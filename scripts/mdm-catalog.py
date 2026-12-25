#!/usr/bin/env python3
# ==============================================================================
# Datei:        scripts/mdm-catalog.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.25.09.00.00
# Beschreibung: Baut den Katalog der iPhone-/iPad-Einstellungen fuer das MDM aus
#               Apples offenem Schema (github.com/apple/device-management, MIT).
# ==============================================================================
"""
Apple veroeffentlicht zu jeder iOS-Version alle Profile, Deklarationen und
Statuswerte als YAML. Daraus entsteht hier EINE kompakte JSON-Datei, die der
Server ausliefert und prueft und aus der die Oberflaeche ihre Formulare baut.
Neue iOS-Version = neuer Lauf dieses Skripts, kein neuer Code:

    git clone --depth 1 https://github.com/apple/device-management /tmp/apple-dm
    python3 scripts/mdm-catalog.py /tmp/apple-dm

Es bleibt nur, was auf iPhone und iPad gilt. Die deutschen Bezeichnungen stehen
getrennt in ``app/mdm/schema/de.json`` und ueberleben einen neuen Lauf.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "server" / "backend" / "app" / "mdm" / "schema" / "apple.json"
SCHEMA = 1

# Teile, die der Server selbst baut (Registrierung, Statusabo, Testmuster) -
# in einer Richtlinie haetten sie nichts verloren.
HIDDEN = {
    "CommonPayloadKeys", "TopLevel", "com.apple.mdm", "com.apple.declarations", "com.apple.osxserver.account",
    "com.apple.configuration.legacy", "com.apple.configuration.legacy.interactive",
    "com.apple.configuration.management.status-subscriptions", "com.apple.configuration.management.test",
    "com.apple.configuration.app.managed", "com.apple.configuration.watch.enrollment",
}
# Schluessel, die jede Nutzlast traegt - setzt der Server.
COMMON = {"PayloadType", "PayloadVersion", "PayloadIdentifier", "PayloadUUID", "PayloadDisplayName",
          "PayloadDescription", "PayloadOrganization"}


def ios(node: dict | None) -> dict:
    return (node or {}).get("iOS") or {}


def text(value: str | None, limit: int = 420) -> str:
    """Beschreibung ohne Markdown-Ballast, auf ganze Saetze gekuerzt."""
    out = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value or "")
    out = re.sub(r"^>\s?", "", out, flags=re.M)
    out = re.sub(r"[ \t]*\n(?![\n\-*\d])", " ", out)
    out = re.sub(r"[ \t]{2,}", " ", out).replace("`", "").strip()
    if len(out) <= limit:
        return out
    cut = out[:limit]
    stop = max(cut.rfind(". "), cut.rfind(".\n"))
    return (cut[:stop + 1] if stop > limit // 3 else cut.rstrip() + " …").strip()


def version(value) -> str:
    value = str(value or "")
    return "" if value in ("", "n/a", "None") else value


def key_out(node: dict, parent: dict, path: tuple = ()) -> dict | None:
    """Ein Schluessel samt Unterschluesseln; None, wenn er auf iOS nicht gilt.

    Apples YAML verweist an einigen Stellen auf sich selbst (Ordner in Ordnern).
    Eine Ebene davon reicht - tiefer geht es auf dem Geraet auch nicht.
    """
    own = ios(node.get("supportedOS"))
    if str(own.get("introduced")) == "n/a" or path.count(id(node)) > 1:
        return None
    path = (*path, id(node))
    eff = {**parent, **{k: v for k, v in own.items() if k in ("introduced", "deprecated", "removed", "supervised")}}
    ue = (own.get("userenrollment") or {}).get("mode")
    if ue:
        eff["byod"] = ue
    out: dict = {"k": str(node.get("key")), "t": str(node.get("type", "<any>")).strip("<>")}
    title = str(node.get("title") or "").strip()
    if title and title != out["k"]:
        out["l"] = title
    if node.get("content"):
        out["d"] = text(node["content"])
    if node.get("presence") == "required":
        out["r"] = 1
    if node.get("rangelist") is not None:
        out["e"] = node["rangelist"]
    if "default" in node and node["default"] is not None:
        out["def"] = node["default"]
    rng = node.get("range") or {}
    if rng.get("min") is not None:
        out["min"] = rng["min"]
    if rng.get("max") is not None:
        out["max"] = rng["max"]
    if node.get("format"):
        out["fmt"] = str(node["format"])
    if node.get("valuetype") or node.get("subtype"):
        out["vt"] = str(node.get("valuetype") or node.get("subtype"))
    if node.get("assettypes"):
        out["asset"] = list(node["assettypes"])
    for src, dst in (("introduced", "os"), ("deprecated", "dep"), ("removed", "rem")):
        if version(eff.get(src)) and version(eff.get(src)) != version(parent.get(src)):
            out[dst] = version(eff.get(src))
    if bool(eff.get("supervised")) and not parent.get("supervised"):
        out["s"] = 1
    if eff.get("byod") == "forbidden" and parent.get("byod") != "forbidden":
        out["nb"] = 1
    subs = [s for s in (key_out(c, eff, path) for c in node.get("subkeys") or []) if s]
    if subs:
        out["keys"] = subs
    return out


def item(path: Path, kind: str, type_key: str) -> tuple[str, dict] | None:
    doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    payload = doc["payload"]
    name = str(payload.get(type_key) or "")
    own = ios(payload.get("supportedOS"))
    if not own or not version(own.get("introduced")) or name in HIDDEN:
        return None
    parent = {"introduced": own.get("introduced"), "deprecated": own.get("deprecated"),
              "removed": own.get("removed"), "supervised": bool(own.get("supervised")),
              "byod": (own.get("userenrollment") or {}).get("mode") or "allowed"}
    variant = re.search(r"\((\w+)\)\.yaml$", path.name)
    out: dict = {"kind": kind, "title": str(doc.get("title") or name), "os": version(own.get("introduced")),
                 "text": text(doc.get("description"))}
    for src, dst in (("deprecated", "dep"), ("removed", "rem")):
        if version(own.get(src)):
            out[dst] = version(own.get(src))
    if kind == "payload":
        out["multi"] = bool(own.get("multiple"))
        if own.get("supervised"):
            out["s"] = 1
        if parent["byod"] == "forbidden":
            out["nb"] = 1
    elif kind == "configuration":
        enrollments = own.get("allowed-enrollments") or []
        if "device" not in enrollments and "supervised" in enrollments:
            out["s"] = 1
        if "user" not in enrollments:
            out["nb"] = 1
        out["multi"] = payload.get("apply") != "single"
    out["keys"] = [k for k in (key_out(n, parent) for n in doc.get("payloadkeys") or [])
                   if k and not (kind == "payload" and k["k"] in COMMON)]
    return name + (f"#{variant.group(1)}" if variant else ""), out


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    src = Path(sys.argv[1]).resolve()
    commit = subprocess.run(["git", "-C", str(src), "log", "-1", "--format=%H|%cs|%s"], check=True,
                            capture_output=True, text=True).stdout.strip().split("|", 2)
    items: dict = {}
    for folder, kind, type_key in (
            ("mdm/profiles", "payload", "payloadtype"),
            ("declarative/declarations/configurations", "configuration", "declarationtype"),
            ("declarative/declarations/assets", "asset", "declarationtype")):
        for path in sorted((src / folder).glob("*.yaml")):
            found = item(path, kind, type_key)
            if found:
                items[found[0]] = found[1]
    status = []
    for path in sorted((src / "declarative/status").glob("*.yaml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        own = ios(doc["payload"].get("supportedOS"))
        name = str(doc["payload"].get("statusitemtype") or "")
        if name and version(own.get("introduced")) and not name.startswith("test."):
            status.append({"name": name, "title": doc.get("title"), "os": version(own.get("introduced")),
                           "enr": own.get("allowed-enrollments") or []})
    skip = []
    for node in yaml.safe_load((src / "other/skipkeys.yaml").read_text(encoding="utf-8"))["payloadkeys"]:
        own = ios(node.get("supportedOS"))
        if not own:                                                 # ohne Angabe: seit jeher und überall
            own = {"introduced": "7.0"}
        if version(own.get("introduced")) and not version(own.get("removed")):
            skip.append({"key": node["key"], "title": re.sub(r"^Skip (.+?)( setup)?( pane)?$", r"\1", node["title"]),
                         "os": version(own.get("introduced")), **({"dep": version(own["deprecated"])}
                                                                  if version(own.get("deprecated")) else {})})
    out = {
        "schema": SCHEMA,
        "source": {"url": "https://github.com/apple/device-management", "commit": commit[0], "date": commit[1],
                   "release": commit[2],
                   "license": "MIT License, Copyright © 2022-2026 Apple Inc."},
        "items": items, "status": status, "skip": skip,
    }
    TARGET.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":"), sort_keys=False, default=str) + "\n",
                      encoding="utf-8")

    def count(keys: list) -> int:
        return sum(1 + count(k.get("keys") or []) for k in keys)
    keys = sum(count(v["keys"]) for v in items.values())
    print(f"{TARGET.relative_to(ROOT)}: {len(items)} Bausteine, {keys} Schlüssel, {len(status)} Statuswerte, "
          f"{len(skip)} Einrichtungsseiten, {TARGET.stat().st_size // 1024} KB ({commit[2]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
