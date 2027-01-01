# Systemvoraussetzungen und VM anlegen

Wie groß muss die VM sein, und was stellt man in Proxmox VE, VMware oder Hyper-V ein? Erst die Größe wählen,
dann die Anleitung für den eigenen Hypervisor.

← [Installation](README.md) · [Appliance (ISO)](iso.md) · [Cluster](../cluster/README.md)

- [Auf einen Blick](#auf-einen-blick)
- [Welche Größe für wie viele Geräte?](#welche-größe-für-wie-viele-geräte)
- [Datenplatte ausrechnen](#datenplatte-ausrechnen)
- [Was für jede VM gilt](#was-für-jede-vm-gilt)
- [Proxmox VE](#proxmox-ve)
- [VMware ESXi und vCenter](#vmware-esxi-und-vcenter)
- [Hyper-V](#hyper-v)
- [Appliance installieren](#appliance-installieren)
- [Eigenes Linux statt Appliance](#eigenes-linux-statt-appliance)
- [Cluster, Datenbankserver, Geräte](#cluster-datenbankserver-geräte)
- [Netzwerk und Ports](#netzwerk-und-ports)
- [Später vergrößern](#später-vergrößern)
- [Wenn etwas klemmt](#wenn-etwas-klemmt)

---

## Auf einen Blick

| | Appliance (ISO) – mindestens | Appliance – empfohlen | Eigenes Linux – mindestens | Eigenes Linux – empfohlen |
|---|---|---|---|---|
| **CPU** | 2 vCPU, x86_64 | 4 vCPU | 1 Kern | 4 vCPU |
| **RAM** | 4 GB, fest | 8 GB, fest | 4 GB (unter 2 GB: Abbruch) | 8 GB |
| **Systemplatte** | **30 GB** | 32 GB | eine Platte, 4 GB frei | eine Platte ab 60 GB |
| **Datenplatte** | 40 GB | 100 GB | – | – |
| **Firmware** | BIOS oder UEFI | UEFI mit Secure Boot | egal | UEFI |
| **TPM 2.0** | nicht nötig | ja (virtuell) | nicht nötig | ja (virtuell) |
| **Netzwerk** | 1 Karte, Internet | feste IPv4-Adresse | 1 Karte, Internet | feste IPv4-Adresse |
| **Betriebssystem** | ist dabei (Ubuntu Server 24.04 LTS) | | Linux, 64 Bit (x86_64 oder ARM64) | Ubuntu Server 24.04 LTS |

- **„Mindestens“** ist das, womit die Installation durchläuft. Für den Alltag „empfohlen“ nehmen.
- **Die Appliance ist ein ISO**, keine fertige VM-Datei (OVA, VHDX, QCOW2). Die VM legst du selbst an, das ISO ist für alle
  drei Hypervisoren dasselbe.
- **GB** heißt hier, was der Hypervisor so nennt (1 GB = 1024 MB).

> **Warum 30 GB für das System?** Der Installer nimmt schon eine Platte mit 25 GB an. Davon gehen aber bis zu 3 GB für
> Startpartitionen ab, und die Prüfung beim ersten Start verlangt 25 GB **für das System selbst**. Mit 25 GB meldet sie
> „FEHLT“, und der Assistent im Browser startet nicht.

## Welche Größe für wie viele Geräte?

Richtwerte zum Anfangen, keine gemessenen Grenzen. Gezählt werden Rechner, Server, Netzwerkgeräte und Handys zusammen.

| Größe | Geräte | vCPU | RAM | Systemplatte | Datenplatte |
|---|---:|---:|---:|---:|---:|
| **Test, Zuhause** | bis 10 | 2 | 4 GB | 32 GB | 60 GB |
| **Klein** | bis 50 | 4 | 8 GB | 32 GB | 100 GB |
| **Mittel** | bis 250 | 6 | 16 GB | 40 GB | 300 GB |
| **Groß** | über 250 | 8 | 32 GB | 40 GB | ab 500 GB, [ausrechnen](#datenplatte-ausrechnen) |

Ohne Appliance gibt es nur eine Platte: System- und Datenplatte zusammenzählen.

**Mehr braucht es mit:**

| Zusätzlich | RAM | Platte |
|---|---:|---:|
| Portainer | + 256 MB | + 400 MB |
| n8n | + 768 MB | + 1,2 GB |
| Open WebUI (ohne Modell) | + 1 GB | + 2,5 GB |
| Postfix | + 128 MB | + 200 MB |
| Viel Syslog (Firewall, die jede Verbindung meldet) | eine Stufe höher | [ausrechnen](#datenplatte-ausrechnen) |
| [Sicherungen von Handys](../mdm/README.md#sicherungen-family) auf dem Server | – | bis 120 GB je Handy (100 GB Bilder und Dateien, 20 GB Apps) |

Handy-Sicherungen besser gleich an einen [Ablageort](../mdm/README.md#ablageort-cloud-oder-nas-statt-server) außerhalb
legen (NAS oder Cloud), dann bleibt die Datenplatte klein.

Nur [einzelne Module](modules.md)? Das Minimum von 4 GB RAM bleibt. Ohne LogM wird vor allem die Platte kleiner.

## Datenplatte ausrechnen

Logs brauchen meist den größten Teil. Eine Million Zeilen belegt rund 300–500 MB:

```
Logs (GB)        = Millionen Zeilen pro Tag × Tage Aufbewahrung × 0,5
Datenplatte (GB) = (40 + Logs × 2 + Sicherungen auf dem Server) ÷ 0,8
```

| Teil | Warum |
|---|---|
| **40** | Container, Build-Cache, Datenbank ohne Logs und Luft für Updates |
| **Logs × 2** | Aufräumen und Zurückspielen schreiben die Daten neu und brauchen so viel freien Platz, wie sie groß sind |
| **÷ 0,8** | ab 80 % Belegung [räumt RIMPERIO auf](../operate/README.md#platte-läuft-voll), davon soll man im Alltag wegbleiben |

**Beispiele:**

| Zeilen pro Tag | Aufbewahrung | Logs | Datenplatte ohne Sicherungen |
|---:|---:|---:|---:|
| 200.000 | 30 Tage | 3 GB | 58 GB → **60 GB** |
| 1 Million | 30 Tage | 15 GB | 88 GB → **100 GB** |
| 5 Millionen | 30 Tage | 75 GB | 238 GB → **250 GB** |
| 5 Millionen | 90 Tage | 225 GB | 613 GB → **650 GB** |

Das ist vorsichtig gerechnet: Ab Werk bleiben Info-Zeilen nur [7 Tage](../operate/logs.md#aufbewahrung-nach-stufen), nur
Warnungen und Fehler länger. Wie viel wirklich ankommt, zeigt nach ein paar Tagen *RIMPERIO-Server → Speicherplatz*.
Lieber klein anfangen und [vergrößern](#später-vergrößern). Verkleinern geht nicht: XFS kann es nicht.

## Was für jede VM gilt

| Einstellung | Wert | Warum |
|---|---|---|
| **Zwei Platten** (nur Appliance) | die Datenplatte **größer** als die Systemplatte | Der Installer nimmt die kleinste als System, die größte für Daten. Beide werden **gelöscht**. Weitere Platten erst nach der Installation anhängen |
| **Plattenart** | SSD oder NVMe | Die Datenbank schreibt ständig. Auf einzelnen Festplatten wird RIMPERIO zäh |
| **RAM** | fest zugewiesen, kein Ballooning, kein dynamischer Speicher | Zieht der Hypervisor RAM ab, beendet der Kernel bei Lastspitzen das Backend (*HTTP 502*). Die Appliance hat keinen Swap |
| **CPU-Typ** | der des Hosts oder ein moderner Typ | sehr alte CPU-Typen bremsen Verschlüsselung und TLS |
| **Firmware** | UEFI, **vor** der Installation festlegen | Späteres Umschalten zwischen BIOS und UEFI: die VM startet nicht mehr |
| **TPM 2.0** | virtuelles TPM | entsperrt den [Tresor](../security/openbao.md) beim Start. Ohne TPM geht es auch, dann hängt er nur am Host-Schlüssel |
| **Zeit** | NTP erreichbar (UDP 123) | ohne synchrone Uhr bricht die Einrichtung ab |
| **Autostart** | an | sonst bleibt RIMPERIO nach einem Neustart des Hosts aus |
| **Wo sie läuft** | nicht nur auf dem Host, den sie überwacht | fällt er aus, meldet es sonst niemand |

> **TPM und Umzug:** Das virtuelle TPM gehört zur VM und muss beim Kopieren, Sichern und Umziehen mit. Fehlt es, ist der Tresor
> versiegelt. Darum nach der Einrichtung einen
> [Wiederherstellungsschlüssel](../security/openbao.md#entsperren-und-wiederherstellung-ab-059) erzeugen und außerhalb der VM
> aufbewahren.

Snapshots sind gut vor einem Update, ersetzen aber keine [Sicherung](../backup/README.md). Nicht wochenlang stehen lassen:
Sie wachsen mit und bremsen die Datenbank.

## Proxmox VE

### In der Oberfläche

*VM erstellen*, unten **Erweitert** anhaken:

| Reiter | Einstellung |
|---|---|
| **Allgemein** | Name `rimperio`, *Beim Booten starten* an |
| **OS** | das ISO von RIMPERIO; Typ *Linux*, Version *6.x – 2.6 Kernel* |
| **System** | Maschine **q35** · BIOS **OVMF (UEFI)** mit EFI-Disk, *Pre-Enroll keys* an (Secure Boot) · SCSI-Controller **VirtIO SCSI single** · *Qemu-Agent* an · *TPM hinzufügen*, Version **v2.0** |
| **Festplatten** | `scsi0`: **32 GB** (System) · *Hinzufügen* → `scsi1`: **100 GB** (Daten). Bei beiden *Discard* und *IO thread* an, auf SSDs auch *SSD-Emulation* |
| **CPU** | 1 Sockel, **4 Kerne**, Typ **host** – im Cluster mit verschiedenen CPUs `x86-64-v2-AES`, sonst klappt das Verschieben im Betrieb nicht |
| **Speicher** | **8192 MiB**, *Ballooning* **aus** |
| **Netzwerk** | Bridge `vmbr0`, Modell **VirtIO**, bei Bedarf VLAN-Tag |

> q35 gehört zu UEFI dazu. Mit i440fx und UEFI findet der Installer das CD-Laufwerk nicht („Unable to find a medium containing
> a live file system“).

### Auf der Konsole des Knotens

Dasselbe in einem Befehl. Vorher anpassen: VM-Nummer `120`, Speicher `local-lvm`, Bridge `vmbr0` und der Name der ISO-Datei.

```bash
qm create 120 --name rimperio --ostype l26 --onboot 1 --agent enabled=1 \
  --machine q35 --bios ovmf \
  --efidisk0 local-lvm:1,efitype=4m,pre-enrolled-keys=1 \
  --tpmstate0 local-lvm:1,version=v2.0 \
  --sockets 1 --cores 4 --cpu host \
  --memory 8192 --balloon 0 \
  --scsihw virtio-scsi-single \
  --scsi0 local-lvm:32,discard=on,iothread=1,ssd=1 \
  --scsi1 local-lvm:100,discard=on,iothread=1,ssd=1 \
  --net0 virtio,bridge=vmbr0 \
  --ide2 local:iso/rimperio-VERSION-amd64.iso,media=cdrom \
  --boot 'order=scsi0;ide2'
```

```bash
qm start 120
```

Die leere Platte wird übersprungen, die VM startet vom ISO. Nach der Installation startet sie von selbst von der Platte.

**Danach in der VM** den Gastagenten einrichten (sauberes Herunterfahren, IP-Anzeige, stimmige Sicherungen):

```bash
sudo apt-get update && sudo apt-get install -y qemu-guest-agent
```

Danach die VM einmal **herunterfahren und starten**.

- **LXC-Container:** Das ISO läuft dort nicht, es braucht eine VM. Auch für ein eigenes Linux eine VM nehmen: Aus einem Container heraus
  haben Updates über die Oberfläche, Neustart und Terminal nicht den nötigen Zugriff auf das System.
- **Mehr RAM später:** *Hardware → Speicher* ändern, dann die VM herunterfahren und starten. Ein Neustart aus der VM heraus reicht nicht.

## VMware ESXi und vCenter

*Neue virtuelle Maschine erstellen*:

| Punkt | Einstellung |
|---|---|
| **Gastbetriebssystem** | Linux → **Ubuntu Linux (64-bit)** |
| **CPU** | **4**, auf einem Sockel |
| **Arbeitsspeicher** | **8 GB**; wird der Host knapp, *Gesamten Gastspeicher reservieren* |
| **SCSI-Controller** | **VMware Paravirtual** |
| **Festplatte 1** | **32 GB** (System) |
| **Festplatte 2** | **100 GB** (Daten), am selben Controller |
| **Bereitstellung** | *Thin* reicht. Dann den Datastore im Blick behalten: Läuft er voll, hält die VM an |
| **Netzwerkadapter** | **VMXNET3** |
| **CD/DVD-Laufwerk** | *Datenspeicher-ISO-Datei* → RIMPERIO-ISO, **Beim Einschalten verbinden** an |
| **VM-Optionen → Startoptionen** | Firmware **EFI**, *Secure Boot* an |
| **Trusted Platform Module** | *Neues Gerät hinzufügen → Trusted Platform Module* |

- **TPM braucht vCenter** mit eingerichtetem Schlüsselanbieter (der eingebaute *Native Key Provider* genügt; dessen Schlüssel sichern!).
  Auf einem einzelnen ESXi ohne vCenter das TPM weglassen, RIMPERIO läuft auch so.
- **Autostart** steht nicht in der VM: am Host unter *Verwalten → System → Autostart*, im Cluster übernimmt es vSphere HA.

**Danach in der VM** die VMware Tools einrichten, falls sie noch fehlen:

```bash
sudo apt-get update && sudo apt-get install -y open-vm-tools
```

## Hyper-V

Im Assistenten *Neu → Virtueller Computer*, danach in den *Einstellungen* der VM:

| Punkt | Einstellung |
|---|---|
| **Generation** | **2** (UEFI) – später nicht mehr änderbar |
| **Arbeitsspeicher** | **8192 MB**, *Dynamischen Arbeitsspeicher* **aus** |
| **Prozessor** | **4** virtuelle Prozessoren |
| **SCSI-Controller** | Platte 1: VHDX **32 GB** (System) · Platte 2: VHDX **100 GB** (Daten) · DVD-Laufwerk mit dem ISO |
| **Sicherheit** | *Sicherer Start* an, Vorlage **Microsoft UEFI-Zertifizierungsstelle** · *Trusted Platform Module* an |
| **Netzwerkkarte** | am **externen** virtuellen Switch, bei Bedarf VLAN-ID |
| **Prüfpunkte** | *Automatische Prüfpunkte* **aus** |
| **Automatische Startaktion** | *Immer automatisch starten* |

> **Die Vorlage ist der häufigste Stolperstein.** Ab Werk steht *Microsoft Windows* darin. Damit startet kein Linux, und die VM
> meldet, dass das Image nicht signiert ist.

Dasselbe in der PowerShell (als Administrator). Oben Ordner, Switch und ISO anpassen:

```powershell
$Name   = "RIMPERIO"
$Ordner = "D:\Hyper-V\RIMPERIO"
$Switch = "Extern"
$Iso    = "D:\ISO\rimperio-VERSION-amd64.iso"

New-VM -Name $Name -Generation 2 -MemoryStartupBytes 8GB -SwitchName $Switch -Path $Ordner `
  -NewVHDPath "$Ordner\system.vhdx" -NewVHDSizeBytes 32GB
New-VHD -Path "$Ordner\daten.vhdx" -SizeBytes 100GB -Dynamic
Add-VMHardDiskDrive -VMName $Name -Path "$Ordner\daten.vhdx"
Add-VMDvdDrive -VMName $Name -Path $Iso

Set-VMMemory -VMName $Name -DynamicMemoryEnabled $false
Set-VMProcessor -VMName $Name -Count 4
Set-VM -Name $Name -AutomaticCheckpointsEnabled $false -AutomaticStartAction Start

# Secure Boot für Linux, virtuelles TPM
Set-VMFirmware -VMName $Name -EnableSecureBoot On -SecureBootTemplate MicrosoftUEFICertificateAuthority
Set-VMKeyProtector -VMName $Name -NewLocalKeyProtector
Enable-VMTPM -VMName $Name

# Erst die Systemplatte, dann das ISO
$hd  = Get-VMHardDiskDrive -VMName $Name | Where-Object Path -like "*system.vhdx"
$dvd = Get-VMDvdDrive -VMName $Name
Set-VMFirmware -VMName $Name -BootOrder $hd, $dvd

Start-VM -Name $Name
```

- **TPM und anderer Host:** Der Schlüssel für das TPM liegt auf diesem Hyper-V-Host (Zertifikate unter *Shielded VM Local Certificates*).
  Zieht die VM auf einen anderen Host um, müssen sie samt privatem Schlüssel mit, sonst startet sie dort nicht.
- **Treiber** für Hyper-V bringt der Linux-Kernel mit. Für die IP-Anzeige und stimmige Prüfpunkte in der VM:

```bash
sudo apt-get update && sudo apt-get install -y linux-cloud-tools-virtual
```

## Appliance installieren

Ab hier ist es überall gleich. ISO und Prüfsumme liegen bei jedem
[Release](https://github.com/Phydran6/RIMPERIO-Server/releases/latest).

1. **VM starten.** Im Bootmenü innerhalb von 30 Sekunden **RIMPERIO installieren** wählen, sonst startet sie von der (leeren) Platte.
2. **Netzwerk** angeben, am besten eine feste Adresse. Die VM braucht dabei Internet.
3. Warten, bis die VM neu startet. Das ISO darf eingelegt bleiben, besser danach auswerfen.
4. Die Konsole zeigt Adresse und Einmalcode. `https://<IP>:8443` öffnen und die Fragen beantworten.
5. **Startpasswort und Backup-Schlüssel** notieren. Sie erscheinen nur einmal.

Alle Einzelheiten: [Appliance (ISO)](iso.md).

## Eigenes Linux statt Appliance

Für alle, die ihr Linux selbst betreuen, und für ARM64 (das ISO gibt es nur für x86_64).

| | |
|---|---|
| **Betriebssystem** | Ubuntu, Debian oder RHEL-Familie (Rocky, Alma …). Empfohlen: Ubuntu Server 24.04 LTS. Andere gehen, wenn Docker läuft; `git` und `curl` dann selbst installieren |
| **Architektur** | x86_64 oder ARM64. **Nicht:** 32-Bit-ARM |
| **Kernel** | ab 4.4 |
| **Docker** | holt der Installer. Ist es schon da: mit Compose-Plugin (`docker compose`) |
| **Platte** | eine reicht. 4 GB frei sind das Minimum für den Start; jedes Update baut neu und will 8 GB frei. Darum ab 60 GB |
| **Rechte** | root oder sudo |

Die Einstellungen der Hypervisoren oben gelten genauso, nur mit **einer** Platte (System + Daten) und dem ISO der Distribution.
Ob der Rechner reicht, sagt die [Systemprüfung](README.md#systemprüfung):

```bash
curl -sSL https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/server/install/preflight.sh | sudo bash
```

Weiter mit der [Installation](README.md#der-kurze-weg).

## Cluster, Datenbankserver, Geräte

**[Cluster](../cluster/README.md#voraussetzungen):** zwei VMs in **gleicher** Größe, Knoten 2 hält eine vollständige Kopie.

- Auf **verschiedene Hosts** legen und per Regel getrennt halten (Anti-Affinität), sonst fallen beide zusammen aus.
- Keine gemeinsame Platte, kein dritter Rechner.
- Im selben Netz zusätzlich eine freie IPv4-Adresse als Cluster-IP.
- Beide Knoten brauchen dieselbe Version von RIMPERIO.

**[Datenbankserver](../dbserver/README.md)** für eigene Anwendungen: immer eine eigene VM mit Ubuntu Server. Richtwerte:

| | Zum Anfangen | Ab etwa 10 Datenbanken |
|---|---|---|
| CPU | 2 vCPU | 4 vCPU |
| RAM | 4 GB | 8–16 GB |
| Platte | 60 GB | Größe aller Datenbanken × 3 plus 30 GB |

Der Faktor 3 kommt von den nächtlichen Sicherungen: Sie liegen 14 Tage auf derselben VM.

**Verwaltete Geräte:**

| Gerät | Voraussetzung |
|---|---|
| Windows | Windows 10 / Server 2016 oder neuer, 64 Bit |
| Linux | systemd; amd64, arm64, armv7 oder armv6 (auch Raspberry Pi) |
| Android | ab Android 9, voller Umfang ab 14 – [mehr](../mdm/README.md) |
| iPhone, iPad | [Mobilgeräte](../mdm/README.md) |
| Synology-NAS | DSM 7 für das Agent-Paket – [mehr](../rmm/nas.md) |

## Netzwerk und Ports

**Zum Server hin:**

| Port | Wofür | Wer |
|---|---|---|
| 443/TCP | Oberfläche, Agents, Apps | alle |
| 80/TCP | Weiterleitung, Let's Encrypt, Rettungsweg | alle; für Let's Encrypt aus dem Internet |
| 514/UDP und TCP | Syslog (nur mit LogM) | Netzwerkgeräte, **nie** aus dem Internet |
| 22/TCP | SSH; im Cluster auch zwischen den Knoten | Administratoren |
| 8443/TCP | Einrichtung der Appliance, schließt danach | dein Rechner |
| 8444/TCP | Oberfläche der [FRITZ!Box](../rmm/fritzbox.md) | Administratoren |
| 8099/TCP, VRRP (IP-Protokoll 112) | Cluster mit Cluster-IP | nur zwischen den Knoten |

Zu den Agents braucht es **keinen** offenen Port: Sie melden sich selbst.

**Vom Server ins Internet** (Installation und Updates, TCP 443 und 80):

| Ziel | Wofür |
|---|---|
| `archive.ubuntu.com` samt Länderspiegel (`de.archive.ubuntu.com`), `security.ubuntu.com` | Pakete des Betriebssystems |
| `github.com`, `*.githubusercontent.com` | RIMPERIO und Updates |
| `get.docker.com`, `download.docker.com` | Docker |
| `*.docker.io`, `*.docker.com` | Container-Images |
| `deb.debian.org`, `pypi.org`, `files.pythonhosted.org`, `registry.npmjs.org` | Bau der Container auf dem Server |
| `downloads.claude.ai` | Claude Code im Backend; ohne geht es auch |
| NTP-Server, UDP 123 | Uhrzeit |
| DNS-Server, UDP/TCP 53 | Namensauflösung |

Dazu kommt, was du selbst einrichtest, etwa Mail, Telegram oder Cloud-Speicher.

## Später vergrößern

**CPU und RAM:** VM herunterfahren, Werte ändern, starten.

**Platte:** Vorher eine [Sicherung](../backup/README.md) machen und Snapshots löschen (VMware und Hyper-V vergrößern sonst nicht).
Dann die Platte im Hypervisor vergrößern und in der Appliance den neuen Platz verteilen, im laufenden Betrieb.

Erst nachsehen, welche Platte welche ist:

```bash
sudo pvs
```

Steht dort zum Beispiel `/dev/sdb1` bei `vg-data`, ist es Platte `/dev/sdb`, Partition `1`. **Datenplatte** vergrößern:

```bash
sudo growpart /dev/sdb 1
```

```bash
sudo pvresize /dev/sdb1
```

```bash
sudo lvextend -l +100%FREE /dev/vg-data/lv-data
```

```bash
sudo xfs_growfs /srv/rimperio
```

**Systemplatte** (`vg-system`, zum Beispiel `/dev/sda3`):

```bash
sudo growpart /dev/sda 3
```

```bash
sudo pvresize /dev/sda3
```

```bash
sudo lvextend -r -l +100%FREE /dev/vg-system/lv-root
```

Kontrolle mit `df -h / /srv/rimperio`. Fehlt `growpart`: `sudo apt-get install cloud-guest-utils`. Sieht die VM die neue Größe nicht,
einmal neu starten.

## Wenn etwas klemmt

| Was passiert | Ursache und Abhilfe |
|---|---|
| „Die Appliance braucht zwei Platten“ | Die zweite Platte fehlt. Anhängen und neu starten; gelöscht wurde noch nichts |
| „Systemplatte … hat … GB“ | Die kleinere der beiden ist zu klein. Auf 32 GB vergrößern |
| Erster Start meldet „FEHLT“, kein Einmalcode | CPU, RAM oder Platte zu klein. Ist die Systemplatte zu klein: VM neu anlegen. Sonst Werte erhöhen, neu starten und auf der Konsole mit **Enter** weitermachen; der Assistent im Browser bleibt zu |
| VM startet wieder ins Bootmenü vom ISO | ISO auswerfen oder in der Startreihenfolge die Systemplatte nach vorn |
| VM startet gar nicht vom ISO (Hyper-V) | Secure-Boot-Vorlage auf *Microsoft UEFI-Zertifizierungsstelle* stellen |
| „Unable to find a medium containing a live file system“ | Proxmox: Maschine **q35** einstellen. VMware: *Beim Einschalten verbinden* beim CD-Laufwerk |
| Installation bricht beim Laden der Pakete ab | kein Internet oder DNS; Adresse, Gateway, VLAN und Firewall prüfen |
| „Keine Zeitsynchronisierung“ | UDP 123 freigeben oder einen NTP-Server im eigenen Netz eintragen |
| Oberfläche zeigt ab und zu *HTTP 502* | zu wenig RAM oder Ballooning an. Mindestens 4 GB fest zuweisen |
| Tresor versiegelt nach Umzug oder Wiederherstellung der VM | TPM fehlt oder ist neu: `sudo rimperio-appliance unseal` mit dem Wiederherstellungsschlüssel |
