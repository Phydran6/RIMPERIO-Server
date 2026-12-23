# FRITZ!Box über den Agent (Sonde)

Steht in einem Netz ein Windows- oder Linux-Rechner mit RIMPERIO-Agent, spricht RIMPERIO
die FRITZ!Box dieses Netzes **über genau diesen Agent** an. Der Agent ist die *Sonde*: Er
stellt die Anfragen im eigenen Netz und schickt die Antworten über seine ohnehin offene
HTTPS-Verbindung zum Server zurück.

← [Fernwartung](README.md) · [NAS und Spezialsysteme](nas.md) · [Dokumentation](../README.md)

- **kein offener Port** am Standort, **kein MyFRITZ!**, kein VPN
- der Server muss das Netz der Box nicht kennen – mehrere Standorte mit `192.168.178.1` sind kein Problem
- es ist dieselbe Weiterleitung wie für ein [NAS an einem anderen Standort](nas.md):
  Agent ab **Version 0.5.0**, kein Agent-Update nötig

## Was RIMPERIO von der Box liest

| Bereich | Inhalt | Schnittstelle |
|---|---|---|
| **System** | Modell, FRITZ!OS, Seriennummer, Laufzeit | TR-064 `DeviceInfo` |
| **FRITZ!OS-Update** | ob eine neue Version da ist, welche | TR-064 `UserInterface` |
| **Internet** | Art (DSL, Kabel, Glasfaser), Leitung synchron, Verbindung, externe IP, Leitungsgeschwindigkeit, Datenmenge | TR-064 `WANCommonInterfaceConfig`, `WANIPConnection`/`WANPPPConnection` |
| **WLAN** | Funknetze (2,4/5/6 GHz, Gast) mit SSID, an/aus, Kanal, Zahl der Geräte | TR-064 `WLANConfiguration` |
| **Heimnetz** | alle bekannten Geräte mit Name, IP, MAC, aktiv, Verbindung | TR-064 `Hosts` |
| **Ereignisprotokoll** | landet in den **Logs** unter einer eigenen Gerätezeile (Art „FRITZ!Box“), eingestuft nach Ereignis-ID | Weboberfläche `data.lua` (Ersatz: TR-064 `GetDeviceLog`) |

Aktionen (nur Administratoren): **Neustart** (Wort `NEUSTART`), **FRITZ!OS-Update einspielen**
(Wort `UPDATE`, vorher läuft ein vorhandener Backup-Auftrag der Box), **Wake-on-LAN** für ein Gerät aus dem Heimnetz.

## Alles, was die Box kann

Die Detailseite hat fünf Reiter und oben den Knopf **Oberfläche der Box öffnen**.

| Wo | Was |
|---|---|
| **Oberfläche der Box öffnen** | die komplette Weboberfläche der Box in einem neuen Fenster – jede Einstellung, jede Seite, wie im eigenen Netz (Administratoren) |
| **Protokolle** | Ereignisprotokoll (Filter nach Stufe, Bereich, Text; „Jetzt von der Box holen“) und **Anrufliste** live von der Box |
| **Einstellungen** | WLAN je Funknetz (an/aus, Name, Schlüssel, Kanal, sichtbar), **Portfreigaben** (anlegen, an/aus, entfernen) |
| **Sicherung** | Konfiguration sichern und herunterladen, Kennwort der Sicherung, Backup-Aufträge und Läufe, Wiederherstellen |
| **Alle Funktionen** | jede Funktion, die die Box über TR-064 anbietet – nach Themen, mit verständlichen Titeln und Feldern |

### Alle Funktionen

Sortiert nach Themen (Internet, WLAN, Heimnetz, Telefonie …) und getrennt nach **Ansehen** und **Ändern**. Die Suche
findet Titel, Erklärungen, Feldnamen und technische Namen.

- **Ansehen** ohne weitere Angaben zeigt das Ergebnis sofort, mit lesbaren Werten (Ein/Aus, Mbit/s, Tage und Stunden).
- **Ändern** füllt das Formular mit dem jetzigen Stand der Box, soweit sie ihn nennt. Braucht es dafür erst eine Nummer
  oder Adresse, lädt *Jetzigen Stand laden* den Rest. Kennwörter nennt die Box meist nicht – bitte neu eingeben.
- Bei heiklen Funktionen steht vorher da, was passiert, noch einmal in der Rückfrage.
- Der technische Name steht unter *Technische Angaben*. Kommt mit einem FRITZ!OS-Update eine Funktion dazu, die RIMPERIO
  noch nicht kennt, bildet es den Titel aus dem technischen Namen.

### Oberfläche der Box

RIMPERIO meldet sich mit dem hinterlegten Benutzer an und öffnet die Startseite der Box unter
`https://<server>:8444/api/fritzbox/web/<sitzung>/` – auf einem eigenen Port, nicht unter der Adresse von RIMPERIO. Alles läuft über die Sonde – es braucht keinen offenen Port, kein MyFRITZ! und
kein VPN. Weil jede Anfrage über den Agent geht, laden Seiten etwas langsamer als im eigenen Netz; Skripte und
Bilder hält RIMPERIO darum je Box und FRITZ!OS-Stand eine Stunde vor.

- Die Adresse gilt nur in dem Browser, in dem sie geöffnet wurde (Cookie nur für diesen Pfad, Startcode einmalig,
  60 Sekunden). Wer sie aus dem Verlauf kopiert, kommt nicht hinein.
- 30 Minuten ohne Klick (spätestens nach 8 Stunden) ist die Sitzung zu, RIMPERIO meldet sich an der Box ab.
  Entfernen der Box beendet offene Sitzungen sofort.
- Erscheint trotzdem die Anmeldeseite der Box: Benutzer wie hinterlegt, das Kennwort steht im Tresor.
- Eine Anfrage über die Sonde darf höchstens 32 MB groß sein. Eine FRITZ!OS-Datei von Hand hochladen
  (*System → Update → FRITZ!OS-Datei*) geht darum nicht – dafür *FRITZ!OS-Update einspielen* in RIMPERIO nutzen.
- Der Browser braucht HTTPS (oder `localhost`) für den Service Worker, der die Anfragen der Box-Seiten umleitet.
  Ohne ihn schreibt RIMPERIO die Verweise selbst um – das deckt die meisten, aber nicht alle Seiten ab.
- Die Seiten der Box laufen im Browser unter einer eigenen Adresse (eigener Port). Skripte der Box kommen damit
  nicht an die Anmeldung von RIMPERIO im Browser. Unter dem Port gibt es nur die Box-Seiten; die Box-Seiten gibt
  es nur unter dem Port. Dazu nur für Administratoren, nur für Boxen, die das Konto ohnehin sieht (Mandant), jede
  Sitzung im Systemtagebuch, und Verbindungen der Box-Seiten nur zurück zu dieser Adresse (CSP).

#### Port der Box-Oberfläche

| Einstellung (`.env`) | Standard | Bedeutung |
| --- | --- | --- |
| `FRITZWEB_PORT` | `8444` | Port für die Box-Seiten; `0` schaltet die Box-Oberfläche ab |
| `FRITZWEB_URL` | leer | feste Adresse, wenn ein vorgeschalteter Proxy den Port umsetzt, z. B. `https://fritz.example.de` |

- Der Port muss von den Browsern der Administratoren erreichbar sein: Firewall öffnen (das Installationsskript
  und die Appliance tun das selbst, wenn sie auch HTTPS freigeben), im Cluster nimmt HAProxy ihn auf der VIP an.
- HTTPS-Modi (Let's Encrypt, eigenes oder internes Zertifikat) nutzen auf dem Port dasselbe Zertifikat wie
  RIMPERIO. Im HTTP-Modus und hinter einem externen Proxy läuft der Port wie RIMPERIO selbst; dort den Port
  ebenfalls weiterleiten oder `FRITZWEB_URL` setzen.
- Nach einer Änderung von `FRITZWEB_PORT` den Stack neu starten (`docker compose up -d`).

### Konfigurationssicherung

- **Sofort:** *Sicherung → Jetzt sichern und herunterladen* – dieselbe `.export`-Datei wie *System → Sicherung*
  an der Box (TR-064 `DeviceConfig#X_AVM-DE_GetConfigFile`).
- **Regelmäßig:** *Backup → Aufträge → Neu → FRITZ!Box-Konfiguration* (oder *Sicherung → Backup-Auftrag anlegen*):
  Zeitplan, Ort außerhalb von RIMPERIO (NAS, SFTP, HiDrive, S3), Aufbewahrung, Verschlüsselung wie jeder
  Backup-Auftrag. Vor einem FRITZ!OS-Update aus RIMPERIO läuft er automatisch.
- **Auf mehrere Orte:** ein Auftrag je Box – unter *Wohin* mehrere Orte anhaken (*Sicherung → Weiteres Ziel
  hinzufügen* öffnet den vorhandenen Auftrag). RIMPERIO holt die Datei nur **einmal** von der Box (also höchstens
  eine Bestätigung) und legt sie an allen Orten ab, je Ort mit eigenem Verlauf. Siehe
  [Ein System auf mehrere Orte sichern](../backup/jobs.md#ein-system-auf-mehrere-orte-sichern).
- **Bestätigung an der Box:** Neuere FRITZ!OS verlangen für die Sicherung eine zusätzliche Bestätigung
  (TR-064 `X_AVM-DE_Auth`, Fehler 866). RIMPERIO fragt sie an und wartet bis zu 2 Minuten; der Hinweis steht am
  laufenden Auftrag (App und Oberfläche), dazu kommt die Meldung *FRITZ!Box: Bestätigung an der Box nötig*:
  **eine Taste an der Box drücken** oder **an einem Telefon der Box den genannten Code wählen** (z. B. `*18136`).
  Nachts läuft so ein Auftrag ohne Bestätigung auf einen Fehler – Zeitplan dann auf eine Zeit legen, zu der
  jemand an der Box ist, oder in der Box unter *System → FRITZ!Box-Benutzer → Anmeldung im Heimnetz* die
  zusätzliche Bestätigung prüfen.
- **Kennwort der Sicherung:** Zugangsdaten in der Datei sind damit verschlüsselt. RIMPERIO legt es beim ersten
  Sichern an und verwahrt es im Tresor („FRITZ!Box … · Sicherung“); es bleibt dort, auch wenn die Box entfernt wird.
- **Wiederherstellen:** Datei herunterladen (Backup-Läufe entschlüsseln dabei), *Oberfläche der Box öffnen →
  System → Sicherung → Wiederherstellen*, Kennwort der Sicherung eingeben. Die Box verlangt dabei meist eine
  Bestätigung direkt am Gerät – das geht nur vor Ort.

**Provider-Check:** Für jede Box misst die Sonde alle 30 Minuten Download und Upload und vergleicht mit der
Leitung laut Box (und deren Byte-Zählern); liegt die Leitung länger als 4 Stunden deutlich darunter, meldet RIMPERIO
eine Provider-Störung – Reiter *Provider-Check*, siehe [Provider-Check](provider-check.md).

Meldungen: *FRITZ!Box meldet ein Problem* (nicht erreichbar, Leitung nicht synchron,
Internet getrennt – Standard an) und *FRITZ!OS-Update verfügbar* (Standard aus), unter
*Überwachung → Meldungen* und in der App.

## Einrichten

1. In der Box einen Benutzer anlegen: *System → FRITZ!Box-Benutzer → Benutzer hinzufügen*,
   z. B. `rimperio`, mit dem Recht **FRITZ!Box Einstellungen**.
2. TR-064 muss an sein: *Heimnetz → Netzwerk → Netzwerkeinstellungen →
   „Zugriff für Anwendungen zulassen“* (ab Werk an).
3. In RIMPERIO: *Geräte → NAS, FRITZ!Box & Spezialsysteme → FRITZ!Box → FRITZ!Box verbinden*.
   Sonde wählen – RIMPERIO sucht im Netz des Agents nach `fritz.box`, dem Gateway seines
   Netzes (`x.y.z.1`) und `192.168.178.1`. Oder die Adresse von Hand angeben.
4. Benutzer und Kennwort eintragen. Bei Boxen ohne Benutzernamen (nur Kennwort) bleibt
   der Benutzer leer – RIMPERIO übernimmt den Namen, den die Box nennt.

Das Kennwort liegt in Vaultwarden (wenn eingerichtet) oder lokal verschlüsselt, nie im
Klartext in der Datenbank und nie in einer API-Antwort.

Danach liest RIMPERIO die Box alle 5 Minuten (einstellbar, ab 60 s). Ist die Sonde
gerade nicht verbunden, fragt RIMPERIO nicht – nach 15 Minuten ohne Sonde steht die Box
auf *nicht erreichbar*. Die Sonde lässt sich in den Einstellungen der Box wechseln.

## Sicherheit

- Der Agent leitet nur an Adressen im lokalen Netz weiter (privat, Loopback, Link-Local,
  CGNAT/VPN) – Einstellung `relay` in `agent.json` (`lan` Standard, `any`, `off`).
  Mit `relay: off` kann der Agent keine Sonde sein.
- TR-064 meldet sich per Digest an, die Weboberfläche mit dem PBKDF2-Verfahren der Box
  (FRITZ!OS ab 7.24, ältere mit MD5-Challenge) – das Kennwort geht nie im Klartext über die Leitung.
- XML-Antworten mit DTD/Entities werden abgelehnt.

## Ohne Agent im Netz

Erreicht der RIMPERIO-Server die Box selbst (gleiches Netz, VPN), geht es auch ohne
Sonde: im Assistenten *Keine Sonde – direkt vom RIMPERIO-Server*. Der frühere
n8n-Sammler (`server/n8n/rimperio.json`) liefert weiterhin nur das Ereignisprotokoll.

## API

| Aufruf | Zweck |
|---|---|
| `GET /api/fritzbox` | Liste |
| `GET /api/fritzbox/probes` | Agents, die als Sonde in Frage kommen (Admin) |
| `POST /api/fritzbox/search` | `{via_agent_id, host?}` – im Netz der Sonde suchen (Admin) |
| `POST /api/fritzbox/connect` | `{host, username, password, via_agent_id, name, site, collect_logs}` (Admin) |
| `GET /api/fritzbox/{id}` | Detail mit vollem Zustand |
| `PUT /api/fritzbox/{id}` | Name, Standort, Abfrage, Protokoll, Sonde (Admin) |
| `POST /api/fritzbox/{id}/refresh` | jetzt lesen (Admin) |
| `POST /api/fritzbox/{id}/action` | `{action: reboot|update|wake, confirm, mac}` (Admin) |
| `DELETE /api/fritzbox/{id}` | entfernen; die Logs bleiben (Admin) |
| `GET /api/fritzbox/{id}/logs` | Ereignisprotokoll, gespeichert (`limit`, `level`, `source`, `q`, `before_id`) |
| `GET /api/fritzbox/{id}/calls` | Anrufliste live von der Box (Admin) |
| `GET /api/fritzbox/{id}/wlan` · `PUT …/wlan/{n}` | Funknetze lesen (`?keys=true` mit Schlüssel) bzw. `{enabled, ssid, passphrase, channel, visible}` ändern (Admin) |
| `GET /api/fritzbox/{id}/ports` · `POST …/ports` · `POST …/ports/delete` | Portfreigaben lesen, anlegen/ändern, entfernen (Admin) |
| `GET /api/fritzbox/{id}/tr064` · `POST …/tr064` | alle TR-064-Dienste und -Aktionen mit Titeln, Feldnamen und Gruppen; `{service, action, args, confirm}` ausführen, Antwort roh (`result`) und lesbar (`rows`) (Admin) |
| `POST /api/fritzbox/{id}/export` | Konfiguration als `.export`-Datei (Admin) |
| `GET /api/fritzbox/{id}/export-password` | Kennwort der Sicherungen (Admin, im Systemtagebuch) |
| `GET /api/fritzbox/{id}/backups` | Backup-Aufträge der Box und ihre Läufe |
| `POST /api/fritzbox/{id}/web` | Weboberfläche öffnen: Startadresse (60 s gültig) (Admin) |
| `GET /api/fritzbox/{id}/web` · `DELETE …/web` | offene Sitzungen ansehen bzw. beenden (Admin) |

Mandanten: Eine Box gehört dem Mandanten ihrer Sonde; Mandanten-Konten sehen nur ihre eigenen.
