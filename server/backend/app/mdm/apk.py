# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.12.10.00
# Beschreibung: RIMPERIO - Android-Pakete (.apk) lesen: Kennung, Version, Name, Unterschrift
# ==============================================================================
"""
In einer .apk liegt das Manifest nicht als Text, sondern in Androids
Binärform; der angezeigte Name steht noch einmal woanders (resources.arsc).
Gelesen wird nur, was die Verwaltung braucht. Alles in der Datei gilt als
fremd: jeder Zugriff ist auf ihre Länge begrenzt, ein Fehler heißt
„kein lesbares App-Paket“.

Die Unterschrift (Prüfsumme des Zertifikats) entscheidet bei Android, ob sich
eine neue Fassung über die alte installieren lässt - darum prüft RIMPERIO sie
schon beim Hochladen.
"""
from __future__ import annotations

import hashlib
import struct
import zipfile
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

ATTR = {0x0101021B: "versionCode", 0x0101021C: "versionName", 0x01010576: "versionCodeMajor", 0x0101020C: "minSdkVersion",
        0x01010270: "targetSdkVersion", 0x01010001: "label"}
STRING, REFERENCE = 0x03, 0x01
SIG_BLOCKS = (0x1B93AD61, 0xF05368C0, 0x7109871A)                    # v3.1, v3, v2
MAX_PART = 64 * 1024 * 1024
# Android-Version je API-Stufe - für „braucht mindestens“
SDK = {21: "5.0", 22: "5.1", 23: "6.0", 24: "7.0", 25: "7.1", 26: "8.0", 27: "8.1", 28: "9", 29: "10", 30: "11", 31: "12",
       32: "12", 33: "13", 34: "14", 35: "15", 36: "16", 37: "17"}


class ApkError(ValueError):
    pass


def android_version(sdk: Any) -> str:
    try:
        number = int(sdk)
    except (TypeError, ValueError):
        return ""
    return "" if number < 21 else SDK.get(number, str(number - 20))


def _u16(raw: bytes, at: int) -> int:
    return struct.unpack_from("<H", raw, at)[0]


def _u32(raw: bytes, at: int) -> int:
    return struct.unpack_from("<I", raw, at)[0]


def _chunks(raw: bytes, start: int, end: int) -> Iterator[Tuple[int, int, int, int]]:
    """(Art, Anfang, Länge des Kopfs, Ende)"""
    while start + 8 <= end:
        kind, head, size = struct.unpack_from("<HHI", raw, start)
        if size < 8 or start + size > end:
            return
        yield kind, start, head, start + size
        start += size


def _strings(raw: bytes, start: int, head: int, end: int) -> List[str]:
    count, _, flags, offset = struct.unpack_from("<IIII", raw, start + 8)
    if count > 1_000_000:
        raise ApkError("zu viele Texte")
    base, out = start + offset, []
    for i in range(count):
        at = base + _u32(raw, start + head + 4 * i)
        if at >= end:
            out.append("")
        elif flags & 0x100:                                         # UTF-8: Zeichenzahl, Bytezahl, Text
            at += 2 if raw[at] & 0x80 else 1
            size = raw[at]
            at += 1
            if size & 0x80:
                size = ((size & 0x7F) << 8) | raw[at]
                at += 1
            out.append(raw[at:at + size].decode("utf-8", "replace"))
        else:
            size = _u16(raw, at)
            at += 2
            if size & 0x8000:
                size = ((size & 0x7FFF) << 16) | _u16(raw, at)
                at += 2
            out.append(raw[at:at + 2 * size].decode("utf-16-le", "replace"))
    return out


def _manifest(raw: bytes) -> Dict[str, Any]:
    if len(raw) < 8 or _u16(raw, 0) != 0x0003:
        raise ApkError("kein Manifest")
    pool: List[str] = []
    ids: List[int] = []
    out: Dict[str, Any] = {}
    for kind, start, head, end in _chunks(raw, _u16(raw, 2), min(len(raw), _u32(raw, 4))):
        if kind == 0x0001:
            pool = _strings(raw, start, head, end)
        elif kind == 0x0180:
            ids = [_u32(raw, at) for at in range(start + head, end - 3, 4)]
        elif kind == 0x0102:
            tag = pool[_u32(raw, start + head + 4)]
            if tag not in ("manifest", "uses-sdk", "application"):
                continue
            first, size, count = struct.unpack_from("<HHH", raw, start + head + 8)
            for i in range(count):
                at = start + head + first + i * size
                name, text, value_kind, value = _u32(raw, at + 4), _u32(raw, at + 8), raw[at + 15], _u32(raw, at + 16)
                key = ATTR.get(ids[name]) if name < len(ids) else None
                key = key or (pool[name] if name < len(pool) else "")
                if value_kind == STRING:
                    value = pool[value] if value < len(pool) else ""
                elif value_kind == REFERENCE:
                    value = ("ref", value)
                elif text != 0xFFFFFFFF and text < len(pool):
                    value = pool[text]
                out.setdefault(f"{tag}.{key}", value)
            if tag == "application":
                break
    return out


def _resource(raw: bytes, wanted: int, depth: int = 0) -> str:
    """Text zu einer Nummer aus resources.arsc - deutsch, wenn vorhanden."""
    if depth > 4 or len(raw) < 12 or _u16(raw, 0) != 0x0002:
        return ""
    pool: List[str] = []
    found: Dict[str, Tuple[int, int]] = {}
    for kind, start, head, end in _chunks(raw, _u16(raw, 2), min(len(raw), _u32(raw, 4))):
        if kind == 0x0001 and not pool:
            pool = _strings(raw, start, head, end)
        elif kind == 0x0200 and _u32(raw, start + 8) == wanted >> 24:
            for inner, at, inner_head, inner_end in _chunks(raw, start + head, end):
                if inner != 0x0201 or raw[at + 8] != (wanted >> 16) & 0xFF:
                    continue
                value = _entry(raw, at, inner_head, inner_end, wanted & 0xFFFF)
                if value is not None:
                    language = raw[at + 28:at + 30]
                    found.setdefault("de" if language == b"de" else "" if language == b"\0\0" else "other", value)
    for language in ("de", "", "other"):
        if language in found:
            value_kind, value = found[language]
            if value_kind == STRING:
                return pool[value] if value < len(pool) else ""
            if value_kind == REFERENCE and value != wanted:
                return _resource(raw, value, depth + 1)
    return ""


def _entry(raw: bytes, at: int, head: int, end: int, index: int) -> Optional[Tuple[int, int]]:
    flags, count, first = raw[at + 9], _u32(raw, at + 12), _u32(raw, at + 16)
    offset = None
    if flags & 0x01:                                                # nur belegte Einträge
        for i in range(count):
            if _u16(raw, at + head + 4 * i) == index:
                offset = _u16(raw, at + head + 4 * i + 2) * 4
    elif index < count:
        offset = _u16(raw, at + head + 2 * index) if flags & 0x02 else _u32(raw, at + head + 4 * index)
        if flags & 0x02:
            offset = None if offset == 0xFFFF else offset * 4
        elif offset == 0xFFFFFFFF:
            offset = None
    if offset is None or at + first + offset + 8 > end:
        return None
    entry = at + first + offset
    entry_flags = _u16(raw, entry + 2)
    if entry_flags & 0x08:                                          # Kurzform
        return entry_flags >> 8, _u32(raw, entry + 4)
    if entry_flags & 0x01:                                          # Liste, kein Text
        return None
    value = entry + _u16(raw, entry)
    return raw[value + 3], _u32(raw, value + 4)


def _prefixed(raw: bytes, at: int) -> Tuple[bytes, int]:
    size = _u32(raw, at)
    if at + 4 + size > len(raw):
        raise ApkError("Unterschrift nicht lesbar")
    return raw[at + 4:at + 4 + size], at + 4 + size


def signer(path: Path) -> str:
    """SHA-256 des Zertifikats, mit dem die Datei unterschrieben ist ("" = nicht zu finden)."""
    with path.open("rb") as handle:
        size = handle.seek(0, 2)
        tail_at = max(0, size - 66_000)
        handle.seek(tail_at)
        tail = handle.read()
        end = tail.rfind(b"PK\x05\x06")
        if end < 0:
            return ""
        directory = _u32(tail, end + 16)
        if directory < 32:
            return ""
        handle.seek(directory - 24)
        foot = handle.read(24)
        if foot[8:] != b"APK Sig Block 42":
            return _signer_v1(path)
        length = struct.unpack_from("<Q", foot, 0)[0]
        if length > MAX_PART or length + 8 > directory:
            return ""
        handle.seek(directory - length)
        block = handle.read(length - 24)
    found: Dict[int, bytes] = {}
    at = 0
    while at + 12 <= len(block):
        part = struct.unpack_from("<Q", block, at)[0]
        if part < 4 or at + 8 + part > len(block):
            break
        found[_u32(block, at + 8)] = block[at + 12:at + 8 + part]
        at += 8 + part
    for kind in SIG_BLOCKS:
        if kind in found:
            first, _ = _prefixed(_prefixed(found[kind], 0)[0], 0)
            signed, _ = _prefixed(first, 0)
            _, after = _prefixed(signed, 0)                         # Prüfsummen
            cert, _ = _prefixed(_prefixed(signed, after)[0], 0)
            return hashlib.sha256(cert).hexdigest()
    return _signer_v1(path)


def _signer_v1(path: Path) -> str:
    from asn1crypto import cms
    with zipfile.ZipFile(path) as archive:
        for info in archive.infolist():
            name = info.filename.upper()
            if name.startswith("META-INF/") and name.endswith((".RSA", ".EC", ".DSA")) and info.file_size < 1 << 20:
                certs = cms.ContentInfo.load(archive.read(info))["content"]["certificates"]
                return hashlib.sha256(certs[0].chosen.dump()).hexdigest()
    return ""


def read(path: Path) -> Dict[str, Any]:
    """Kennung, Version, Name und Unterschrift. Wirft ApkError mit Klartext."""
    try:
        with zipfile.ZipFile(path) as archive:
            known = {i.filename: i for i in archive.infolist()}
            if "AndroidManifest.xml" not in known:
                inner = any(n.endswith(".apk") for n in known)
                raise ApkError("Das ist ein Bündel aus mehreren Paketen (.apks, .xapk). Bitte die einzelne .apk hochladen."
                               if inner else "In der Datei steckt keine Android-App (.apk).")
            if known["AndroidManifest.xml"].file_size > MAX_PART:
                raise ApkError("Die Datei ist kein lesbares App-Paket (.apk).")
            data = _manifest(archive.read("AndroidManifest.xml"))
            label = data.get("application.label")
            if isinstance(label, tuple):
                table = known.get("resources.arsc")
                label = _resource(archive.read("resources.arsc"), label[1]) if table and table.file_size <= MAX_PART else ""
        if data.get("manifest.split"):
            raise ApkError("Das ist nur ein Teil einer App (Split). Bitte die vollständige .apk hochladen.")
        version = data.get("manifest.versionName")
        code = int(data.get("manifest.versionCode") or 0) | (int(data.get("manifest.versionCodeMajor") or 0) << 32)
        out = {"identifier": str(data.get("manifest.package") or ""), "version": version if isinstance(version, str) else "",
               "version_code": str(code), "name": str(label or ""), "min_sdk": int(data.get("uses-sdk.minSdkVersion") or 1),
               "signer": signer(path), "warnings": []}
    except ApkError:
        raise
    except (zipfile.BadZipFile, struct.error, IndexError, KeyError, ValueError, TypeError, OSError) as exc:
        raise ApkError("Die Datei ist kein lesbares App-Paket (.apk).") from exc
    if not out["identifier"]:
        raise ApkError("In der App fehlt der Paketname.")
    if not out["signer"]:
        raise ApkError("Die App ist nicht unterschrieben - Android installiert sie so nicht.")
    out["min_os"] = android_version(out["min_sdk"])
    return out
