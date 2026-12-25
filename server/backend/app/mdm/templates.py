# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.08.00.00
# Beschreibung: RIMPERIO - fertige Vorlagen für Firma und Zuhause
# ==============================================================================
"""
Niemand soll aus hunderten Schaltern sein erstes Regelwerk bauen. Die Vorlagen
sind ein sinnvoller Anfang: anlegen, zuweisen, später ändern.

``needs`` nennt, was nur der Benutzer wissen kann (WLAN-Name, Zertifikat ...).
Solche Vorlagen öffnet die Oberfläche im Editor, statt sie gleich anzulegen.

Apple nimmt Einschränkungen aus mehreren Richtlinien zusammen; es gewinnt immer
die strengere. Vorlagen lassen sich deshalb ohne Sorge kombinieren.
"""
from __future__ import annotations

from typing import Any, Dict, List

RESTRICTIONS, PASSCODE, WIFI = "com.apple.applicationaccess", "com.apple.configuration.passcode.settings", "com.apple.wifi.managed"


def _part(kind: str, values: Dict[str, Any], name: str = "") -> Dict[str, Any]:
    return {"type": kind, "name": name, "values": values}


TEMPLATES: List[Dict[str, Any]] = [
    # --- Firma ----------------------------------------------------------------
    {"key": "company-base", "mode": "company", "kind": "profile", "platform": "apple", "recommended": True,
     "name": "Grundschutz", "text": "Sechsstelliger Code, Sperre nach fünf Minuten, verschlüsselte Sicherung, keine "
                                    "Warnungen bei unsicheren Servern wegklicken.",
     "content": [
         _part(PASSCODE, {"RequirePasscode": True, "RequireComplexPasscode": False, "MinimumLength": 6,
                          "MaximumInactivityInMinutes": 5, "MaximumGracePeriodInMinutes": 0,
                          "MaximumFailedAttempts": 10}),
         _part(RESTRICTIONS, {"forceEncryptedBackup": True, "allowUntrustedTLSPrompt": False,
                              "allowDiagnosticSubmission": False, "forceLimitAdTracking": True}),
     ]},
    {"key": "company-data", "mode": "company", "kind": "profile", "platform": "apple", "recommended": True,
     "name": "Firmendaten bleiben in Firmen-Apps",
     "text": "Dokumente und Text aus Firmen-Apps lassen sich nicht in private Apps weitergeben - auch nicht über die "
             "Zwischenablage oder AirDrop. Wichtig für private Geräte.",
     "content": [_part(RESTRICTIONS, {"allowOpenFromManagedToUnmanaged": False, "requireManagedPasteboard": True,
                                      "forceAirDropUnmanaged": True, "allowManagedAppsCloudSync": False})]},
    {"key": "company-strict", "mode": "company", "kind": "profile", "platform": "apple",
     "name": "Firmengeräte: strenge Vorgaben",
     "text": "Nur für betreute Geräte: Zurücksetzen, fremde Profile, Kopplung mit Computern und Vertrauen in "
             "unbekannte Entwickler sind gesperrt.",
     "content": [_part(RESTRICTIONS, {"allowEraseContentAndSettings": False, "allowUIConfigurationProfileInstallation": False,
                                      "allowHostPairing": False, "allowEnterpriseAppTrust": False,
                                      "allowEnablingRestrictions": False, "forceAutomaticDateAndTime": True})]},
    {"key": "company-wifi", "mode": "company", "kind": "profile", "platform": "apple",
     "name": "Firmen-WLAN mit Zertifikat", "needs": "Name des WLANs und der RADIUS-Server",
     "text": "Jedes Gerät bekommt ein eigenes Zertifikat von RIMPERIO (EAP-TLS). Kein Kennwort, das jemand weitergibt.",
     "content": [_part("rimperio.device-cert", {"CommonName": "{{device.serial}}", "Days": 365, "Keysize": 2048}),
                 _part(WIFI, {"SSID_STR": "", "AutoJoin": True, "EncryptionType": "WPA2",
                              "EAPClientConfiguration": {"AcceptEAPTypes": [13]}})]},
    {"key": "company-kiosk", "mode": "company", "kind": "profile", "platform": "apple",
     "name": "Kiosk: nur eine App", "needs": "Welche App (Bundle-ID)",
     "text": "Das Gerät zeigt nur diese App - für Kasse, Empfang oder Anzeige. Nur betreute Geräte.",
     "content": [_part("com.apple.app.lock", {"App": {"Identifier": ""}})]},
    {"key": "company-compliance", "mode": "company", "kind": "compliance", "platform": "any", "recommended": True,
     "name": "Firmenstandard", "text": "Code, Verschlüsselung, aktuelles System, regelmäßiger Kontakt. Bei Verstoß sofort "
                                       "melden, nach drei Tagen die Firmen-Einstellungen entziehen.",
     "rules": {"passcode": True, "passcode_compliant": True, "encryption": True, "min_os_apple": "18.0",
               "min_os_android": "13", "security_patch_days": 120, "no_root": True, "max_offline_days": 30,
               "profiles_ok": True},
     "actions": [{"do": "alert", "after_hours": 0}, {"do": "mail_user", "after_hours": 0},
                 {"do": "quarantine", "after_hours": 72}]},
    {"key": "company-updates", "mode": "company", "kind": "update", "platform": "apple", "recommended": True,
     "name": "iOS-Updates binnen einer Woche",
     "text": "Neue Versionen installieren sich spätestens nach sieben Tagen um 20 Uhr von selbst.",
     "config": {"mode": "latest", "days": 7, "time": "20:00"}},
    {"key": "company-groups", "mode": "company", "kind": "groups", "platform": "any", "recommended": True,
     "name": "Gruppen, die sich selbst füllen", "text": "Firmengeräte, private Geräte, iPhones, iPads.",
     "groups": [("Firmengeräte", {"match": "all", "rules": [{"field": "ownership", "op": "eq", "value": "company"}]}),
                ("Private Geräte", {"match": "all", "rules": [{"field": "ownership", "op": "eq", "value": "personal"}]}),
                ("iPhones", {"match": "all", "rules": [{"field": "platform", "op": "eq", "value": "ios"}]}),
                ("iPads", {"match": "all", "rules": [{"field": "platform", "op": "eq", "value": "ipados"}]})]},
    # --- Firma, Android ---------------------------------------------------------
    {"key": "company-android-base", "mode": "company", "kind": "profile", "platform": "android", "recommended": True,
     "name": "Android: Grundschutz", "text": "Sicherer Code, Sperre nach fünf Minuten, keine Apps aus unbekannten Quellen, "
                                             "kein USB-Debugging, Play Protect an.",
     "content": [_part("android.passcode", {"Complexity": "medium", "WorkComplexity": "medium", "LockAfter": 300}),
                 _part("android.restrictions", {"allowUnknownSources": False, "allowDebugging": False,
                                                "allowSafeBoot": False, "forceVerifyApps": True,
                                                "allowCopyToPersonal": False})]},
    {"key": "company-android-wifi", "mode": "company", "kind": "profile", "platform": "android",
     "name": "Android: WLAN mit eigenem Zertifikat", "needs": "Name des WLANs, Anmeldeserver und dessen Zertifikat",
     "text": "Jedes Gerät meldet sich mit seinem eigenen Zertifikat an - ohne Kennwort, das man verraten könnte.",
     "content": [{**_part("android.device-cert", {"CommonName": "{{device.serial}}", "UPN": "{{user.email}}"}), "id": "c0ffee01"},
                 _part("android.wifi", {"SSID": "", "Security": "eap", "EapMethod": "tls", "Identity": "{{user.email}}",
                                        "ClientCert": "c0ffee01"})]},
    {"key": "company-android-kiosk", "mode": "company", "kind": "profile", "platform": "android",
     "name": "Android: Kiosk", "needs": "Welche App (Paketname) oder Webseite",
     "text": "Das Gerät zeigt nur diese App oder Webseite - für Kasse, Empfang oder Anzeige. Nur vollständig verwaltet.",
     "content": [_part("android.kiosk", {"ScreenOn": True, "AutoStart": True})]},
    {"key": "company-android-updates", "mode": "company", "kind": "update", "platform": "android", "recommended": True,
     "name": "Android-Updates nachts", "text": "Systemupdates installieren sich zwischen 22 und 4 Uhr.",
     "config": {"type": "windowed", "start": 1320, "end": 240}},
    # --- Zuhause ----------------------------------------------------------------
    {"key": "home-base", "mode": "home", "kind": "profile", "platform": "apple", "recommended": True,
     "name": "Grundschutz für Zuhause",
     "text": "Ein Code muss sein, die Sicherung am Computer ist verschlüsselt. Mehr nicht.",
     "content": [_part(PASSCODE, {"RequirePasscode": True, "MinimumLength": 6}), _part(RESTRICTIONS, {"forceEncryptedBackup": True})]},
    {"key": "home-wifi", "mode": "home", "kind": "profile", "platform": "apple", "recommended": True,
     "name": "Unser WLAN", "needs": "Name und Kennwort des WLANs",
     "text": "Alle Geräte verbinden sich von selbst - auch Gäste-iPads, ohne das Kennwort zu verraten.",
     "content": [_part(WIFI, {"SSID_STR": "", "AutoJoin": True, "EncryptionType": "WPA2"})]},
    {"key": "home-dns", "mode": "home", "kind": "profile", "platform": "apple",
     "name": "Eigener DNS (Pi-hole, AdGuard Home)", "needs": "Adresse des DNS-Servers (https://…/dns-query)",
     "text": "Werbung und Tracker blockt der eigene DNS-Server - auch unterwegs.",
     "content": [_part("com.apple.dnsSettings.managed", {"DNSSettings": {"DNSProtocol": "HTTPS", "ServerURL": ""}})]},
    {"key": "home-ca", "mode": "home", "kind": "profile", "platform": "apple",
     "name": "Zertifikat des Homelabs", "needs": "Zertifikat der eigenen Zertifizierungsstelle",
     "text": "Danach warnt Safari bei den eigenen Diensten nicht mehr.",
     "content": [_part("com.apple.security.root", {})]},
    {"key": "home-compliance", "mode": "home", "kind": "compliance", "platform": "any", "recommended": True,
     "name": "Alles in Ordnung?", "text": "Meldet, wenn ein Gerät keinen Code hat oder lange nicht aktualisiert wurde.",
     "rules": {"passcode": True, "min_os_apple": "18.0", "max_offline_days": 30},
     "actions": [{"do": "alert", "after_hours": 24}]},
    {"key": "home-updates", "mode": "home", "kind": "update", "platform": "apple", "recommended": True,
     "name": "iOS-Updates von selbst", "text": "Nach zwei Wochen installiert sich ein Update nachts um drei von selbst.",
     "config": {"mode": "latest", "days": 14, "time": "03:00"}},
    {"key": "home-android-base", "mode": "home", "kind": "profile", "platform": "android", "recommended": True,
     "name": "Android: Grundschutz für Zuhause", "text": "Ein Code muss sein, Play Protect ist an. Mehr nicht.",
     "content": [_part("android.passcode", {"Complexity": "low"}), _part("android.restrictions", {"forceVerifyApps": True})]},
    {"key": "home-android-wifi", "mode": "home", "kind": "profile", "platform": "android",
     "name": "Android: Unser WLAN", "needs": "Name und Kennwort des WLANs",
     "text": "Die Geräte verbinden sich von selbst - ohne das Kennwort zu verraten.",
     "content": [_part("android.wifi", {"SSID": "", "Security": "wpa"}), _part("android.restrictions", {"allowWifiSharing": False})]},
    {"key": "home-android-dns", "mode": "home", "kind": "profile", "platform": "android",
     "name": "Android: Eigener DNS (AdGuard Home)", "needs": "Adresse des DNS-Servers (DNS over TLS)",
     "text": "Werbung und Tracker blockt der eigene DNS-Server - auch unterwegs. Ab Android 10, vollständig verwaltet.",
     "content": [_part("android.dns", {"Host": ""})]},
    {"key": "home-android-dashboard", "mode": "home", "kind": "profile", "platform": "android",
     "name": "Android: Altes Tablet als Wandanzeige", "needs": "Adresse der Webseite (Home Assistant, Grafana …)",
     "text": "Zeigt dauerhaft eine Webseite im Vollbild, der Bildschirm bleibt am Ladegerät an.",
     "content": [_part("android.kiosk", {"Url": "", "ScreenOn": True, "Reload": 60})]},
]
BY_KEY = {t["key"]: t for t in TEMPLATES}


def public(template: Dict[str, Any]) -> Dict[str, Any]:
    return {k: template.get(k) for k in ("key", "mode", "kind", "platform", "name", "text", "needs", "recommended",
                                         "content")}
