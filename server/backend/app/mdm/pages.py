# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.09.00.00
# Beschreibung: RIMPERIO - Seiten, die auf dem Handy bei der Registrierung erscheinen
# ==============================================================================
"""
Diese Seiten öffnet jemand, der RIMPERIO nicht kennt - auf dem eigenen Handy,
oft skeptisch. Darum: ein Schritt nach dem anderen, und vor der Zustimmung
steht schwarz auf weiß, was der Betreiber sehen kann und was nicht.

Ohne JavaScript und ohne fremde Dateien (siehe ``CSP``). Der QR-Code für ein neues
Android-Gerät steckt als Bild in der Seite selbst.
"""
from __future__ import annotations

import hashlib
import base64
import re
from html import escape
from typing import List

from ..models import MdmEnrollment, MdmOrg
from . import enroll
from . import org as orgs

STYLE = """
:root{color-scheme:light dark;--bg:#f4f5f7;--card:#fff;--ink:#16181d;--soft:#5b6270;--line:#dfe2e8;--go:#1257c4;--warn:#b3261e}
@media(prefers-color-scheme:dark){:root{--bg:#101216;--card:#1a1d23;--ink:#eceef2;--soft:#a2a9b8;--line:#2d323c;--go:#6fa3ff;--warn:#ff8a80}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:17px/1.5 -apple-system,system-ui,Roboto,sans-serif}
main{max-width:34rem;margin:0 auto;padding:1.5rem 1rem 3rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:1.1rem 1.2rem;margin:0 0 1rem}
h1{font-size:1.5rem;line-height:1.25;margin:.5rem 0 1rem}h2{font-size:1.05rem;margin:0 0 .5rem}
p{margin:.4rem 0}ul,ol{margin:.3rem 0;padding-left:1.3rem}li{margin:.25rem 0}.soft{color:var(--soft)}.bad{color:var(--warn)}
.go{display:block;text-align:center;background:var(--go);color:#fff;text-decoration:none;font-weight:600;padding:.85rem 1rem;
border-radius:12px;border:0;font-size:1.05rem;width:100%;margin:.6rem 0}
@media(prefers-color-scheme:dark){.go{color:#0b1220}}
label{display:block;margin:.7rem 0 .25rem}
input{width:100%;font:inherit;padding:.7rem .8rem;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--ink)}
code{font-size:.95em;word-break:break-all}
.qr{display:block;width:100%;max-width:22rem;height:auto;margin:.8rem auto;background:#fff;border-radius:10px;padding:.5rem}
"""
CSP = ("default-src 'none'; style-src 'sha256-" + base64.b64encode(hashlib.sha256(STYLE.encode()).digest()).decode()
       + "'; img-src data:; form-action 'self' apple-remotemanagement-user-login:; frame-ancestors 'none'; base-uri 'none'")


def _shell(title: str, body: str) -> str:
    return (f"<!doctype html><html lang=\"de\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" "
            f"content=\"width=device-width,initial-scale=1\"><meta name=\"robots\" content=\"noindex\">"
            f"<title>{escape(title)}</title><style>{STYLE}</style></head><body><main>{body}</main></body></html>")


def message(title: str, text: str) -> str:
    return _shell(title, f"<h1>{escape(title)}</h1><div class=\"card\"><p>{escape(text)}</p></div>")


def _list(entries: List[str]) -> str:
    return "<ul>" + "".join(f"<li>{escape(e)}</li>" for e in entries) + "</ul>"


def _contact(org: MdmOrg) -> str:
    parts = [escape(p) for p in (org.email or "", org.phone or "") if p]
    return f"<p class=\"soft\">Fragen? {escape(orgs.display_name(org))}: {' · '.join(parts)}</p>" if parts else ""


def _privacy(org: MdmOrg, channel: str, ownership: str, platform: str) -> str:
    known = enroll.privacy(org, channel, ownership, platform)
    name = escape(orgs.display_name(org))
    return (f"<div class=\"card\"><h2>Das kann {name} sehen und tun</h2>{_list(known['can'])}</div>"
            f"<div class=\"card\"><h2>Das nicht</h2>{_list(known['cannot'])}</div>")


def invitation(org: MdmOrg, row: MdmEnrollment, token: str, agent: str, qr: str = "") -> str:
    """Startseite einer Einladung - passend zum Gerät, auf dem sie geöffnet wird. ``qr``: zum Einrichten eines neuen Android."""
    name = escape(orgs.display_name(org))
    apple, android = bool(re.search(r"iPhone|iPad|Macintosh", agent)), "Android" in agent
    note = f"<div class=\"card\"><p>{escape(org.note)}</p></div>" if org.note else ""
    owner = row.platform == "android" and row.channel == "owner"      # den QR-Code zeigt auch ein iPhone oder Mac
    title = f"{'Neues Handy' if owner else 'Dieses Gerät'} bei {orgs.display_name(org)} anmelden"
    head = f"<h1>{escape(title)}</h1>{note}"
    if row.channel == "user":
        steps = (f"<div class=\"card\"><h2>So geht es</h2><ol><li>Einstellungen öffnen</li><li>Allgemein → VPN und "
                 f"Geräteverwaltung</li><li>„Beim Arbeits- oder Schulaccount anmelden“ antippen</li>"
                 f"<li>Mit <code>{escape(row.user_email or '')}</code> anmelden</li><li>Diesen Code eingeben: "
                 f"<code>{escape(token)}</code></li></ol></div>")
        return _shell(title, head + steps + _privacy(org, "user", "personal", "apple") + _contact(org))
    if android and row.platform == "apple":
        return message("Falsches Gerät", "Diese Einladung ist für ein iPhone oder iPad.")
    if apple and row.platform == "android" and not owner:
        return message("Falsches Gerät", "Diese Einladung ist für ein Android-Gerät.")
    if row.platform == "android" or (android and row.platform == "any"):
        return _android(org, row, token, title, head, android, qr)
    if not apple:
        return _shell(title, head + "<div class=\"card\"><h2>Bitte auf dem Gerät öffnen</h2><p>Öffnen Sie diesen Link "
                      "auf dem iPhone oder iPad, das angemeldet werden soll - in Safari.</p></div>" + _contact(org))
    go = (f"<div class=\"card\"><h2>1. Profil laden</h2><p>Auf „Zulassen“ tippen, wenn das Gerät fragt.</p>"
          f"<a class=\"go\" href=\"/api/mdm/enroll/{escape(token)}/profile\">Profil laden</a>"
          f"<h2>2. Profil installieren</h2><p>Einstellungen öffnen. Ganz oben steht „Profil geladen“ - antippen, dann "
          f"„Installieren“. Das Gerät fragt nach dem Code und ob Sie der Verwaltung vertrauen.</p>"
          f"<h2>3. Fertig</h2><p>Einstellungen und Apps von {name} kommen in den nächsten Minuten von selbst.</p></div>")
    return _shell(title, head + _privacy(org, "device", row.ownership or "company", "apple") + go + _contact(org))


def _android(org: MdmOrg, row: MdmEnrollment, token: str, title: str, head: str, here: bool, qr: str) -> str:
    from . import android
    name, contact, channel = escape(orgs.display_name(org)), _contact(org), enroll.android_channel(org, row.channel)
    if channel == "owner":
        code = f"<img class=\"qr\" src=\"{escape(qr, quote=True)}\" alt=\"QR-Code zum Einrichten des neuen Handys\">" if qr else ""
        where = " von dieser Seite" if qr else ", den die Verwaltung angelegt hat,"
        return _shell(title, head + "<div class=\"card\"><h2>Ein neues Handy einrichten</h2><p>Das Handy wird vollständig verwaltet. "
                      "Das geht beim ersten Einschalten - ein Handy in Benutzung muss dafür zurückgesetzt werden.</p><ol>"
                      + ("<li>Diese Seite auf einem anderen Gerät öffnen, zum Beispiel am Computer.</li>" if qr else "")
                      + "<li>Das neue Handy einschalten und auf dem ersten Bild sechsmal auf dieselbe Stelle tippen.</li>"
                      f"<li>Mit dem neuen Handy den QR-Code{where} scannen und den Schritten folgen.</li></ol>{code}</div>"
                      + _privacy(org, "owner", row.ownership or "company", "android") + contact)
    if channel == "app" and here:
        return _shell(title, head + _android_app(row, android.web_link(org, token))
                      + _privacy(org, "app", enroll.ownership(org, row), "android") + contact)
    if not here:
        return _shell(title, head + "<div class=\"card\"><h2>Bitte auf dem Gerät öffnen</h2><p>Öffnen Sie diesen Link auf dem "
                      "Android-Gerät, das angemeldet werden soll.</p></div>" + contact)
    go = (f"<div class=\"card\"><h2>1. App laden und installieren</h2><p>Android fragt, ob der Browser Apps installieren darf. "
          f"Bitte zustimmen - die Erlaubnis lässt sich danach wieder entziehen.</p>"
          f"<a class=\"go\" href=\"/api/mdm/android/agent.apk\">App laden</a>"
          f"<h2>2. Anmelden</h2><p>Die App richtet ein Arbeitsprofil ein: einen getrennten Bereich für {name}.</p>"
          f"<a class=\"go\" href=\"{escape(android.web_link(org, token), quote=True)}\">Jetzt anmelden</a>"
          f"<h2>3. Fertig</h2><p>Firmen-Apps tragen danach einen kleinen Koffer im Symbol.</p></div>"
          f"<div class=\"card\"><h2>Es klappt nicht?</h2><p>Android erlaubt je Gerät nur ein Arbeitsprofil. Zeigt die App, dass "
          f"es schon eines gibt: App hier noch einmal laden und über die alte installieren - eine angefangene Anmeldung läuft "
          f"dann von selbst weiter. Bleibt es dabei, das alte Arbeitsprofil in den Einstellungen des Geräts entfernen (im "
          f"Suchfeld „Arbeitsprofil“ eingeben).</p></div>")
    return _shell(title, head + _privacy(org, "work", "personal", "android") + go + contact)


def _android_app(row: MdmEnrollment, link: str) -> str:
    return (f"<div class=\"card\"><h2>1. App laden und installieren</h2><p>Android fragt, ob der Browser Apps installieren darf. "
            f"Bitte zustimmen.</p><a class=\"go\" href=\"/api/mdm/android/agent.apk\">App laden</a>"
            f"<h2>2. Anmelden</h2><p>Die App läuft ganz normal im privaten Bereich. Es entsteht kein Arbeitsprofil, und alle Apps "
            f"und Daten bleiben, wie sie sind.</p><a class=\"go\" href=\"{escape(link, quote=True)}\">Jetzt anmelden</a>"
            f"<h2>3. Freigaben</h2><p>Die App zeigt danach, was sie noch braucht - zum Beispiel, um Apps zu installieren. Jeder "
            f"Punkt lässt sich einzeln annehmen oder ablehnen.</p></div>"
            f"<div class=\"card\"><h2>Schon ein Arbeitsprofil von einem früheren Versuch?</h2><p>Das braucht es nicht mehr. "
            f"Die App erkennt es und hilft beim Entfernen. Gelöscht wird nur, was darin liegt.</p></div>")


def sign_in(org: MdmOrg, account: str, error: str = "") -> str:
    title = f"Anmelden bei {orgs.display_name(org)}"
    problem = f"<p class=\"bad\" role=\"alert\">{escape(error)}</p>" if error else ""
    return _shell(title, f"<h1>{escape(title)}</h1><div class=\"card\"><form method=\"post\">{problem}"
                  f"<label for=\"a\">Account</label><input id=\"a\" name=\"account\" type=\"email\" "
                  f"value=\"{escape(account, quote=True)}\" autocomplete=\"username\" required>"
                  f"<label for=\"c\">Code aus der Einladung</label><input id=\"c\" name=\"code\" autocomplete=\"one-time-code\" "
                  f"autocapitalize=\"characters\" spellcheck=\"false\" required>"
                  f"<button class=\"go\" type=\"submit\">Weiter</button></form></div>"
                  + _privacy(org, "user", "personal", "apple") + _contact(org))
