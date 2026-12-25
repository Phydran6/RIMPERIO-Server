# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.21.30.00
# Beschreibung: RIMPERIO - Baustein „Name, Hintergrundbild und Schalter“ für iPhone und iPad
# ==============================================================================
"""
Manches kann Apple nur als Befehl (``Settings``), nicht als Profil: Gerätename,
Hintergrundbild, Bluetooth ... Jeder Eintrag wird einzeln geprüft - passt einer
nicht zum Gerät, fehlt nur er und nicht der ganze Baustein.
"""
from __future__ import annotations

from typing import Any, Dict, List

from ..models import MdmDevice, MdmOrg
from . import catalog, profiles

SWITCHES = ("Bluetooth", "DataRoaming", "PersonalHotspot")
DEFAULT_APPS = ("WebBrowser", "Calling", "Messaging")


def items(sections: List[dict], secrets: Dict[str, str], device: MdmDevice, org: MdmOrg) -> List[Dict[str, Any]]:
    """Einträge für den Befehl ``Settings``."""
    spec = catalog.get("rimperio.settings")
    known, out = profiles.variables(device, org), []
    for section in sections:
        values = profiles.substitute(catalog.join_secrets(section.get("values") or {}, secrets), known)
        fit = {k["k"]: k for k in spec["keys"] if not catalog.fits(
            {**k, "kind": "settings"}, os_version=device.os_version or "", supervised=bool(device.supervised),
            byod=profiles.is_byod(device))}
        values = profiles.convert("rimperio.settings", spec["keys"],
                                  {k: v for k, v in values.items() if k in fit and v not in (None, "", {})}, {})
        if values.get("DeviceName"):
            out.append({"Item": "DeviceName", "DeviceName": str(values["DeviceName"])[:60]})
        if values.get("Wallpaper"):
            out.append({"Item": "Wallpaper", "Image": values["Wallpaper"], "Where": values.get("WallpaperWhere") or 3})
        out += [{"Item": name, "Enabled": bool(values[name])} for name in SWITCHES if name in values]
        if values.get("TimeZone"):
            out.append({"Item": "TimeZone", "TimeZone": values["TimeZone"]})
        defaults = {name: values[name] for name in DEFAULT_APPS if values.get(name)}
        if defaults:
            out.append({"Item": "DefaultApplications", **defaults})
        options = {target: bool(values[name]) for name, target in (
            ("ActivationLock", "ActivationLockAllowedWhileSupervised"), ("IdleReboot", "IdleRebootAllowed"))
            if name in values}
        if options:
            out.append({"Item": "MDMOptions", "MDMOptions": options})
        if values.get("Accessibility"):
            out.append({"Item": "AccessibilitySettings", **values["Accessibility"]})
        if values.get("SharedDevice") and (device.info or {}).get("IsMultiUser"):
            out.append({"Item": "SharedDeviceConfiguration", **values["SharedDevice"]})
    return out
