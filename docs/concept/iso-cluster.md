# RIMPERIO – ISO- und Cluster-Konzept

Stand der Umsetzung (v0.26.0) zuerst, darunter das Konzept unverändert.

← [Zur Haupt-README](../../README.md) · [Cluster](../cluster/README.md) · [Appliance-ISO](../install/iso.md)

## Umsetzungsstand

| Bereich | Stand | Wo |
|---|---|---|
| ISO: Ubuntu Server LTS, Autoinstall, nur Netzwerk interaktiv | umgesetzt | `server/iso/autoinstall/` |
| Bootmenü Deploy · Restore · Von Platte, Theme | umgesetzt (GRUB für BIOS und UEFI; Ubuntu 24.04 hat kein isolinux) | `server/iso/grub/` |
| Secure Boot | signierte Ubuntu-Kette unverändert übernommen | `build-iso.sh` |
| Build per GitHub Actions: Tag → laden, einfügen, `xorriso`, QEMU-Boottest, Größenprüfung, Upload mit SHA256 | umgesetzt; Boottest BIOS und UEFI | `.github/workflows/iso-release.yml` |
| ISO ≤ 1,5 GB | **1441 MiB** – nur ohne Paket-Pool und HWE-Kernel; die Installation braucht deshalb Internet | `build-iso.sh` |
| RIMPERIO offline installierbar (Pakete/Images im ISO) | **nicht möglich** im 1,5-GB-Ziel – Container-Images werden beim Setup geladen (offener Punkt beantwortet) | |
| Firstboot: Mindestanforderungen, `/etc/issue` mit URL und Einmalcode, Konsole als Alternative | umgesetzt | `server/iso/appliance/` |
| Web- und Konsolen-Wizard mit gemeinsamem Backend, Deploy-Skript intern | umgesetzt (Web: Python-Standardbibliothek, HTTPS 8443) | `rimperio-appliance`, `webwizard.py` |
| Wizard: Hostname, Zeitzone, NTP (Pflicht), UFW (Standard aus), Cluster | umgesetzt | |
| Wizard: Benachrichtigungskanäle | **offen** – werden danach in RIMPERIO eingerichtet | |
| Abschluss: Admin + Backup-Key einmalig, Download, Passwortwechsel erzwungen | umgesetzt | `install.sh`, `main.py` |
| Setup-Code einmalig, verfällt (Abschluss/24 h), Log + Retry bei Fehlern | umgesetzt | |
| Storage: System Disk 1 LVM ext4, Daten Disk 2 LVM XFS | umgesetzt (Daten/Docker unter `/srv/rimperio`) | `early.py` |
| Cluster: 2 Nodes, kein Witness, Node 1 Primary, Node 2 Hot Standby | umgesetzt | `server/cluster/` |
| Join-Token ≥ 48 Zeichen, einmal, 1 h, ein Copy-&-Paste-Block | umgesetzt (Konsole; nicht im Browser) | `rimperio-cluster init/join` |
| Netzmodus beim Join: VIP oder DNS | umgesetzt; DNS über RFC 2136, Cloudflare oder eigenes Skript | |
| Versionsprüfung beim Join | umgesetzt | |
| PG Streaming Replication, Dateien gespiegelt | umgesetzt (Dateien per SSH statt `lsyncd`) | |
| Replikation zwischen Standorten über WireGuard/TLS | **abweichend:** SSH-Tunnel | [Abweichungen](../cluster/README.md#abweichungen-vom-konzept) |
| Failover nach 60 s, nur wenn Node 2 Gateway/externes Ziel erreicht; `promote` | umgesetzt (`FAILOVER_TIMEOUT`) | |
| Failback: Node 1 passiv, `pg_rewind`, übernimmt danach wieder | umgesetzt (`failback on/off/now`) | |
| Split-Brain: Konfiguration neuester gewinnt, Logs/Events zusammengeführt | umgesetzt | |
| NTP Pflicht, Warnung ab 2 s | umgesetzt | |
| Node entfernen (leave, force-remove, auflösen, Desaster per ISO) | umgesetzt | |
| keepalived/HAProxy als Container | **abweichend:** Host-Pakete | [Abweichungen](../cluster/README.md#abweichungen-vom-konzept) |
| Agents kennen beide Node-Adressen | umgesetzt | `agent/internal/core/cluster.go` |
| TLS selbstsigniert beim Setup, später LE/NPM | umgesetzt (Caddy `tls internal`) | |
| Backups immer verschlüsselt, Restore nur mit Key und gleicher Major, nie auf älter | umgesetzt (nicht mehr erzwingbar) | `server/backend/app/backup.py` |
| Backup-Ziele SMB, S3, Upload | vorhanden; **NFS und USB nur als Quelle beim Wiederherstellen** der Appliance – als Ziel offen | |
| Agent-Zertifikate/CA im Backup | Agents authentisieren sich per Token; die Token sind im Backup (Bereich „Geräte & Agent-Token“) | |
| Rollierendes Update Node 2 → Failover → Node 1 → Failback | umgesetzt | `rimperio-cluster update` |
| Meldung bei Node-Wechsel über alle Kanäle | umgesetzt (je Art einmal, 30 min Ruhe) | |
| „Dienste lauschen nur auf den nötigen IPs“ | teilweise (DB nur `127.0.0.1`, Prüfport 8099 nur zwei Pfade) | |

### Offene Punkte – Vorschläge

| Punkt | Vorschlag / Stand |
|---|---|
| DNS-Anbieter/API | eingebaut: RFC 2136 (eigener DNS), Cloudflare, eigenes Skript (Pi-hole u. a.) |
| Mindestanforderungen | 2 vCPU, 4 GB RAM, System 25 GB, Daten 40 GB (geprüft bei Installation und Erststart) |
| Ports | 80/443 (Web, Agents), 514 UDP/TCP (Syslog), 22 (SSH, Cluster), VRRP (Cluster `vip`), 8099 (Prüfport `vip`), 8443 (nur Einrichtung) |
| Web-Wizard Technik/Design | Python-Standardbibliothek, kein JavaScript, gleiche Farben wie das Bootmenü – Design kann später an die Oberfläche angeglichen werden |
| Container-Images im ISO | passen nicht (Ubuntu-Basis allein ~1,4 GiB) – werden beim Setup geladen |

---

# Konzept

## Ziel und Grundlagen

RIMPERIO wird künftig über ein eigenes ISO statt per Skript ausgerollt, inklusive Clustering mit maximal 2 Nodes.

- Basis: Ubuntu Server (LTS), unattended per Autoinstall (cloud-init YAML)
- Einrichtung nach dem Vorbild von 3CX: wahlweise per Web-Wizard oder Konsole
- Web- und Konsolen-Wizard nutzen dasselbe Backend; das bestehende Deploy-Skript bleibt intern und wird vom Wizard aufgerufen
- Zielgröße ISO: max. 1,5 GB (Puffer zum GitHub-Limit von 2 GB pro Release-Datei)

### ISO-Aufbau und Build

Das ISO ist ein remastertes Ubuntu-Server-Image mit eigenem Bootmenü, Autoinstall-Datei und den RIMPERIO-Paketen.

| Bestandteil | Inhalt |
| --- | --- |
| Bootmenü | GRUB (UEFI) und isolinux (BIOS), eigenes Theme mit Logo und Farben |
| Menüeinträge | RIMPERIO deploy · RIMPERIO restore from backup · Von Platte starten |
| Autoinstall | `user-data` YAML, einzige interaktive Sektion: Netzwerk |
| RIMPERIO | Pakete bzw. komprimierte Container-Images, offline installierbar |
| Firstboot | Wizard-Dienst (Web + Konsole), Setup-Code-Anzeige |
| Secure Boot | Signierte Ubuntu-Kette, keine eigenen Kernel-Module |

**Build über GitHub Actions**

1. Trigger: Release-Tag im Repo
2. Ubuntu-ISO laden und entpacken
3. Autoinstall, Pakete, Wizard und Bootmenü einfügen
4. Mit `xorriso` bootfähig neu packen
5. Automatischer Boot-Test in QEMU: Installation muss ohne Hänger durchlaufen, Wizard muss erreichbar sein
6. Größenprüfung (Abbruch über 1,5 GB)
7. Upload als Release-Asset inkl. SHA256-Prüfsumme

### Installations- und Setup-Ablauf

Der Installer fragt nur das Netzwerk ab; alle weiteren Eingaben macht der Wizard nach dem ersten Boot.

1. Boot vom ISO, Auswahl im Bootmenü (Deploy oder Restore)
2. Netzwerk: DHCP oder statische IP, optional VLAN
3. Ubuntu installiert sich unattended (Root bleibt gesperrt, kein Passwort im ISO)
4. Erster Boot: Prüfung der Mindestanforderungen (CPU, RAM, Disk), bei Fehler klare Meldung statt Hänger
5. Konsole zeigt vor dem Login (`/etc/issue`): Setup-URL und Einmal-Code, z. B. `https://10.0.0.50:8443 – Code: 7F3K-92QX`; alternativ „Setup in der Konsole fortsetzen“
6. Wizard: Hostname, Zeitzone, NTP (Pflicht), Benachrichtigungskanäle, optional UFW
7. Cluster: neuen Cluster anlegen oder bestehendem beitreten (siehe Cluster)
8. Abschluss: zufällig generierter Admin und Backup-Key werden einmalig angezeigt, Key zusätzlich als Download; Admin-Passwort muss beim ersten Login geändert werden

Setup-Code: zufällig beim ersten Boot erzeugt, einmal gültig, verfällt nach Abschluss oder Zeitablauf. Bei Fehlern zeigt der Wizard das Install-Log und bietet Retry an.

### Storage

System und Daten liegen getrennt, beide auf LVM; ZFS entfällt, weil Proxmox die Redundanz übernimmt.

| Bereich | Ort | Dateisystem |
| --- | --- | --- |
| System | Disk 1, LVM | ext4 |
| Daten und Backups | Disk 2 (empfohlen), eigenes LVM-Volume | XFS |

LVM erlaubt späteres Vergrößern, Hinzufügen von Platten und Snapshots ohne Neupartitionierung.

### Cluster

Maximal 2 Nodes, kein Witness: Node 1 ist immer Primary, Node 2 ist Hot Standby mit fester Priorität.

**Beitritt**

- Node 1 erzeugt den Join-Token: mind. 48 Zeichen zufällig, einmal gültig, verfällt nach 1 h
- Token und Cluster-Konfig als ein Copy-&-Paste-Block (Base64/JSON), im Web oder in der Konsole einfügbar
- Beim Join Auswahl des Netzmodus: gleiches Netz (VIP) oder getrennte Netze (DNS)
- Versionsprüfung: Node mit abweichender Version wird abgelehnt

**Datenabgleich**

- PostgreSQL Streaming Replication, Node 1 → Node 2 live
- Dateien (Uploads, Configs) in der DB oder per `lsyncd` gespiegelt
- Zwischen Standorten läuft die Replikation über WireGuard bzw. TLS, beim Join automatisch eingerichtet

**Failover und Failback**

- Node 2 übernimmt, wenn Node 1 länger als 60 s nicht erreichbar ist und Node 2 selbst das Gateway (bzw. bei Standorten ein externes Ziel wie 1.1.1.1) erreicht
- Übernahme per `promote` der Datenbank
- Kommt Node 1 zurück, bleibt er passiv, gleicht sich per `pg_rewind` ab und übernimmt erst danach wieder
- Konfliktregel bei Split-Brain: Konfiguration und Zustände → neuester Eintrag gewinnt; Logs und Events → beide Seiten werden zusammengeführt
- NTP ist Pflicht; Warnung ab 2 s Zeitabweichung

**Node entfernen**

| Fall | Vorgehen |
| --- | --- |
| Node lebt | Geordnetes Verlassen, vorher Übergabe von Daten und Rolle |
| Node ist tot | Force-Remove vom lebenden Node aus |
| Letzter Node | Kein Entfernen, nur Cluster auflösen, mit Warnung |
| Alle Nodes tot | Desaster-Fall: neuer Node per ISO, „Restore from backup“, neuer Cluster |

### Netzwerk und Erreichbarkeit

Agents und Nutzer sprechen immer die Cluster-Adresse an; je nach Netz hält eine virtuelle IP oder ein DNS-Eintrag sie beim aktiven Node.

| Modus | Gleiches Netz/VLAN | Getrennte Netze/Standorte |
| --- | --- | --- |
| Cluster-Adresse | Virtuelle IP über keepalived (Priorität Node 1) | DNS-Failover: Node 2 setzt den Eintrag per API um (TTL ca. 60 s) |
| Umschaltzeit | Wenige Sekunden | Ca. 1–2 Minuten |
| Weiterleitung | HAProxy-Container auf beiden Nodes, Healthcheck auf den aktiven Node | HAProxy wie links |

- keepalived und HAProxy laufen als Container mit `network_mode: host` und `NET_ADMIN`
- DNS: `rimperio.<domain>` → Cluster-Adresse, `rimperio-n1.<domain>` und `rimperio-n2.<domain>` → Node-IPs
- Agents kennen zusätzlich beide Node-Adressen und probieren der Reihe nach, falls die Cluster-Adresse nicht antwortet
- TLS: selbstsigniertes Zertifikat beim Setup, später Let's Encrypt oder Nginx Proxy Manager

### Backup und Restore

Backups sind immer verschlüsselt; ein Restore ist nur mit Key und innerhalb derselben Major-Version möglich.

- Quellen und Ziele: SMB, NFS, S3, USB, Upload über die Web-UI
- Backup-Key wird am Ende des Setups angezeigt und als Download angeboten; ohne Key ist das Backup verloren
- Zertifikate bzw. CA der Agents sind im Backup enthalten, Agents verbinden sich nach einem Restore automatisch neu

| Backup | Zielsystem | Ergebnis |
| --- | --- | --- |
| 2.1 | 2.4 | Erlaubt, Daten werden migriert |
| 2.4 | 2.1 | Blockiert (älteres Ziel) |
| 1.x | 2.x | Blockiert, nur über Upgrade-Pfad |

### Betrieb: Updates, Meldungen, Sicherheit

Updates laufen ohne neues ISO über Paket-Repo bzw. Container-Registry, rollierend ohne Ausfall.

- Update-Reihenfolge: Node 2 aktualisieren → Failover auf Node 2 → Node 1 aktualisieren → Failback
- Meldung bei Node-Wechsel über alle im Setup gewählten Kanäle (z. B. Mail, Telegram)
- UFW optional als Schalter im Wizard, Standard aus; Dienste lauschen nur auf den nötigen IPs
- Admin: zufällig generiert, Passwortwechsel beim ersten Login erzwungen

### Offene Punkte

- [ ] Welcher DNS-Anbieter bzw. welche API für DNS-Failover (Cloudflare, Pi-hole, eigener DNS)?
- [ ] Mindestanforderungen festlegen (CPU, RAM, Disk)
- [ ] Ports und Dienste für Agents, Web-UI, Replikation definieren
- [ ] Web-Wizard: Technik und Design festlegen
- [ ] Prüfen, ob die Container-Images komprimiert ins 1,5-GB-Ziel passen oder beim Setup nachgeladen werden
