# STRATO HiDrive als Backup-Ort

*Backup → Orte → Ort anlegen → Art „STRATO HiDrive“* – Sicherungen verschlüsselt in den
HiDrive-Speicher von STRATO (Rechenzentren in Deutschland).

← [Backup-Bereich](jobs.md) · [Alle Dokumente](../README.md)

---

## Kurz

| | |
|---|---|
| **Wege** | WebDAV (`webdav.hidrive.strato.com`, jeder Tarif) oder SFTP (`sftp.hidrive.strato.com`, nur mit Protokoll-Paket) |
| **Anmeldung** | HiDrive-Benutzername (**klein geschrieben**) und Passwort |
| **Ordner** | relativ zum eigenen Bereich `/users/<benutzer>` – mit `/` am Anfang ab der HiDrive-Wurzel |
| **Übertragung** | in Teilen (256 MB), 4 Verbindungen gleichzeitig, nur IPv4, Wiederholung je Teil |
| **Zeitfenster** | auf Wunsch nur nachts; was nicht fertig wird, geht im nächsten Fenster weiter |
| **Verschlüsselung** | wie jeder Ort: AES-256-GCM durch RIMPERIO, bevor etwas das Haus verlässt |
| **Proxmox-VMs** | Auftrag Art *Proxmox-VM/-Container*, unter *Wohin* HiDrive anhaken – siehe [Proxmox-VMs in die Cloud sichern](jobs.md#proxmox-vms-in-die-cloud-sichern) |

## Das Problem: die Schreibgeschwindigkeit

HiDrive ist über das Internet angebunden. Eine einzelne Verbindung erreicht wegen der Latenz oft nur
einen Bruchteil der Upload-Leitung; eine Sicherung von mehreren hundert GB dauert so schnell länger als
eine Nacht. Bricht eine lange Übertragung kurz vor Schluss ab, fängt ein einfaches Skript wieder bei
null an.

RIMPERIO geht deshalb anders vor:

1. **Erst fertig machen, dann übertragen.** Die Sicherung wird vollständig erstellt, verschlüsselt und
   unter `/backups/staging` auf dem RIMPERIO-Server bereitgelegt.
2. **In Teilen.** Die Datei geht als `<name>.part001`, `.part002` … an HiDrive. Jeder fertige Teil
   wird im Lauf vermerkt.
3. **Parallel.** Mehrere Teile laufen gleichzeitig über eigene Verbindungen (Vorgabe 4, wie
   `rclone --transfers=4`) – das gleicht die Latenz aus.
4. **Nur im Fenster.** Mit „nur in einem Zeitfenster übertragen“ (z. B. 22:00–06:00) startet nach
   Fensterende kein neuer Teil. Der Lauf steht auf **pausiert – nächstes Fenster**; im nächsten
   Fenster macht RIMPERIO beim ersten fehlenden Teil weiter. Schritt für Schritt, so viele Nächte wie
   nötig.
5. **Robust.** Ein Teil, der scheitert, wird nach 15 s und nach 60 s noch einmal versucht. Klappt es
   dann immer noch nicht, wartet der Lauf aufs nächste Fenster. Erst nach drei Fenstern hintereinander
   ohne einen einzigen neuen Teil gilt der Lauf als fehlgeschlagen.
6. **Neustart egal.** Wird RIMPERIO mitten in der Übertragung neu gestartet (Update), geht es beim
   nächsten Takt an derselben Stelle weiter.

Im Verlauf steht je Lauf „12 / 40 Teile am Ort“ und im Protokoll die erreichte Geschwindigkeit
(z. B. `24/40 Teile am Ort · 6.3 MB/s`).

> **Platz auf dem RIMPERIO-Server:** Bis eine Sicherung ganz bei HiDrive liegt, belegt sie ihre volle
> Größe unter `/backups/staging`. Für große Rechner- oder Proxmox-Sicherungen genug Platz einplanen.

## Einrichten

### 1. HiDrive vorbereiten (im Browser)

1. Unter **my.hidrive.com** mit dem **Administrator-Konto** anmelden.
2. Links **Verwaltung → Nutzer** öffnen. Am besten gibt es einen eigenen Nutzer nur für die Sicherungen
   (z. B. „Backup“); neue Nutzer gibt es dort über *Jetzt bestellen*.
3. Beim Nutzer rechts auf den **Stift** klicken. Es öffnet sich die Seite des Nutzers:
   - **Nutzerdaten → Benutzername** – genau diesen Namen in RIMPERIO eintragen (z. B. `backup-homelab`),
     **nicht** die E-Mail-Adresse und nicht den Anzeigenamen („Vor- und Zuname“).
   - **Zugriffsrechte und Protokolle** – rechts auf den **Stift**, dann mindestens **WebDAV** und
     **FTPS / SFTP** anhaken und speichern. Ohne diese Haken lässt HiDrive den Nutzer zwar anmelden,
     aber nicht an seine Dateien – RIMPERIO meldet dann „Der eigene Bereich … ist nicht erreichbar“ bzw.
     „Server beendet SFTP sofort“.
   - Unter **Servernamen und URLs** stehen die Adressen (`webdav.hidrive.strato.com`,
     `sftp.hidrive.strato.com`) – eintragen muss man sie nicht, RIMPERIO kennt sie.

Fehlt FTPS / SFTP in der Liste, ist es im Tarif nicht enthalten (Protokoll-Paket). WebDAV reicht – der
Assistent nimmt dann automatisch WebDAV.

### 2. Ort in RIMPERIO anlegen – der Assistent macht den Rest

*Backup → Orte → Ort anlegen → Art „STRATO HiDrive (Benutzer + Passwort)“*

1. **HiDrive-Benutzer** und **Passwort** eintragen (Groß-/Kleinschreibung egal – RIMPERIO schreibt klein).
2. Auf Wunsch **nur nachts übertragen** (Vorgabe 22:00–06:00).
3. **Automatisch einrichten** drücken.

RIMPERIO probiert dann selbst:

- **WebDAV** und, wenn das nicht geht, **SFTP**,
- sucht den eigenen Bereich `/users/<benutzer>` und legt darin den Ordner `rimperio` an,
- schreibt eine Testdatei, liest sie zurück und löscht sie,
- speichert den Ort mit dem Weg, der funktioniert hat.

Jeder Schritt steht mit ✓ oder ✗ im Fenster. Geht kein Weg, steht darunter **„Noch zu tun“** – genau das
eine, was nur in HiDrive selbst geht (meist: WebDAV für den Nutzer freigeben, siehe Schritt 1.3 –
das kann RIMPERIO nicht selbst, weil nur der HiDrive-Administrator Protokolle freigeben darf).
Danach noch einmal „Automatisch einrichten“; Benutzer und Passwort bleiben stehen.

Unter **Erweitert** lassen sich bei Bedarf der zuerst probierte Weg, der Ordner, die Zahl der
Verbindungen (Vorgabe 4) und die Teilgröße (256 MB) ändern – nötig ist das nicht.

Den Zeitplan des Auftrags so legen, dass die Sicherung kurz vor Fensterbeginn fertig ist (z. B. Auftrag
21:30, Fenster ab 22:00).

RIMPERIO legt fehlende Ordner selbst an und sucht dabei von unten nach oben: HiDrive zeigt `/users`
normalen Benutzern nicht und meldet einen fehlenden Ordner teils als „Zugriff verweigert“ (403) statt
„nicht gefunden“.

> **Nicht verwechseln:** *Cloud-Speicher (S3) → STRATO HiDrive S3* ist ein **eigenes Produkt** mit Bucket,
> Access Key und Secret Key. Für das normale HiDrive mit Benutzer und Passwort immer die Art
> „STRATO HiDrive“ nehmen – das Formular bietet bei HiDrive S3 einen Knopf zum Wechseln.

### WebDAV oder SFTP?

| | WebDAV | SFTP |
|---|---|---|
| Tarif | jeder | Protokoll-Paket bzw. Advanced/Premium |
| Grenze je Datei | 4 GB – kein Problem, RIMPERIO teilt ohnehin (höchstens 3 GB je Teil) | keine |
| Tempo | ähnlich; beide profitieren von mehreren Verbindungen | ähnlich |

### HiDrive S3

Für den Objektspeicher **HiDrive S3** (eigenes Produkt) die Art **Cloud-Speicher (S3)** wählen,
Anbieter *STRATO HiDrive S3*: Endpunkt `https://s3.hidrive.strato.com`, Region `eu-central-1`,
Pfad-Adressierung an. Bucket und Schlüssel kommen aus der HiDrive-S3-Verwaltung.

## Fehlersuche

| Meldung | Ursache / Lösung |
|---|---|
| `HiDrive: … (HTTP 401) – Anmeldung abgelehnt` | Benutzer oder Passwort falsch; Benutzer klein geschrieben? |
| `SFTP: Anmeldung abgelehnt` | Benutzername (*Verwaltung → Nutzer → Stift → Nutzerdaten → Benutzername*, nicht die E-Mail-Adresse) oder Passwort falsch |
| `SFTP: Anmeldung klappt, aber der Server beendet SFTP sofort` (früher `EOF during negotiation`) | Passwort stimmt, aber SFTP ist für den Nutzer nicht freigegeben: *Verwaltung → Nutzer → Stift → Zugriffsrechte und Protokolle → Stift → FTPS / SFTP* anhaken |
| `Einen Bereich /users/… gibt es für diese Anmeldung nicht; sichtbar unter /users: …` | Der Benutzername im Ort passt nicht zum eigenen Bereich. RIMPERIO zeigt, welche Ordner unter `/users` sichtbar sind – den passenden Namen (klein) eintragen, z. B. `backup-homelab2026` statt `backup-homelab` |
| `Der eigene Bereich /users/… ist für diese Anmeldung nicht erreichbar` | WebDAV ist für den Nutzer nicht freigegeben (*Verwaltung → Nutzer → Stift → Zugriffsrechte und Protokolle → Stift → WebDAV*) oder der Benutzername ist ein anderer |
| `HTTP 403 – Zugriff verweigert` | Der Benutzer darf in den Ordner nicht schreiben (Ordnerfreigabe) – anderen Ordner im eigenen Bereich wählen |
| `keine Verbindung … timed out` | IPv6-Problem (Haken „nur IPv4“), Firewall lässt 443 bzw. 22 nach außen nicht durch |
| `HTTP 507 – Kein Platz mehr am Ort` | HiDrive voll – Aufbewahrung im Auftrag verkleinern oder Speicher erweitern |
| Lauf bleibt „pausiert“ | Fenster ist gerade zu; im Protokoll steht, wie viele Teile schon am Ort sind |
| `Die bereitgelegte Datei fehlt` | `/backups/staging` wurde geleert (z. B. Volume neu angelegt) – Lauf abbrechen, Auftrag neu starten |

## Ohne RIMPERIO zurückholen

Teile herunterladen (HiDrive-Weboberfläche, WebDAV-Laufwerk oder `rclone`), zusammensetzen und
entschlüsseln:

```bash
ls -v Server-taeglich-20261214-213000.zip.rimpbak.part* | xargs -d '\n' cat > Server-taeglich-20261214-213000.zip.rimpbak
python3 rimperio-decrypt.py Server-taeglich-20261214-213000.zip.rimpbak
```

Das Passwort steht in Vaultwarden („RIMPERIO · Backup-Schlüssel“), das Skript unter
[`docs/backup/rimperio-decrypt.py`](rimperio-decrypt.py) – siehe
[Ohne RIMPERIO entschlüsseln](jobs.md#ohne-rimperio-entschlüsseln).
