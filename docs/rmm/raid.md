# RAID-Überwachung und quittierbare Alarme

Fällt in einem RAID eine Platte aus, muss man es sofort wissen. Solange der Verbund
weiterläuft, merkt sonst niemand etwas, bis die zweite Platte geht. Der RIMPERIO-Agent
prüft darum **alle 5 Minuten** jeden RAID-Verbund des Rechners und meldet ihn dem Server.
Der macht daraus Alarme über Mail, Telegram, Webhook/n8n und die App.

**Linux-Software-RAID (mdadm) meldet schneller** (Agent ab 0.78.0): Der Agent liest alle 10 Sekunden `/proc/mdstat`
und meldet sich sofort, wenn sich der Zustand ändert – ein Ausfall ist nach etwa 20 Sekunden beim Server. Kommt der
Bericht nicht an, geht er mit dem nächsten Check-in noch einmal raus.

> **Welcher Weg ist schnell?** Telegram, Mail und Webhook gehen sofort raus. Die App fragt im Hintergrund nur alle
> 15 Minuten nach (kürzer erlaubt Android nicht). Wer sofort Bescheid wissen will, richtet Telegram ein.

← [Fernwartung](README.md) · [Agent](../../agent/README.md)

## Was erkannt wird

| System | Quelle | Braucht |
|---|---|---|
| Linux-Software-RAID | `/proc/mdstat` (mdadm, auch Intel VROC/IMSM) | nichts, ohne root |
| ZFS (auch Proxmox) | `zpool status` | nichts; sonst über das Hilfsskript |
| Btrfs mit mehreren Platten | `/sys/fs/btrfs` (fehlende Platten, Fehlerzähler) | nichts, ohne root |
| Dell PERC | `perccli64 /call show J` | **perccli**, root |
| Broadcom/LSI MegaRAID | `storcli64 /call show J`, sonst `MegaCli64 -LDInfo` | **storcli** (oder MegaCli), root |
| Dell mit OpenManage | `omreport storage vdisk` | OMSA, root |
| HPE Smart Array | `ssacli ctrl all show config` | **ssacli**, root |
| Adaptec / Microchip SmartRAID | `arcconf GETCONFIG n LD` | **arcconf**, root |
| Windows-Speicherplätze (Storage Spaces) | `Get-VirtualDisk`, `Get-PhysicalDisk`, `Get-StorageJob` | nichts |
| Windows-Spiegel / RAID-5 (dynamische Datenträger) | `diskpart` → `list volume` | nichts (nur bei dynamischen Datenträgern) |

Unter Windows läuft der Agent als SYSTEM, die Hersteller-Werkzeuge findet er im `PATH` und
an den üblichen Installationsorten. Unter Linux läuft er unter einem eigenen Dienstkonto.
Hardware-Controller liest er darum über das Hilfsskript (`sudo -n rimperio-helper
storage-report`, nur lesend, feste Aufrufe) und nur dann, wenn ein solcher Controller im
System steckt (Treiber `megaraid_sas`, `hpsa`, `smartpqi`, `aacraid` …), höchstens alle
15 Minuten.

> **Linux: Hilfsskript einmal erneuern.** Die Aufgabe `storage-report` kam mit 0.25.0
> dazu. Das Agent-Update tauscht nur das Programm, nicht das Hilfsskript. Auf Linux-Servern
> mit Hardware-RAID den Installer **einmal erneut ausführen** (*Agent hinzufügen → Linux*).
> Bis dahin steht der Controller als „nicht überwacht“ in der Liste, mit genau diesem Hinweis.

### Controller ohne Werkzeug: „nicht überwacht“

Steckt ein RAID-Controller im Rechner, aber das passende Werkzeug fehlt, kann niemand einen
Plattenausfall sehen. Das meldet RIMPERIO als **Warnung** („RAID-Controller … wird nicht
überwacht“) und nennt das Werkzeug. Nach der Installation verschwindet die Warnung mit dem
nächsten Bericht von selbst.

## Zustände und Alarme

| Zustand | Bedeutung | Alarm |
|---|---|---|
| in Ordnung | alles redundant | Entwarnung, falls vorher ein Alarm lief |
| Prüflauf | Scrub, Konsistenzprüfung, Resync ohne Ausfall | keiner |
| Wiederaufbau | Platte ersetzt, wird neu synchronisiert (mit %) | **Warnung** |
| eingeschränkt | läuft ohne volle Redundanz (Platte defekt oder weg) | **kritisch** |
| ausgefallen | Verbund offline / nicht zusammengesetzt | **kritisch** |
| nicht mehr gefunden | war da, ist nach dem Lesen der Quelle weg | **kritisch** |

Die Meldung nennt Rechner, Verbund, RAID-Level, Controller, den Zustand im Wortlaut des
Werkzeugs und die betroffenen Platten, z. B.:

> srv-dc01: RAID c0/v0/0 OS (RAID1) – PERC H730P Mini eingeschränkt – ohne volle Redundanz.
> Status: Dgrd. Platten: 32:1 defekt

Bei mdadm (Agent ab 0.78.0) steht außerdem dabei:

- **welche Platte** ausgefallen ist, mit Modell und **Seriennummer** – auch wenn sie ganz verschwunden ist. RIMPERIO
  merkt sich dafür die Platten, solange der Verbund gesund ist.
- **wie viel Reserve bleibt** (RAID 1, 4, 5, 6): „Noch eine Platte Reserve“ oder „KEINE Reserve mehr“. Fällt eine
  weitere Platte aus, geht der Alarm erneut raus („Verschlechtert: …“), auch wenn er schon quittiert war.

> imperio: RAID md0 (raid6) – Linux-Software-RAID (mdadm) eingeschränkt – ohne volle Redundanz. Noch eine Platte
> Reserve. Ausgefallen: sdb1, WDC WD20EFRX, S/N WD-WCC4M0000000

Ereignisart unter *Benachrichtigungen*: **RAID defekt oder eingeschränkt** (`rmm_raid`),
ab Werk an, auch für die App.

Ein bewusst entfernter Verbund („nicht mehr gefunden“) wird vergessen, sobald ein
Administrator den Alarm **schließt**.

### Verbund nicht überwachen

Läuft ein Verbund absichtlich eingeschränkt (etwa bei einer Datenrettung), nimmt ihn ein Administrator im Reiter *RAID*
des Rechners mit **Nicht überwachen** aus. Ein laufender Alarm endet still. Verschwindet der Verbund, verfällt die
Ausnahme: Ein neuer mit demselben Namen wird wieder überwacht.

### Ist das RAID auch eingehängt?

Das prüft ein Check: *Überwachung → Checks*, Typ **Skript**, Shell `sh`, Skript `mountpoint -q /srv/daten`, Schwere
**kritisch**, Takt 60 s, nur für diesen Rechner.

## Quittieren

Jeder Alarm (RAID, Offline, Schwelle, Check, SNMP) lässt sich quittieren: in der Oberfläche
unter *Überwachung → Alarme*, je Rechner im Reiter *Meldungen* und in der App unter *Mehr →
Alarme & RAID*.

- **Quittieren** heißt „gesehen, wird erledigt“. Gespeichert wird, wer, wann und eine
  optionale Notiz („Platte bestellt“). Der Alarm bleibt sichtbar, bis der Zustand behoben
  ist, erinnert aber nicht mehr.
- **Erinnerung:** Aktive, kritische, *unquittierte* Alarme werden alle `remind_hours`
  Stunden erneut gemeldet (Vorgabe 12, 0 = aus; *Alarme → Schwellen*).
- **Schlimmer geworden** (Warnung → kritisch): Die Quittung ist hinfällig, der Alarm geht
  als „Verschlechtert: …“ neu raus.
- **Von selbst erledigt:** Ein *kritischer* Alarm, der sich von selbst erledigt hat,
  bleibt **offen**, bis ihn jemand quittiert. Ein RAID, das kurz ausgefallen war,
  verschwindet so nicht still. Warnungen (CPU, Wiederaufbau …) erledigen sich von selbst.
- **Schließen** (nur Administratoren): Der Zustand gilt als erledigt, auch wenn der Agent
  ihn noch meldet. Kommt er wieder, entsteht ein neuer Alarm.
- **Mehrere auf einmal:** auswählen und *Ausgewählte quittieren*, oder *Alle offenen
  quittieren* (je Rechner oder insgesamt).

Filter: **Offen** (aktiv, oder kritisch und nie quittiert) · **Nicht quittiert** ·
**Quittiert** (noch aktiv) · **Erledigt** · **Alle**. Das Menü zeigt die Zahl der nicht
quittierten Alarme, *RAID* die Zahl der Rechner mit RAID-Problem.

Jede Quittung steht im Systemtagebuch (Kategorie `rmm`).

## API

| Aufruf | Zweck |
|---|---|
| `GET /api/rmm/alerts?state=open\|unacknowledged\|acknowledged\|resolved\|all&agent_uid=&category=` | Alarme (`category`: raid, offline, threshold, check, snmp …) |
| `GET /api/rmm/alerts/counts` | offen, aktiv, nicht quittiert, davon kritisch, RAID |
| `POST /api/rmm/alerts/{id}/ack` `{"note": "…"}` | quittieren |
| `POST /api/rmm/alerts/{id}/unack` | Quittung zurücknehmen |
| `POST /api/rmm/alerts/ack` `{"ids": […]}` oder `{"all_open": true, "agent_uid": "…"}` | mehrere quittieren |
| `POST /api/rmm/alerts/{id}/resolve` | schließen (Admin) |
| `GET /api/rmm/agents/{uid}/raid` | RAID-Bericht eines Rechners |
| `PUT /api/rmm/agents/{uid}/raid/ignored` `{"key": "raid:mdadm:md50", "ignored": true}` | Verbund nicht (mehr) überwachen (Admin) |
| `GET /api/rmm/raid` | alle Rechner mit RAID |

Der Agent schickt den Bericht im Check-in (`POST /api/rmm/agent/checkin`, Feld `raid`).
Ältere Server ignorieren das Feld.
