# Wiederherstellen: Schritt für Schritt

Für jede Sicherungsart: was du brauchst und wie du sie zurückholst – auch wenn RIMPERIO weg ist.

← [Sicherung](README.md) · [Backup-Bereich](jobs.md) · [Alle Dokumente](../README.md)

| Was ist weg? | Abschnitt |
|---|---|
| der RIMPERIO-Server | [RIMPERIO selbst](#rimperio-selbst) |
| Dateien auf einem Rechner oder Raspberry Pi | [Ordner von einem Rechner](#ordner-von-einem-rechner) |
| Einstellungen des NAS | [Synology-Konfiguration](#synology-konfiguration-dss) |
| Dateien auf dem NAS | [Hyper Backup](#hyper-backup) |
| Einstellungen der FRITZ!Box | [FRITZ!Box](#fritzbox) |
| eine virtuelle Maschine | [Proxmox](#proxmox-vm-oder--container) |
| ein Handy oder Tablet | [Mobilgerät](#mobilgerät) |
| eine PostgreSQL-Datenbank | [Datenbankserver](#datenbankserver) |

---

## Zuerst: Was brauche ich?

**Ohne Schlüssel keine Wiederherstellung.** Diese Dinge gehören zusätzlich an einen Ort außerhalb von RIMPERIO:
ausgedruckt oder in einen Passwortmanager, der ohne deinen Server geht. Ein Vaultwarden auf demselben Server zählt nicht.

| Schlüssel | Wofür | Wo er liegt |
|---|---|---|
| **Backup-Schlüssel des Servers** | alle `.rimpbak`-Dateien, Sicherungen ohne eigenes Passwort | „RIMPERIO · Backup-Schlüssel“ im Tresor |
| **Eigener Schlüssel eines Auftrags** | nur die Dateien dieses Auftrags | „RIMPERIO · Backup-Schlüssel …“ (Name des Auftrags) im Tresor |
| **Kennwort der FRITZ!Box-Sicherung** | die `.export`-Datei an der Box einspielen | „RIMPERIO · FRITZ!Box … · Sicherung“ im Tresor |
| **Teile des Wiederherstellungsschlüssels** | den [ganzen Tresor](../security/openbao.md#der-ganze-tresor-in-der-sicherung-ab-061) zurückholen | dort, wo du sie beim Erzeugen abgelegt hast |
| **`secret_key`** | Zugänge, die RIMPERIO selbst verschlüsselt hat (ohne OpenBao, Anmeldung an Vaultwarden) | `/opt/rimperio/secrets/secret_key` auf dem Server, **nie** in einer Sicherung |
| **Anmeldung am alten Server** | nach dem Zurückspielen gelten die alten Konten, samt zweitem Faktor | bei dir |

„Tresor“ heißt Vaultwarden, wenn es eingerichtet ist, sonst OpenBao oder die Datenbank. **In Vaultwarden** siehst du die
Einträge direkt. **Ohne Vaultwarden** zeigt die Oberfläche sie nicht an. Dann auf dem Server:

```bash
cd /opt/rimperio
sudo docker compose exec -T -u 10020:10020 backend python - < docs/backup/rimperio-keys.py
sudo cat secrets/secret_key
```

> **Verlass dich auf diese Ausgabe, nicht auf den Zettel von der Installation.** Wurde der Server mit einer Version vor
> 0.86.1 und ohne OpenBao installiert, kann er einen anderen Schlüssel benutzen als den angezeigten. Daran ändert auch ein
> Update nichts, denn vorhandene Sicherungen brauchen den alten. Nach einem Umzug gilt der Schlüssel des früheren Servers.
> Probe: eine echte Sicherung [von Hand entschlüsseln](#ohne-rimperio).

Leg [rimperio-decrypt.py](rimperio-decrypt.py) gleich mit dazu.

---

## Die Datei holen

### Mit RIMPERIO

*Backup → Verlauf & Wiederherstellen → Herunterladen*. RIMPERIO setzt Teile zusammen, prüft die Prüfsumme und entschlüsselt.
Du bekommst das Original.

### Ohne RIMPERIO

1. **Datei am Ort suchen.** Jeder Auftrag hat einen Ordner `<Nummer>-<Auftrag>`, darin `<Auftrag>-<Datum>-<Uhrzeit>.…` (Uhrzeit in UTC). Umlaute und Leerzeichen im Namen sind durch `-` ersetzt: „Server täglich“ liegt in `0001-Server-t-glich`.
2. **Teile zusammensetzen**, falls dort `.part001`, `.part002` … liegen (unter Linux):

   ```bash
   ls -v DATEI.rimpbak.part* | xargs -d '\n' cat > DATEI.rimpbak
   ```

   `ls -v` sortiert nach Nummer. Ein einfaches `cat DATEI.rimpbak.part*` vertauscht ab 1.000 Teilen die Reihenfolge.
3. **Entschlüsseln** (Ubuntu, Debian). `--info` zeigt ohne Passwort, was in der Datei steckt:

   ```bash
   sudo apt install python3-cryptography
   python3 rimperio-decrypt.py DATEI.rimpbak --info
   python3 rimperio-decrypt.py DATEI.rimpbak
   ```

   Gefragt ist der Schlüssel des Servers, der die Sicherung **gemacht** hat, oder der eigene Schlüssel des Auftrags.

Endet die Datei nicht auf `.rimpbak`, entfällt Schritt 3.

*Geprüft mit 0.82.0 unter Ubuntu 24.04: `.rimpbak` vom Ort geholt und entschlüsselt, 1.250 Teile zusammengesetzt. Nicht geprüft: Entschlüsseln unter Windows.*

---

## RIMPERIO selbst

### Auf demselben Server

1. *Backup → Verlauf & Wiederherstellen*, bei der gewünschten Sicherung *Zurückspielen …*.
2. *Backup → RIMPERIO selbst sichern*: Sicherung wählen, Bereiche und Modus wählen, zurückspielen.
3. Neu anmelden. Die bereitgelegte Sicherung liegt verschlüsselt in der Liste; du kannst sie löschen.

### Auf einem neuen Server

Der neue Server braucht **dieselbe oder eine neuere Version** innerhalb derselben Hauptversion
([Versionsprüfung](README.md#versionsprüfung)).

1. **Installieren.**
   - Mit dem [ISO](../install/iso.md#wiederherstellen): *RIMPERIO wiederherstellen*. Von USB, SMB oder NFS holt der Assistent die neuesten fünf Sicherungen selbst, auch `.rimpbak` und Dateien in Teilen. Liegt sie woanders (SFTP, S3, HiDrive), „später im Browser hochladen“ wählen.
   - Ohne ISO: wie eine [neue Installation](../install/README.md).
2. **Öffnen oder hochladen,** beides unter *Backup → RIMPERIO selbst sichern*. Hat der Assistent sie gefunden, steht sie unter *Gefunden, noch verschlossen*: Backup-Schlüssel des alten Servers eingeben, *Öffnen*. Sonst unter *Sicherung von einem anderen Server* die Datei wählen, so wie sie am Ort liegt (`.zip.rimpbak` oder `.zip`, höchstens 1,5 GB, Teile vorher [zusammensetzen](#ohne-rimperio)). Bei `.rimpbak` den Backup-Schlüssel des **alten** Servers dazu eingeben, denn der neue hat einen eigenen (oder den eigenen Schlüssel des Auftrags). RIMPERIO öffnet sie damit und legt sie mit dem Schlüssel des neuen Servers verschlüsselt ab.
3. **Zurückspielen**, Modus *Ersetzen*. Das Passwortfeld bleibt bei `.rimpbak` leer. Bei einer `.zip` (aus Aufträgen ohne „Verschlüsseln“ oder von Hand angelegt) gehört der Backup-Schlüssel des alten Servers hinein oder das eigene Passwort. Mit den Teilen des Wiederherstellungsschlüssels kommt auf Wunsch der ganze Tresor mit.
4. **Neu anmelden**, mit Konto und Passwort des alten Servers.
5. **Meldet RIMPERIO „Schlüssel fehlt, bitte hinterlegen“?** Dann den `secret_key` des alten Servers eintragen. Bis dahin schlagen auch neue Sicherungen fehl. Die Datei vom alten Server liegt hier als `secret_key.alt`:

   ```bash
   cd /opt/rimperio
   sudo cp -p secrets/secret_key secrets/secret_key.neu
   sudo cat secret_key.alt | sudo tee secrets/secret_key > /dev/null
   sudo docker compose restart backend
   ```

   Unter *Integrationen → Vaultwarden* darf danach nichts mehr als „Nicht lesbar“ stehen.
6. **Alten Server ausgeschaltet lassen.** Sonst sichern beide an dieselben Orte und löschen dort nach ihrer Aufbewahrung.

Gut zu wissen:

- Ab jetzt gilt wieder der Backup-Schlüssel des alten Servers. Orte, Aufträge und Verlauf sind zurück, ältere Sicherungen lassen sich direkt herunterladen. Der Lauf, aus dem du wiederherstellst, steht dort als abgebrochen; das ist normal.
- Logdaten kommen nur zurück, wenn der Bereich im Auftrag angehakt war.
- Nicht dabei sind die Sicherungen der [Handys](#mobilgerät) und eigene App-Dateien.

*Geprüft: Auftrag mit und ohne „Verschlüsseln“, Datei vom Ort hochladen und zurückspielen, auch mit dem Schlüssel eines anderen Servers (die CI prüft das bei jeder Änderung); Anmelden mit dem alten Konto und Eintragen des `secret_key` mit 0.82.0 zwischen zwei Servern ohne OpenBao. Suche und Übernahme des ISO-Assistenten mit einem Datenträger-Abbild. Nicht geprüft: eine Installation vom ISO mit echtem USB-Datenträger, SMB oder NFS und der ganze Tresor in diesem Ablauf.*

---

## Ordner von einem Rechner

Die Sicherung ist ein `tar.gz`. RIMPERIO spielt es nicht selbst zurück, du entpackst es auf dem Rechner.

### Linux und Raspberry Pi

Im Archiv fehlt der erste Schrägstrich: Aus `/etc/pihole` wird `etc/pihole`. Erst ansehen und in einen leeren Ordner entpacken:

```bash
tar -tzf DATEI.tar.gz | head
sudo mkdir -p /root/restore
sudo tar -xzpf DATEI.tar.gz -C /root/restore etc/pihole
```

Passt alles, an den alten Platz. Vorher den Dienst anhalten, danach wieder starten:

```bash
sudo tar -xzpf DATEI.tar.gz -C / etc/pihole
```

- Das **überschreibt** gleichnamige Dateien. Neuere, die nicht im Archiv sind, bleiben liegen.
- **Neu aufgesetzter Rechner:** `tar` ordnet nach dem Namen des Kontos zu. Gibt es das Konto noch nicht, bleibt die alte Nummer stehen. Also erst das Programm installieren, dann entpacken und den Besitzer mit `ls -l` prüfen.

### Windows

Gepackt wird mit `tar.exe`. In einer PowerShell als Administrator:

```powershell
tar.exe -tzf DATEI.tar.gz
mkdir C:\restore
tar.exe -xzf DATEI.tar.gz -C C:\restore
```

- Im Archiv fehlt der Laufwerksbuchstabe: Aus `C:\Daten\Büro` wird `Daten/Büro`. Von dort an den alten Platz kopieren.
- Hat ein Auftrag gleichnamige Ordner auf **zwei Laufwerken** (`C:\Daten` und `D:\Daten`), landen beide im selben Ordner; bei gleichnamigen Dateien bleibt nur die vom zuletzt gepackten Laufwerk übrig.
- Windows-Berechtigungen sind nicht dabei. Die Dateien erben die des Zielordners.

### Was nicht dabei ist

- Dateien, die der Agent nicht lesen durfte. Sie werden übersprungen, der Lauf meldet trotzdem Erfolg.
- ACLs und erweiterte Attribute.
- **Datenbanken im laufenden Betrieb** sind so nicht verlässlich. Dafür regelmäßig einen Dump schreiben und den Dump sichern.

*Geprüft unter Ubuntu 24.04 mit dem echten Skript des Agents: Inhalt, Rechte, Besitzer und Verweise sind gleich. Windows: Packen und Entpacken mit `tar.exe` wie beschrieben, auch mit Umlauten und zwei Laufwerken. Die CI prüft beides bei jeder Änderung.*

---

## Synology-Konfiguration (.dss)

> **Das sind nur Einstellungen, keine Dateien aus den Freigaben.** Dateien kommen aus [Hyper Backup](#hyper-backup).

1. Die `.dss` [holen](#die-datei-holen).
2. **DSM 7:** *Systemsteuerung → Aktualisieren & Wiederherst. → Konfigurationssicherung*, unter *DSM-Konfigurationen wiederherstellen* auf *Wiederherstellen*. **DSM 6.2:** *Systemsteuerung → Aktualisieren & Wiederherst. → Konfiguration wiederherstellen*.
3. *Durchsuchen*, Datei wählen, dann die Einstellungen anhaken.
4. *Nicht übereinstimmende Einstellungen überschreiben* nur anhaken, wenn der alte Stand den jetzigen ersetzen soll.
5. Bestätigen. DSM hält währenddessen alle Dienste an.

Enthalten sind unter anderem Benutzer, Gruppen, Freigaben, Dateidienste und der Aufgabenplaner. **Nicht** enthalten sind
Hyper-Backup-Aufgaben. Das Kennwort des Kontos, mit dem du wiederherstellst, bleibt unter DSM 7 das aktuelle.

*Nach der Anleitung von Synology ([DSM 7](https://kb.synology.com/de-de/DSM/help/DSM/AdminCenter/system_configbackup?version=7), [DSM 6.2](https://kb.synology.com/de-de/DSM/help/DSM/AdminCenter/system_configbackup?version=6)), nicht an einem NAS durchgespielt.*

---

## Hyper Backup

RIMPERIO stößt die Aufgabe nur an. Zurück geht es in Hyper Backup auf dem NAS. Ist die Aufgabe verschlüsselt, brauchst du ihr
Kennwort oder ihren Verschlüsselungsschlüssel. **RIMPERIO kennt beides nicht.**

**Einzelne Dateien:** links die Aufgabe wählen, *Backup Explorer* öffnen, Version auf der Zeitleiste wählen, Dateien markieren,
*Wiederherstellen*. Mit *Kopieren nach…* oder *Herunterladen* gehen die Berechtigungen verloren.

**Alles:** oben links *Wiederherstellen → Daten*, die Aufgabe wählen und dem Assistenten folgen. Systemkonfiguration und
Anwendungen kommen nur auf diesem Weg zurück.

**Das alte NAS ist weg:**

1. Auf dem neuen NAS Hyper Backup installieren.
2. *Wiederherstellen → Daten → Aus vorhandenen Repositorys wiederherstellen*, das Sicherungsziel wählen.
3. Kennwort oder Schlüssel eingeben und dem Assistenten folgen.

**Gar kein NAS zur Hand:** [Hyper Backup Explorer](https://kb.synology.com/de-de/DSM/help/HyperBackupExplorer/hyperbackupexplorer)
(Windows, Mac, Ubuntu, Fedora) öffnet die Sicherung am Rechner: *Lokale Sicherung durchsuchen*, dann die Datei
`SynologyHyperBackup.bkpi` am Sicherungsziel. Dateien mit *Kopieren nach* herausholen.

*Nach der [Anleitung von Synology](https://kb.synology.com/de-de/DSM/help/HyperBackup/restore), nicht an einem NAS durchgespielt.*

---

## FRITZ!Box

Die `.export` [holen](#die-datei-holen), in der Box *System → Sicherung → Wiederherstellen* und das Kennwort der Sicherung
eingeben. Die Box verlangt meist eine Bestätigung vor Ort. Einzelheiten: [FRITZ!Box](../rmm/fritzbox.md#konfigurationssicherung).

*In dieser Anleitung nicht durchgespielt.*

## Proxmox-VM oder -Container

- **Mit Ort:** Datei [holen](#die-datei-holen), auf den Knoten nach `/var/lib/vz/dump/` kopieren, in Proxmox wiederherstellen. Den Dateinamen nicht ändern, nur `.rimpbak` entfällt.
- **Ohne Ort:** Die Sicherung liegt nur auf dem Speicher in Proxmox und wird dort wiederhergestellt.

Einzelheiten: [Proxmox-VMs in die Cloud sichern](jobs.md#proxmox-vms-in-die-cloud-sichern).

*In dieser Anleitung nicht durchgespielt.*

## Mobilgerät

*Backup → Verlauf & Wiederherstellen → Zurückholen …* und das Gerät wählen, auch ein neues (in der App: *Backup → Verlauf*, Lauf antippen,
*Auf den Server zurückholen*). Das legt alles aus der Sicherung wieder auf den Server. Aufs Handy kommt es danach unter *Sicherungen*,
einzeln oder mit *Auf ein anderes Handy übertragen*.

Ohne RIMPERIO: Die [entschlüsselte Datei](#die-datei-holen) ist ein normales ZIP.

| Ordner | Inhalt |
|---|---|
| `bilder/` | alle Dateien mit ihren Ordnern |
| `apps/` | je App die Installationsdateien (`.apk`) und ihre Dateien als `dateien.zip` |
| `daten/kontakte.vcf` | Kontakte, am Handy in der App *Kontakte* importieren |
| `daten/kalender/*.ics` | Termine, je Kalender eine Datei, etwa für Google Kalender oder Outlook |
| `daten/hintergrundbild.zip` | das Hintergrundbild |

Einzelheiten: [Sicherungen der Handys](../mdm/README.md#sicherungen-family).

*In dieser Anleitung nicht durchgespielt.*

## Datenbankserver

Die nächtlichen Sicherungen liegen auf der VM selbst: `rimperio-db backups <name>`, dann
`rimperio-db restore <name> <Datei> --confirm <name>`. Ist die VM weg, hilft nur ein Backup-Auftrag für diesen Ordner, zurück
wie bei [Ordnern](#ordner-von-einem-rechner). Einzelheiten: [Datenbankserver](../dbserver/README.md#sicherung).

*Zurückspielen auf derselben VM prüft die CI. Nicht geprüft: der Weg über eine neue VM.*

---

## Probe-Restore

*Prüfen* im Verlauf zeigt nur, dass sich die Datei holen, entschlüsseln und lesen lässt. Es zeigt **nicht**, dass du mit deinen
abgelegten Schlüsseln einen neuen Server hinbekommst.

**Zweimal im Jahr:** RIMPERIO auf einer leeren VM [wiederherstellen](#auf-einem-neuen-server), nur mit dem, was offline liegt.
Die VM dabei vom Netz der Backup-Orte trennen und danach löschen. Sonst startet sie die Aufträge des echten Servers.
