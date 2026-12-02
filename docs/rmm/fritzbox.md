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
(Wort `UPDATE`), **Wake-on-LAN** für ein Gerät aus dem Heimnetz.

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

Mandanten: Eine Box gehört dem Mandanten ihrer Sonde; Mandanten-Konten sehen nur ihre eigenen.
