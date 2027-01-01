<div align="center">

<img src="docs/assets/rimperio-icon.png" alt="RIMPERIO" width="140">

# RIMPERIO

**Logs, Überwachung und Fernwartung – selbst gehostet, ein Server, eine Oberfläche.**

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/Phydran6/RIMPERIO-Server?include_prereleases)](https://github.com/Phydran6/RIMPERIO-Server/releases)
[![CI](https://github.com/Phydran6/RIMPERIO-Server/actions/workflows/ci.yml/badge.svg)](https://github.com/Phydran6/RIMPERIO-Server/actions/workflows/ci.yml)

</div>

RIMPERIO sammelt die Logs aller Systeme im Netz und wartet die eigenen Rechner aus der
Ferne. Server, Arbeitsplätze, Switches, Firewalls und die FRITZ!Box melden hierher. Auf
Windows- und Linux-Rechnern läuft zusätzlich ein schlanker Agent, über den sich Befehle,
Skripte, Updates und Prüfungen steuern lassen. Ein Docker-Stack, ein Installationsbefehl,
alles im Browser.

## Was RIMPERIO kann

| Bereich | Funktionen |
|---|---|
| **Logs** | Syslog UDP/TCP 514, HTTPS-Agents für Linux/Windows, Parser (RFC 5424/3164, UniFi, Cisco, Fortinet, JSON, Netfilter), **Klartext je Zeile** (was ist passiert, was tun), Themenbereiche, **Rausch-Erkennung und Sperrregeln**, Dubletten zusammenfassen, Aufbewahrung nach Stufen und je Gerät, Suche, Export, Archivierung |
| **Fernwartung** | RIMPERIO-Agent (Windows `.exe`/`.msi`, Linux), **Verteilung per Active Directory: GPO-Paket für den DC, Agent installiert und aktualisiert sich beim Rechnerstart selbst**: Live-Werte, Inventur, Befehle und Skript-Bibliothek, Patchmanagement mit **Stufen (Normal/Wichtig/Kritisch) und Dringlichkeit (sofort/zeitnah/irgendwann)**, **DB-Updates mit Probelauf**, Checks (Dienst, Port, Ping, Platte, Skript …), **Alarme zum Quittieren** (wer, wann, Notiz; Erinnerung an unquittierte), **RAID-Überwachung alle 5 min** (Dell PERC, MegaRAID, HPE Smart Array, Adaptec, mdadm, ZFS, Btrfs, Windows-Speicherplätze und -Spiegel – [mehr](docs/rmm/raid.md)), **Hardware: vollständige Specs je Rechner, Asset-Liste mit CSV, Alarme bei SMART-, RAM-, Treiber- und Plattenfehlern und Bluescreens** ([mehr](docs/rmm/hardware.md)), **Schwachstellen: CVEs der Pakete, aktiv ausgenutzte Lücken, fehlende Sicherheitsupdates, Konfigurationsmängel und Support-Ende mit Kennzahl je Rechner – was ohne Menschen geht, wird automatisch behoben, gemeldet wird nur, was dich braucht** ([mehr](docs/rmm/vulns.md)); Proxmox: **komplett verwalten – auch in der App** (Gäste starten/stoppen, Snapshots, Sicherungen und Wiederherstellen, Hardware, Migrieren, Klonen, Löschen, Knoten, Tasks), Snapshots vor dem Patchen, **Hypervisor-Überwachung für Proxmox VE, VMware vCenter/ESXi und Hyper-V: Knoten, jede VM, Speicher, Replikation, Sicherungen, HA, SMART und ZFS, Hardware-Sensoren, vCenter-Alarme und Lizenzen – mit Alarmen und 14 Tagen Verlauf** ([mehr](docs/rmm/hypervisor.md)), **Knoten patchen – rollierend, mit Zeitplan**, **Konsole für Knoten/LXC/VM**; **Live-Shell (Linux/Windows), Remotedesktop und Live-Sitzung im Browser** über einen verschlüsselten Agent-Tunnel (kein offener Port), **RDP mit der Microsoft „Windows App“ aus der Handy-App** durch denselben Tunnel (ohne VPN); **Docker-Stacks** (Compose-YAML im Browser bearbeiten); **Datenbankserver** (PostgreSQL auf eigener VM: anlegen, sichern, zurückspielen – [mehr](docs/dbserver/README.md)); **Raspberry Pi** (arm64/armv7/armv6) mit Temperatur und Drosselung |
| **NAS** | **Synology DSM per HTTPS** ohne Agent: Einrichten aus der Netzwerksuche, Login mit TOTP, Prüfliste, Zustand (Speicher, Platten, Temperatur), **DSM- und Paket-Updates** von Hand oder im Wartungsfenster, **Container (Container Manager): Neustart, Image-Updates, Compose ändern**, **SNMP automatisch einschalten**, Hyper Backup, **Paket „RIMPERIO Agent“ für das DSM-Paketzentrum**; TrueNAS mit API-Schlüssel (auch Apps) |
| **Backup** | eigener Bereich: **Aufträge** (RIMPERIO, Ordner auf Rechnern und Raspberry Pis, NAS-Konfiguration, Hyper Backup, Proxmox-VMs), **Orte** außerhalb des Servers (NAS per SMB, SFTP, FTP(S), **Cloud-Speicher S3**, STRATO HiDrive, **SharePoint, OneDrive, Google Drive, Dropbox** per Assistent), Zeitplan, Aufbewahrung, **AES-256-GCM-verschlüsselt**, Verlauf mit Probe-Wiederherstellung |
| **Mobilgeräte (MDM)** | Je Instanz als **Enterprise** oder **Family**: iPhones, iPads und **Android-Geräte** registrieren (Link, QR-Code, Apple Business, Android mit oder ohne Arbeitsprofil), Richtlinien aus Apples vollständigem Katalog und einem eigenen für Android, **eigene Verwaltungs-App ohne Google-Konto**, **Einstellungen eines Handys aus der Ferne** (Android: Anzeige, Töne, Internet-Filter, Akku, Verbote …), Kiosk, Apps samt Lizenzen, Regeln mit Folgen, Update-Fristen, Sperren, Verloren-Modus, Zurücksetzen mit Freigabe durch eine zweite Person; Vorlagen für **Firma** und **Zuhause** – [mehr](docs/mdm/README.md) |
| **Family** | **Sicherungen:** Android-Handys sichern täglich Apps, Bilder, Dateien, Kontakte, Kalender und mehr – nur was die Person erlaubt, zurückholen kann sie es selbst, auch auf ein neues Handy – [mehr](docs/mdm/README.md#sicherungen-family). **Kindersicherung:** Gerätezeiten, Höchstzeit, gesperrte Apps, Webfilter, Pause und Wünsche je Kind – für Android, iPhone und iPad, Windows- und Linux-PCs, über die FRITZ!Box auch für Konsole und Fernseher; Eltern ohne Admin-Rechte – [mehr](docs/family/README.md) |
| **Netz** | Netzwerk-Discovery (Subnetze, SNMP), Einbindung von Linux-Rechnern per SSH; **FRITZ!Box über den Agent im selben Netz als Sonde** (Internet, WLAN, Heimnetz, Ereignisprotokoll, Neustart, FRITZ!OS-Update, Wake-on-LAN – [mehr](docs/rmm/fritzbox.md)); **Provider-Check**: Download/Upload jeder Leitung alle 30 min gegen FRITZ!Box bzw. Digitalisierungsbox, Provider-Störung erst nach 4 h – [mehr](docs/rmm/provider-check.md) |
| **Melden & Auswerten** | Mail, Telegram, Webhook/n8n; KI-Auswertung (Claude, ChatGPT, Gemini, OpenRouter, Open WebUI, Ollama, OpenAI-kompatibel – mit Modellauswahl und Vorlagen je Bereich); **Analyse-Chat** – „Was ist los?“ in der App, per Telegram oder n8n fragen, RIMPERIO prüft Logs, Alarme und Checks selbst ([mehr](docs/integrations/README.md#analyse-chat)); Handy-App |
| **Zugang** | Benutzer und Rollen, MFA, Passkeys, LDAP, Microsoft 365 (SSO), Zugangsschlüssel und Einladungen; **Zugangsdaten in Vaultwarden** (per HTTPS, Ende-zu-Ende verschlüsselt) |
| **Lizenz & Abrechnung** | Server lizenzfrei (Community); Lizenz je Gerät, Instanz oder Mandant – gesteuert über ein GitHub-Lizenz-Repository oder eigenen Lizenz-Endpunkt; Geräte lizenzieren sich selbst; **Abrechnung je Gerät** mit eigenen Preisen (Klasse, Mandant, Gerät), Monatsabrechnung, CSV, Abrechnungs-API – [mehr](docs/license/README.md) |
| **Mandanten** | Auf Wunsch **mandantenfähig**: eine Instanz, mehrere Kunden, sauber getrennt (eigene Konten, Geräte, Logs, Updates, Meldungen; Betreiber schaltet um) – beim Installieren (`--multi-tenant`) oder jederzeit später. Oder **eine Instanz je Kunde** auf demselben Server (`--instance kunde1`) – [Mandanten](docs/tenants/README.md) |
| **Betrieb** | **Autopilot: RIMPERIO hält sich selbst aktuell** (kritische Updates per App freigeben), Updates per Klick, Sicherungen (immer verschlüsselt), Konsole im Browser, Container-Verwaltung (**Zusatzdienste wie Open WebUI selbst aktualisieren** – mit Version und Neuigkeiten, auch in der App), Plattenwächter, Systemtagebuch, TLS/Reverse Proxy |
| **Cluster** | **Zwei Knoten, eine Adresse:** Cluster-IP mit Lastverteilung (gleiches Netz) oder **DNS-Failover über Standorte und Rechenzentren** (nur SSH dazwischen); Knoten 1 Primary, Knoten 2 Hot Standby, **Failover nach 60 s, automatische Rückkehr zu Knoten 1**, Split-Brain-Abgleich, Beitritt per Copy-&-Paste-Block, rollierende Updates, Agents kennen beide Knoten; je Rollenwechsel **genau eine Meldung** – [Cluster](docs/cluster/README.md) |
| **Appliance-ISO** | Ubuntu Server LTS mit Autoinstall: booten, Netzwerk angeben, fertig – Einrichtung danach **im Browser (Einmalcode) oder auf der Konsole**, System- und Datenplatte getrennt (LVM, ext4/XFS), Backup-Schlüssel einmal angezeigt; Bootmenü mit *Wiederherstellen* – [Appliance](docs/install/iso.md) |

**Nur einen Teil davon?** RIMPERIO besteht aus drei Modulen: **RMM** (Rechner und Netz), **MDM** (Handys, Tablets,
Kindersicherung) und **LogM** (Logs). Bei der Installation wählst du eines, zwei oder alle; später geht das unter
*Einstellungen → Module* – [mehr](docs/install/modules.md).

## Schnellstart

**Server** – auf einem Linux-Host als root, mit **mindestens 4 GB RAM** (Zusatzdienste kommen
dazu, [Systemvoraussetzungen](docs/install/requirements.md)). Der Assistent zeigt, was schon
installiert ist, und fragt alles Weitere ab:

```bash
curl -sSL https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/server/setup.sh | sudo bash
```

Der Assistent fragt auch die **Module** und die **Domain für HTTPS** ab und zeigt vor dem Start den fertigen
Einzeiler – direkt geht es so ([alle Optionen](docs/install/README.md#https-gleich-bei-der-installation)):

```bash
curl -sSL https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/install.sh \
  | sudo bash -s -- --domain rmm.example.de --email du@example.de --yes
```

Nur einzelne Module: zusätzlich `--modules mdm` oder `--modules rmm,logm`.

Danach: Oberfläche unter `https://DOMAIN` bzw. `http://SERVER-IP` (Anmeldung `admin` mit dem
Startpasswort, das der Installer am Ende anzeigt, **sofort ändern**), API-Referenz für Administratoren unter *Hilfe → API-Referenz*, Health-Check unter *RIMPERIO-Server → Dienste & Endpunkte*, Syslog auf Port 514.

**Rechner anbinden** – in der Oberfläche unter *Geräte → Rechner → Agent hinzufügen*
stehen die fertigen Befehle (PowerShell, MSI, Linux) samt Server-Adresse – und für eine
Windows-Domäne das [GPO-Paket](docs/rmm/active-directory.md) für den Domänencontroller.
Für reine Log-Lieferung gibt es die Log-Agents: [agent/logship](agent/logship/README.md).
Unter Linux laufen beide Agents unter einem eigenen Dienstkonto (Standard `rimperio`),
nicht als root, und liegen unter `/opt/RMM/rimperio`
([Einzelheiten](agent/README.md#linux-dienstkonto-statt-root)).

## Wegweiser

| Ich will … | Hier |
|---|---|
| installieren, aktualisieren, deinstallieren | [docs/install](docs/install/README.md) · [docs/updates](docs/updates/README.md) |
| die VM richtig anlegen (CPU, RAM, Platten; Proxmox VE, VMware, Hyper-V) | [docs/install/requirements.md](docs/install/requirements.md) |
| RIMPERIO als Appliance aus dem ISO aufsetzen | [docs/install/iso.md](docs/install/iso.md) |
| mehrere Kunden betreuen | [docs/tenants](docs/tenants/README.md) |
| zwei Server als Cluster betreiben (Cluster-IP oder DNS-Failover, Ausfallsicherheit) | [docs/cluster](docs/cluster/README.md) · [Konzept und Stand](docs/concept/iso-cluster.md) |
| den Betrieb verstehen (Platte, Aufbewahrung, Wächter) | [docs/operate](docs/operate/README.md) · [docs/backup](docs/backup/README.md) |
| Rechner fernwarten, Agent bauen und signieren | [agent](agent/README.md) · [agent/installer](agent/installer/README.md) |
| den Agent per Active Directory (GPO) verteilen | [docs/rmm/active-directory](docs/rmm/active-directory.md) |
| Logs von Geräten einsammeln | [agent/logship](agent/logship/README.md) · [docs/integrations](docs/integrations/README.md) |
| die API ansprechen | [docs/api](docs/api/README.md) |
| wissen, was sich geändert hat | [docs/changelog](docs/changelog/README.md) |

> **Herkunft:** RIMPERIO vereint die frühere RMM-Fassung mit dem Log-Server
> [LogBot](https://github.com/Phydran6/Logbot-Server). LogBot bleibt nutzbar, wird aber
> nicht mehr weiterentwickelt – neue Funktionen kommen nur noch hier.

## Download

Agent-Dateien (Windows `.exe`/`.msi`, Linux amd64/arm64) gibt es unter
**[Releases](https://github.com/Phydran6/RIMPERIO-Server/releases/latest)**, ausschließlich
von GitHub Actions aus diesem Quellcode gebaut.

*Free code signing provided by [SignPath.io](https://about.signpath.io/),
certificate by [SignPath Foundation](https://signpath.org/).*
Details: [Code signing policy](#code-signing-policy).

## Code signing policy

*Die Signier-Richtlinie steht auf Englisch, weil die SignPath Foundation sie so
verlangt und prüft.*

Free code signing provided by [SignPath.io](https://about.signpath.io/),
certificate by [SignPath Foundation](https://signpath.org/).

Signed artifacts (`rimperio-agent.exe`, `rimperio-agent.msi`) are built
exclusively from this repository's source code by the GitHub Actions workflow
[`agent-release.yml`](.github/workflows/agent-release.yml) on GitHub-hosted
runners. Every release signing request is approved manually.

### Team roles

| Role | Members |
|---|---|
| Committers and reviewers | [Phydran6](https://github.com/Phydran6) |
| Approvers | [Phydran6](https://github.com/Phydran6) |

Changes from contributors outside the team are reviewed by a committer before
they are merged.

### Privacy policy

This program will not transfer any information to other networked systems
unless specifically requested by the user or the person installing or operating
it. The RIMPERIO agent communicates **only** with the RIMPERIO server whose
address is configured during installation (`SERVER=…`). That server is operated
by the person or organization that installed the agent, not by this project. The
agent sends system and inventory data (hardware, operating system, installed
software, update status, check results) and runs tasks issued from that server.
No data is sent to the RIMPERIO authors or any other third party.

### Uninstall

Remove *RIMPERIO Agent* via *Settings → Apps* (or
`msiexec /x rimperio-agent.msi`). Without the MSI, run `rimperio-agent uninstall`
as administrator (removes service and configuration), then delete
`C:\Program Files\RIMPERIO Agent\`. On Linux: `sudo /opt/RMM/rimperio/bin/rimperio-agent uninstall`
(removes the service, everything under `/opt/RMM/rimperio`, the sudo rule and the service
account the installer created). See
[agent/installer/README.md](agent/installer/README.md#deinstallieren).

<div align="center">
<sub>Entwickelt von <a href="https://github.com/Phydran6">Phydran6</a> · MIT-Lizenz</sub>
</div>
