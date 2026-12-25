# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.18.00.00
# Beschreibung: RIMPERIO - Familie: Regeln eines Kindes als Richtlinien für iPhone, iPad und Android
# ==============================================================================
"""
Die Einstellungen laufen als gewöhnliche Richtlinie über app/mdm - mit
Rückmeldung, Wiederholung und Push. In der Liste der Richtlinien erscheinen
sie nicht (``options.family``), sonst änderte sie jemand von Hand.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List

# Geht auf iPhones immer: Telefon, Nachrichten, Uhr (Wecker!), „Wo ist?“ und die Seite „Mehr Zeit“
APPLE_ALWAYS = ("com.apple.mobilephone", "com.apple.MobileSMS", "com.apple.mobiletimer", "com.apple.findmy", "com.apple.webapp")
APPLE_AGE = {4: 100, 9: 200, 12: 300, 17: 600}
_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*(\.[A-Za-z0-9_-]+)+$")
_PACKAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")


def ids(names: List[str], *, android: bool = False) -> List[str]:
    """Nur was eine App-Kennung sein kann - Programme vom PC (steam.exe) bleiben draußen."""
    return [n for n in names or [] if (_PACKAGE if android else _ID).match(n) and not n.lower().endswith(".exe")]


def _section(kind: str, values: Dict[str, Any], number: int) -> Dict[str, Any]:
    return {"id": f"fa{number:06d}", "type": kind, "name": "", "values": values}


def apple(rules: Dict[str, Any], mode: str, ask_url: str) -> List[Dict[str, Any]]:
    """``mode``: open | learning | blocked - danach richtet sich, welche Apps zu sehen sind."""
    limits: Dict[str, Any] = {
        "forceAutomaticDateAndTime": True, "allowEraseContentAndSettings": False,
        "allowUIConfigurationProfileInstallation": False, "allowMarketplaceAppInstallation": False,
        "allowWebDistributionAppInstallation": False, "allowInAppPurchases": bool(rules["purchases"]),
        "allowAppInstallation": rules["store"] != "off",
    }
    if rules["age"]:
        limits.update(ratingRegion="de", ratingApps=APPLE_AGE[rules["age"]], allowExplicitContent=False)
    if rules["web"] != "off":
        limits.update(allowSafariPrivateBrowsing=False, allowSafariHistoryClearing=False, allowVPNCreation=False)
    if mode == "open":
        blocked = [n for n in ids(rules["blocked"]) if n not in APPLE_ALWAYS]
        if blocked:
            limits["blockedAppBundleIDs"] = blocked
    else:
        limits["allowListedAppBundleIDs"] = list(dict.fromkeys(
            [*APPLE_ALWAYS, *ids(rules["always"]), *(ids(rules["learning"]) if mode == "learning" else [])]))
    out = [_section("com.apple.applicationaccess", limits, 1)]
    if rules["web"] == "strict":
        out.append(_section("com.apple.webcontent-filter", {"FilterType": "BuiltIn", "AllowListBookmarks": [
            {"URL": f"https://{site}", "Title": site} for site in rules["sites_allowed"]]}, 2))
    elif rules["web"] == "adult":
        out.append(_section("com.apple.webcontent-filter", {
            "FilterType": "BuiltIn", "AutoFilterEnabled": True,
            **({"DenyListURLs": [f"https://{s}" for s in rules["sites_blocked"]]} if rules["sites_blocked"] else {}),
            **({"PermittedURLs": [f"https://{s}" for s in rules["sites_allowed"]]} if rules["sites_allowed"] else {})}, 2))
    if ask_url:
        out.append(_section("com.apple.webClip.managed", {"URL": ask_url, "Label": "Mehr Zeit", "IsRemovable": False,
                                                          "FullScreen": True, "IgnoreManifestScope": True}, 3))
    return out


def android(rules: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Das Feste. Zeiten, Pause und neue Apps regelt die Verwaltungs-App nach Plan (engine.payload)."""
    limits: Dict[str, Any] = {
        "allowFactoryReset": False, "allowSafeBoot": False, "allowDateTime": False, "allowDebugging": False,
        "allowMultiUser": False, "allowUserSwitch": False, "allowPrivateSpace": False, "allowUnknownSources": False,
        "allowGrantAdmin": False, "forceVerifyApps": True,
    }
    if rules["store"] == "off":
        limits["allowInstallApps"] = False
    if rules["web"] != "off" or rules["dns"]:
        limits["allowVpnConfig"] = False
    if rules["dns"]:
        limits["allowPrivateDns"] = False
    out = [_section("android.restrictions", limits, 1)]
    if rules["web"] != "off":
        strict = rules["web"] == "strict"
        out.append(_section("android.web", {
            "SafeSites": True, "SafeSearch": True, "YouTube": "strict" if strict else "moderate", "allowIncognito": False,
            "Block": ["*"] if strict else rules["sites_blocked"], "Allow": rules["sites_allowed"]}, 2))
    if rules["dns"]:
        out.append(_section("android.dns", {"Host": rules["dns"]}, 3))
    blocked = ids(rules["blocked"], android=True)
    if blocked:
        out.append(_section("android.apps", {"Mode": "block", "Blocked": blocked}, 4))
    return out
