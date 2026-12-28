# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.19.01.00
# Beschreibung: RIMPERIO - Mobilgeräte: Einstellungen eines einzelnen Android-Handys lesen und ändern
# ==============================================================================
"""
Helligkeit, Töne, Schriftgröße, privates DNS - was in den Einstellungen des Handys steht, hier aus der Ferne.

Der Katalog nennt zu jedem Punkt, was das Handy dafür braucht (``needs``, eines davon genügt):

=========  =====================================================================
``free``   nichts weiter
``write``  Freigabe „Systemeinstellungen ändern“ (schaltet die Person am Handy ein)
``dnd``    Freigabe „Bitte nicht stören“ (ebenso)
``secure`` erweiterte Freigabe, einmal am Handy oder am PC eingerichtet
``owner``  volle Verwaltung (Device Owner)
=========  =====================================================================

Drei Arten von Punkten:

* ``raw``: ein oder mehrere Werte in Androids Tabellen (Bereich, Name, Wert). Die kennt nur dieser Server - neue
  brauchen keine neue App auf dem Handy.
* ``own``: das macht die App selbst (android-agent/ in RIMPERIO-App, Controls.kt) - Lautstärke, WLAN, Klingelton.
* ``section``: Schalter aus den Richtlinien (schema/android.json), hier für ein einzelnes Gerät. Nur volle Verwaltung.

Was gelten soll, steht in ``MdmDeviceControl.wanted``: {Punkt: {value, hold, stamp, at, by}}. ``stamp`` ist bei jeder
Änderung neu: Das Handy stellt einen Punkt einmal um und lässt ihn dann in Ruhe - außer bei ``hold``, da holt es ihn
zurück, wenn ihn jemand verstellt.
"""
from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy.ext.asyncio import AsyncSession

from ..models import MdmDevice, MdmDeviceControl, MdmDeviceDetail, MdmOrg
from . import androidpolicy, catalog, commands
from . import org as orgs

AGENT = "1.9.0"                         # ab dieser Fassung kann es die App auf dem Handy
Triple = Tuple[str, str, str]           # Bereich, Name, Wert

GROUPS = (("display", "Anzeige"), ("sound", "Töne und Vibration"), ("network", "Internet und Verbindungen"),
          ("security", "Standort und Sicherheit"), ("power", "Akku"), ("time", "Zeit, Name und Eingabe"),
          ("assist", "Bedienungshilfen"), ("bans", "Erlauben und verbieten"), ("raw", "Weitere Werte"))

# Freigaben am Handy: Name, wofür. Die Reihenfolge ist die der Oberfläche.
GRANTS = (
    ("write", "Systemeinstellungen ändern", "Helligkeit, Schriftgröße, Klingelton und andere einfache Einstellungen"),
    ("dnd", "Bitte nicht stören", "Handy stumm oder laut stellen, Ruhe einschalten"),
    ("battery", "Im Hintergrund melden", "Änderungen kommen sofort an statt erst nach Minuten oder Stunden"),
    ("notify", "Benachrichtigungen", "Nachrichten der Verwaltung und Hinweise auf fehlende Freigaben"),
    ("lock", "Bildschirm sperren", "Ein verlorenes Handy aus der Ferne sperren"),
    ("install", "Apps installieren", "Apps vorschlagen und aktualisieren"),
    ("files", "Dateizugriff", "Dateien, Bilder und Chat-Sicherungen von Apps sichern"),
    ("usage", "Nutzungsdaten", "Bildschirmzeit je App (Kindersicherung)"),
    ("location", "Standort", "Das Handy wiederfinden"),
)
MISSING = {"write": "Am Handy fehlt die Freigabe „Systemeinstellungen ändern“.",
           "dnd": "Am Handy fehlt die Freigabe „Bitte nicht stören“.",
           "bluetooth": "Am Handy fehlt die Freigabe „Geräte in der Nähe“.",
           "secure": "Dafür braucht das Handy einmal die erweiterte Freigabe.",
           "owner": "Das geht nur bei voller Verwaltung."}

# Damit ließe sich heimlich mitlesen oder der Schutz des Handys abschalten. Das stellt nur die Person selbst ein -
# die App auf dem Handy lehnt dieselben Namen ab (Controls.kt, FORBIDDEN).
FORBIDDEN = re.compile(
    r"accessibility_(enabled|button|shortcut|qs)|enabled_accessibility|enabled_notification|notification_(listener|assistant)|"
    r"assistant|voice_(interaction|recognition)|autofill_service|credential|_default_application|input_method|"
    r"install_non_market|package_verif|verifier|unknown_sources|android_id|bluetooth_address|device_provisioned|"
    r"user_setup_complete|hidden_api|trust_agent|lock_pattern|lockscreen\.|always_on_vpn|mock_location|"
    r"(?<!show_)passw|passphrase|token|secret|private_key|_psk", re.IGNORECASE)
NAME = re.compile(r"[A-Za-z0-9_.\-]{1,120}")
HOST = re.compile(r"(?=.{4,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")
# Diese Werte darf eine vollständige Verwaltung auch ohne erweiterte Freigabe setzen (Liste von Android).
OWNER_RAW = {"system/screen_brightness_mode", "system/screen_off_timeout", "global/adb_enabled", "global/auto_time",
             "global/auto_time_zone", "global/stay_on_while_plugged_in", "global/private_dns_mode",
             "global/private_dns_specifier", "secure/default_input_method"}


class Refused(ValueError):
    """Klartext für die Oberfläche."""


@dataclass(frozen=True)
class Option:
    value: str
    label: str
    raw: Tuple[Triple, ...] = ()


@dataclass(frozen=True)
class Control:
    key: str
    group: str
    title: str
    kind: str                               # switch | choice | percent | text
    hint: str = ""
    options: Tuple[Option, ...] = ()        # switch: „on“ und „off“
    needs: Tuple[str, ...] = ("free",)
    default: str = ""                       # gilt, wenn das Handy dazu noch nichts gespeichert hat
    os: str = ""                            # ab Android
    until: str = ""                         # ohne volle Verwaltung nur bis Android
    last: str = ""                          # gibt es nur bis Android (danach fehlt der Punkt in der Liste)
    phone: bool = False                     # Die Auswahl kommt vom Handy
    custom: str = ""                        # eigener Wert erlaubt: Beschriftung des Felds
    pattern: Optional[re.Pattern] = None
    template: Tuple[Triple, ...] = ()       # eigener Wert: „{}“ steht für ihn
    section: Tuple[str, str] = ("", "")     # Richtlinie: Baustein, Feld
    sticky: bool = field(default=False)     # lässt sich nur festhalten (Richtlinie)

    @property
    def names(self) -> List[str]:
        return list(dict.fromkeys(f"{w}/{n}" for part in ([o.raw for o in self.options] + [self.template]) for w, n, _ in part))


def _needs(triples: Iterable[Triple]) -> Tuple[str, ...]:
    """Ergibt sich aus den Tabellen: Was braucht das Handy, um diese Werte zu schreiben?"""
    names = {f"{w}/{n}" for w, n, _ in triples}
    first = "write" if all(n.startswith("system/") for n in names) else "secure"
    return (first, "owner") if names <= OWNER_RAW else (first,)


def _switch(key: str, group: str, title: str, name: str, hint: str = "", *, on: str = "1", off: str = "0",
            default: str = "off", **more: Any) -> Control:
    where, _, setting = name.partition("/")
    options = (Option("on", "Ein", ((where, setting, on),)), Option("off", "Aus", ((where, setting, off),)))
    return Control(key, group, title, "switch", hint, options, _needs(options[0].raw), default, **more)


def _choice(key: str, group: str, title: str, name: str, values: Sequence[Tuple[str, str]], hint: str = "",
            **more: Any) -> Control:
    where, _, setting = name.partition("/")
    options = tuple(Option(v, label, ((where, setting, v),)) for v, label in values)
    return Control(key, group, title, "choice", hint, options, more.pop("needs", None) or _needs(options[0].raw), **more)


def _own(key: str, group: str, title: str, kind: str, needs: Tuple[str, ...], hint: str = "",
         values: Sequence[Tuple[str, str]] = (), **more: Any) -> Control:
    return Control(key, group, title, kind, hint, tuple(Option(v, label) for v, label in values), needs, **more)


ON_OFF = (("on", "Ein"), ("off", "Aus"))


def _all(names: Sequence[str], value: str) -> Tuple[Triple, ...]:
    return tuple((n.partition("/")[0], n.partition("/")[2], value) for n in names)


MOTION = ("global/window_animation_scale", "global/transition_animation_scale", "global/animator_duration_scale")


def _dns(host: str) -> Tuple[Triple, ...]:
    # Erst der Name, dann die Betriebsart: Umgekehrt fragte das Handy kurz den alten Server.
    return (("global", "private_dns_specifier", host), ("global", "private_dns_mode", "hostname"))


_ALL: List[Control] = [
    # --- Anzeige ---------------------------------------------------------------------------------------------------
    _switch("brightness_auto", "display", "Helligkeit automatisch", "system/screen_brightness_mode",
            "Passt die Helligkeit an das Licht in der Umgebung an."),
    _own("brightness", "display", "Helligkeit", "percent", ("write", "owner"),
         "Schaltet die automatische Helligkeit aus."),
    _choice("screen_timeout", "display", "Bildschirm aus nach", "system/screen_off_timeout",
            [("15000", "15 Sekunden"), ("30000", "30 Sekunden"), ("60000", "1 Minute"), ("120000", "2 Minuten"),
             ("300000", "5 Minuten"), ("600000", "10 Minuten"), ("1800000", "30 Minuten"), ("2147483647", "Nie")], default="60000"),
    _switch("rotation", "display", "Automatisch drehen", "system/accelerometer_rotation"),
    _choice("font_scale", "display", "Schriftgröße", "system/font_scale",
            [("0.85", "Klein"), ("1.0", "Normal"), ("1.15", "Groß"), ("1.3", "Größer"), ("1.5", "Sehr groß"),
             ("1.8", "Riesig"), ("2.0", "Am größten")],
            "Gilt für Menüs und die meisten Apps.", default="1.0"),
    _own("dark_mode", "display", "Dunkles Design", "choice", ("secure",), "",
         [("off", "Hell"), ("on", "Dunkel"), ("auto", "Abends dunkel")], os="10.0"),
    _switch("night_light", "display", "Nachtlicht", "secure/night_display_activated",
            "Weniger blaues Licht. Samsung hat dafür einen eigenen Schalter, der sich nicht fernsteuern lässt."),
    Control("night_light_auto", "display", "Nachtlicht von selbst", "choice", "", (
        Option("0", "Nur von Hand", (("secure", "night_display_auto_mode", "0"),)),
        Option("2", "Von Sonnenuntergang bis -aufgang", (("secure", "night_display_auto_mode", "2"),)),
        Option("1", "Von 21 bis 7 Uhr", (("secure", "night_display_custom_start_time", "75600000"),
                                         ("secure", "night_display_custom_end_time", "25200000"),
                                         ("secure", "night_display_auto_mode", "1")))), ("secure",), "0"),
    _switch("always_on", "display", "Uhr auf dem ausgeschalteten Bildschirm", "secure/doze_always_on",
            "Always-on-Display. Nicht jedes Handy hat es."),
    _switch("wake_by_notification", "display", "Bildschirm bei Benachrichtigungen einschalten", "secure/doze_enabled",
            default="on"),
    Control("animations", "display", "Bewegungen im Bild", "choice", "Aus wirkt ruhiger und auf alten Handys schneller.", (
        Option("1", "Normal", _all(MOTION, "1.0")), Option("0.5", "Schnell", _all(MOTION, "0.5")),
        Option("0", "Aus", _all(MOTION, "0.0"))), ("secure",), "1"),

    # --- Töne ------------------------------------------------------------------------------------------------------
    _own("ringer", "sound", "Klingelmodus", "choice", ("dnd",), "„Stumm“ schaltet auf vielen Handys auch „Bitte nicht stören“ ein.",
         [("normal", "Laut"), ("vibrate", "Nur vibrieren"), ("silent", "Stumm")]),
    _own("dnd", "sound", "Bitte nicht stören", "choice", ("dnd",), "",
         [("off", "Aus"), ("priority", "Nur Wichtiges"), ("alarms", "Nur Wecker"), ("none", "Völlige Ruhe")]),
    _own("volume_ring", "sound", "Lautstärke: Klingeln", "percent", ("free",)),
    _own("volume_notification", "sound", "Lautstärke: Benachrichtigungen", "percent", ("free",),
         "Viele Handys koppeln sie an das Klingeln."),
    _own("volume_media", "sound", "Lautstärke: Musik und Videos", "percent", ("free",)),
    _own("volume_alarm", "sound", "Lautstärke: Wecker", "percent", ("free",)),
    _own("volume_call", "sound", "Lautstärke: Telefonieren", "percent", ("free",)),
    _own("ringtone", "sound", "Klingelton", "choice", ("write",), "", phone=True),
    _own("notification_sound", "sound", "Ton für Benachrichtigungen", "choice", ("write",), "", phone=True),
    _own("alarm_sound", "sound", "Weckton", "choice", ("write",), "", phone=True),
    _switch("vibrate_on_ring", "sound", "Beim Klingeln vibrieren", "system/vibrate_when_ringing", last="12"),
    _switch("vibrate", "sound", "Vibration", "system/vibrate_on", "Der Hauptschalter: Klingeln, Wecker und Tippen. Samsung und "
            "Xiaomi haben dafür teils eigene.", default="on", os="13.0"),
    _switch("touch_sounds", "sound", "Töne beim Tippen", "system/sound_effects_enabled", default="on"),
    _switch("haptics", "sound", "Vibration beim Tippen", "system/haptic_feedback_enabled", default="on"),
    _switch("dial_tones", "sound", "Wähltöne", "system/dtmf_tone", default="on"),

    # --- Internet --------------------------------------------------------------------------------------------------
    Control("private_dns", "network", "Filter fürs Internet (Privates DNS)", "choice",
            "Gilt überall, auch unterwegs. Das Handy prüft den Server vorher.", (
                Option("opportunistic", "Automatisch (ohne Filter)", (("global", "private_dns_mode", "opportunistic"),)),
                Option("off", "Aus", (("global", "private_dns_mode", "off"),)),
                Option("family.cloudflare-dns.com", "Jugendschutz (Cloudflare)", _dns("family.cloudflare-dns.com")),
                Option("family.adguard-dns.com", "Jugendschutz und Werbung (AdGuard)", _dns("family.adguard-dns.com")),
                Option("dns.adguard-dns.com", "Werbung und Tracker (AdGuard)", _dns("dns.adguard-dns.com")),
                Option("dns.quad9.net", "Schädliche Seiten (Quad9)", _dns("dns.quad9.net"))),
            ("secure", "owner"), "opportunistic", custom="Eigener Server (DNS over TLS)", pattern=HOST, template=_dns("{}")),
    _own("wifi", "network", "WLAN", "switch", ("owner",), "Ohne WLAN braucht das Handy mobile Daten, sonst ist es nicht mehr "
         "erreichbar.", ON_OFF, until="9"),
    _own("bluetooth", "network", "Bluetooth", "switch", ("owner",), "", ON_OFF, until="12"),

    # --- Standort und Sicherheit --------------------------------------------------------------------------------------
    _own("location", "security", "Standort", "switch", ("secure", "owner"), "Der Schalter für das ganze Handy.", ON_OFF),
    Control("lock_notifications", "security", "Benachrichtigungen auf dem Sperrbildschirm", "choice", "", (
        Option("all", "Mit Inhalt", (("secure", "lock_screen_show_notifications", "1"),
                                     ("secure", "lock_screen_allow_private_notifications", "1"))),
        Option("hide", "Ohne vertraulichen Inhalt", (("secure", "lock_screen_show_notifications", "1"),
                                                     ("secure", "lock_screen_allow_private_notifications", "0"))),
        Option("none", "Gar nicht", (("secure", "lock_screen_show_notifications", "0"),))), ("secure",), "all"),
    _choice("lock_after", "security", "Sperren, sobald der Bildschirm aus ist", "secure/lock_screen_lock_after_timeout",
            [("0", "Sofort"), ("5000", "Nach 5 Sekunden"), ("15000", "Nach 15 Sekunden"), ("30000", "Nach 30 Sekunden"),
             ("60000", "Nach 1 Minute"), ("300000", "Nach 5 Minuten"), ("600000", "Nach 10 Minuten")], default="5000"),
    Control("passcode", "security", "Gerätecode verlangen", "choice", "Das Handy fordert zum Einrichten auf, wenn der Code fehlt.",
            tuple(Option(v, label) for v, label in (("low", "Muster oder PIN"), ("medium", "PIN mit 4 Ziffern, keine Reihe"),
                                                    ("high", "PIN mit 8 Ziffern, keine Reihe"))),
            ("owner",), section=("android.passcode", "Complexity"), sticky=True),
    _switch("show_passwords", "security", "Kennwörter beim Tippen kurz zeigen", "system/show_password", default="on"),
    _switch("usb_debugging", "security", "USB-Debugging", "global/adb_enabled",
            "Im Alltag besser aus. Manche Banking-Apps starten sonst nicht."),
    _switch("developer", "security", "Entwickleroptionen", "global/development_settings_enabled"),

    # --- Akku ------------------------------------------------------------------------------------------------------
    _switch("battery_saver", "power", "Energiesparmodus", "global/low_power", "Am Ladekabel schaltet Android ihn wieder aus."),
    Control("battery_saver_at", "power", "Energiesparen von selbst", "choice", "",
            tuple(Option(v, label, (("global", "automatic_power_save_mode", "0"), ("global", "low_power_trigger_level", v)))
                  for v, label in (("0", "Nie"), ("5", "Bei 5 %"), ("10", "Bei 10 %"), ("15", "Bei 15 %"), ("20", "Bei 20 %"),
                                   ("30", "Bei 30 %"), ("50", "Bei 50 %"))), ("secure",), "0"),
    _switch("adaptive_battery", "power", "Selten genutzte Apps bremsen", "global/adaptive_battery_management_enabled",
            "Intelligenter Akku", default="on"),
    _switch("stay_on", "power", "Bildschirm beim Laden anlassen", "global/stay_on_while_plugged_in", on="15"),

    # --- Zeit, Name, Eingabe ------------------------------------------------------------------------------------------
    _switch("auto_time", "time", "Uhrzeit aus dem Netz", "global/auto_time", default="on"),
    _switch("auto_time_zone", "time", "Zeitzone aus dem Netz", "global/auto_time_zone", default="on"),
    _own("time_zone", "time", "Zeitzone", "text", ("owner",), "Zum Beispiel Europe/Berlin. Leer lassen geht nicht: Dafür gibt es "
         "„Zeitzone aus dem Netz“.", pattern=re.compile(r"[A-Za-z]+(/[A-Za-z0-9_+\-]+){0,2}")),
    _choice("clock_24h", "time", "Uhr", "system/time_12_24", [("24", "24 Stunden"), ("12", "12 Stunden (AM/PM)")]),
    Control("device_name", "time", "Name des Handys", "text", "Steht am Handy unter „Über das Telefon“. Bluetooth und Hotspot haben "
            "eigene Namen.", (), ("secure",),
            pattern=re.compile(r"[^\x00-\x1f\x7f]{1,60}"), template=(("global", "device_name", "{}"),)),
    _own("keyboard", "time", "Tastatur", "choice", ("secure", "owner"), "Zur Auswahl stehen Tastaturen, die am Handy eingeschaltet "
         "sind.", phone=True),
    _switch("spell_checker", "time", "Rechtschreibprüfung", "secure/spell_checker_enabled", default="on"),

    # --- Bedienungshilfen -----------------------------------------------------------------------------------------------
    _switch("bold_text", "assist", "Fettschrift", "secure/font_weight_adjustment", on="300", os="12.0"),
    _switch("high_contrast", "assist", "Text mit hohem Kontrast", "secure/high_text_contrast_enabled"),
    _switch("invert", "assist", "Farben umkehren", "secure/accessibility_display_inversion_enabled"),
    Control("color_fix", "assist", "Farbkorrektur", "choice", "", (
        Option("off", "Aus", (("secure", "accessibility_display_daltonizer_enabled", "0"),)),
        *(Option(v, label, (("secure", "accessibility_display_daltonizer", v),
                            ("secure", "accessibility_display_daltonizer_enabled", "1")))
          for v, label in (("12", "Rot-Grün (Grünschwäche)"), ("11", "Rot-Grün (Rotschwäche)"), ("13", "Blau-Gelb"),
                           ("0", "Graustufen")))), ("secure",), "off"),
    _switch("magnify", "assist", "Vergrößern durch dreimal Tippen", "secure/accessibility_display_magnification_enabled"),
    _choice("long_press", "assist", "Langes Drücken gilt nach", "secure/long_press_timeout",
            [("400", "Kurz"), ("1000", "Mittel"), ("1500", "Lang")], default="400"),
    Control("read_time", "assist", "Hinweise länger zeigen", "choice", "Für Meldungen, die sonst nach Sekunden verschwinden.",
            tuple(Option(v, label, (("secure", "accessibility_non_interactive_ui_timeout_ms", v),
                                    ("secure", "accessibility_interactive_ui_timeout_ms", v)))
                  for v, label in (("0", "Normal"), ("10000", "10 Sekunden"), ("30000", "30 Sekunden"), ("60000", "1 Minute"),
                                   ("120000", "2 Minuten"))), ("secure",), "0", os="10.0"),
    _switch("captions", "assist", "Untertitel", "secure/accessibility_captioning_enabled"),
]


GOOGLE_BACKUP = "ban:allowBackup"


def _bans() -> List[Control]:
    """Die Schalter der Richtlinie „Einschränkungen“, hier für ein einzelnes Gerät."""
    hints = {GOOGLE_BACKUP: "Sichert App-Daten ins Google-Konto der Person. Nur Google kommt an das Innere der Apps heran."}
    return [Control(f"ban:{name}", "bans", key["l"], "switch", hints.get(f"ban:{name}") or key.get("d") or "",
                    (Option("on", "Erlaubt" if not key.get("xv") else "Ein"), Option("off", "Verboten" if not key.get("xv") else "Aus")),
                    ("owner",), "off" if key.get("xv") else "on", os=key.get("os") or "", section=("android.restrictions", name), sticky=True)
            for name, key in androidpolicy.restrictions().items() if not key.get("w")]


def _default(control: Control, org: Optional[MdmOrg]) -> str:
    """Auf verwalteten Firmengeräten ist die Google-Sicherung ab Werk aus. In der Familie lässt RIMPERIO sie an."""
    return "off" if control.key == GOOGLE_BACKUP and not orgs.is_home(org) else control.default


CONTROLS: Dict[str, Control] = {}

# Zwei Vorgaben, die Android gegeneinander ausspielt („Nur vibrieren“ und „Klingeln: 20 %“). Die neuere gilt, die ältere
# entfällt. (Punkt, Werte) - ohne Werte: egal welcher.
RIVALS = ((("brightness", ()), ("brightness_auto", ("on",))), (("time_zone", ()), ("auto_time_zone", ("on",))),
          (("ringer", ("vibrate", "silent")), ("volume_ring", ())), (("ringer", ("vibrate", "silent")), ("volume_notification", ())),
          (("ringer", ()), ("dnd", ("priority", "alarms", "none"))), (("ringer", ("silent",)), ("dnd", ())))


def rivals(key: str, value: str, wanted: Dict[str, Dict[str, Any]]) -> List[str]:
    """Welche bisherigen Vorgaben hebt diese auf?"""
    out = []
    for pair in RIVALS:
        for (mine, values), (other, against) in (pair, pair[::-1]):
            if mine == key and (not values or value in values) and other in wanted and (not against or wanted[other]["value"] in against):
                out.append(other)
    return list(dict.fromkeys(out))


def known() -> Dict[str, Control]:
    if not CONTROLS:
        CONTROLS.update({c.key: c for c in [*_ALL, *_bans()]})
    return CONTROLS


def find(key: str) -> Optional[Control]:
    """Punkt aus dem Katalog - oder ein beliebiger Wert aus Androids Tabellen („raw:secure/name“)."""
    if not key.startswith("raw:"):
        return known().get(key)
    where, _, name = key[4:].partition("/")
    if where not in ("system", "secure", "global") or not NAME.fullmatch(name) or FORBIDDEN.search(name):
        return None
    triple = ((where, name, "{}"),)
    return Control(key, "raw", f"{name} ({where})", "text", "", (), _needs(triple), pattern=re.compile(r"[^\x00-\x08\x0b-\x1f\x7f]{0,2000}"),
                   template=triple)


# =============================================================================
# Darf und kann das Gerät?
# =============================================================================
def supported(device: MdmDevice) -> str:
    """Warum lassen sich hier keine Einstellungen steuern? "" = es geht."""
    if device.platform != "android":
        return "Einstellungen lassen sich nur auf Android-Geräten einzeln steuern."
    if device.status != "enrolled":
        return "Das Gerät ist nicht verwaltet."
    if device.ownership == "personal":
        return "Das Handy gehört der Person selbst. RIMPERIO ändert daran nichts."
    if device.channel == "work":
        return "RIMPERIO steckt in einem Arbeitsprofil und erreicht die Einstellungen des Handys nicht."
    return ""


def _version(device: MdmDevice) -> Tuple[int, ...]:
    return catalog.version_tuple(device.os_version) if device.os_version else ()


def _gone(control: Control, device: MdmDevice) -> bool:
    version = _version(device)
    return bool(control.last and version and version[0] > int(control.last))


def blocked(control: Control, device: MdmDevice, seen: Dict[str, Any]) -> str:
    """Kann dieses Gerät den Punkt grundsätzlich nicht? "" = doch, notfalls nach einer Freigabe."""
    version = _version(device)
    if control.os and version and version < catalog.version_tuple(control.os):
        return f"braucht Android {catalog.version_tuple(control.os)[0]}"
    if _gone(control, device):
        return f"gibt es nur bis Android {control.last}"
    if (seen.get("own") or {}).get(control.key, "") is None:
        return "gibt es auf diesem Handy nicht"
    if device.channel == "owner" or set(control.needs) != {"owner"}:
        return ""
    if control.until and version and version[0] <= int(control.until):
        return ""
    return MISSING["owner"]


def missing(control: Control, device: MdmDevice, access: Dict[str, Any]) -> str:
    """Welche Freigabe fehlt am Handy? "" = keine."""
    if "free" in control.needs or device.channel == "owner" and "owner" in control.needs:
        return ""
    wanted = [n for n in control.needs if n != "owner"]
    if not wanted or any(access.get(n) for n in wanted):
        return ""
    return wanted[0]


# =============================================================================
# Werte
# =============================================================================
def clean(control: Control, value: Any, choices: Dict[str, Any]) -> str:
    """Wert prüfen und in die Schreibweise bringen, in der er gespeichert wird."""
    if control.kind == "switch":
        if value in (True, "on"):
            return "on"
        if value in (False, "off"):
            return "off"
        raise Refused(f"{control.title}: nur Ein oder Aus.")
    if control.kind == "percent":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
            raise Refused(f"{control.title}: bitte 0 bis 100 Prozent.")
        return str(int(round(value)))
    text = str(value if value is not None else "").strip()
    if control.phone:
        if text not in {str(c[0]) for c in choices.get(control.key) or []}:
            raise Refused(f"{control.title}: Diese Auswahl kennt das Handy nicht (mehr).")
        return text
    if any(text == o.value for o in control.options):
        return text
    if control.pattern is not None and control.pattern.fullmatch(text):
        return text
    raise Refused(f"{control.title}: „{text[:60]}“ geht hier nicht." if text else f"{control.title}: Der Wert fehlt.")


def label(control: Control, value: str, choices: Dict[str, Any]) -> str:
    """So heißt der Wert in der Oberfläche und auf dem Handy."""
    if value == "":
        return ""
    if control.kind == "percent":
        return f"{value} %"
    if control.phone:
        return next((str(c[1]) for c in choices.get(control.key) or [] if str(c[0]) == value), value)
    return next((o.label for o in control.options if o.value == value), value)


def triples(control: Control, value: str) -> List[Triple]:
    option = next((o for o in control.options if o.value == value), None)
    if option is not None:
        return list(option.raw)
    return [(w, n, v.replace("{}", value)) for w, n, v in control.template]


def _same(have: Any, want: str) -> bool:
    if have is None:
        return False
    if str(have) == want:
        return True
    try:
        return abs(float(have) - float(want)) < 0.001
    except (TypeError, ValueError):
        return False


def current(control: Control, seen: Dict[str, Any]) -> str:
    """Was gilt gerade am Handy? "" = unbekannt."""
    if not control.names:
        value = (seen.get("own") or {}).get(control.key)
        return "" if value is None else str(value)
    raw = seen.get("raw") or {}
    if not any(name in raw for name in control.names):         # zeigt Android keiner App
        return ""
    if not any(raw.get(name) is not None for name in control.names):
        return control.default
    # Je mehr Werte passen, desto genauer: „Gar nicht“ steht sonst hinter „Mit Inhalt“.
    fits = [o for o in control.options if all(_same(raw.get(f"{w}/{n}"), v) for w, n, v in o.raw)]
    if fits:
        return max(fits, key=lambda o: len(o.raw)).value
    if control.template:
        fixed = [(w, n, v) for w, n, v in control.template if v != "{}"]
        w, n, _ = next(t for t in control.template if t[2] == "{}")
        if all(_same(raw.get(f"{a}/{b}"), c) for a, b, c in fixed):
            return str(raw.get(f"{w}/{n}") or "")
    if control.default and all(raw.get(f"{w}/{n}") in (None, v) or _same(raw.get(f"{w}/{n}"), v)
                               for o in control.options if o.value == control.default for w, n, v in o.raw):
        return control.default
    if control.kind == "switch":            # Hersteller nehmen für „Ein“ auch andere Zahlen
        return "off" if raw.get(control.names[0]) in ("0", "", None) else "on"
    return str(raw.get(control.names[0]) or "")


# =============================================================================
# Für das Gerät
# =============================================================================
async def _row(db: AsyncSession, device: MdmDevice) -> MdmDeviceControl:
    row = await db.get(MdmDeviceControl, device.id)
    if row is None:
        row = MdmDeviceControl(device_id=device.id, wanted={}, seen={})
        db.add(row)
    return row


def _wanted(row: Optional[MdmDeviceControl]) -> List[Tuple[Control, Dict[str, Any]]]:
    out = []
    for key, want in ((row.wanted if row else None) or {}).items():
        control = find(key)
        if control is not None:
            out.append((control, want))
    order = {key: i for i, key in enumerate(known())}
    return sorted(out, key=lambda pair: order.get(pair[0].key, len(order)))


async def for_android(db: AsyncSession, device: MdmDevice) -> Optional[Dict[str, Any]]:
    """Teil des Soll-Zustands: was einzustellen und was zu melden ist."""
    if supported(device):
        return None
    row = await db.get(MdmDeviceControl, device.id)
    seen = (row.seen if row else None) or {}
    choices, steps = seen.get("choices") or {}, []
    for control, want in _wanted(row):
        if control.section[0] or blocked(control, device, seen):
            continue
        value = str(want.get("value") or "")
        step = {"key": control.key, "title": control.title, "text": label(control, value, choices), "hold": bool(want.get("hold")),
                "stamp": want.get("stamp") or ""}
        steps.append({**step, "write": [list(t) for t in triples(control, value)]} if control.names else {**step, "value": value})
    read = sorted({name for c in [*known().values(), *(c for c, _ in _wanted(row))] for name in c.names})
    return {"set": steps, "read": read}


async def sections(db: AsyncSession, device: MdmDevice) -> Dict[str, Dict[str, Any]]:
    """Schalter aus den Richtlinien, die nur für dieses Gerät gelten: {Baustein: {Feld: Wert}}."""
    if device.channel != "owner" or supported(device):
        return {}
    out: Dict[str, Dict[str, Any]] = {}
    for control, want in _wanted(await db.get(MdmDeviceControl, device.id)):
        kind, name = control.section
        if kind and not blocked(control, device, {}):
            out.setdefault(kind, {})[name] = want["value"] == "on" if control.kind == "switch" else want["value"]
    return out


async def renew(db: AsyncSession, device: MdmDevice) -> None:
    """Dasselbe Handy hat sich neu angemeldet (ohne commit): Festgehaltenes gilt weiter, einmal Umgestelltes nicht."""
    row = await db.get(MdmDeviceControl, device.id)
    if row is not None:
        row.wanted = {key: want for key, want in (row.wanted or {}).items() if want.get("hold")}
        row.seen, row.seen_at = {}, None


async def _from_profiles(db: AsyncSession, device: MdmDevice) -> Dict[str, str]:
    """Was Richtlinien diesem Gerät schon vorgeben: {Punkt: Wert}. Hier lässt es sich nicht lockern."""
    from . import android, engine, groups
    if device.channel != "owner":
        return {}
    out: Dict[str, str] = {}
    for profile in engine._active_profiles(device, await groups.assigned(db, device)):
        for section in android.sections(profile, device)[0]:
            values = section.get("values") or {}
            if section.get("type") == "android.restrictions":
                keys = androidpolicy.restrictions()
                out.update({f"ban:{name}": "on" if value else "off" for name, value in values.items()
                            if name in keys and bool(value) == bool(keys[name].get("xv"))})
            elif section.get("type") == "android.passcode" and values.get("Complexity") in androidpolicy.LEVELS[1:]:
                out["passcode"] = max(values["Complexity"], out.get("passcode") or "none", key=androidpolicy.LEVELS.index)
    return out


def _short(value: Any, size: int = 300) -> Any:
    return value if isinstance(value, (bool, int, float)) or value is None else str(value).replace("\x00", "")[:size]


async def from_android(db: AsyncSession, device: MdmDevice, data: Any) -> None:
    """Meldung des Handys: heutige Werte, Auswahllisten, Freigaben und was aus den Aufträgen wurde."""
    if not isinstance(data, dict) or supported(device):
        return

    def part(name: str, most: int, size: int = 300) -> Dict[str, Any]:
        found = data.get(name)
        return {str(k)[:160]: _short(v, size) for k, v in list(found.items())[:most]} if isinstance(found, dict) else {}

    names = {name for c in known().values() for name in c.names}
    row = await _row(db, device)
    names |= {name for control, _ in _wanted(row) for name in control.names}
    found = data.get("choices") if isinstance(data.get("choices"), dict) else {}
    done = data.get("done") if isinstance(data.get("done"), dict) else {}
    seen = {"raw": {k: v for k, v in part("raw", 400, 2000).items() if k in names},
            "own": {k: v for k, v in part("own", 60).items() if k in known()},
            "access": {k: bool(v) for k, v in part("access", 40).items()},
            "choices": {str(k)[:40]: [[_short(c[0], 500), _short(c[1], 120)] for c in v[:300] if isinstance(c, list) and len(c) == 2]
                        for k, v in list(found.items())[:10] if isinstance(v, list)},
            "done": {str(k)[:160]: {"stamp": str(v.get("stamp") or "")[:16], "error": str(v.get("error") or "")[:300]}
                     for k, v in list(done.items())[:400] if isinstance(v, dict)}}
    if row.seen != seen:
        row.seen = seen
    row.seen_at = datetime.utcnow()


# =============================================================================
# Für Oberfläche und App
# =============================================================================
def _state(control: Control, want: Optional[Dict[str, Any]], device: MdmDevice, seen: Dict[str, Any],
           report: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """(ok | waiting | grant | error | "", Text). ``report``: Rückmeldung zu den Richtlinien, None = noch nicht da."""
    if want is None:
        return "", ""
    reason = blocked(control, device, seen)
    if reason:
        return "error", reason[:1].upper() + reason[1:] + ("" if reason.endswith(".") else ".")
    if control.section[0]:
        if report is None:
            return "waiting", ""
        keys = [k for k in _parts(control, want) if k in report]
        text = next((str(report[k]) for k in keys if report[k]), "")
        return ("error", text) if text else ("ok", "")
    done = (seen.get("done") or {}).get(control.key) or {}
    if done.get("stamp") == want.get("stamp"):
        error = str(done.get("error") or "")
        if error.startswith("need:"):
            return "grant", MISSING.get(error[5:], MISSING["write"])
        return ("error", error) if error else ("ok", "")
    lacking = missing(control, device, seen.get("access") or {})
    return ("grant", MISSING[lacking]) if lacking and seen else ("waiting", "")


def _parts(control: Control, want: Dict[str, Any]) -> List[str]:
    if control.section[0] == "android.passcode":
        return ["passcode"]
    key = androidpolicy.restrictions().get(control.section[1]) or {}
    return [f"restriction:{key.get('x')}", f"off:{key.get('x')}"]


def _outdated(device: MdmDevice) -> bool:
    return catalog.version_tuple(device.agent_version or "0") < catalog.version_tuple(AGENT)


def _item(control: Control, want: Optional[Dict[str, Any]], device: MdmDevice, org: Optional[MdmOrg], seen: Dict[str, Any],
          report: Optional[Dict[str, Any]], ruled: Dict[str, str]) -> Dict[str, Any]:
    choices, reason = seen.get("choices") or {}, blocked(control, device, seen)
    value = current(control, seen)
    if control.section[0]:                  # Richtlinie: gilt, was hier steht - oder in einem Profil
        value = want["value"] if want else _default(control, org)
        if control.key in ruled:
            if control.group == "bans":
                value, reason = ruled[control.key], reason or "Das gibt eine Richtlinie vor. Ändern lässt es sich nur dort."
            else:
                value = max(value or "none", ruled[control.key], key=androidpolicy.LEVELS.index)
    state, text = _state(control, want, device, seen, report)
    options = [{"value": str(c[0]), "label": str(c[1])} for c in choices.get(control.key) or []] if control.phone \
        else [{"value": o.value, "label": o.label} for o in control.options]
    lacking = "" if reason else missing(control, device, seen.get("access") or {})
    return {"key": control.key, "title": control.title, "hint": control.hint, "type": control.kind, "options": options,
            "custom": control.custom, "value": value, "text": label(control, value, choices), "possible": not reason, "reason": reason,
            "missing": lacking, "missing_text": MISSING.get(lacking, ""), "holdable": not control.sticky,
            "wanted": None if want is None else {
                "value": want.get("value"), "text": label(control, str(want.get("value") or ""), choices), "hold": bool(want.get("hold")),
                "at": want.get("at"), "by": want.get("by") or ""},
            "state": state, "error": text}


def access(device: MdmDevice, org: Optional[MdmOrg], seen: Dict[str, Any]) -> Dict[str, Any]:
    """Was darf RIMPERIO auf diesem Handy, und was fehlt?"""
    from . import agentapk
    have, version, settings = seen.get("access") or {}, _version(device), orgs.settings(org)
    whole = device.channel == "owner"
    hidden = {"location": whole or settings["location"] != "always", "files": settings["mode"] != "home" or not settings["app_backup"],
              "usage": settings["mode"] != "home", "lock": whole, "battery": whole, "install": whole}
    grants = [{"key": key, "title": title, "text": text, "given": bool(have.get(key))} for key, title, text in GRANTS
              if key in have and not hidden.get(key)]
    package = agentapk.COMPONENT.partition("/")[0]
    return {"level": "owner" if whole else "secure" if have.get("secure") else "basic", "secure": bool(have.get("secure")),
            "grants": grants,
            # Ab Android 12 geht die Freischaltung am Handy selbst (WLAN-Debugging), sonst mit einem PC am Kabel.
            "on_phone": bool(version and version[0] >= 12),
            "commands": {"secure": f"adb shell pm grant {package} android.permission.WRITE_SECURE_SETTINGS",
                         "owner": f"adb shell dpm set-device-owner {agentapk.COMPONENT}"}}


def old(found: Dict[str, Any]) -> bool:
    """Kann sich seit der letzten Meldung am Handy etwas geändert haben? ``found``: aus overview()."""
    return bool(found["supported"]) and found["seen_at"] < (datetime.utcnow() - timedelta(seconds=15)).isoformat()


async def overview(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg]) -> Dict[str, Any]:
    reason = supported(device)
    row = None if reason else await db.get(MdmDeviceControl, device.id)
    seen, wanted = (row.seen if row else None) or {}, (row.wanted if row else None) or {}
    if not reason and not seen:
        reason = f"Die Verwaltungs-App auf dem Handy ist dafür zu alt ({device.agent_version or 'unbekannt'}). Bitte dort auf {AGENT} " \
                 "oder neuer aktualisieren." if _outdated(device) else "Das Handy hat seine Einstellungen noch nicht gemeldet."
    if supported(device) or not seen:
        return {"supported": False, "reason": reason, "groups": [], "access": None, "seen_at": None, "waiting": 0}
    state = device.state or {}
    report = (state.get("report") or {}) if state.get("policy") == state.get("policy_have") else None
    listed = [c for c in known().values() if (c.group != "bans" or device.channel == "owner") and (c.key in wanted or not _gone(c, device))]
    listed += [c for c, _ in _wanted(row) if c.group == "raw"]
    items: Dict[str, List[Dict[str, Any]]] = {}
    ruled = await _from_profiles(db, device)
    for control in listed:
        items.setdefault(control.group, []).append(_item(control, wanted.get(control.key), device, org, seen, report, ruled))
    everything = [i for group in items.values() for i in group]
    return {"supported": True, "reason": "", "access": access(device, org, seen),
            "groups": [{"key": key, "title": title, "items": items[key]} for key, title in GROUPS if key in items],
            "seen_at": row.seen_at.isoformat() + "Z" if row.seen_at else None,
            "waiting": sum(i["state"] == "waiting" for i in everything)}


async def change(db: AsyncSession, device: MdmDevice, values: Dict[str, Dict[str, Any]], clear: Iterable[str], actor: str
                 ) -> List[str]:
    """Vorgaben setzen und zurücknehmen (ohne commit). Rückgabe: Klartext fürs Protokoll."""
    reason = supported(device)
    if reason:
        raise Refused(reason)
    row, org = await _row(db, device), await orgs.find(db, device.tenant_id)
    seen = row.seen or {}
    wanted, choices, said = dict(row.wanted or {}), seen.get("choices") or {}, []
    for key in clear:
        if wanted.pop(key, None) is not None:
            control = find(key)
            said.append(f"{control.title if control else key}: keine Vorgabe mehr")
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")
    for key, entry in values.items():
        control = find(key)
        if control is None:
            raise Refused("Diese Einstellung darf RIMPERIO nicht ändern. Das geht nur am Handy selbst." if key.startswith("raw:")
                          else "Diese Einstellung gibt es nicht.")
        obstacle = blocked(control, device, seen)
        if obstacle:
            raise Refused(f"{control.title}: {obstacle}")
        value = clean(control, entry.get("value"), choices)
        if control.group == "bans" and value == _default(control, org):         # „erlaubt“ ist der Normalfall, keine Vorgabe
            if wanted.pop(key, None) is not None:
                said.append(f"{control.title}: {label(control, value, choices)}")
            continue
        for other in rivals(key, value, wanted):
            del wanted[other]
            said.append(f"{known()[other].title}: keine Vorgabe mehr")
        wanted[key] = {"value": value, "hold": control.sticky or bool(entry.get("hold")), "stamp": secrets.token_hex(4), "at": now,
                       "by": actor[:64]}
        said.append(f"{control.title}: {label(control, value, choices)}" + (" (festgehalten)" if entry.get("hold") and not control.sticky else ""))
    if len(wanted) > 300:
        raise Refused("So viele Vorgaben auf einmal nimmt das Handy nicht an.")
    row.wanted = wanted
    if said:
        commands.event(db, device, "controls", "Einstellungen: " + "; ".join(said)[:900], actor=actor)
    return said


async def copy(db: AsyncSession, source: MdmDevice, target: MdmDevice, actor: str) -> Tuple[int, List[str]]:
    """Vorgaben eines Handys auf ein anderes übertragen (ohne commit): (übernommen, was dort nicht geht)."""
    row = await db.get(MdmDeviceControl, source.id)
    here, there = ((row.seen if row else None) or {}).get("choices") or {}, (await _row(db, target)).seen or {}
    values, left = {}, []
    for control, want in _wanted(row):
        try:
            value = _fitting(control, want["value"], label(control, want["value"], here), target, there)
        except Refused:
            left.append(control.title)
            continue
        values[control.key] = {"value": value, "hold": want.get("hold")}
    if values:
        await change(db, target, values, [], actor)
    return len(values), left


def _fitting(control: Control, value: str, text: str, target: MdmDevice, there: Dict[str, Any]) -> Any:
    """Der Wert, wie ihn ``target`` versteht. Wirft Refused, wenn er dort nicht geht."""
    choices = there.get("choices") or {}
    if blocked(control, target, there):
        raise Refused(control.title)
    if control.phone:                       # Klingeltöne: Dieselbe Nummer ist auf jedem Handy ein anderer Ton, der Name zählt.
        value = next((str(c[0]) for c in choices.get(control.key) or [] if str(c[1]) == text), "")
    clean(control, _typed(control, value), choices)
    return _typed(control, value)


# Sagen nur, wie es gerade war: Nachts festgehalten, stünde das Handy nach dem Zurückholen auf „Nicht stören“.
MOMENTARY = {"brightness", "ringer", "dnd", "night_light", "battery_saver", "wifi", "bluetooth", "usb_debugging", "developer",
             "time_zone"}
MUTE = {"volume_ring", "volume_notification"}           # stumm geschaltet zeigt das Handy hier 0


def snapshot(seen: Dict[str, Any]) -> Dict[str, List[str]]:
    """Die Einstellungen eines Handys zum Aufheben: {Punkt: [Wert, Bezeichnung]}. Verbote gehören dem Server und fehlen."""
    out, choices = {}, seen.get("choices") or {}
    for control in known().values():
        value = "" if control.section[0] or control.key in MOMENTARY else current(control, seen)
        if value and not (control.key in MUTE and value == "0"):
            out[control.key] = [value, label(control, value, choices)]
    return out


async def put_back(db: AsyncSession, device: MdmDevice, saved: Dict[str, List[str]], actor: str) -> Tuple[int, List[str], List[str]]:
    """Gegenstück zu ``snapshot`` (ohne commit): (umgestellt, dafür fehlt eine Freigabe, geht hier nicht)."""
    row = await _row(db, device)
    there, wanted, values, later, left = row.seen or {}, row.wanted or {}, {}, [], []
    for control in known().values():
        if control.key not in saved or (wanted.get(control.key) or {}).get("hold"):      # Festgehaltenes geht vor
            continue
        value, text = saved[control.key]
        try:
            value = _fitting(control, value, text, device, there)
        except Refused:
            left.append(control.title)
            continue
        if str(value) == current(control, there):
            continue
        if missing(control, device, there.get("access") or {}):
            later.append(control.title)
            continue
        values[control.key] = {"value": value, "hold": False}
    if values:
        await change(db, device, values, [], actor)
    return len(values), later, left


def _typed(control: Control, value: str) -> Any:
    return int(value) if control.kind == "percent" else value


async def raw(db: AsyncSession, device: MdmDevice, org: Optional[MdmOrg]) -> Dict[str, Any]:
    """Alle Werte aus Androids Tabellen, die das Handy zuletzt genannt hat - für die Liste „Weitere Werte“."""
    from . import devicelogs
    if supported(device) or not devicelogs.details_allowed(device, orgs.settings(org)):
        return {"rows": [], "at": None}
    row = await db.get(MdmDeviceDetail, device.id)
    out = []
    for section in (row.sections if row else None) or []:
        found = re.search(r"\((global|secure|system)\)$", section.get("title") or "")
        if found:
            out += [{"key": f"raw:{found.group(1)}/{name}", "where": found.group(1), "name": name, "value": value,
                     "locked": find(f"raw:{found.group(1)}/{name}") is None} for name, value in section.get("rows") or []]
    return {"rows": out, "at": row.updated_at.isoformat() + "Z" if row and row.updated_at else None}
