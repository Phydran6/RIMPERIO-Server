# Schwachstellen

← [Fernwartung](README.md)

RIMPERIO (ab 0.28.0) zeigt je Rechner und für alle Rechner, wie es um die Sicherheit steht: *Überwachung →
Schwachstellen*, je Rechner der Reiter *Sicherheit*, in der App unter Gerät → *Sicherheit*.

## Was geprüft wird

| Bereich | Wie | Wann |
|---|---|---|
| **Lücken in installierten Paketen** (Linux: Debian, Ubuntu, Raspberry Pi OS, Proxmox, Rocky, Alma) | Paketliste aus der Inventur gegen die freie Datenbank [OSV](https://osv.dev) – Debian/Ubuntu über Quellpakete | alle 12 h je Rechner und sobald sich Pakete ändern |
| **Aktiv ausgenutzte Lücken** | CISA-KEV-Katalog (Update-Quellen) | mit dem Abgleich |
| **Fehlende Sicherheitsupdates** (Windows und Linux) | letzter Patch-Scan | mit jeder Inventur |
| **Konfiguration** | Prüfungen des Agents (siehe unten) | mit jeder Inventur (30 min) |
| **Support-Ende** des Betriebssystems | Windows (Build und Edition), Windows Server, Debian, Ubuntu, CentOS, Rocky/Alma/RHEL | mit jeder Inventur |

Aufgeführt werden nur Lücken, für die es **ein Update gibt** – die übrigen (Hersteller hat noch keinen Fix oder
stuft sie als unwichtig ein) werden nur gezählt. Schwere nach CVSS 3.x; aktiv ausgenutzte Lücken zählen immer als
kritisch. Windows-Lücken zeigen sich als fehlende Sicherheitsupdates.

**Kernel:** Gewertet wird nur der **laufende** Kernel. Ältere, die Ubuntu, Debian oder Rocky nach einem Update als Rückfall
behalten, zählen nicht. Ist der neue Kernel installiert, läuft aber noch der alte, steht bei der Lücke „wirkt nach dem
Neustart“. Lässt sich der laufende Kernel keinem Paket zuordnen (Container, eigener Kernel), zählen alle.

### Prüfungen des Agents

- **Windows:** SMBv1 aus, Remotedesktop nur mit NLA, Benutzerkontensteuerung an, keine automatische Anmeldung (mit
  Passwort in der Registry), Gastkonto aus, Virenschutz aktiv, Defender-Echtzeitschutz, Signaturen höchstens 7 Tage
  alt, Firewall in allen Profilen, Windows Update nicht abgeschaltet, kein Neustart ausstehend, BitLocker auf dem
  Systemlaufwerk, Secure Boot.
- **Linux:** SSH-Anmeldung als root mit Passwort gesperrt, SSH nur mit Schlüssel, Firewall-Dienst aktiv, kein
  Neustart ausstehend, nur root hat UID 0.

## Automatische Behebung (ab 0.38.0, Standard: an)

Was sich ohne Menschen beheben lässt, behebt RIMPERIO selbst – und meldet sich nur, wenn es dich braucht.

| Befund | Was passiert |
|---|---|
| **Windows-Konfiguration:** SMBv1 an, RDP ohne NLA, UAC aus, Gastkonto aktiv, Virenschutz/Defender aus, Echtzeitschutz aus, Signaturen veraltet, Firewall aus, Windows-Update-Dienst abgeschaltet | Auftrag an den Agent (PowerShell als SYSTEM), danach sofort eine frische Inventur zur Nachprüfung |
| **Neustart ausstehend** (Windows und Linux) | Neustart im **Wartungsfenster** der Patch-Richtlinie (Standard 02:00–05:00), mit 2 Minuten Vorwarnung, nie während eines Patch-Laufs. Ist in der Richtlinie „Neustart: nie“ gesetzt, bleibt es dir überlassen |
| **Lücken in Paketen** (Linux) | über das [Patchmanagement](patching.md): RIMPERIO stößt eine Patch-Suche an, Sicherheitsupdates laufen dort als Grundpatch (Linux „sofort“). Je Lücke steht dabei, wie weit das Update ist (gefunden, wartet auf Freigabe, installiert, Neustart fehlt, fehlgeschlagen) – filterbar nach *Fehlgeschlagen*, *Braucht dich*, *Läuft automatisch*, *Abgelehnt* |
| **Fehlende Windows-Sicherheitsupdates** | wie bisher über das Patchmanagement |

**Braucht dich** (wird nie automatisch geändert, weil es aussperren kann oder eine Entscheidung ist): BitLocker
(Wiederherstellungsschlüssel), Secure Boot (Firmware), automatische Anmeldung (Kiosk?), Linux: SSH-Einstellungen,
Firewall-Regeln, weitere Konten mit UID 0, Betriebssystem ohne Support.

**SSH auf Linux-Rechnern** (ab 0.55) lässt sich trotzdem aus RIMPERIO härten – je Rechner, von Hand: *Rechner →
Sicherheit → SSH-Härtung*. Das Hilfsskript des Agents schaltet die Passwort-Anmeldung ab, sperrt root (oder lässt es
nur mit Schlüssel zu) und vertraut auf Wunsch der SSH-CA aus OpenBao. Vorher prüft es, ob noch ein Konto einen Schlüssel
hat und ob die Einstellungen wirken; danach fragt es sshd, was er anbietet. Dann läuft ein **Rückfall von 10 Minuten**:
in einer zweiten Sitzung anmelden und bestätigen, sonst nimmt der Rechner die Änderung selbst zurück. Alles steht im
Systemtagebuch (`ssh_harden.*`). API: `GET`/`POST /api/rmm/agents/{uid}/ssh-harden` mit
`{"op": "status"|"apply"|"confirm"|"revert", "level": "strict"|"keys", "use_ca": true, "force": false}`.

**Ablauf und Nachprüfung.** Ist der Rechner offline oder läuft gerade ein Patch-Lauf, wartet die Behebung. Nach dem
Auftrag fordert RIMPERIO eine frische Inventur an; erst wenn die Prüfung dort stimmt, gilt der Mangel als behoben
(*automatisch behoben*, 7 Tage sichtbar). Meldet der Rechner den Mangel weiterhin (z. B. weil eine Gruppenrichtlinie
ihn zurückstellt) oder schlägt der Auftrag fehl, folgt nach 2 Stunden ein neuer Versuch – höchstens **3 Versuche in
7 Tagen**. Kommt ein behobener Mangel zurück, wird erneut behoben (zählt mit).

**Gemeldet wird nur noch:**

| Fall | Alarm |
|---|---|
| automatische Behebung nach 3 Versuchen fehlgeschlagen (jede Schwere) | `vuln:cfg:<prüfung>` Warnung „Automatische Behebung fehlgeschlagen …“ |
| schwerer Mangel ohne automatische Behebung | `vuln:cfg:<prüfung>` Warnung „… braucht dich: <Grund>“ |
| Rechner kommt nach Neustart bzw. Behebung nicht zurück (45 min) | `vuln:fix:offline` **kritisch** |
| aktiv ausgenutzte Lücke: Update fehlgeschlagen oder nach **12 h** noch offen | `vuln:kev` kritisch |
| kritische Lücke (CVSS ≥ 9): Update fehlgeschlagen oder nach **48 h** noch offen | `vuln:critical` Warnung |
| Betriebssystem ohne Support | `vuln:eol` Warnung |

Ein im Patch-Center abgelehntes oder ausgenommenes Update wird nicht erneut gemeldet. Läuft für einen Befund eine
automatische Behebung, wird ein älterer Alarm dazu still beendet (ohne „Behoben“-Meldung); die Entwarnung kommt, wenn
der Mangel wirklich weg ist.

**Einstellungen** (*Schwachstellen → Automatische Behebung*, nur Betreiber): ganz abschalten (dann wird wieder jeder
Befund sofort gemeldet), je Prüfung abschalten (z. B. SMBv1, wenn ein alter Scanner es braucht, oder die Firewall),
Fristen für aktiv ausgenutzte und kritische Lücken. Am Rechner (Reiter *Sicherheit*) steht je Prüfung der Stand;
**Jetzt beheben** versucht es sofort erneut – auch nach Fehlversuchen oder wenn die Behebung für diese Prüfung aus ist
(*Jetzt neu starten* startet sofort neu). Jede Behebung steht im Systemtagebuch (`vulns.autofix`).

API: `PUT /api/rmm/vulns/config` mit `autofix`, `autofix_skip` (Liste von Prüfungen), `kev_grace_hours`,
`cve_grace_hours`; `POST /api/rmm/agents/{uid}/vulns/fix` mit `{"key": "smb1"}`. `GET /api/rmm/agents/{uid}/vulns`
liefert je Prüfung und je Lücke `fix` (Stand, Hinweis), dazu `fix` mit `offline`.

## Kennzahl

0–100, 100 = keine bekannten Mängel. Abzüge: aktiv ausgenutzte Lücke 25, kritische 8, hohe 3, mittlere 1, schwerer
Konfigurationsmangel 10, übriger 3, fehlendes Sicherheitsupdate 1 (höchstens 20), Betriebssystem ohne Support 30.

## Alarme (Ereignis *Schwachstellen und Sicherheitsmängel*, quittierbar)

Mit automatischer Behebung siehe [oben](#automatische-behebung-ab-0380-standard-an). Ist sie abgeschaltet, gilt:

| Art | Schwere | Wann |
|---|---|---|
| `vuln:kev` | kritisch | aktiv ausgenutzte Lücke, Update verfügbar |
| `vuln:critical` | Warnung | Lücken mit CVSS ≥ 9, Update verfügbar |
| `vuln:eol` | Warnung | Betriebssystem bekommt keine Sicherheitsupdates mehr |
| `vuln:cfg:<prüfung>` | Warnung | schwerer Konfigurationsmangel (SMBv1, RDP ohne NLA, UAC aus, Virenschutz aus …) |

## Gegenprobe der Quelle

Vor jedem Abgleich fragt RIMPERIO die Quelle nach einer Lücke, die sie kennen **muss**: Heartbleed (CVE-2014-0160) in einem uralten openssl.
Meldet sie die nicht, ist sie kaputt oder gefälscht. Dann wird nichts übernommen, die bisherigen Ergebnisse bleiben stehen, und du bekommst
eine Meldung. Ein eigener Spiegel (`osv_url`) muss darum auch Debian enthalten.

Jede Änderung an den Einstellungen steht im Systemtagebuch. Schwächt sie die Prüfung (abgeschaltet, andere Quelle, längere Fristen, Ausnahmen
von der Behebung), kommt zusätzlich eine Meldung.

Gegen verändertes RIMPERIO selbst hilft [Releases unterschreiben](../security/release-signing.md).

## Netz und Einstellungen

Der Server fragt `https://api.osv.dev` ab (nur Paketname, Version und Distribution – keine Rechnernamen).
Ergebnisse werden zwischengespeichert, gleiche Pakete auf vielen Rechnern also nur einmal abgefragt. Abschalten oder
Takt ändern: `PUT /api/rmm/vulns/config` (`enabled`, `interval_hours`, `osv_url` für einen eigenen Spiegel).
