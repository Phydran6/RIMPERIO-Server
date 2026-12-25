# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.15.00.00
# Beschreibung: RIMPERIO - Android: Richtlinien in einen Soll-Zustand für das Gerät übersetzen
# ==============================================================================
"""
Ein iPhone bekommt jede Richtlinie einzeln und mischt selbst. Android kennt
keine Richtlinien, nur Schalter - hier werden darum alle zugewiesenen
Richtlinien zu **einem** Soll-Zustand zusammengefasst. Die App auf dem Gerät
(android-agent/ in RIMPERIO-App) stellt ihn her und meldet je Teil zurück, ob
es geklappt hat.

Widersprechen sich zwei Richtlinien, gewinnt die strengere; bei Werten, die
nicht strenger oder lockerer sein können (Proxy, Hintergrundbild), die mit der
höheren Priorität.

Die Einschränkungen schickt der Server unter ihrem Namen in Android
(``no_config_wifi``). Neue Schalter brauchen damit nur einen Eintrag in
``schema/android.json`` und keine neue App.
"""
from __future__ import annotations

import base64
import re
from typing import Any, Dict, List, Optional, Tuple

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12

from . import catalog, pki

LEVELS = ["none", "low", "medium", "high"]
CHROME = "com.android.chrome"


def restrictions() -> Dict[str, Dict[str, Any]]:
    """Schalter der Einschränkungen: Feldname -> Beschreibung."""
    return {k["k"]: k for k in (catalog.get("android.restrictions") or {}).get("keys") or []}


def _obstacle(key: Dict[str, Any], os_version: str, owner: bool) -> str:
    if key.get("s") and not owner:
        return "nur auf vollständig verwalteten Geräten"
    if key.get("w") and owner:
        return "nur im Arbeitsprofil"
    if key.get("os") and os_version and catalog.version_tuple(os_version) < catalog.version_tuple(key["os"]):
        return f"braucht Android {catalog.version_tuple(key['os'])[0]}"
    return ""


def names(values: Any) -> List[str]:
    """Listenfelder kommen als ["a"] oder [{"Package": "a"}]."""
    out: List[str] = []
    for value in values or []:
        text = str(next(iter(value.values()), "") if isinstance(value, dict) else value).strip()
        if text and text not in out:
            out.append(text)
    return out


def _pem(data: str) -> str:
    return pki.load_cert(catalog.decode(data)).public_bytes(serialization.Encoding.PEM).decode()


def _key_file(data: str, password: str) -> Dict[str, Any]:
    """.p12 öffnen und so weitergeben, dass Android es ohne Kennwort lesen kann."""
    try:
        key, cert, more = pkcs12.load_key_and_certificates(catalog.decode(data), (password or "").encode() or None)
    except ValueError as exc:
        raise ValueError("Die .p12-Datei lässt sich mit diesem Kennwort nicht öffnen") from exc
    if key is None or cert is None:
        raise ValueError("In der .p12-Datei fehlt der Schlüssel oder das Zertifikat")
    raw = key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    return {"key": base64.b64encode(raw).decode(), "algorithm": "EC" if "EllipticCurve" in type(key).__name__ else "RSA",
            "certs": [c.public_bytes(serialization.Encoding.PEM).decode() for c in [cert, *more]]}


class Builder:
    """Sammelt die Bausteine. ``parts``: Baustein -> Teile des Soll-Zustands, von denen er abhängt."""

    def __init__(self, os_version: str, owner: bool):
        self.os_version, self.owner = os_version or "", owner
        self.out: Dict[str, Any] = {"restrictions": [], "off": [], "wifi": [], "ca": [], "certs": [], "settings": []}
        self.parts: Dict[str, List[str]] = {}
        self.notes: Dict[str, str] = {}

    # --- Hilfen --------------------------------------------------------------
    def _need(self, section: str, *keys: str) -> None:
        self.parts.setdefault(section, []).extend(k for k in keys if k not in self.parts.get(section, []))

    def _first(self, name: str, value: Any) -> None:
        self.out.setdefault(name, value)

    def _add(self, name: str, values: List[Any]) -> None:
        known = self.out.setdefault(name, [])
        known.extend(v for v in values if v not in known)

    def _least(self, target: Dict[str, Any], name: str, value: Any) -> None:
        if value:
            target[name] = min(int(value), target.get(name) or int(value))

    def _usable(self, item: Dict[str, Any], values: Dict[str, Any], section: str) -> Dict[str, Any]:
        """Felder weglassen, die dieses Gerät nicht kennt - und merken, welche."""
        keys = {k["k"]: k for k in item.get("keys") or []}
        out, left = {}, []
        for name, value in values.items():
            reason = _obstacle(keys.get(name) or {}, self.os_version, self.owner)
            if reason:
                left.append(f"{keys[name]['l']} ({reason})")
            else:
                out[name] = value
        if left:
            self.notes[section] = "Ohne: " + ", ".join(left[:6]) + (" …" if len(left) > 6 else "")
        return out

    def add(self, section: str, item_type: str, values: Dict[str, Any], sid: str) -> None:
        """``section``: „Richtlinie/Baustein“, ``sid``: Kennung des Bausteins allein (für Verweise)."""
        item = catalog.get(item_type)
        values = self._usable(item, values, section)
        getattr(self, "_" + item_type.partition(".")[2].replace("-", "_"))(section, values, sid)
        self.parts.setdefault(section, [])

    # --- Bausteine -----------------------------------------------------------
    def _restrictions(self, section: str, values: Dict[str, Any], sid: str) -> None:
        keys = restrictions()
        for name, value in values.items():
            key = keys.get(name)
            if key is not None and key["x"] == "backup_service" and value:      # ab Werk aus: ausdrücklich einschalten
                self.out["backup"] = True
                self._need(section, "backup")
            if key is None or bool(value) != bool(key.get("xv")):
                continue
            if re.match(r"^(no_|disallow_|ensure_|allow_)", key["x"]):
                self._add("restrictions", [key["x"]])
                self._need(section, f"restriction:{key['x']}")
            else:
                self._add("off", [key["x"]])
                self._need(section, f"off:{key['x']}")

    def _passcode(self, section: str, values: Dict[str, Any], sid: str) -> None:
        code = self.out.setdefault("passcode", {})
        for name, short in (("Complexity", "complexity"), ("WorkComplexity", "work_complexity")):
            level = values.get(name)
            if level in LEVELS:
                code[short] = LEVELS[max(LEVELS.index(level), LEVELS.index(code.get(short) or "none"))]
        for name, short in (("LockAfter", "lock_after"), ("StrongAuthHours", "strong_auth_hours"),
                            ("MaxFailed", "max_failed"), ("ExpireDays", "expire_days")):
            self._least(code, short, values.get(name))
        for key in (catalog.get("android.passcode") or {}).get("keys") or []:
            if key.get("kg") and values.get(key["k"]) is False:
                off = code.setdefault("keyguard_off", [])
                if key["kg"] not in off:
                    off.append(key["kg"])
        self._need(section, "passcode")

    def _frp(self, section: str, values: Dict[str, Any], sid: str) -> None:
        self._add("frp", names(values.get("Accounts")))
        self._need(section, "frp")

    def _wifi(self, section: str, values: Dict[str, Any], sid: str) -> None:
        kind = values.get("Security") or "wpa"
        entry: Dict[str, Any] = {"id": sid, "ssid": values["SSID"], "security": kind, "hidden": bool(values.get("Hidden")),
                                 "random_mac": values.get("RandomMac", True)}
        if kind in ("wpa", "wpa3"):
            if len(str(values.get("Password") or "")) < 8:
                raise ValueError("WLAN: Das Kennwort hat mindestens 8 Zeichen")
            entry["password"] = values["Password"]
        elif kind == "eap":
            entry["eap"] = {short: values[name] for name, short in (
                ("EapMethod", "method"), ("Phase2", "phase2"), ("Identity", "identity"), ("AnonymousIdentity", "anonymous"),
                ("UserPassword", "password"), ("Domain", "domain"), ("ClientCert", "cert")) if values.get(name)}
            if values.get("ServerCA"):
                entry["eap"]["ca"] = _pem(values["ServerCA"])
            entry["eap"].setdefault("method", "peap")
        self.out["wifi"].append(entry)
        self._need(section, f"wifi:{sid}")

    def _dns(self, section: str, values: Dict[str, Any], sid: str) -> None:
        self._first("dns", {"host": values.get("Host") or ""})
        self._need(section, "dns")

    def _vpn(self, section: str, values: Dict[str, Any], sid: str) -> None:
        self._first("vpn", {"package": values["Package"], "lockdown": bool(values.get("Lockdown"))})
        self._need(section, "vpn")

    def _proxy(self, section: str, values: Dict[str, Any], sid: str) -> None:
        if not values.get("Pac") and not values.get("Host"):
            raise ValueError("Proxy: Server oder PAC-Datei fehlt")
        self._first("proxy", {"host": values.get("Host") or "", "port": int(values.get("Port") or 8080),
                              "exclude": names(values.get("Exclude")), "pac": values.get("Pac") or ""})
        self._need(section, "proxy")

    def _ca(self, section: str, values: Dict[str, Any], sid: str) -> None:
        self.out["ca"].append({"id": sid, "pem": _pem(values["File"])})
        self._need(section, f"ca:{sid}")

    def _device_cert(self, section: str, values: Dict[str, Any], sid: str) -> None:
        # Was im Zertifikat steht, entscheidet der Server beim Ausstellen - hier nur der Auftrag.
        self.out["certs"].append({"id": sid, "issue": section, "days": int(values.get("Days") or 365)})
        self._need(section, f"cert:{sid}")

    def _client_cert(self, section: str, values: Dict[str, Any], sid: str) -> None:
        self.out["certs"].append({"id": sid, **_key_file(values["File"], values.get("Password") or "")})
        self._need(section, f"cert:{sid}")

    def _apps(self, section: str, values: Dict[str, Any], sid: str) -> None:
        rules = self.out.setdefault("app_rules", {})
        for name, short in (("Blocked", "blocked"), ("Keep", "keep"), ("StayAwake", "stay_awake"), ("System", "system")):
            known = rules.setdefault(short, [])
            known.extend(n for n in names(values.get(name)) if n not in known)
        if values.get("Mode") == "allow":
            allowed = names(values.get("Allowed"))
            rules["allowed"] = [a for a in rules["allowed"] if a in allowed] if "allowed" in rules else allowed
        rules["hide"] = bool(rules.get("hide")) or bool(values.get("Hide"))
        if values.get("Permissions"):
            rules.setdefault("permission_policy", values["Permissions"])
        known_rules = {(r["package"], r["permission"]) for r in rules.setdefault("permissions", [])}
        for rule in values.get("PermissionRules") or []:
            if (rule.get("Package"), rule.get("Permission")) not in known_rules:
                rules["permissions"].append({"package": rule["Package"], "permission": rule["Permission"],
                                             "state": rule["State"]})
        accounts = rules.setdefault("accounts", [])
        accounts.extend(a for a in names(values.get("Accounts")) if a not in accounts)
        self._need(section, "app_rules")

    def _web(self, section: str, values: Dict[str, Any], sid: str) -> None:
        web = self.out.setdefault("chrome", {})
        for name, short in (("Block", "URLBlocklist"), ("Allow", "URLAllowlist")):
            entries = names(values.get(name))
            if entries:
                web[short] = web.get(short, []) + [e for e in entries if e not in web.get(short, [])]
        if values.get("SafeSites"):
            web["SafeSitesFilterBehavior"] = 1
        if values.get("SafeSearch"):
            web["ForceGoogleSafeSearch"] = True
        level = {"moderate": 1, "strict": 2}.get(values.get("YouTube") or "", 0)
        if level:
            web["ForceYouTubeRestrict"] = max(level, web.get("ForceYouTubeRestrict", 0))
        if values.get("allowIncognito") is False:
            web["IncognitoModeAvailability"] = 1
        if values.get("allowPasswords") is False:
            web["PasswordManagerEnabled"] = False
        if values.get("Homepage"):
            web.setdefault("HomepageLocation", values["Homepage"])
            web.setdefault("HomepageIsNewTabPage", False)
        self._need(section, "chrome")

    def _kiosk(self, section: str, values: Dict[str, Any], sid: str) -> None:
        packages, url = names(values.get("Apps")), values.get("Url") or ""
        if not packages and not url:
            raise ValueError("Kiosk: Bitte Apps oder eine Webseite angeben")
        shown = {"showHome": "home", "showOverview": "overview", "showNotifications": "notifications",
                 "showStatus": "status", "showPower": "power", "useLock": "keyguard"}
        self._first("kiosk", {"apps": packages, "url": url, "reload": int(values.get("Reload") or 0),
                              "auto_start": bool(values.get("AutoStart")), "screen_on": bool(values.get("ScreenOn")),
                              "exit_code": str(values.get("ExitCode") or ""),
                              "features": [short for name, short in shown.items() if values.get(name)]})
        self._need(section, "kiosk")

    def _device(self, section: str, values: Dict[str, Any], sid: str) -> None:
        known = self.out.setdefault("device", {})
        for name, short in (("LockText", "lock_text"), ("SupportShort", "support_short"), ("SupportLong", "support_long"),
                            ("AutoTime", "auto_time"), ("TimeZone", "time_zone"), ("ScreenTimeout", "screen_timeout"),
                            ("Brightness", "brightness"), ("Location", "location")):
            if name in values:
                known.setdefault(short, values[name])
                self._need(section, f"device:{short}")
        if values.get("Wallpaper"):
            known.setdefault("wallpaper", {"image": values["Wallpaper"], "where": int(values.get("WallpaperWhere") or 3)})
            self._need(section, "device:wallpaper")

    def _custom(self, section: str, values: Dict[str, Any], sid: str) -> None:
        for name in names(values.get("Restrictions")):
            self._add("restrictions", [name])
            self._need(section, f"restriction:{name}")
        for entry in values.get("Settings") or []:
            row = {"where": entry.get("Where") or "global", "name": entry["Name"], "value": str(entry["Value"])}
            if not any((r["where"], r["name"]) == (row["where"], row["name"]) for r in self.out["settings"]):
                self.out["settings"].append(row)
            self._need(section, f"setting:{row['where']}/{row['name']}")

    def policy(self) -> Dict[str, Any]:
        out = {k: v for k, v in self.out.items() if v not in (None, [], {})}
        out["restrictions"] = sorted(self.out["restrictions"])
        out["off"] = sorted(self.out["off"])
        return out


def probe(section: Dict[str, Any], secrets: Dict[str, str]) -> None:
    """Beim Speichern einmal übersetzen - falsche Angaben fallen so auf, bevor ein Gerät sie bekommt."""
    try:
        Builder("99", (catalog.get(section["type"]) or {}).get("w") is None).add(
            "0/0", section["type"], catalog.join_secrets(section.get("values") or {}, secrets), section["id"])
    except KeyError as exc:
        raise ValueError(f"{catalog.title(section['type'])}: {exc.args[0]} fehlt") from exc


def section_state(keys: List[str], report: Dict[str, Any]) -> Tuple[str, str]:
    """(ok | partial | pending | failed, Fehlertext) eines Bausteins aus der Rückmeldung des Geräts."""
    errors = [str(report[k]) for k in keys if report.get(k)]
    if errors:
        return ("failed" if len(errors) == len(keys) else "partial"), "; ".join(dict.fromkeys(errors))[:300]
    return ("ok" if all(k in report for k in keys) else "pending"), ""


def profile_state(states: List[str]) -> str:
    if any(s in ("failed", "partial") for s in states):
        return "partial" if any(s in ("ok", "partial") for s in states) else "failed"
    return "installed" if all(s == "ok" for s in states) else "pending"


def describe(item: Dict[str, Any], *, os_version: str, owner: bool) -> Optional[str]:
    """Warum passt der ganze Baustein nicht? None = passt."""
    return _obstacle(item, os_version, owner) or None
