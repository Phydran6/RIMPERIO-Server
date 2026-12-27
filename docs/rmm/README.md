# Fernwartung (RMM)

Rechner mit RIMPERIO-Agent aus der Ferne überwachen und steuern. In der Oberfläche unter
**Fernwartung**.

← [Dokumentation](../README.md) · [Agent](../../agent/README.md) · [Installer & Signatur](../../agent/installer/README.md)
· [Patchmanagement](patching.md) · [SNMP](snmp.md) · [NAS & Raspberry Pi](nas.md) · [FRITZ!Box](fritzbox.md)
· [Provider-Check](provider-check.md) · [Hypervisoren (Proxmox, VMware, Hyper-V)](hypervisor.md) · [RAID & Quittieren](raid.md) · [Hardware](hardware.md) · [Schwachstellen](vulns.md)
· [Agent per Active Directory (GPO)](active-directory.md)

## Ein Gerät, eine Zeile

Ein Rechner ist **ein** Gerät – egal ob er Logs schickt, den RIMPERIO-Agent trägt oder
beides. Meldet sich der Agent an und gibt es schon ein Gerät mit gleichem Hostnamen (etwa
eines, das per Syslog liefert), wird es weiterverwendet. Die Gerätekarte unter *Geräte*
verlinkt dann zur Fernwartung, die Rechner-Ansicht zu den Logs.

## Rechner anbinden

1. Unter *Geräte → Zugangsschlüssel* eine **Einladung** anlegen
   (zählbar, läuft ab). Der Generalschlüssel geht auch, sollte aber nicht auf jeden Rechner.
2. *Geräte → Rechner → Agent hinzufügen*: Schlüssel eintragen, Befehl kopieren
   (PowerShell, MSI oder Linux).
3. Der Rechner erscheint nach dem ersten Check-in (≤ 1 Minute).

**Viele Windows-Rechner in einer Domäne:** *Agent hinzufügen → Windows per Active Directory
(GPO)* baut ein Paket für den Domänencontroller – danach installiert sich der Agent beim Start
jedes Rechners in den gewählten OUs selbst. Siehe [Agent per Active Directory](active-directory.md).

Der Agent bekommt bei der Anmeldung ein eigenes Token; der Server speichert nur dessen
SHA-256. „Agent entfernen“ trennt den Agent vom Gerät, die Logs bleiben.

## Was es gibt

| Seite | Inhalt |
|---|---|
| **Rechner** | Liste mit Status, Standort, System, Agent-Version, CPU/RAM/Platte; Detail mit Befehlen, Skripten, Patches, Checks, Platten/Prozessen und Inventur |
| **Agent-Update** (auf *Rechner*) | Agents auf die Version des Servers bringen – von Hand (je Rechner, alle veralteten) oder **automatisch** (Standard an; Vorreiter, dann Gruppen; optional Zeitfenster und nur bei Änderungen am Agent). Linux über das Hilfsskript, Windows per MSI/Programmdatei, jeweils mit Prüfsumme; fertig, wenn sich der Agent mit der neuen Version meldet. Auch in der App (*Mehr → Agent-Update*). Linux-Agents vor 0.18.0 einmal mit dem Installer aktualisieren |
| **QEMU-Gastagent** (auf *Rechner*) | Linux-VMs unter Proxmox VE bekommen `qemu-guest-agent` **automatisch** (Standard an): wenn sie einer VM eines angebundenen Proxmox-Hosts zugeordnet sind oder sich als QEMU-VM ausweisen und der Kanal zu Proxmox da ist. Nicht in Containern (LXC), auf echter Hardware oder unter anderen Hypervisoren. Damit er arbeitet, muss in Proxmox die VM-Option „QEMU Guest Agent“ an sein: RIMPERIO schaltet sie nach der Installation ein (Standard an, einmal je VM; nur bei Zuordnung über MAC-Adresse oder von Hand; der API-Token braucht `VM.Config.Options`). Sie wirkt erst, wenn die VM einmal ganz aus- und wieder eingeschaltet wurde – das bleibt dir überlassen, ein Hinweis steht am Rechner. Sicherungen und Snapshots halten dann kurz die Dateisysteme an. Braucht den Agent ab 0.74.0 und apt, dnf oder yum |
| **Skripte** | Bibliothek (PowerShell, cmd, bash, sh), Ausführung je Rechner |
| **Checks** | Prüfungen, die der Agent selbst im Takt ausführt: CPU, RAM, Platte, Dienst, Port, Ping, Skript (Exit-Code) – global, je Standort oder je Rechner |
| **NAS** | Synology DSM und TrueNAS über HTTPS – Zustand, Updates, SNMP, Hyper Backup; an anderen Standorten über einen Agent dort (auch als Paket „RIMPERIO Agent“ auf dem NAS) – siehe [NAS und Spezialsysteme](nas.md) |
| **Provider-Check** | Download und Upload jeder Internetleitung alle 30 min, verglichen mit dem Modem (FRITZ!Box, Digitalisierungsbox) bzw. dem Vertrag; Provider-Störung erst nach 4 h deutlich zu langsam – siehe [Provider-Check](provider-check.md) |
| **FRITZ!Box** | über einen Agent im selben Netz als Sonde: Zustand, Internet, WLAN, Heimnetz, Ereignisprotokoll in die Logs, Neustart, FRITZ!OS-Update, Wake-on-LAN – siehe [FRITZ!Box über den Agent](fritzbox.md) |
| **Raspberry Pi & Spezialsysteme** | Einplatinenrechner mit Agent (arm64, armv7, armv6): Modell, Auslastung, Temperatur, Drosselung, Updates; Pis ohne Fernwartung nachrüsten |
| **Patch-Center** | Windows-, Linux- und Docker-Updates: Freigaben mit KI-Einschätzung, Läufe mit Proxmox-Snapshot und Prüfung — siehe [Patchmanagement](patching.md) |
| **Patch-Richtlinien** | Zeitplan, Wartungsfenster, Freigaberegeln, KI, Sicherung, Prüfung, Docker — global, je Standort oder Rechner |
| **Update-Quellen** | Sicherheitsmeldungen, bekannte Probleme, Release-Notizen, eigene RSS-Feeds, Websuche |
| **Proxmox VE** (unter *Geräte*) | Hosts & Gäste: Proxmox-Hosts, Zuordnung Rechner ↔ VM, offene Sicherungen. Knoten patchen & Konsole: Updates der Knoten, rollierender Patch-Lauf (Knoten für Knoten, Neustart nach neuem Kernel, Quorum-Prüfung) von Hand oder im Wartungsfenster je Host, Shell. **Verwalten** (Schnittstelle `/api/pve/manage`, in der App unter *Mehr → Proxmox*): Gäste starten/herunterfahren/stoppen, Snapshots, Sicherung jetzt, wiederherstellen, Hardware, Platte vergrößern, migrieren, klonen, löschen; Knoten-Zustand, alle Gäste starten/stoppen, Neustart, Herunterfahren; Tasks mit Protokoll |
| **SNMP-Geräte** | Netzwerkgeräte ohne Agent überwachen — siehe [SNMP](snmp.md) |
| **Alarme** | RAID, Offline, Schwelle überschritten, Check fehlgeschlagen, SNMP – **quittierbar** (wer, wann, Notiz), Erinnerung an unquittierte kritische Alarme; Schwellen einstellen – siehe [RAID & Quittieren](raid.md) |
| **RAID** | Alle RAID-Verbünde aller Rechner: Hardware-Controller (Dell PERC, MegaRAID, HPE Smart Array, Adaptec), mdadm, ZFS, Btrfs, Windows-Speicherplätze und -Spiegel; Controller ohne Werkzeug als „nicht überwacht“ – siehe [RAID & Quittieren](raid.md) |
| **Hardware** | Asset-Liste aller Rechner (Hersteller, Modell, Seriennr., CPU, RAM-Riegel, Platten, BIOS, TPM, BitLocker) mit CSV-Export; Hardware-Fehler als Alarm: SMART, RAM/ECC, Machine Check, Treiberprobleme, Bluescreens – siehe [Hardware](hardware.md) |
| **Schwachstellen** | Lücken in installierten Paketen (OSV, nur mit Update), aktiv ausgenutzte (CISA KEV), fehlende Sicherheitsupdates, Konfigurationsmängel (SMBv1, RDP ohne NLA, Virenschutz, Firewall, SSH …), Support-Ende; Kennzahl je Rechner; **automatische Behebung** (Windows-Konfiguration, Neustart im Wartungsfenster, Lücken über das Patchmanagement), **SSH-Härtung** je Linux-Rechner (mit Probe und Rückfall, ab 0.55); Alarm nur, wenn es dich braucht – siehe [Schwachstellen](vulns.md) |

Lesen darf jeder angemeldete Benutzer, **Eingriffe nur Administratoren**. Jeder Eingriff
(Befehl, Skript, Patch, Änderung) steht im **Systemtagebuch** (Kategorie `rmm`).

## Melden

Alarme gehen über dasselbe Meldesystem wie alles andere: *Benachrichtigungen* (Mail,
Telegram, Webhook/n8n). Je Art ein- und ausschaltbar: *Rechner offline*, *über Schwelle*,
*Check fehlgeschlagen*, *RAID defekt oder eingeschränkt*, *Updates verfügbar*, *Freigabe nötig*, *Patch-Lauf fehlgeschlagen/
erfolgreich*, *Agent-Update fehlgeschlagen*, *SNMP-Gerät meldet ein Problem*; bei Behebung kommt eine Entwarnung.
Freigaben und Fehlschläge stehen zusätzlich im **Eingang** (Glocke oben rechts, App). Jede Meldung nennt ihr
Ziel (`target`: Rechner, NAS, FRITZ!Box, Patch-Lauf …) – in der App führt Antippen direkt dorthin.

## Sicherung

Der Bereich **Fernwartung (RMM)** sichert Skripte, Checks, Ergebnisse, Patch-Stand,
Befehlsverlauf und Alarme. Messwerte (Telemetrie) bleiben 14 Tage und werden nicht
gesichert.

## API

Die Oberfläche spricht `/api/rmm/…` (Anmeldung wie überall), der Agent `/api/rmm/agent/…`
(Bearer-Token). Vollständig und ausprobierbar in der API-Dokumentation (Über RIMPERIO, nur Administratoren).

| Pfad | Zweck |
|---|---|
| `POST /api/rmm/agent/enroll` | Anmeldung mit Zugangsschlüssel → Agent-Token |
| `POST /api/rmm/agent/checkin` | Lebenszeichen + Messwerte, holt Befehle und Checks ab |
| `POST /api/rmm/agent/inventory` · `results` · `check-results` | Inventur, Befehlsergebnisse, Check-Ergebnisse |
| `POST /api/rmm/agent/unregister` | Abmeldung durch den Agent (beim Deinstallieren) |
| `GET /api/rmm/agents` · `/agents/{uid}` | Rechner (mit `uninstall_pending`) |
| `DELETE /api/rmm/agents/{uid}` | Eintrag sofort entfernen; mit `?uninstall=true` stattdessen den Agent sich selbst deinstallieren lassen |
| `POST /api/rmm/agents/{uid}/commands` · `/run-script/{id}` · `/patches/{scan,apply}` | Eingriffe |
| `GET/PUT /api/guest-agent/config` · `POST /api/guest-agent/agents/{uid}` | QEMU-Gastagent: Automatik und VM-Option an/aus, auf einem Rechner jetzt installieren |
| `GET/POST/PUT/DELETE /api/rmm/scripts` · `/checks` | Bibliothek und Prüfungen |
| `GET /api/rmm/alerts` · `/summary` · `/settings` | Alarme, Übersicht, Schwellen |
