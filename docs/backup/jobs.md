# Backup-Bereich: Aufträge, Orte, Verlauf

*Backup* im linken Menü – ein eigener Bereich: **was** gesichert wird (Aufträge), **wohin** (Orte)
und was dabei herauskam (Verlauf & Wiederherstellen). Die Sicherung von RIMPERIO selbst vor
Eingriffen steht weiter unter [Sicherung](README.md) und ist dort mit dabei.

← [Sicherung](README.md) · [Alle Dokumente](../README.md)

---

## Orte – wohin

| Art | Wofür |
|---|---|
| **SMB-Freigabe** | NAS (Synology, QNAP, TrueNAS) oder Windows-Server. SMB2/3. Für ein verbundenes NAS lässt sich die Adresse übernehmen |
| **STRATO HiDrive** | Cloud-Speicher in Deutschland, per WebDAV (jeder Tarif) oder SFTP (Protokoll-Paket). Überträgt in Teilen über mehrere Verbindungen, auf Wunsch nur nachts – siehe [STRATO HiDrive](hidrive.md) |
| **Cloud-Speicher (S3)** | AWS, Hetzner, Wasabi, Backblaze B2, IONOS, Cloudflare R2, STRATO HiDrive S3, MinIO |
| **SharePoint, OneDrive for Business** | Microsoft 365: Assistent legt eine eigene Entra-App mit Logo an; Website, Bibliothek und Ordner wählen oder anlegen; am Ende Schreibrecht nur auf diesen Ort – siehe [Cloud-Orte](cloud.md) |
| **OneDrive (privat)** | privates Microsoft-Konto; die App dafür legt der Assistent in Entra an – siehe [Cloud-Orte](cloud.md) |
| **Google Drive** | Google-Konto (eigener OAuth-Client) oder geteilte Ablage in Google Workspace (Dienstkonto) – siehe [Cloud-Orte](cloud.md) |
| **Dropbox** | eigener App-Key, auch Team-Bereich – siehe [Cloud-Orte](cloud.md) |
| **WebDAV** | Nextcloud, ownCloud, Synology WebDAV und andere |
| **SFTP** | jeder Linux-Server, viele NAS, Hetzner Storage Box |
| **FTPS / FTP** | wenn nichts anderes geht (FTP unverschlüsselt) |
| **Ordner am RIMPERIO-Server** | nur noch Altbestand: lässt sich lesen und herunterladen, neue Sicherungen gehen an einen Ort außerhalb |

Beim Speichern wird jeder Ort **geprüft**: Testdatei schreiben, zurücklesen, vergleichen, löschen.
Zugangsdaten liegen in [Vaultwarden](../integrations/README.md#vaultwarden-zugangsdaten), sonst lokal
verschlüsselt. Je Auftrag entsteht am Ort ein Unterordner `0007-<Name>/`.

### Übertragung in Teilen und Zeitfenster

Für Orte im Internet (HiDrive immer, WebDAV und SFTP auf Wunsch) geht eine große Sicherung **in
Teilen** an den Ort (Vorgabe 256 MB je Teil, `<datei>.part001`, `.part002` …):

* **mehrere Verbindungen gleichzeitig** (HiDrive: 4) – das gleicht die Latenz aus, eine einzelne
  Verbindung schafft zu Cloud-Speichern oft nur einen Bruchteil der Leitung;
* **Wiederholung je Teil** – ein kurzer Aussetzer kostet einen Teil, nicht den ganzen Lauf;
* **Zeitfenster** (z. B. 22:00–06:00): nach Fensterende beginnt kein neuer Teil mehr. Der Lauf steht
  dann auf **„pausiert – nächstes Fenster“** und macht im nächsten Fenster beim ersten fehlenden Teil
  weiter – Schritt für Schritt, auch über mehrere Nächte. Bis dahin liegt die verschlüsselte Datei
  unter `/backups/staging` auf dem RIMPERIO-Server bereit. Kleine Sicherungen (bis eine Teilgröße,
  etwa NAS- und FRITZ!Box-Konfigurationen) gehen auf Wunsch sofort.
* Solange ein Lauf noch übertragen wird, startet derselbe Auftrag nicht neu. Scheitert die Übertragung
  in drei Fenstern nacheinander ohne jeden Fortschritt, ist der Lauf fehlgeschlagen.
* Beim Zurückholen setzt RIMPERIO die Teile wieder zusammen und prüft die Prüfsumme. Von Hand:
  `cat datei.rimpbak.part* > datei.rimpbak` (Linux) bzw. `copy /b datei.rimpbak.part001+datei.rimpbak.part002 datei.rimpbak` (Windows).

**Synology als Ort:** *Systemsteuerung → Freigegebener Ordner* → z. B. `Backup` anlegen, einen eigenen
Benutzer mit Lese-/Schreibrecht nur auf diesen Ordner, SMB (*Dateidienste*) an. In RIMPERIO:
Art SMB, Server = IP des NAS, Freigabe `Backup`, Unterordner `rimperio`.

## Aufträge – was und wann

| Art | Was passiert | Verschlüsselt |
|---|---|:-:|
| **RIMPERIO-Server** | Sicherung der gewählten Bereiche (wie unter *Sicherung*) | ✓ |
| **Ordner auf einem Rechner** | Linux, Windows, **Raspberry Pi**: der Agent packt die Ordner als `tar.gz` und schickt sie per HTTPS an RIMPERIO; verschlüsselt wird beim Empfang | ✓ |
| **NAS-Konfiguration** | DSM-Konfiguration als `.dss` (Benutzer, Freigaben, Einstellungen) – klein, ideal vor Updates | ✓ |
| **FRITZ!Box-Konfiguration** | Konfiguration der Box als `.export` (wie *System → Sicherung*), über die Sonde; läuft automatisch vor einem FRITZ!OS-Update aus RIMPERIO. Kennwort der Datei im Tresor, siehe [FRITZ!Box](../rmm/fritzbox.md#konfigurationssicherung) | ✓ |
| **Hyper Backup auf dem NAS** | Aufgabe auf dem NAS anstoßen und das Ergebnis abwarten; Ziel und Versionen regelt Hyper Backup | (Hyper Backup) |
| **Proxmox-VM/-Container** | `vzdump` (Snapshot-Modus, zstd) auf einen Proxmox-Speicher oder PBS – **mit Ort** weiter an STRATO HiDrive, S3, NAS …, siehe [unten](#proxmox-vms-in-die-cloud-sichern) | ohne Ort: (Proxmox), mit Ort: ✓ |

**Zeitplan:** täglich zur Uhrzeit, an bestimmten Tagen, alle n Stunden oder nur von Hand (Zeitzone
Europe/Berlin). **Aufbewahrung:** siehe [unten](#aufbewahrung-was-bleibt-was-geht) – Generationen
(je Tag, Woche, Monat eine), Höchstalter, Speichergrenze; ältere Dateien werden am Ort gelöscht. **Überfällig:** ohne erfolgreichen Lauf seit dem 2,5-Fachen des Takts (täglich:
30 h, wöchentlich: 8 Tage) oder der eingestellten Stundenzahl gibt es eine Meldung.

### Aufbewahrung: was bleibt, was geht

Damit kein Ort volläuft, löscht RIMPERIO alte Sicherungen selbst – nach jedem erfolgreichen Lauf und
zusätzlich **einmal am Tag** (ab 5 Uhr). Eingestellt wird das im Auftrag unter *Aufbewahrung*, als Vorlage
oder mit eigenen Werten:

| Vorlage | behält |
|---|---|
| **Smart (Empfehlung)** – Vorgabe für neue Aufträge | die letzten 3, eine Woche täglich, vier Wochen wöchentlich, zwölf Monate monatlich |
| **Sparsam** | die letzten 2, drei Tage täglich, vier Wochen wöchentlich, drei Monate monatlich |
| **Langes Archiv** | die letzten 3, 14 Tage täglich, 8 Wochen wöchentlich, 24 Monate monatlich, 5 Jahre jährlich |
| **Einfach: die letzten 14** | nur die neuesten 14 (das bisherige Verhalten) |

Die Einzelwerte:

| Wert | Wirkung |
|---|---|
| Immer die letzten *n* | die neuesten *n* bleiben |
| Alles aus den letzten *n* Tagen | alles Jüngere bleibt (bei stündlichen Aufträgen vorsichtig wählen) |
| je Tag / Woche / Monat / Jahr eine, für *n* … | aus jedem Zeitraum bleibt die jeweils neueste – das Großvater-Vater-Sohn-Schema |
| **Höchstalter** in Tagen | harte Grenze: Älteres geht, auch wenn eine Regel oben es behalten würde |
| **Speichergrenze** in GB | harte Grenze: zusammen höchstens so viel, die ältesten gehen zuerst |

Mit *Smart* liegen für ein ganzes Jahr täglicher Sicherungen rund 23 Dateien am Ort statt 365 – und der
Stand von vor drei Monaten ist trotzdem da. **Die neueste erfolgreiche Sicherung wird nie gelöscht**, auch
nicht durch Höchstalter oder Speichergrenze: Läuft ein Auftrag wochenlang nicht, bleibt die letzte erhalten.

Beim Ändern zeigt der Auftrag sofort, wie viele Sicherungen bleiben und welche gelöscht würden (mit Grund).
Nach dem Speichern fragt RIMPERIO, ob die überzähligen gleich gelöscht werden sollen – sonst passiert das beim
nächsten Lauf bzw. nachts. Bestehende Aufträge behalten ihre bisherige Regel, bis man sie umstellt. Bei
Hyper-Backup-Aufgaben und Proxmox-Sicherungen ohne Ort regelt das Zielsystem die Aufbewahrung.

### Ein Gerät auf mehrere Orte sichern

Ein Gerät (FRITZ!Box, NAS, Rechner, RIMPERIO selbst) lässt sich auf **beliebig viele Orte** sichern –
z. B. die FRITZ!Box aufs NAS, zu STRATO HiDrive und in einen S3-Speicher:

1. *Auftrag anlegen* (oder auf der Geräteseite *Backup-Auftrag anlegen* bzw. *Weiteres Ziel hinzufügen*).
2. Unter **Wohin** alle gewünschten Orte anhaken. Orte, auf die diese Quelle schon gesichert wird, tragen
   „schon vorhanden“; vorgeschlagen ist der erste noch freie.
3. *Speichern* – RIMPERIO legt **je Ort einen Auftrag** an („FRITZ!Box – Konfiguration → HiDrive“ …).

Für einen weiteren Ort zu einem vorhandenen Auftrag: in der Liste **Kopieren** – gleiche Quelle, gleicher
Zeitplan, anderer Ort.

Warum je Ort ein eigener Auftrag: Jeder Ort hat seinen eigenen Verlauf, seine eigene Aufbewahrung und
seine eigene Übertragung. Ist ein Ort nicht erreichbar oder wartet HiDrive aufs Nachtfenster, laufen die
anderen trotzdem fertig.

**Das Gerät wird trotzdem nur einmal gefragt:** Laufen mehrere Aufträge derselben FRITZ!Box bzw.
desselben NAS (Konfiguration) nach Zeitplan, holt RIMPERIO die Datei nur einmal und legt sie an allen
Orten ab – bei der FRITZ!Box also höchstens eine Bestätigung an der Box. Abfragen werden 15 Minuten lang
übernommen; *Jetzt sichern* holt immer frisch. **Vor einem FRITZ!OS- bzw. DSM-Update** laufen alle
Aufträge des Geräts nacheinander; das Update geht weiter, sobald mindestens ein Ort die Sicherung hat.

### Rechner-Sicherungen im Detail

1. RIMPERIO legt den Lauf mit einem **Einmal-Schlüssel** an und schickt dem Agent ein kurzes Skript.
2. Der Agent packt die Ordner:
   * **Linux / Raspberry Pi:** über das Hilfsskript des Agents mit root-Rechten
     (`rimperio-helper backup-tar` – nur absolute, vorhandene Pfade, kein `..`, nur lesen). Ältere
     Installationen ohne diese Aufgabe sichern, was das Dienstkonto lesen darf – Agent neu installieren
     holt das Hilfsskript nach.
   * **Windows:** `tar.exe` (ab Windows 10) als SYSTEM, Upload mit `curl.exe`.
3. Der Strom geht per HTTPS an `PUT /api/backup-upload/<Lauf>` mit dem Einmal-Schlüssel. Der Server
   verschlüsselt beim Empfang und legt die Datei am Ort ab. **Der Rechner bekommt nie Zugang zum Ort.**
   Ein zweiter Upload mit demselben Schlüssel wird abgelehnt.
4. Ist der Rechner offline, wartet der Lauf bis zu 12 Stunden auf ihn.

### Proxmox-VMs in die Cloud sichern

Eine VM oder ein Container auf Proxmox VE lässt sich wie jedes andere Gerät an einen **Ort** sichern –
z. B. zu **STRATO HiDrive**, in einen S3-Speicher oder aufs NAS, auch auf mehrere Orte zugleich:

1. *Backup → Aufträge → Auftrag anlegen*, Art **Proxmox-VM/-Container**.
2. Proxmox-Host und VM/Container wählen. *Speicher in Proxmox* leer lassen (dann `local` bzw. der erste
   Datei-Speicher des Knotens) oder einen Datei-Speicher nennen (Verzeichnis, NFS, CIFS).
3. Unter **Wohin** den Ort anhaken (z. B. *HiDrive*). Kein Ort angehakt = wie bisher, die Sicherung bleibt
   nur auf dem Proxmox-Speicher.
4. Verschlüsselung, Zeitplan und Aufbewahrung wie bei den anderen Aufträgen.

So läuft ein Lauf:

1. Proxmox legt die Sicherung mit `vzdump` auf dem Speicher ab (Proxmox-Task, Ergebnis wird geprüft).
2. Über die Knoten-Shell startet RIMPERIO auf dem Knoten einen Upload (`curl`, losgelöst im Hintergrund):
   Die Datei geht per HTTPS mit einem **Einmal-Schlüssel** an `PUT /api/backup-upload/<Lauf>` – wie bei
   Rechner-Sicherungen. **Proxmox bekommt nie Zugang zum Ort.**
3. RIMPERIO prüft die Größe gegen Proxmox, verschlüsselt beim Empfang und bringt die Datei an den Ort
   (bei HiDrive in Teilen und im Nachtfenster, siehe oben). Der Dateiname bleibt der von vzdump
   (`vzdump-qemu-100-….vma.zst` + `.rimpbak`).
4. Ist die Sicherung am Ort, löscht RIMPERIO die Kopie in Proxmox – außer *Kopie zusätzlich in Proxmox
   behalten* ist an. Scheitert der Lauf, bleibt sie in Proxmox liegen.

**Voraussetzungen:**

* Der Zugang zu Proxmox braucht **Shell-Rechte** auf dem Knoten (`root@pam` per Passwort bzw. ein Token mit
  `Sys.Console`) und `VM.Backup`, `Datastore.AllocateSpace` auf dem Speicher.
* Der Speicher legt **Dateien** ab – Proxmox Backup Server (PBS) geht dafür nicht.
* Der Knoten erreicht RIMPERIO unter der **öffentlichen Adresse** (*Einstellungen → HTTPS*); ohne sie nimmt
  RIMPERIO seine Adresse im Netz des Knotens und prüft das Zertifikat nicht. Vertraut der Knoten einem
  selbstsignierten Zertifikat nicht (Fehler `curl 60`), im Auftrag *Zertifikat von RIMPERIO nicht prüfen*
  einschalten.
* Auf RIMPERIO ist kurzzeitig Platz für eine ganze Sicherung nötig (`/backups`).

**Zurückspielen:** Im *Verlauf* die Sicherung herunterladen (RIMPERIO entschlüsselt dabei), die Datei
nach `/var/lib/vz/dump/` auf den Knoten kopieren und in Proxmox unter *Speicher local → Backups →
Wiederherstellen* bzw. mit `qmrestore` / `pct restore` zurückspielen.

**Fehlersuche:** Der Lauf nennt den Rückgabewert von `curl` mit Hinweis – `7` = Knoten erreicht RIMPERIO
nicht (Firewall, Adresse), `60` = Zertifikat, `22` = RIMPERIO hat den Upload abgelehnt (Grund steht im Lauf).
RIMPERIO sieht alle fünf Minuten auf dem Knoten nach; kommt nach 12 Stunden nichts an, ist der Lauf
fehlgeschlagen.

## Verschlüsselung

Alles, was RIMPERIO selbst ablegt, ist mit **AES-256-GCM** verschlüsselt (je Auftrag abschaltbar).
Format `RIMPBAK1`, Dateiendung `.rimpbak`, als Strom in Blöcken zu 1 MB:

```
"RIMPBAK1" | u32 Länge | Kopf (JSON: Verfahren, Salt, Runden, Inhalt, Auftrag, Zeitpunkt)
je Block:  u32 Länge | AES-256-GCM(Block)
           Nonce = Kopf.nonce (8 Byte) | Blocknummer
           AAD   = SHA-256(Kopf)[:16] | Blocknummer | letzter Block ja/nein
Schlüssel = PBKDF2-HMAC-SHA256(Passwort, Salt, Kopf.iter Runden)   – neu 600 000, früher 310 000
```

Vertauschte, veränderte oder abgeschnittene Blöcke fallen beim Entschlüsseln auf. Zusätzlich steht die
SHA-256 der gespeicherten Datei im Lauf und wird vor jedem Zurückholen verglichen.

Das **Passwort** erzeugt RIMPERIO beim ersten verschlüsselten Auftrag zufällig und legt es als
**„RIMPERIO · Backup-Schlüssel“** in Vaultwarden ab (oder lokal verschlüsselt). Je Auftrag geht auch ein
eigener Schlüssel. **Diesen Eintrag nie löschen** – ohne ihn sind die Sicherungen verloren.

### Ohne RIMPERIO entschlüsseln

```bash
pip install cryptography
python3 rimperio-decrypt.py RIMPERIO-taeglich-20261126-023000.zip.rimpbak
# Passwort: aus Vaultwarden, „RIMPERIO · Backup-Schlüssel“
python3 rimperio-decrypt.py DATEI.rimpbak --info     # nur den Kopf zeigen, ohne Passwort
```

Das Skript liegt unter [`docs/backup/rimperio-decrypt.py`](rimperio-decrypt.py) und braucht nur Python 3.

## Verlauf & Wiederherstellen

Jeder Lauf mit Zeitpunkt, Dauer, Ort, Größe (verschlüsselt und Inhalt), Prüfsumme und Protokoll.

| Knopf | |
|---|---|
| **Herunterladen** | holt die Datei vom Ort, prüft die Prüfsumme, entschlüsselt – im Browser kommt das Original (`.zip`, `.tar.gz`, `.dss`) |
| **.rimpbak** | die Datei so, wie sie am Ort liegt |
| **Prüfen** | Probe-Wiederherstellung: holen, Prüfsumme, entschlüsseln, Archiv lesen (Einträge zählen) – ersetzt nichts |
| **Zurückspielen …** | nur RIMPERIO-Sicherungen: entschlüsselt unter *Sicherung* bereitlegen, dort Bereiche wählen und zurückspielen |
| **Löschen** | Datei am Ort löschen |
| **Abbrechen** | nur pausierte Läufe: Übertragung abbrechen, schon übertragene Teile am Ort und die bereitgelegte Datei löschen |

## Meldungen

*Einstellungen → Benachrichtigungen* (und App): **Sicherung fehlgeschlagen**, **Sicherung überfällig**
(beide ab Werk an), **Sicherung erledigt** (ab Werk aus).

## API

| Methode | Pfad | |
|---|---|---|
| GET | `/api/backups/overview` | Kennzahlen, Schlüssel, Arten |
| GET/POST/PUT/DELETE | `/api/backups/targets[/{id}]` | Orte (`password` leer = unverändert) |
| POST | `/api/backups/targets/{id}/test` | schreiben, lesen, löschen |
| POST | `/api/backups/hidrive/setup` | HiDrive-Assistent: `username`, `password` (leer + `target_id` = hinterlegtes), `name`, `path`, `options` – probiert WebDAV und SFTP, legt den Ordner an, testet und speichert den Ort nur, wenn ein Weg geht; Antwort mit `steps`, `protocol` bzw. `todo` |
| POST/GET | `/api/backups/cloud/…` | Assistent für SharePoint, OneDrive, Google Drive, Dropbox – siehe [Cloud-Orte](cloud.md#api) |
| | | Orte `hidrive`/`webdav`/`sftp`: `options` mit `window`, `window_start`, `window_end`, `streams`, `part_mb`, `small_now`; HiDrive zusätzlich `protocol` (`webdav`/`sftp`) und `ipv4` |
| GET/POST/PUT/DELETE | `/api/backups/jobs[/{id}]` | Aufträge (`?delete_files=true` löscht auch die Dateien) |
| POST | `/api/backups/jobs` mit `target_ids: [1, 2, 3]` | ein Auftrag je Ort (Name „… → Ort“), Antwort ist dann eine Liste |
| | | Art `pve` mit `target_id`/`target_ids`: vzdump, dann an den Ort (ohne Ort: bleibt in Proxmox); `source`: `host_id`, `node`, `vmid`, `guest_type`, `storage`, `keep_on_pve`, `insecure` |
| | | `keep_last`, `keep_days` und `retention`: `daily`, `weekly`, `monthly`, `yearly`, `max_days`, `max_gb` (fehlt `retention` beim Ändern, bleibt sie; beim Anlegen ohne Angabe: *Smart*) |
| GET | `/api/backups/retention/presets` | Vorlagen der Aufbewahrung |
| POST | `/api/backups/jobs/{id}/retention/preview` | was eine (geänderte) Aufbewahrung jetzt behält bzw. löscht – ohne zu löschen |
| POST | `/api/backups/jobs/{id}/retention/apply` | jetzt aufräumen |
| POST | `/api/backups/jobs/{id}/run` | jetzt sichern |
| GET | `/api/backups/runs?job_id=` | Verlauf (Status `paused`: Teil-Übertragung wartet auf das nächste Fenster, `detail.parts_done`/`parts_total`) |
| GET | `/api/backups/runs/{id}/download?decrypt=true` | Kopf `Authorization` oder `?token=` (Ticket `backup-download`) |
| POST | `/api/backups/runs/{id}/verify` | Probe-Wiederherstellung |
| POST | `/api/backups/runs/{id}/to-restore` | RIMPERIO-Sicherung unter *Sicherung* bereitlegen |
| PUT | `/api/backup-upload/{run}` | Upload des Agents bzw. des Proxmox-Knotens (Kopf `X-Upload-Token`, einmalig) |
