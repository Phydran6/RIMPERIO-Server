# RIMPERIO-Appliance (ISO)

Ein bootfähiges ISO auf Basis von **Ubuntu Server 24.04 LTS**: VM anlegen, ISO einlegen,
„installieren“ wählen, Netzwerk angeben – der Rest läuft von selbst. Eingerichtet wird danach
im Browser oder auf der Konsole, nach dem Vorbild von 3CX.

← [Installation](README.md) · [Cluster](../cluster/README.md) · [Konzept und Stand](../concept/iso-cluster.md)

## Herunterladen

Jedes Release hat das ISO als Anhang: `rimperio-<version>-amd64.iso` und daneben
`rimperio-<version>-amd64.iso.sha256`.

```bash
sha256sum -c rimperio-0.29.0-amd64.iso.sha256
```

## VM anlegen

| | Mindestens | Hinweis |
|---|---|---|
| CPU | 2 vCPU (x86_64) | |
| RAM | 4 GB | |
| Platte 1 (System) | 30 GB | die **kleinere** Platte; LVM `vg-system`, ext4 |
| Platte 2 (Daten) | 40 GB | die **größere** Platte; LVM `vg-data`, **XFS** unter `/srv/rimperio` – Docker, Datenbank, Sicherungen |
| Firmware | BIOS oder UEFI | Secure Boot geht: die signierte Ubuntu-Kette (shim, GRUB, Kernel) bleibt unverändert |
| TPM 2.0 | empfohlen (vTPM) | Damit entsperrt sich der Tresor (OpenBao) beim Start über den TPM; ohne nur über den Host-Schlüssel. Hyper-V: „Trusted Platform Module“, Proxmox: TPM-State v2.0, VMware: vTPM |
| Netzwerk | Internet während der Installation | siehe unten |

**Empfohlen: 4 vCPU, 8 GB RAM, 32 GB + 100 GB.** Größen je Gerätezahl und Schritt für Schritt für
[Proxmox VE](requirements.md#proxmox-ve), [VMware](requirements.md#vmware-esxi-und-vcenter) und
[Hyper-V](requirements.md#hyper-v): [Systemvoraussetzungen](requirements.md).

Die Installation **löscht beide Platten**. Fehlt eine Platte oder ist eine zu klein, hält sie
an, **bevor** etwas verändert wurde, und zeigt auf dem Bildschirm die gefundenen Platten und was fehlt.
Platte in der VM ergänzen oder vergrößern, dann mit Enter erneut prüfen (ab 0.101.1; vorher stand dort nur
„Sorry, an unknown error occurred“).

## Bootmenü

| Eintrag | Wirkung |
|---|---|
| **RIMPERIO installieren** | Neuinstallation (Deploy) |
| **RIMPERIO wiederherstellen** | Neuinstallation; der Assistent holt danach eine Sicherung (USB, SMB, NFS oder später im Browser hochladen) |
| **Von Festplatte starten** | Ist die Appliance schon installiert: Standard nach 30 s – ein vergessenes ISO im Laufwerk löscht so nie eine laufende Appliance |

Auf einer leeren VM wartet das Menü ohne Zeitlimit auf deine Auswahl.

## Installation

Gefragt wird nur das **Netzwerk** (DHCP oder statisch, optional VLAN). Alles andere steht fest:
Sprache Deutsch, Tastatur deutsch, Ubuntu *minimal*, OpenSSH, **root gesperrt**, ein Konto
`rimperio` ohne Passwort (das setzt der Assistent). Danach startet die VM neu.

**Internet ist nötig.** Damit das ISO unter 1,5 GiB bleibt (GitHub erlaubt 2 GB je Datei),
enthält es keinen Paket-Pool und keine Container-Images: Kernel und Pakete kommen vom
Ubuntu-Spiegel, die RIMPERIO-Container beim Einrichten aus der Registry. Ohne Internet bricht
die Installation mit einer Meldung ab.

## Einrichten

Nach dem ersten Start prüft die Appliance die Mindestanforderungen und zeigt auf der Konsole:

```
  RIMPERIO Appliance  (0.29.0)

  Einrichtung im Browser:  https://10.0.0.50:8443
  Einmalcode:              7F3K-92QX

  Oder hier auf der Konsole weiter: Enter druecken.
```

Web und Konsole fragen dasselbe und rufen dasselbe Backend auf (`rimperio-appliance apply`):

| Frage | |
|---|---|
| **Betriebsart (zuerst)** | **Einzelserver (Standalone)**, Cluster – Knoten 1 (neu anlegen) oder Cluster – Knoten 2 (beitreten). Erst nach dieser Wahl kommen die übrigen Fragen; ein Einzelserver lässt sich später zum Cluster erweitern – siehe [Cluster](../cluster/README.md) |
| Module | **RMM, MDM, LogM – eines, zwei oder alle** (Standard: alle), später änderbar – [mehr](modules.md). Knoten 2 übernimmt die Auswahl von Knoten 1 |
| Hostname | vollständiger Name, z. B. `rimperio-n1.firma.local` – daraus wird die HTTPS-Adresse (selbst signiert; Let's Encrypt später in der Oberfläche) |
| Zeitzone | Standard `Europe/Berlin` |
| NTP-Server | **Pflicht**; ohne Zeitsynchronisierung geht es nicht weiter |
| Passwort für `rimperio` | Betriebssystem-Konto für SSH und Konsole, mind. 20 Zeichen, Buchstaben und Ziffern |
| Firewall (UFW) | Standard **aus**; an: SSH, HTTP/HTTPS, mit LogM auch Syslog (514 UDP/TCP), VRRP |
| nur „Wiederherstellen“ | Quelle der Sicherung |

Danach installiert der Assistent RIMPERIO (`install.sh`, Docker auf der Datenplatte) und zeigt
**einmal**:

- das **Startpasswort** des Kontos `admin` (muss bei der ersten Anmeldung geändert werden),
- den **Backup-Schlüssel** – jede Sicherung ist damit verschlüsselt, ohne ihn gibt es keine
  Wiederherstellung auf einem neuen Server.

Im Browser gibt es beides zusätzlich als Datei. Mit „Notiert“ wird die Zugangsdatei gelöscht,
der Web-Assistent beendet sich und Port 8443 schließt. Schlägt ein Schritt fehl, zeigt der
Assistent das Protokoll (`/var/log/rimperio-appliance.log`) und bietet „Nochmal“ an.

**Einmalcode:** zufällig beim ersten Start, 8 Zeichen ohne verwechselbare; gilt bis zum
Abschluss, höchstens 24 Stunden (danach zeigt die Konsole einen neuen). Nach 5 falschen
Eingaben 5 Minuten Sperre, nach 30 bleibt der Web-Assistent zu – die Konsole geht immer.

Benachrichtigungskanäle (E-Mail, Teams, Telegram …) richtest du danach in RIMPERIO ein.

**Wiederherstellungsschlüssel (ab 0.61 an der Konsole angeboten):** Am Ende der Einrichtung
an der Konsole (Einzelserver) fragt der Assistent, ob er gleich einen
Wiederherstellungsschlüssel für den Tresor erzeugen soll – jeden Teil einzeln zeigen
(mit QR-Code), zur Kontrolle neu eingeben, Ort vermerken. Später geht das in RIMPERIO
(*Einstellungen → Tresor*) oder mit `sudo rimperio-appliance recovery`. Ist der Tresor
versiegelt (TPM getauscht, VM umgezogen), steht das in `/etc/issue`; entsperren mit
`sudo rimperio-appliance unseal`. Siehe [OpenBao](../security/openbao.md#entsperren-und-wiederherstellung-ab-059).

## Wiederherstellen

1. ISO booten, **RIMPERIO wiederherstellen** wählen, Netzwerk angeben.
2. Im Assistenten zusätzlich die Quelle wählen: USB-Datenträger, SMB-Freigabe, NFS-Export oder
   „später im Browser hochladen“. Er sucht bis vier Ordner tief und übernimmt die **neuesten fünf** Sicherungen von RIMPERIO:
   - aus Backup-Aufträgen (`….zip.rimpbak`, auch in Teilen `.part001` …),
   - von Hand angelegte (`rimperio-backup-*.zip`) und andere ZIP-Dateien von RIMPERIO.

   Der Datenträger wird nur lesend eingehängt. Was nicht passt, nennt das Protokoll mit Grund: ein Teil fehlt, zu wenig Platz,
   Sicherung eines anderen Geräts.
3. In RIMPERIO *Backup → RIMPERIO selbst sichern* öffnen. `.rimpbak`-Dateien stehen dort unter **„Gefunden, noch
   verschlossen“**: den **Backup-Schlüssel des alten Servers** eingeben, *Öffnen*. Der Assistent fragt nie danach.
4. Die Sicherung aus der Liste **zurückspielen**. Bei `rimperio-backup-*.zip` kommt der Backup-Schlüssel des alten Servers erst hier
   ins Passwortfeld. Ab 0.61 auf Wunsch auch den **ganzen Tresor** – dafür braucht es die Teile des
   Wiederherstellungsschlüssels, der beim Sichern galt; danach gibt es einen neuen.

Schritt für Schritt, auch danach: [Wiederherstellen → Auf einem neuen Server](../backup/restore.md#auf-einem-neuen-server).

**Gebraucht wird vom alten Server:**

- sein **Backup-Schlüssel**. Der neue Server zeigt am Ende der Einrichtung einen eigenen an; der öffnet alte Sicherungen nicht.
- sein **`secret_key`** (`/opt/rimperio/secrets/secret_key`). Er steckt absichtlich in keiner Sicherung. Fehlt er, sind Zugänge,
  die RIMPERIO selbst verschlüsselt hat, nicht lesbar („Schlüssel fehlt, bitte hinterlegen“).
  [So trägst du ihn ein](../backup/restore.md#auf-einem-neuen-server).

Regeln: Sicherungen sind immer verschlüsselt; zurückgespielt wird nur innerhalb **derselben
Hauptversion** und nie auf einen älteren Stand (2.1 → 2.4 ja, 2.4 → 2.1 nein, 1.x → 2.x nein).
Agents melden sich nach der Wiederherstellung von selbst wieder (ihre Token sind in der
Sicherung).

## Updates

Kein neues ISO nötig: Updates kommen wie bei jeder Installation aus dem Repository bzw. der
Registry (Oberfläche **Updates** oder `install.sh update`), im Cluster rollierend.

## Selbst bauen

```bash
sudo apt-get install xorriso qemu-system-x86 qemu-utils ovmf swtpm
bash server/iso/build-iso.sh                       # holt Ubuntu, prüft SHA256, baut dist/rimperio-<v>-amd64.iso
bash server/iso/test-iso.sh dist/rimperio-*-amd64.iso bios   # QEMU-Boottest (mit KVM)
```

| Datei | Inhalt |
|---|---|
| `server/iso/build-iso.sh` | Ubuntu-ISO holen und prüfen, verkleinern (Pool, HWE-Kernel), RIMPERIO einspielen, mit `xorriso` packen (BIOS + UEFI wie im Original), Größe prüfen (> 1536 MiB = Abbruch), SHA256 |
| `server/iso/test-iso.sh` | Installation in QEMU auf zwei leere Platten, dann erster Start bis `RIMPERIO-FIRSTBOOT-OK`; ab 0.61 mit TPM aus swtpm (`tpm=yes`, `TPM=off` schaltet ab) |
| `server/iso/autoinstall/` | `user-data` (Autoinstall), `early.py` (Plattenwahl, Prüfung, BIOS/UEFI) |
| `server/iso/grub/` | Bootmenü und Theme |
| `server/iso/appliance/` | `rimperio-appliance` (Backend), `webwizard.py`, systemd-Dienste |
| `.github/workflows/iso-release.yml` | baut, testet (BIOS und UEFI) und hängt das ISO bei jedem Release an; bei Pull Requests, die `server/iso/` ändern, nur Bau und Test |

Das Bootmenü läuft unter BIOS und UEFI über GRUB (Ubuntu 24.04 hat kein isolinux mehr).
