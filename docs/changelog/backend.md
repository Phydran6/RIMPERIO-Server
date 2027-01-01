# Changelog — Backend

FastAPI-API (`backend/`). Versionsformat: [Semantic Versioning](README.md#versionsschema) ab `0.0.1`, davor `YYYY.MM.DD.HH.MM.SS`.

## 0.100.0 — Releases mit dem Passkey freigeben

### Added
- `releaseapprove.py`: eigener Passkey für Freigaben (ES256, Prüfung der Person Pflicht), Release prüfen und Manifest bauen, Freigabe an den Host (`/api/updates/release/…`).
- `provenance.py`: Herkunftsnachweis (GitHub Attestation) gegen das fest hinterlegte Fulcio-Zertifikat.
- Host-Helfer: `release.approve`, `release.approvals`, Unterbefehle `passkey-add|list|remove`, `release-approval`. `rimperio-trust.sh passkey`.

### Changed
- `rimperio-update.sh` nimmt neben der Unterschrift am Release auch eine gültige Freigabe auf diesem Host.
- Eine angehängte Unterschrift zählt nur noch, wenn der Server Schlüssel dafür hat.

### Known limits
- Nicht im Cluster: Die Freigabe gilt nur auf dem Knoten, auf dem sie erteilt wurde.
- Das Transparenzlog (Rekor) wird nicht abgefragt.

## 0.99.0 — Proxmox-Tasks mitlesen

### Added
- `pvetask.py`: `follow` reicht das Protokoll eines Proxmox-Tasks laufend weiter (Fortschritt, Aussetzer bis 5 min), `reason`/`explain` ziehen den eigentlichen Fehler heraus, `guest_size`/`choose` wählen den Speicher für die Zwischenablage.
- `live.flow` rechnet das Tempo mit, `live.still` beendet einen Abschnitt. `Store.on_sent`: Fortschritt beim Ablegen an allen Arten von Orten.

### Changed
- Backup-Läufe: `log` hat je Zeile ein `level` und bis zu 400 Zeilen (vorher 200). vzdump mit `WARNINGS: n` gilt als gelungen.
- Patch-Läufe nennen bei gescheiterter Sicherung den Grund aus dem Protokoll von Proxmox.

### Fixed
- Bei mehreren Orten übernahm jeder weitere Lauf die Fehlerzeile des ersten und schrieb sie noch einmal (`_fail`).

### Known limits
- Bei Containern nennt vzdump keinen Fortschritt, dort laufen nur die Zeilen mit.

## 0.98.0 — Live zusehen

### Added
- `live.py`: laufende Vorgänge im Speicher (`start`, `watch`, `traced`, `say`, `progress`, `counted`), Mitschrift von Protokollen, die sonst erst am Ende gespeichert werden (`note`), Zwischenausgaben der Agents (`output`).
- `livesources.py`: alles, was läuft, in einer Form – aus dem Speicher und aus Backup-, NAS-, Patch-, Datenbank-, Agent- und Handy-Aufträgen, Proxmox, Containern, Netzwerksuche und Updater. Der Befehlstext eines Auftrags steht nie darin.
- `GET /api/live` (`about`, `area`) und `GET /api/live/{id}` (`after`, `mark`), nur für Admins, je Mandant getrennt. Fähigkeit `live` in `/api/app/bootstrap`.
- `mdm/watch.py`: Handy-Sicherung, Zurückholen und Umzug aus den Anfragen des Handys; `POST /api/mdm/android/live` für das, was nur das Handy weiß.
- `POST /api/rmm/agent/progress`: Ausgabe laufender Aufträge.

### Known limits
- Das Holen eines Images durch den Host-Helfer zeigt nur die Schritte und am Ende die Ausgabe.
- Nach einem Neustart des Backends fehlt, was nur im Speicher stand.

## 0.97.0 — Aufräumen, das wirklich Platz schafft

### Added
- Host-Helfer: `docker.cleanup` (Build-Cache, Images ohne Namen) und `disk.usage` (größte Ordner).
- `GET /api/settings/disk/breakdown`, `diskguard.breakdown()`, `dockerapi.disk_usage()`.
- `rimperio-update.sh`: `docker_cleanup` nach Update und Auffrischen (Cache älter als 24 h), `remove_old_images` (alte Tags der eigenen Images, auch `:previous`), `make_room` vor dem Bauen bei weniger als 8 GB frei.

### Changed
- `diskguard.cleanup()`: Docker-Reste vor den Logs, von selbst höchstens stündlich. Läufe ohne Wirkung stehen nur noch halbstündlich im Tagebuch.

### Fixed
- `mdm/offsite.py`: Der Stau vor dem Ablageort ist auf `BACKLOG` (2 GB) begrenzt, bei knappem Platz auf weniger (`limit`). Er wuchs bisher, bis nur noch 1 GB frei war – oder ohne Ende, wenn der Ort nicht erreichbar war. Ankommende Dateien zählen sofort mit (`passing`).
- Der Plattenwächter verkürzte ab 88 % die Aufbewahrung und startete jede Minute `VACUUM FULL`, auch wenn die Logs kaum Platz belegten (`logs_matter`, 5 %).

## 0.96.0 — Ablageort für die Sicherungen der Handys

### Added
- `mdm/offsite.py`, Tabelle `mdm_blobs`, Einstellung `backup_target`: Gesichertes geht in verschlüsselten Stücken von 32 MB an einen Backup-Ort und wird auf dem Server gelöscht. `offsite.source` liest eine Datei, egal wo sie liegt; `offsite.loop` bringt hin und löscht dort.
- `place` in `GET /api/mdm/backups`. `DELETE /api/backups/targets/{id}` lehnt ab, solange dort Sicherungen von Handys liegen.

### Changed
- `appbackup.missing`, `databackup.complete`: bekommen, was es gibt (`present`), statt selbst auf der Platte nachzusehen.
- Mit Ablageort bleibt 1 GB frei statt 5 GB; Übertragungen warten bis zu 8 Minuten auf Platz.

## 0.95.0 — MDM RIMPERIO läuft nur bei Bedarf

### Changed
- Einstellung `android_live` (Vorgabe aus) ersetzt `android_instant` (Vorgabe an). Der alte Wert zählt nicht mehr: Jedes Speichern der
  Vorgaben schrieb ihn mit.
- `android.connection()`: `report.instant` nur mit `android_live` oder auf vollständig verwalteten Kindergeräten; dort mit `report.awake` = nur bei
  eingeschaltetem Bildschirm (MDM RIMPERIO ab 1.17.0, ältere halten die Verbindung dort wie bisher dauernd).

## 0.94.4 — Einladungs-Mail im RIMPERIO-Stil

### Changed
- `invites.mail_text()`: ruhigerer Aufbau nach dem Muster der Gäste-Einladung
  (Gruß, kurze Einleitung, beschrifteter Schritt-Block, freundlicher Abschluss).
  Betreff, Schritte und die Hinweise (kein Arbeitsprofil, Gültigkeit) bleiben;
  weiter Du in der Familie, Sie in der Firma.

## 0.94.3 — Apps umbenannt: „MDM RIMPERIO“ / „MGMT RIMPERIO“

### Changed
- Nutzerseitige Texte (Einladungs-Mail über `agentapk.NAME`, Sicherungs- und
  Familien-Hinweise in `appbackup.py`, `mediabackup.py`, `databackup.py`,
  `transfer.py`, `family.py`, SSO-Rückkehrseite in `sso.py`) nennen die Apps
  jetzt „MDM RIMPERIO“ bzw. „MGMT RIMPERIO“.
- Unverändert: Release-Identität und Unterschriften-Prüfung (`releasetrust.py`,
  `rimperio-sign.sh`), Scheme `rimperio-mdm://`, Dateinamen, Paketnamen.

## 0.94.2 — „Jetzt anmelden“ als intent://-Link

### Fixed
- `android.web_link()`: Der Rollout-Knopf „Jetzt anmelden“ nutzt jetzt einen `intent://`-Link mit Paketnamen und
  `browser_fallback_url`, weil Chrome und Samsung Internet reine `rimperio-mdm://`-Links aus einem Knopf oft nicht mehr
  öffnen. `pages.py` verwendet ihn für beide Android-Knöpfe (App ohne/mit Arbeitsprofil). `link()` bleibt unverändert für
  den `adb am start`-Befehl und die API.

## 0.94.0 — Unterschriebene Releases

### Added
- `releasetrust.py`: Pflicht und Prüfsummen aus dem auf dem Host geprüften Manifest (`install.info` → `signing`). `TrustError` → HTTP 409. `GET /api/agent-tokens/installers` liefert `commands`.
- `rimperio-update.sh verify`, `rimperio-trust.sh`, `scripts/rimperio-sign.sh`; hostd-Aktion `release.verify`.
- `vulns.check_source` (Gegenprobe mit CVE-2014-0160), `vulns.report_config_change` (Systemtagebuch, Meldung).

### Changed
- `updater`: Releases mit `signed`; mit Pflicht zählen nur unterschriebene, Kanal `edge` ist gesperrt, `signing` und `unsigned` im Status.
- `agentupdate`, `gpopackage`, `dsmpackage`, `mdm/agentapk`: mit Pflicht nur Dateien, die zum unterschriebenen Manifest passen, sonst keine.

## 0.93.0 — SMS pausiert

### Changed
- `databackup.PAUSED`: Arten, die weder angeboten noch gesichert oder zurückgeholt werden, mit Grund. Zurzeit `sms`. Vorhandene Stände bleiben sichtbar und löschbar; die Einstellung `backup_data` bleibt, wie sie ist.

## 0.92.0 — SMS ohne zweite App

### Changed
- `databackup`: SMS ab „RIMPERIO-MDM“ 1.14.0, die sie selbst liest (`Kind.agent`).
- `appbackup.full`: eine Stelle für „passt das noch auf den Server?“. Dateien bis 50 MB lassen 0,5 GB frei statt 5 GB (`SMALL`, `SMALL_RESERVE`); für Bilder und Apps bleiben 5 GB. Die Meldung nennt den freien Platz.

### Removed
- `agentapk`: Zusatz-App `de.phytech.rimperio.sms` samt `/api/mdm/android/sms.apk`, `sms` im Soll-Zustand und in `GET /api/mdm/android-agent`, `engine.fetch_addon`.

## 0.91.0 — Eingang für gefundene Sicherungen

### Added
- `backupintake`: `/backups/eingang` mit den Sicherungen, die der ISO-Assistent gefunden hat. `waiting` in `GET /api/backup/overview`, `POST /api/backup/waiting/{name}/take`, `DELETE /api/backup/waiting/{name}`. Übernommen wird über `take`, danach ist die Datei im Eingang weg. Der Ordner zählt beim belegten Platz mit.
- Offener Altbestand im Eingang braucht keinen Schlüssel und wird täglich versiegelt (`seal_waiting`).
- ISO: `server/iso/appliance/restore_find.py` sucht, wählt und kopiert; `rimperio-appliance.sh` hängt nur noch ein und aus (auch im Fehlerfall).

## 0.90.0 — `.rimpbak` annehmen, nichts im Klartext ablegen

### Added
- `backupintake.py`: der eine Weg nach `/backups`, für Upload und *Zurückspielen …*. `take` erkennt ZIP und RIMPBAK1 am Inhalt, prüft den Kopf (nur `content = rimperio-backup`), öffnet mit dem angegebenen Passwort oder den Schlüsseln dieses Servers und versiegelt offenen Inhalt (`payload.zip` → `payload.bin`). Stückweise, Zwischendateien mit 0600, auch im Fehlerfall gelöscht und beim Start aufgeräumt.
- `POST /api/backup/upload`: Feld `passphrase`. `409` = Schlüssel fehlt oder passt nicht, `413` = zu groß (auch der entschlüsselte Inhalt).
- `POST /api/backup/{name}/seal` und `open` in der Liste: Altbestand mit offenem Inhalt verschlüsseln.
- `backup.own_keys`: Beim Zurückspielen ohne Passwort probiert der Server auch den Schlüssel aus der Installation. So gehen Sicherungen von vor einem Umzug weiter auf.

### Changed
- `backupjobs.read_header`, Grenzen für Kopf, Blöcke und Rundenzahl beim Lesen von RIMPBAK1; `WrongPassword`. Das Format bleibt gleich.
- `backup.store_uploaded` entfällt. `backup.read_manifest`: `name` ist immer der Dateiname.

### Tests
- `tests/db/test_backup_intake.py`. Smoke: Auftrag, `.rimpbak`, Hochladen, Zurückspielen.

## 0.89.0 — RIMPERIO-MGMT und RIMPERIO-MDM

### Changed
- Die Verwaltungs-App heißt „RIMPERIO-MDM“ (bisher „RIMPERIO Verwaltung“), die App fürs eigene Handy „RIMPERIO-MGMT“. Paketnamen, Schnittstellen und Dateinamen bleiben.
- `agentapk`: Beide Apps haben eigene Releases (`mdm-v…`, `sms-v…`). Gesucht wird in den letzten 100 Releases, es zählt die höchste Version statt der ersten Fundstelle.

## 0.88.0 — Module RMM, MDM und LogM

### Added
- `modules.py`: welche Module laufen (`RIMPERIO_MODULES`, Einstellung `modules`; ein geänderter Wert in der `.env` gewinnt). `ModuleGateMiddleware` sperrt die Wege ausgeschalteter Module: 403 mit `code: module_disabled` für die Oberfläche, 503 mit `Retry-After` für Geräte. Der Check-in der Agents bleibt immer offen.
- `GET/PUT /api/modules` (Ändern nur Betreiber-Administratoren). Container für Syslog und Fernzugriff stellt der Host-Helfer um.
- `GET /api/app/bootstrap`: `server.modules`, Fähigkeit `modules`; Fähigkeiten ausgeschalteter Module fehlen.
- `docker-compose.yml`: `RIMPERIO_SYSLOG_REPLICAS`, `RIMPERIO_GUACD_REPLICAS`. `install.sh`, `setup.sh`, `preflight.sh`: `--modules`. Appliance: Antwort `modules`.

### Changed
- Hintergrundaufgaben warten, solange ihr Modul aus ist. Aufbewahrung, Archivierung und Backup laufen weiter.
- Dienste-Status, Diagnose und Wächter melden ausgeschaltete Teile nicht als Fehler.

### Tests
- `test_modules.py`: alle Kombinationen, jede Regel trifft einen Weg, `install.sh` schreibt dieselben Werte wie die Oberfläche. `test_iso.py`: Frage, Prüfung, Formular und Firewall. `hostd_test.go`: erlaubte Werte.

## 0.87.0 — SMS sichern

### Added
- `databackup`: Art `sms`. Je Art steht jetzt dabei, ab welcher „RIMPERIO Verwaltung“ sie geht (`Kind.agent`, SMS ab 1.11.0) und ob die Person beim Zurückholen mitmachen muss (`Kind.attended`). Fähigkeit `mdm-sms-backup`.
- `agentapk`: hält neben der Verwaltungs-App die Zusatz-App `de.phytech.rimperio.sms` bereit, aus demselben Release oder von Hand. Angenommen wird sie nur mit derselben Unterschrift wie die Verwaltungs-App. `GET /api/mdm/android-agent` nennt sie unter `sms`, Geräte laden sie unter `/api/mdm/android/sms.apk`.
- Soll-Zustand: `sms` (Version, Prüfsumme, Größe der Zusatz-App), sobald SMS gesichert werden oder zurückkommen. Schaltet jemand SMS ein und die Zusatz-App fehlt noch, holt der Server sie sofort.
- `portable.smses`: SMS als `sms.xml` im Paket des Backup-Auftrags.

### Changed
- `POST /api/mdm/data/{id}/restore` mit SMS legt statt eines Befehls einen Auftrag für die Seite am Handy an (`transfer.place`).
- `GET /api/mdm/devices/{id}/transfer`: Was nicht mitkann, nennt den Grund (`reason`).
- Kann ein Gerät etwas nicht, etwa ein Tablet ohne SMS, ist der Zustand `empty` mit Begründung statt `error`.
- Hochladen einer Verwaltungs-App als Firmen-App lehnt auch die Zusatz-App ab.

## 0.86.1 — Backup-Schlüssel aus der Installation ab dem ersten Start

### Fixed
- `main.adopt_initial_backup_key` läuft nach `backupjobs.ensure_schema` statt als früher Startschritt. Auf einer frischen Datenbank fehlte dort noch `stored_secrets`, die Übernahme scheiterte bis zum nächsten Neustart. Im Cluster läuft sie damit nur noch auf dem Leader.
- `backupjobs.default_key` legt einen fehlenden Schlüssel aus `RIMPERIO_BACKUP_KEY_INITIAL` an und nur ohne diesen Wert zufällig (`initial_key`). Der Parameter `password` entfällt.

### Tests
- `tests/db/test_backup_key.py`: erster Start ohne die Tabelle, erster Gebrauch, vorhandener Schlüssel bleibt. Smoke: Der Schlüssel aus der `.env` gilt ohne Neustart und nach dem Umzug nach OpenBao.

## 0.86.0 — Handy komplett sichern, Umzug auf ein neues Handy

### Added
- `mdm/databackup.py` und Tabelle `mdm_data_backups`: Kontakte, Kalender, Anrufliste, Hintergrundbild und Einstellungen als Stände, verschlüsselt auf der Platte (Schlüssel je Mandant bei den Geheimnissen). Alte Stände werden dünner: eine Woche täglich, einen Monat wöchentlich, ein Jahr monatlich.
- `routes/mdm_data.py`: `GET/DELETE /api/mdm/devices/{id}/data`, `POST /api/mdm/data/{id}/restore`, `DELETE /api/mdm/data/{id}`; Geräteweg `/api/mdm/android/data…`. Fähigkeit `mdm-data-backup`.
- `mdm/transfer.py`: alles auf ein anderes Handy, `GET/POST /api/mdm/devices/{id}/transfer`, Geräteweg `/api/mdm/android/transfer…`. Kontakte, Termine und Anrufe nur bei derselben Person.
- Vorgaben `backup_all_files` und `backup_data`. Soll-Zustand: `app_backup.data`, `app_backup.media: [""]` (ganzer gemeinsamer Speicher, nur für „RIMPERIO Verwaltung“ ab 1.10.0), `transfer`. Rückmeldung `saves`: was die Person am Handy erlaubt hat. Befehle `data_restore`, `device_restore`.
- `mdm/portable.py`: Kontakte als `.vcf` und Kalender als `.ics` im Paket des Backup-Auftrags.
- `controls.snapshot`, `controls.put_back`: Einstellungen aufheben und zurückstellen, Klingeltöne nach Namen statt Nummer.
- `what=media|files` in `GET /api/mdm/devices/{id}/media`.

### Changed
- `GET /api/mdm/backups`: je Handy zusätzlich `data`, `media`, `transfer` und der ganze belegte Platz; `kinds` nennt, was sich sichern lässt.
- `export`: Paket des Backup-Auftrags mit Kontakten, Kalender und den übrigen Arten; `bring_back` trägt sie mit altem Datum ein.
- `enroll.privacy`: nennt jede eingeschaltete Art.
- `backupjobs.Encryptor`: Zahl der Runden wählbar; `decrypt_blocks` liefert Stück für Stück aus.
- Zurück zu Enterprise geht es erst ohne gesicherte Kontakte, Bilder und Dateien (409).

### Fixed
- Einstellungen auf ein anderes Handy übertragen: Klingeltöne kamen falsch an, weil ihre Nummern auf jedem Handy andere sind.

## 0.85.0 — Handy-Einstellungen aus der Ferne

### Added
- `mdm/controls.py` und Tabelle `mdm_device_controls`: Einstellungen eines einzelnen Android-Handys. Der Katalog nennt je Punkt, was er am Handy braucht (`write`, `dnd`, `secure`, `owner`); neue Punkte aus Androids Tabellen brauchen keine neue App. Werte, mit denen sich mitlesen ließe, sind gesperrt (`FORBIDDEN`).
- `GET/PUT /api/mdm/devices/{id}/controls` (`?ask=true` fragt beim Handy nach), `GET …/controls/raw`, `POST …/controls/copy`. Fähigkeit `mdm-controls`.
- Soll-Zustand: `controls` (`set`, `read`) und `report.full`. Rückmeldung: `controls` und `mode`.
- Volle Verwaltung ohne Zurücksetzen: Meldet sich ein Gerät mit `mode: owner`, wird aus dem Eintrag `app` ein vollständig verwalteter (`android._promote`), mit Eintrag im Systemtagebuch.

### Changed
- `android.enroll_device`: Dasselbe Handy behält seinen Eintrag, auch wenn es zwischen `app` und `owner` wechselt. Eine `app`-Einladung nimmt auch ein vollständig verwaltetes Handy an, außer es gehört der Person.
- Googles Sicherung (`policy.backup`) bleibt in Family auf vollständig verwalteten Geräten an, auch ohne App-Sicherung.
- `enroll.privacy`: nennt das Ändern der Einstellungen.

## 0.84.0 — Einladung per E-Mail, Family nie mit Arbeitsprofil

### Added
- `mdm/invites.py`: Auswahl für „Gerät hinzufügen“ (`GET /api/mdm/enrollments/options`) und Text der Einladung per E-Mail, je Betriebsart und Gerät. `progress.mailed`.
- `POST /api/mdm/enrollments/{id}/resend`: neuer Link zur selben Einladung (`enroll.renew`), auf Wunsch per E-Mail. `renewable` in der Liste.
- `replaces` in `POST /api/mdm/enrollments`: Meldet sich das neue Gerät an, übernimmt es Notiz und Gruppen, der Vorgänger wird abgemeldet (`android._replace`).
- `POST /api/mdm/android/move`: Ein Arbeitsprofil in Family holt sich selbst die Einladung für den privaten Bereich. `obsolete` im Soll-Zustand, `convert` am Gerät.
- `name` in `PUT /api/mdm/devices/{id}` (Android). `chosen` in `GET /api/mdm/org`. Fähigkeit `mdm-invite`.

### Changed
- `enroll.android_channel`: In Family gilt jede Android-Einladung außer `owner` als `app`, auch ältere mit `work`. `work` braucht eine ausdrückliche Wahl von Enterprise (sonst `400`).
- `POST /api/mdm/android/progress` nennt zusätzlich `mode`. „RIMPERIO Verwaltung“ ab 1.8.0 legt ein Arbeitsprofil nur bei `work` und `company` an.
- Einladungsseite für vollständig verwaltete Geräte zeigt den QR-Code zum Einrichten (`img-src data:` in der CSP).

## 0.83.0 — Wiederherstellen dokumentiert

### Added
- `docs/backup/restore.md` und `docs/backup/rimperio-keys.py` (Backup-Schlüssel und FRITZ!Box-Kennwörter im Backend-Container ausgeben).
- `tests/test_restore_docs.py`: jede Art aus `KINDS` hat einen Abschnitt; Ordner-Sicherung mit dem echten Agent-Skript packen und nach der Anleitung zurückholen. CI (Windows): dasselbe mit `tar.exe`. Smoke: `rimperio-keys.py` mit OpenBao.

## 0.82.0 — Android ohne Arbeitsprofil

### Added
- `mdm`: Kanal `app` für Einladungen und Geräte. Fähigkeit `mdm-android-app` in `/api/app/bootstrap`.
- `POST /api/mdm/android/progress` nennt `channel` und `ownership` der Einladung. Agents ohne `can: ["app"]` bekommen bei solchen Einladungen `403`.

### Changed
- Kanal `app`: keine Richtlinien; Befehle, die mehr Rechte brauchen, sind mit Grund gesperrt (`commands.WITHOUT_PROFILE`). App-Sicherungen auch hier.
- Unbekannte Einladung: Die Meldung verweist auf den Link der neuesten.

## 0.81.0 — Mobilgeräte: Bilder und ganzes Gerät

### Added
- `mdm/mediabackup.py`: Bilder und Videos je Gerät, gemeinsame Ablage mit den App-Sicherungen; Gelöschtes bleibt `backup_media_days` Tage. Geräteweg `/api/mdm/android/media…`, Befehl `file_restore`.
- `mdm/export.py`: ganzes Gerät als ZIP packen und wieder einlesen. Auftragsart `mdm_device`, `POST /api/backups/runs/{id}/to-device`.
- Einstellungen `backup_media` (aus), `backup_media_folders`, `backup_media_days` (90), `backup_media_gb` (100). Fähigkeit `backup-mobile`.

### Changed
- Zurück zu Enterprise geht es erst, wenn auch keine Bilder mehr gesichert sind (409).

## 0.80.0 — Gäste

### Added
- `guests.py`, `routes/guests.py`: `GET/POST /api/guests`, `PUT/DELETE /api/guests/{id}`, `POST /api/guests/{id}/invite` (nur Betreiber-Admins), `POST /api/auth/invite/check` und `/accept` (öffentlich, begrenzt).
- `auth.apply_tenant_scope`: Mandant und Rolle eines Gasts kommen je Anfrage aus `guest_access`; schreibende Anfragen mit fremdem Mandanten bekommen `403`.
- Gäste ohne Zweitfaktor: `403` mit `X-MFA-Setup-Required: 1`, bis er eingerichtet ist.
- `/api/auth/me`: `is_guest`, `mfa_enabled`. `/api/tenants/context`: `is_guest`; bei Gästen nennt `tenants` ihre Mandanten.

### Security
- `sso.upsert_user` weist Gastkonten ab.

## 0.79.0 — RAID: welche Platte, wie viel Reserve

### Added
- `raid.py`: merkt sich die Platten eines gesunden Verbunds (`known[…].members`) und nennt im Alarm die fehlenden samt Seriennummer; Reserve bei RAID 1/4/5/6; `ignored` je Rechner.
- `PUT /api/rmm/agents/{uid}/raid/ignored`: Verbund nicht (mehr) überwachen.
- `rmm.raise_alert(escalate=…)`: erneut melden, obwohl die Schwere gleich bleibt (RAID: weitere Platte weg).

### Changed
- Wiederaufbau, während zwei oder mehr Platten fehlen, ist kritisch.

### Fixed
- `hwhealth.py`: keine Entwarnung für Platten, deren SMART nicht gelesen wurde.
- `alerts.py`: gescheiterte Wege werden nachgeholt (`RETRY_DELAYS`); vorher lief die Sperrfrist, obwohl nichts ankam. Nach dem zweiten Nachversuch Hinweis in der App (`delivery_failed`).
- `PUT /api/alerts/config` verwarf `app`.
- Host-Helfer (`bao_seal.go`, `bao_recovery.go`): Sperre `unseal.lock` um Entsperren, Vermerk und Neubinden; `bao.login` überschrieb sonst `last_unseal` von `bao.unseal`. Wer OpenBao schon offen vorfindet, vermerkt nichts.
- Host-Helfer (`bao_snapshot.go`): „nothing new to snapshot“ (Raft hat seit dem Start noch keinen Eintrag) führt zu einem neuen Versuch statt zum Abbruch.
- `hvpve.py`: `disks/list` mit `skipsmart=1`; Proxmox startet sonst je Abfrage und Platte `smartctl`, woran sich manche USB-Adapter aufhängen. Einstellung `pve_smart` (ab Werk aus) schaltet SMART wieder ein. Ohne SMART keine Entwarnung für offene Plattenalarme.

## 0.78.0 — Provider-Checks löschen und zuordnen

### Added
- `/api/tenants/assign`, `/assignable`: `fritz_devices`, `line_checks`. Check, Modem und Protokoll-Gerät der FRITZ!Box wandern gemeinsam.
- `POST /api/linechecks/{id}/restore`, `GET /api/linechecks?removed=true`; Spalte `line_checks.removed`.

### Fixed
- `DELETE /api/linechecks/{id}` auch für Standard-Checks; offene Meldungen dazu werden erledigt.
- `linecheck.run`: hält die Zeile während der Messung nicht mehr gesperrt.

## 0.77.0 — Pi-hole als Update

### Added
- `patchmgmt.py`: Pi-hole ist ohne passende Regel *Wichtig* statt *Grundpatch*. Gilt auch für gespeicherte Richtlinien.

### Fixed
- `patchmgmt.py`: Der Standard je Plattform (`fallback`) galt bei *Wichtig* und *Kritisch* als *Grundpatch*.

## 0.76.0 — Raspberry Pis richtig verwalten

### Added
- `GET /api/nas/special`: Auslastung und Stand des Patchmanagements (`patches`) je Board; `log_only` mit `device_id`, `ssh`, `os_guess`.
- `GET /api/discovery/devices`: `agent.rmm`, `agent.agent_uid`.

### Changed
- `onboard.py`: Die Einladung ist an das vorhandene Gerät gebunden, wenn es nur Logs schickt und über MAC oder IP erkannt ist.

### Fixed
- `discovery.py`: `method` war bei Geräten, die Logs liefern, immer `none`. Ohne RIMPERIO-Agent bleibt es `agent_linux`/`agent_windows`.
- `nas.py`: Pis mit Log-Agent standen als „ohne Agent“, weil der Log-Agent keine MAC meldet. Abgleich jetzt wie in der Netzwerksuche (`match_agents`).

## 0.75.3 — Update-Sicherungen nur für root

### Security
- `rimperio-update.sh`, `install-hostd.sh`: Ordner der Update-Sicherungen mit Rechten `700`.

## 0.75.2 — Obergrenze für Anfragen

### Security
- `bodylimit.py`: Obergrenze für den Rumpf jeder Anfrage (`413`), auch ohne `Content-Length`. FastAPI liest ihn vor der Anmeldeprüfung ein.

## 0.75.1 — Rückfall nur mit passender Datenbank

### Fixed
- `rimperio-update.sh`: Datenbank-Abzug wird vor dem Start des alten Standes eingespielt, in einer Transaktion und in eine geleerte Datenbank. Scheitert das, läuft der neue Stand weiter.
- `rimperio-update.sh`: Lief der neue Stand schon und fehlt der Abzug, gibt es keinen automatischen Rückfall. Lief er nie, bleibt die Datenbank unberührt.

### Added
- `scripts/tests/test-rimperio-update.sh` (`scripts/check.sh update`): Rückfall an einem kleinen echten Stack.

## 0.75.0 — Container-Rückweg mit Daten

### Added
- `containerbackup.py`: `rollback: true` nur an Agents ab 0.75.0; `docker_release` nach bestandenem Lauf.
- Richtlinie `docker.backup_max_mb` (2048). `PatchItem.data.no_backup`: Update wartet auf Freigabe, weil es keine vollständige Sicherung gibt.

### Changed
- `dbmigrate`: Bei gleicher Hauptversion sichert der Agent das Datenverzeichnis, der letzte Abzug entfällt. Sonst Abzug wie bisher und `rollback: false`.
- `compose.save_stack`: Die alte Compose-Datei kommt nicht zurück, wenn eine neue Version schon lief.

### Fixed
- Ist die Prüfung nach dem Update abgeschaltet, nennt die Meldung über einen fehlgeschlagenen Lauf jetzt den Grund.

## 0.74.0 — QEMU-Gastagent auf Proxmox-VMs

### Added
- `guestagent.py`, `routes/guestagent.py`: installiert `qemu-guest-agent` über das Hilfsskript auf Linux-VMs, die einer Proxmox-VM zugeordnet sind oder sich als QEMU ausweisen. Höchstens 5 gleichzeitig, nach Fehlern täglich, höchstens 3 Versuche. Danach `agent: 1` in der VM-Konfiguration (`pve.enable_guest_agent`), nur bei Zuordnung über MAC oder von Hand.
- `GET/PUT /api/guest-agent/config` (`auto`, `vm_option`, beide Standard an), `POST /api/guest-agent/agents/{uid}`; `GET /api/rmm/agents/{uid}` liefert `guest_agent` (null, wo er nicht hingehört).

## 0.73.0 — Dienste nach Wichtigkeit

### Added
- `svcrating.py`: feste Regeln und KI-Vorschlag je Dienst; Spalte `system_lists.rating`. `GET …/systems` liefert je Eintrag `important`, `suggested`, `source`, `reason`; `POST …/systems/confirm` nimmt `include`. Fähigkeit `system-rating`.

### Changed
- Systemprüfung und Vorher-Nachher-Vergleich übergehen nicht wichtige Dienste.
- Von der Prüfung festgehaltene Sicherungen (`keep_auto`) werden alle 12 Stunden neu geprüft.

## 0.72.0 — Snapshots mit Proxmox abgleichen

### Added
- `snapsync.py`: liest die Snapshots aller Gäste; `reconcile` (stündlich im Patch-Takt) ordnet sie ihrem Lauf wieder zu.
- `GET /api/patching/pve/snapshots/foreign`, `POST /api/patching/pve/snapshots/foreign/delete` (`{"items": [{"host_id", "vmid", "name"}]}`).

### Fixed
- `cleanup_snapshots` berücksichtigt auch abgebrochene Läufe (`CLEANUP_RUN`).

## 0.71.0 — Einzelne Apps steuern

### Added
- `mdm/appcontrol.py`, Spalte `mdm_devices.app_rules`; `PUT /api/mdm/devices/{id}/apps/{package}` (`intent`, `lock`, `keep`). `GET /api/mdm/devices/{id}/apps` liefert auf Android je App `control`.

## 0.70.0 — Enterprise und Family, App-Sicherungen

### Added
- `mdm/appbackup.py`, `routes/mdm_backup.py`, Tabelle `mdm_app_backups`: App-Dateien, Rechte und abgelegte Dateien je Gerät; gleiche Dateien liegen je Mandant nur einmal (`mdm/backups/t<Mandant>/<sha256>`). Befehle `app_backup` und `app_restore`.
- Einstellungen `app_backup`, `backup_files`, `backup_self` (an), `backup_keep` (3), `backup_quota_gb` (20), `backup_folders`.
- Einladungen mit `child_id`: Das Gerät steht nach der Anmeldung gleich unter der Kindersicherung (Android und Apple).
- `GET /api/mdm/devices?area=family|child`, Feld `child` am Gerät; Fähigkeiten `mdm-areas`, `mdm-app-backup`.

### Changed
- Family schaltet auf verwalteten Android-Geräten die Google-Sicherung frei (sonst ist sie dort aus).
- Kinder lassen sich nur noch im Family-Betrieb anlegen. Zurück zu Enterprise geht es erst ohne Kinder und App-Sicherungen (409).

## 0.69.0 — Gerätedaten und Logs von Android

### Added
- `mdm/devicelogs.py`, Tabellen `mdm_device_details` und `mdm_logs`, Spalte `mdm_device_apps.details`.
- `POST /api/mdm/android/logs` (Ausweis: Geräteschlüssel; doppelt geschickte Zeilen zählen einmal), `GET /api/mdm/devices/{id}/details`, `GET /api/mdm/devices/{id}/logs` (nur Admins).
- Einstellungen `details` (an), `device_logs`, `network_logs` (aus), `logs_days` (30). Je Gerät bleiben höchstens 200.000 Zeilen. Logs sind nicht Teil der Sicherung.
- Die Seite der Einladung nennt, was davon eingeschaltet ist.

## 0.68.0 — Stand der Anmeldung

### Added
- `mdm_enrollments.progress` und `mdm/enroll.py: track/progress`: letzter Schritt, Gerät und Grund je Einladung; `GET /api/mdm/enrollments` liefert `progress`.
- `POST /api/mdm/android/progress`: Die Verwaltungs-App meldet Schritte vor der Registrierung (Ausweis: Einladungscode). 403, wenn die Einladung nicht mehr gilt.
- Abgewiesene Registrierungen (`/android/enroll`) vermerken ihren Grund an der Einladung.

### Fixed
- Der Server holt neue Fassungen der Verwaltungs-App auch, wenn Android-Geräte erst eingeladen und noch nicht angemeldet sind.

## 0.67.2 — Log-Nummern mit 64 Bit

### Changed
- `logs.id` ist in neuen Installationen `BIGINT`; das Modell rechnet überall mit 64 Bit.

### Added
- Systemprüfung `db_log_ids`: verbrauchte 32-Bit-Nummern, Warnung ab 50 %, Fehler ab 85 %, mit Befehl zum Umstellen.

## 0.67.1 — Schneller bei vielen Geräten

### Changed
- `models.AGENT_SLIM` / `AGENT_NO_INVENTORY`: Abfragen über viele Geräte lassen `inventory` und `docker_inventory` weg. `GET /api/patching/systems` liest die Systemlisten in einer Abfrage statt einer je Gerät.

## 0.67.0 — Familie (Kindersicherung)

### Added
- **Paket `app/family/`**: `plan.py` (Regeln → Plan für acht Tage, reine Rechnung), `policies.py` (Regeln → Richtlinien für Apple und Android), `engine.py` (Nutzung zählen, Geräte umschalten, Wünsche, FRITZ!Box über TR-064 `X_AVM-DE_HostFilter`), `page.py` (Seite des Kindes, ohne JavaScript).
- Routen `/api/family/*`; `/api/family/ask/{token}` ohne Anmeldung, begrenzt. `POST /api/mdm/android/family/ask` für die Verwaltungs-App. Check-in und `wait` des Agents nehmen und liefern `family`. Fähigkeit `family`.
- Richtlinien der Familie laufen über `app/mdm`, sind in der Liste ausgeblendet und dort nicht änderbar.
- `tests/family_cases.json`: gemeinsame Fälle für Server, PC-Agent und Verwaltungs-App; `tests/db/test_family.py`.

## 0.66.0 — Mobilgeräte: Android

### Added
- **`app/mdm/android.py`, `androidpolicy.py`**: Schnittstelle der Verwaltungs-App. Alle Richtlinien eines Geräts werden zu einem Soll-Zustand vereint (strengste Einstellung gewinnt), die App meldet je Teil Erfolg oder Grund. Offene Verbindung für sofortige Befehle.
- **`apk.py`**: liest eigene `.apk` (Paket, Version, Symbol, Signatur v2/v3) ohne fremde Werkzeuge. **`agentapk.py`**: holt die Verwaltungs-App aus dem Release von RIMPERIO-App, prüft Paket, Version und gleichbleibende Signatur.
- Katalog `schema/android.json` und acht Vorlagen; Katalog-Routen mit `platform`.
- Routen `/api/mdm/android/*` (Gerät), `/api/mdm/android-agent*` (Verwaltung), `/api/mdm/enroll/{code}/ca`.
- Regeln `no_root`, `security_patch_days`, `min_os_android`; Update-Pläne für Android.
- Tests `tests/db/test_android.py` mit nachgebautem Gerät.

## 0.65.0 — Mobilgeräte (MDM) für iPhone und iPad

### Added
- **Paket `app/mdm/`**: Grunddaten und Zertifizierungsstelle je Mandant (`org`, `pki`), Registrierung (`enroll`, `links`, `pages`), SCEP (`scep`), Push über HTTP/2 (`apns`), Protokoll und Befehle (`apple`, `commands`), Profile und deklarative Verwaltung (`profiles`, `ddm`), Bestand (`inventory`), Gruppen und Zuweisungen (`groups`), Apps und Lizenzen (`apps`, `vpp`), Apple Business (`ade`), Regeln (`compliance`), Updates (`osupdates`), Abgleich im Hintergrund (`engine`), Vorlagen (`templates`).
- **Katalog** `app/mdm/schema/apple.json`, erzeugt aus Apples `device-management` (MIT) mit `scripts/mdm-catalog.py`; deutsche Texte in `de.json`, eigene Bausteine in `rimperio.json`.
- **Routen** `/api/mdm/*` (Verwaltung) und `/api/mdm/enroll|apple|scep…` (Geräte, ohne Sitzung – geprüft über Einladung, Gerätezertifikat und Signatur). Fähigkeit `mdm`.
- 21 Tabellen (`mdm_*`, Mandantenschutz per RLS), Sicherungsteil `mdm`, Lizenzklasse `mobile`, Tagebuch-Kategorie `mdm`, Alarme `mdm:*`.
- Pakete `h2` (Push) und `asn1crypto` (CMS).
- Tests: `tests/test_mdm_core.py`; `tests/db/` mit simuliertem iPhone und Push-Dienst gegen eine echte Datenbank (`RIMPERIO_TEST_DATABASE_URL`, in der CI PostgreSQL als Dienst).

## 0.64.2 — Server-Sicherung ohne Lücken

### Fixed
- `backup._dump_table`: ein Cursor statt Seiten mit `OFFSET` (Zeilen fehlten bei gleichzeitigem Löschen). Packen, Verschlüsseln und Schreiben in Threads; die Datei entsteht als `.part` und wird erst fertig umbenannt.
- `backupjobs._store_bytes_or_file`: Kopieren in einem Thread.
- `Dockerfile`: `--timeout-graceful-shutdown 4`, damit offene Warte-Anfragen der Agents den Stopp nicht aufhalten.

### Changed
- GZip-Stufe 5 statt 9.

## 0.64.1 — Archivierung: nur noch Neues

### Changed
- `archiving`: merkt sich Ziel und Stand (`archiving_state`); Packen in einem eigenen Thread, Löschen in Häppchen mit je einem Commit. `GET`/`PUT /api/archiving/config` liefern `deleted_earlier` (Stufe → Tage).

## 0.64.0 — Rauschfilter, schnellerer Log-Eingang, Startpasswort

### Added
- **`app/lognoise.json`, `app/lognoise.py`:** 89 Regeln für bekannte Routine und die Prüfung dazu (Stufen `standard`, `strict`, `off`). Kopien im Syslog-Empfänger und im Agent; `scripts/lognoise.sh sync|check`. Beispielzeilen in `tests/lognoise_samples.json` prüfen Python und Go gegeneinander.
- **`app/noisefilter.py`:** Einstellung `log_noise_filter` (`mode`, `keep`), Tabelle `log_noise` (Tag, Gerät, Regel, Anzahl; 30 Tage). `GET`/`PUT /api/log-handling/noise-filter`. Der Check-in liefert `logs.noise` und nimmt `log_noise` entgegen.
- **`app/schema.py`:** Spalten beim Start nur anlegen, wenn sie fehlen. `ALTER TABLE … IF NOT EXISTS` sperrt die Tabelle auch dann, wenn nichts zu tun ist, und hing hinter einer laufenden Sicherung.

- **`app/logquery.py`:** gemeinsame Filter für Weboberfläche, App, Webhooks und KI. Gerät, Quelle und Stufe werden erst unter den vorkommenden Werten gesucht und dann exakt verglichen. Schreibweisen wie `err`/`error` gelten als dieselbe Stufe.
- `GET /api/logs/count`; `GET /api/logs?total=false` liefert die Liste ohne Gesamtzahl (`total: null`).

### Security
- **`app/startpassword.py`:** Der Tausch von `admin/admin` scheiterte beim allerersten Start (Spalten von `users` fehlten noch). Die Spalten stehen jetzt vorher; zusätzlich weist die Anmeldung `admin/admin` immer ab und holt den Tausch nach.

### Changed
- `logingest.store_events` speichert eine Lieferung mit einer Anweisung (Spalten als Arrays) statt Stück für Stück und committet selbst. `raw_message` bleibt leer, wenn sie `message` gleicht; `Log.raw_message` setzt den Text beim Lesen ein.
- Dubletten merkt sich der Eingang über die ID der Zeile. Die Suche nach dem Text kostete auf großen Tabellen bis zu hunderte Millisekunden.
- bcrypt und DNS-Abfragen laufen nicht mehr in der Ereignisschleife; dasselbe gilt für die Statistik unter *Log-Handling*.
- Caddy: Laden und Überwachen im Hintergrund, auch ohne Cluster. Eine nur zum Ausprobieren geladene Konfiguration bleibt bis zum Neustart von Caddy.
- Wächter und Systemcheck zählen eine weggelassene Zeile als Lebenszeichen – sonst käme auf ruhigen Rechnern „Keine neuen Logs“.

- Aufbewahrung je Stufe merkt sich, bis wohin gelöscht ist, statt stündlich alle alten Zeilen zu lesen; einmal am Tag weiter vollständig.
- Indexe auf `logs` werden im Hintergrund angelegt. Der Empfang speichert Stufen einheitlich (`warn` → `warning`).

### Fixed
- `/api/logs`, `/api/logs/export`: `start_date`/`end_date` mit Zeitzone endeten mit 500.
- `loghandling.delete_matching` löschte nach dem LIKE-Muster der Vorlage und damit zu viel; reguläre Ausdrücke wertete PostgreSQL anders aus als der Empfang.
- `scan_problem_logs` konnte Fehlerzeilen übersehen, die zwischen zwei Abfragen ankamen.
- Regel aus einer Logzeile: `[` im Namen von Gerät oder Quelle galt als Platzhalter.
- Eine gescheiterte Lieferung merkte sich ihre Zeilen als gesehen; die Wiederholung des Agents verwarf sie als doppelt.
- `logexplain`: Ereignisnummern zählen nur zusammen mit ihrem Anbieter; `unit/programm` wird für die Themen erkannt.
- Tests: `test_startup.py`, `test_lognoise.py`, `test_syslog_server.py`, `test_agent_logs.py`, `test_logquery.py`.

## 0.63.2 — Schwachstellen: laufender Kernel

### Fixed
- `vulns.scan_agent` wertet nur den laufenden Kernel (`specs.os.kernel`, `split_kernels`); ohne Zuordnung bleibt es bei allen. Lücken darin tragen `kernel`, mit bereits installiertem neuerem Kernel `kernel_ready`. Ein Neustart in einen anderen Kernel löst einen neuen Abgleich aus.
- `vulnfix.cve_plan`: Kernel-Lücken folgen dem Update des Metapakets (`linux-image-generic`, `kernel` …); neuer Stand `reboot`. dnf/yum-Updates werden trotz Architektur im Schlüssel gefunden (`patch_states`).
- Tests: `tests/test_vulns.py`, `tests/test_vulnfix.py`.

## 0.63.1 — Claude-Abo: Anmeldung hängt nicht mehr

### Fixed
- `claude_code.LoginSession`: Code und Enter gingen in einem Schreibvorgang an `claude setup-token`. Claude Code 2.1.x wertet das als eingefügten Text, das Enter blieb im Eingabefeld und `/api/ai/claude-login/finish` lief in die Zeitgrenze (90 s). Jetzt erst der Code, dann – sobald er angezeigt wird – Enter allein.
- Test: das Ersatz-Skript in `tests/test_ai_claude_code.py` verhält sich beim Einfügen wie das Original.

## 0.63.0 — FRITZ!Box: Alle Funktionen verständlich

### Added
- **`app/fritzlabels.py`**: Texte zu den TR-064-Diensten, -Aktionen und -Feldern, lesbare Werte und welche lesende Aktion den jetzigen Stand liefert (`prefill`).
- `GET /api/fritzbox/{id}/tr064` ergänzt `title`, `desc`, `group`, `hint`, `warn`, `label`, `options`, `secret`, `prefill`; `POST` ergänzt `rows`. Die bisherigen Felder bleiben. Fähigkeit `fritzbox-labels`.
- Tests: `tests/test_fritzlabels.py`.

### Fixed
- `X_AVM-DE_DialGetConfig` gilt als lesend. Das Tagebuch nennt den Titel der ausgeführten Funktion.

## 0.62.4 — Gemini: nur nutzbare Modelle

### Changed
- `ai.list_models` (Gemini) probiert jedes Text-Modell mit einer winzigen Anfrage (gleichzeitig, höchstens 10 s, Ergebnis gilt je Schlüssel eine Stunde). 403, 404, Kontingent 0 und „nicht unterstützt“ blenden das Modell aus; Überlastung, Ratenlimit und Zeitüberschreitung nicht. `nano-banana` und `decision` zählen nicht mehr als Text-Modelle.
- Fehlermeldung bei HTTP 503 mit Hinweis, kein doppelter Punkt am Ende.
- Tests: `tests/test_ai_gemini.py`.

## 0.62.3 — Zusatzdienste: docker-proxy und guacd

### Fixed
- `containers.SERVICE_BY_COMPONENT` kennt `docker-proxy`: Update aus Oberfläche, App und Autopilot. Nach dem Neu-Erzeugen wartet der Auftrag, bis Docker über den Proxy wieder antwortet. Stoppen ist gesperrt, Neustart geht.
- Version von guacd aus der Startmeldung im Protokoll (`log_version`, `dockerapi.startup_logs`).

### Added
- `version.build_date` und `version.base` (App: `build_date`, `base`): Baudatum des Images und Version des Unterbaus.
- Tests: `tests/test_container_updates.py`.

## 0.62.2 — Datenbankserver: Aufträge verfallen

### Fixed
- Aufträge von `app/dbserver.py`, die ein Agent nicht binnen 180 s abholt, werden beim Zustellen (`/api/rmm/agent/checkin`, `/wait`) und beim Abfragen verworfen statt später ausgeführt.

### Changed
- Tagebuch: `dbserver.result` mit dem Ergebnis ändernder Aufträge. RSA-Schlüssel zum Verpacken des Passworts mit 3072 Bit.
- `server/dbserver/tests/test-dbserver.sh` ersetzt `test-dbserver.sh`: dazu Zwischenzertifikat, Zertifikat erneuern, zweite Datenbank, Nachtlauf.

## 0.62.1 — Datenbankserver: Nachträge

### Fixed
- `pgvector/pgvector` wird als PostgreSQL erkannt (`dbmigrate.DB_IMAGE`, Patch-Regel „Datenbank-Container“, NAS-Container). Gespeicherte Richtlinien mit der unveränderten alten Regel bekommen die neue Fassung (`patchmgmt.normalize_rule`).
- `/api/rmm/db-servers` ist für Mandanten-Konten gesperrt (`tenancy.TENANT_DENY`); der Weg lag im erlaubten Bereich `/api/rmm`.
- Tests: `tests/test_db_images.py`, `tests/test_tenancy.py`.

## 0.62.0 — Datenbankserver

### Added
- **`app/dbserver.py`, `/api/rmm/db-servers`** (Admin): Datenbanken auf Rechnern mit `rimperio-db` verwalten. Lesen wartet auf die Antwort; Ändern reiht einen Auftrag ein (`/jobs/{id}`), nur wenn der Rechner online und kein anderer Auftrag offen ist. Das Passwort kommt mit einem RSA-Schlüssel je Abruf verpackt zurück. Eingetragene Server stehen in der Einstellung `db_servers`.
- **`server/dbserver/rimperio-db.sh`** mit Prüfung gegen echte Container (`test-dbserver.sh`, `scripts/check.sh dbserver`).
- Tests: `tests/test_dbserver.py`.

## 0.61.0 — Tresor aus der Sicherung

### Added
- **Sicherung:** mit dem Bereich *Einstellungen* auch `openbao/vault.json` (hostd `bao.snapshot`); im Manifest nur `openbao_vault` (dabei, von wann, Schema, Teile – oder der Grund, warum nicht).
- **Zurückspielen:** `vault_shares` in `POST /api/backup/restore` – der ganze Tresor kommt vor den Tabellen zurück (hostd `bao.restore`), Fehler ändern nichts. Danach Token vergessen, Ausweis verwerfen (`hostd.drop_tls`), neue DB-Konten (`dbcreds.after_vault_restore`). Das Ergebnis trägt den neuen Wiederherstellungsschlüssel (`vault.recovery`).
- `hostd.call`: zeigt der Helfer ein Zertifikat einer anderen CA (Tresor zurückgespielt, auch in einem anderen Prozess), wird der Ausweis verworfen und einmal neu geholt.
- Tests: `tests/test_vault_backup.py`, zwei neue Fälle in `tests/test_hostd_mtls.py` (andere CA, Datei eines anderen Prozesses bleibt).

## 0.60.0 — Assistent für den Wiederherstellungsschlüssel

### Added
- **`app/recoveryshares.py`, `POST /api/vault/openbao/recovery/place`** (Admin): einen Teil ablegen – auf einen Backup-Ort (`rimperio-recovery/`), in ein privates GitHub-Repository (immer verschlüsselt, Token nur für den Aufruf), auf ein rclone-Ziel (Konfiguration nur für den Aufruf; `ssh`, `*_command` und lokale Arten abgelehnt) oder „selbst“. Danach zurücklesen und vergleichen, dann `bao.recovery.mark`. Verschlüsselung im `openssl enc -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -a`-Format.
- **`app/sealed.py`: Entsperr-Seite.** Kann das Backend versiegelt nicht starten (`RIMPERIO_DB_SOURCE=openbao`), läuft auf seinem Port ein Zwischenserver mit `GET /api/health` (503), `GET /api/sealed`, `POST /api/sealed/unseal` (10 Versuche je Minute und Absender); nach dem Entsperren geht der Start sofort weiter (`dbcreds.prepare`), der Port wird vorher frei.
- Image: `rclone` (Debian-Paket).
- Tests: `tests/test_recovery_place.py` (openssl-Format auch gegen `openssl`, Backup-Ort mit Abweichung, GitHub mit nachgebauter API, rclone mit nachgebautem Programm, Route, Entsperr-Seite mit echtem Port, Begrenzung, Start danach).

## 0.59.0 — TPM-Entsperren und Wiederherstellungsschlüssel

### Added
- **`POST /api/vault/openbao/unseal`** (Admin): Entsperren mit 1–5 Teilen des Wiederherstellungsschlüssels über den Host-Helfer (`bao.unseal`, geht ohne mTLS-Zertifikat); 5 Versuche je Minute, Tagebuch ohne Teile.
- **`POST /api/vault/openbao/recovery`** (Admin, eigener Zweitfaktor): neuer Wiederherstellungsschlüssel (`1`, `2of3`, `3of5`); die Teile kommen genau einmal zurück, dazu je ein QR-Code; im Tagebuch nur die Kennungen.
- `GET /api/vault/openbao` meldet beim Host `seal` (Ablage, PCRs, letztes Entsperren), `recovery`, `sealed`, `cluster`.
- **Meldung `openbao_sealed`** (Kategorie System, Standard an): kann der Host OpenBao nicht allein entsperren, geht sie über alle Wege raus – ohne Datenbank, aus `alerts.json`. Der Weg in die App scheitert dann still, die übrigen gehen.
- Tests: `tests/test_openbao_recovery.py`.

## 0.58.0 — Kurzlebige Datenbank-Konten im Cluster

### Changed
- **`app/cluster.py`:** Die Leader-Frage an die eigene Datenbank (`RIMPERIO_CLUSTER_LOCAL_DB`) meldet sich mit dem kurzlebigen Konto aus OpenBao an, wenn die Konten von dort kommen (`_local_login`); die Rolle kommt per Replikation auch auf den Standby.
- `app/dbcreds.py`: gilt im Cluster wie beim Einzelserver (Beschreibung nachgezogen).
- Tests: `test_cluster.py` (`LocalLoginTest`).

## 0.56.0 — Geheimnisse aus OpenBao in der Sicherung

### Added
- **`app/backupsecrets.py`:** Die Bereiche `settings` und `nas_backup` nehmen die Inhalte aus OpenBao mit (`openbao/<bereich>.json` im verschlüsselten Payload): Einstellungen mit `@openbao` aus `config/<schlüssel>`, Zugänge mit `backend = 'openbao'` aus `secrets/<id>`. Nicht dabei: `config/jwt`. Beim Zurückspielen über `secretstore.hide` bzw. `vault._store` zurück – nach OpenBao oder, ohne OpenBao, mit secretbox in die Datenbank; Modus `merge` lässt Vorhandenes stehen.
- Tests: `tests/test_backup_secrets.py`.

### Changed
- **`app/backup.py`:** Manifest und `payload-info.json` mit `openbao` (Anzahl je Bereich) und `openbao_unreadable`; Ergebnis des Zurückspielens mit `openbao_restored` und `openbao_missing` (Verweise, hinter denen nichts liegt – etwa aus Sicherungen von 0.52 bis 0.55).

## 0.55.0 — SSH-Härtung anderer Linux-Rechner

### Added
- **`app/sshharden.py`:** Aufträge an das Hilfsskript des Agents (`ssh-harden status|apply|confirm|revert`), Zustand in `Agent.extra_data["ssh_harden"]` (Auftrag, letzter Stand von sshd), Auswertung der `@@`-Zeilen sofort bei den Ergebnissen (`/api/rmm/agent/results`) und beim Lesen; nach dem Härten `testing` mit Frist (10 Minuten), danach `hardened`, `rolled_back` oder `reverted`. Öffentlicher Schlüssel der SSH-CA aus OpenBao (`ssh/public_key`). Einträge im Systemtagebuch (`ssh_harden.*`).
- **API:** `GET`/`POST /api/rmm/agents/{uid}/ssh-harden` (Lesen für alle, Aktionen nur Admins).
- Tests: `tests/test_sshharden.py`.

### Changed
- Hinweise der Schwachstellen zu SSH (Linux) nennen die SSH-Härtung.
## 0.54.1 — Aufträge nach einem Agent-Neustart

### Fixed
- `POST /api/rmm/agent/wait`: nur die jüngste Warte-Anfrage eines Agents nimmt Aufträge und Weiterleitungen an, und nur bei bestehender Verbindung. Der erste Check-in nach einem Neustart löst die Anfrage des alten Prozesses ab. Vorher konnten Aufträge an den beendeten Prozess gehen und bis zur Frist auf „läuft“ stehen (`app/agentwake.py`: `begin_wait`, `is_current`; Tests in `tests/test_agentwait.py`).

## 0.54.0 — mTLS zum Host-Helfer

### Added
- **`app/hostd.py`:** Client-Zertifikat aus OpenBao (`pki/issue/rimperio-backend`, 24 h, Erneuerung 8 h vor Ablauf); Aufrufe an den Host-Helfer über mTLS, sobald er es anbietet. `ping`, `bao.status`, `bao.login` gehen ohne. Nebenprozesse teilen das Zertifikat über `/tmp/.rimperio-hostd/client.json` (tmpfs, 0600); der Schlüssel ist nur zum Laden kurz eine eigene Datei. Ohne OpenBao oder mit älterem Helfer weiter das Token.
- `GET /api/vault/openbao`: `hostd` (mTLS aktiv, Ablauf) und beim Helfer `pki`, `ssh_ca`, `mtls`.
- Tests `test_hostd_mtls.py` (nachgebauter Helfer auf echtem Unix-Socket, nachgebaute PKI).

### Changed
- `rimperio-update.sh`: Rückfall auf einen Stand vor 0.54 ruft `rimperio-hostd mtls-reset`.

## 0.53.0 — Kurzlebige Datenbank-Konten aus OpenBao

### Added
- `app/dbcreds.py`: mit `RIMPERIO_DB_SOURCE=openbao` holt das Backend sein Datenbank-Konto aus OpenBao (`database/creds/backend`, 1 h, alle 20 Min verlängert, sonst neues Konto) und wechselt beim Verbinden in die Besitzerrolle (`SET ROLE`). Das `JWT_SECRET` liegt in OpenBao (`config/jwt`; der Wert aus der `.env` wird übernommen).
- Konto des Syslog-Empfängers (`database/creds/syslog`, 24 h) als Datei im tmpfs-Volume `dbcreds`; Rechte der Gruppe `rimperio_syslog` nur auf `agents`, `logs`, `settings`, `log_rules`.
- Nebenprozesse im Container (Wartungsskripte) nutzen das Konto des laufenden Backends (`/tmp/.rimperio-db/backend.json`, 0600).
- Endpunkt `POST /api/vault/openbao/db` (Host-Aktion `bao.db`, Systemtagebuch `openbao.db`); `GET /api/vault/openbao` mit Stand der Datenbank-Konten.
- Tests in `tests/test_dbcreds.py`.

### Changed
- `GET /api/settings/database`: mit kurzlebigen Konten `source: "openbao"`, ohne Passwort.

## 0.52.1 — Wartung

### Fixed
- `app/background.py` (`spawn`): hält nebenher gestartete Aufgaben fest (`journal.fire`, `pvemanage`, `pvepatch`, `pveterm`, `linecheck`, `selfupdate`, `claude_code`, `backupcloud_setup`, `POST /api/rmm/vulns/scan`); ohne Referenz durfte der Garbage Collector sie mitten im Lauf einsammeln.
- `sso.save_config`: die Prüfung auf `discovery_url` beim Anbieter `generic` stand hinter einem `raise` und lief nie.
- `PUT /api/users/{id}`: der letzte aktive Administrator des Betreibers behält Rolle und Zugang (400); `role` nur `user` oder `admin`.
- `scripts/rimperio-update.sh`: Suche nach dem PostgreSQL-Dienst ohne `compose | grep -q` (SIGPIPE mit `pipefail`).
- Tests in `tests/test_maintenance.py`.

### Removed
- Ungenutzt: `backupcloud._file_chunks`, `dockerapi.inspect_container`, `hostexec.split_lines`, `pvemanage.next_vmid`, `stacks._env_path`, Schemas `TokenData`, `AgentTokenCreate`, `AgentTokenResponse`.

## 0.52.0 — Zugangsdaten in OpenBao

### Added
- `app/bao.py`: OpenBao-Client – Anmeldung per AppRole mit einer eingepackten, einmal nutzbaren Secret-ID vom Host-Helfer (`bao.login`), Token nur im Speicher, Verlängerung alle 20 Minuten, neue Anmeldung bei 403/503.
- `app/secretstore.py`: Geheimnisse der Einstellungen (Mail, SSO, KI samt weiterer KIs und Webhook-Header, LDAP, Alarme, Archivierung, Websuche, Vaultwarden-Anbindung) liegen in OpenBao (`rimperio/config/<Schlüssel>`), in der Datenbank nur `@openbao`; ohne OpenBao verschlüsselt (`sb1:`). Ist OpenBao kurz weg, bleibt das Geheimnis beim Speichern erhalten.
- Endpunkte `GET /api/vault/openbao`, `POST /api/vault/openbao/migrate` (Systemtagebuch `openbao.migrated`).
- Tests in `tests/test_openbao_store.py`.

### Changed
- `vault.py`: gespeicherte Zugänge ohne Vaultwarden liegen in OpenBao (`rimperio/secrets/<id>`, Backend `openbao`); vorhandene ziehen beim Start von selbst um.
- `secretstore`: Listeneinträge über ihre `id` (`connections[*].api_key`).
- `mail.py`, `sso.py`, `ai.py` (auch `_write` der weiteren KIs), `ldap_auth.py`, `routes/ldap.py`, `alerts.py`, `archiving.py`, `advisories.py`: lesen und schreiben Geheimnisse über `secretstore`.

### Security
- Bis 0.51 standen SMTP-/Relay-Passwort, SSO-Client-Secret, KI-API-Schlüssel (auch der weiteren KIs), Webhook-Header der KI, LDAP-Bind-Passwort, Telegram-Token, Webhook-Geheimnis, Archiv-Passwort und Websuche-Schlüssel **im Klartext** in `settings`. Sie werden beim Start umgezogen.

## 0.51.0 — Mehrere KIs, Zuordnung je Bereich, Ausweichen

### Added
- `ai`: weitere KIs in `ai_config.connections` (je `id`, `name`, Weg, Modell, Adresse, Schlüssel; höchstens 10), die bisherigen Felder sind die Haupt-KI (`main`, Anzeigename `name`); `routing` je Bereich (`primary`, `fallback` – `null` = allgemein) und allgemeine Ausweich-Reihenfolge `fallback`.
- `ai.chain`/`available`/`primary`/`precheck`/`run_chain`: KIs eines Bereichs nacheinander fragen; Claude-Abo mit bekanntem Limit wird übersprungen, `LimitReached`, Verbindungs- und Anbieterfehler führen zur nächsten KI. Antworten tragen `connection`, `connection_name`, bei Ausweichen `fallback_from` und `fallback_note`. Ausdrücklich gewählte KI (`connection`) ohne Ausweichen.
- `ai.save_connection`/`delete_connection` (räumt Verweise auf)/`save_routing`, `public_connection`, `connection_list`, `area_view`, `limit_view` (bei Ausweich-KI `limited: false`, `claude_limited`, `fallback_to`), `claude_connection` (Erinnerung und Anmelde-Assistent auch für ein Claude-Abo als weitere KI).
- Endpunkte `POST /api/ai/connections`, `PUT|DELETE /api/ai/connections/{id}`, `PUT /api/ai/routing`; `as_extra` in `POST /api/ai/claude-login/finish` (Claude-Abo als weitere KI statt als Haupt-KI); `POST /api/ai/test?connection=…`; `connection` in `POST /api/ai/models`, `/api/ai/analyze`, `/api/ai/preview`, `/api/app/chat`, `/api/app/chat/jobs` und `POST /api/log-handling/explain/{id}?connection=…`; `connections`/`areas` bzw. `chain` und `connection_name` in `/api/ai/status` und `/api/app/chat/status`.
- Fähigkeit `ai-connections` in `/api/app/bootstrap`.
- Tests in `tests/test_ai_connections.py`.

### Changed
- `ai.ask`, `ai.chat`, `ai.ask_text` fragen über die Zuordnung des Bereichs (`area`: `log_analysis`, `chat`, `patch_assess`, `db_review`, `log_explain`); Websuche nur bei einer KI, die sie kann. `ai.test_connection` prüft genau eine KI.
- Nur ein Claude-Abo je Server (Haupt-KI oder weitere KI).

## 0.50.0 — Terminal über SSH

### Added
- `app/hostterm.py`: Ed25519-Schlüssel je Sitzung (nur im Speicher), Zertifikat vom Host-Helfer (`terminal.cert`), SSH per paramiko mit Prüfung des Server-Schlüssels, Probe-Anmeldung, Härtung mit Probe vorher/nachher und Rückfall, TOTP für sudo.
- Endpunkte `GET /api/shell/ssh`, `POST /api/shell/ssh/harden`, `POST /api/shell/totp/setup|confirm|disable` (Systemtagebuch, QR-Code).
- Tests in `tests/test_hostterm.py`.

### Changed
- `shell.py`: Sitzungen per SSH als Terminal-Konto; die Root-Shell (nsenter) nur noch im Notfall-Overlay. `availability()` und `open_session()` sind asynchron und nennen Konto und Grund.
- `docker-compose.yml`: Backend mit `extra_hosts: host.docker.internal:host-gateway`.
- FAQ (*Was ist die Konsole?*) beschreibt das neue Terminal.
## 0.49.0 — Claude-Abo: Assistent, Token-Ablauf, Nutzungslimit

### Added
- `claude_code.LoginSession`, `login_start`/`login_finish`/`login_cancel`: `claude setup-token` im Pseudo-Terminal (eigenes HOME, 1000 Spalten breit), Link aus dem OSC-8-Verweis, Code weitergeben, Token (`sk-ant-oat…`) auslesen; eine Anmeldung zur Zeit, 15 Minuten gültig.
- `claude_code`: Nutzungslimit aus `rate_limit_event` (stream-json) in `STATE`; `LimitReached` (erreicht, mit Zeitpunkt), `blocked()` lehnt bis zum Zurücksetzen ohne Aufruf ab; `public_state()` mit `limited`, `warning`, `utilization`, `resets_at`, `resets_text`, `message`, `auth_error`.
- `ai`: `token_created_at`/`token_created_estimated` in der Einstellung (gesetzt beim Speichern eines neuen Tokens, für alte Tokens geschätzt), `token_expiry`, `claude_status`, `public_config.claude`; Limit-Stand in `ai_claude_state` gesichert (Neustart, zweiter Knoten); `claude_loop` erinnert 30/7/1 Tag vor dem Ablauf und beim Ablauf (`notify.push`, je Stufe einmal).
- Endpunkte `GET /api/ai/claude`, `POST /api/ai/claude-login/start|finish|cancel` (finish speichert Weg, Token, Modell und testet); `limit` in `/api/ai/status` und `/api/app/chat/status`, in Chat-Aufträgen bei erreichtem Limit.
- Fähigkeit `ai-claude-login` in `/api/app/bootstrap`.

### Changed
- `claude_code.run`: `--output-format stream-json --verbose` statt `json`.
- Erreichtes Abo-Limit gibt HTTP 429 statt 502 (Log-Auswertung, Analyse-Chat); der Chat sammelt dann gar nicht erst den Lagebericht.
## 0.48.0 — Backup: ein Auftrag je System

### Added
- `BackupJob.target_ids` (JSON, Orte in Reihenfolge; `target_id` bleibt der erste), `BackupRun.target_id` und `BackupRun.batch_id` (erster Lauf derselben Ausführung); Spalten per `ensure_schema`.
- `backupjobs`: `job_target_ids`, `set_targets`, `run_target_id`, `batch_status`; `_deliver_all` legt eine Datei an allen Orten ab (am Stück zuerst, Teil-Übertragung danach im Takt, Fehler je Ort); `_share` übernimmt Quelle und Protokoll in die Ort-Läufe.
- Zusammenführen: `system_key`, `settings_key`, `base_name`, `merge_jobs`, `merge_duplicates` (beim Start und nach `POST /jobs` – nur bei gleichen Einstellungen); `POST /api/backups/jobs/{id}/merge`.
- Fähigkeit `backup-multi-target` (`/api/app/bootstrap`).
- Tests in `tests/test_backup_multi.py` (Verteilen, Ort-Fehler, Aufbewahrung je Ort, Zusammenführen, ältere Apps).

### Changed
- `start` legt je Ort einen Lauf an; Orte, an die noch übertragen wird, lässt der Lauf aus. `receive_upload`, `check_waiting`, `_run_before_update` und die Proxmox-Aufräumung (erst wenn alle Orte fertig) arbeiten je Ausführung.
- Fortsetzen pausierter Teil-Übertragungen je Lauf (`_resuming`), nicht mehr je Auftrag.
- Aufbewahrung je Ort (`retention_plan`/`prune` mit `target_id`).
- `POST /api/backups/jobs` legt einen Auftrag mit allen `target_ids` an (keine Liste mehr); `PUT` nimmt `target_ids`, ohne sie bleiben die Orte.
- Meldungen nennen bei mehreren Orten den Ort („… → HiDrive fehlgeschlagen“).

## 0.47.0 — userns-remap

### Added
- `diagnostics.check_userns` (Sicherheit): liest `/proc/self/uid_map`; ok mit Basis, Hinweis mit Befehl zum Umstellen ohne Remapping. Tests in `tests/test_userns_check.py`.

### Changed
- `entrypoint.sh`: Kopieren der Geheimnisse bricht nicht mehr ab, wenn die Rechte nicht passen, sondern nennt `rimperio-userns.sh fix-perms`.
- `scripts/rimperio-update.sh`: setzt nach dem Host-Helfer die Besitzer passend zur Basis (`fix-perms`).

## 0.46.0 — Ohne Rechte auf dem Host

### Added
- `app/hostd.py`: Aufrufe an `rimperio-hostd` über den Unix-Socket (`/run/rimperio-hostd/hostd.sock`, Token aus `/run/rimperio/hostd_token`, Rückfall `/run/rimperio-secrets/hostd_token`); `HostdError`, `available`, `ping`, `cmd_ok`/`cmd_output`.
- `app/dockerapi.py`: Docker-API über den Socket Proxy (`DOCKER_HOST=tcp://docker-proxy:2375`): `ps` im Format von `docker ps`, `inspect_container`, `image_digests`, `version`, `logs`, `lifecycle` (start/stop/restart).
- `entrypoint.sh`: Volumes (`/app/data`, `/backups`, `/caddy-certs`, Cluster-Anfragen) an UID 10020, Geheimnisse nach `/run/rimperio` (tmpfs, 0400), dann `setpriv` auf 10020 ohne Fähigkeiten, `no-new-privs`. Im Notfall-Overlay bleibt es root.
- `scripts/rimperio-dbswitch.sh` (aus `dbswitch._script`), `scripts/rimperio-host-security.sh` (aus `selfupdate.HOST_SECURITY_SCRIPT`) – beide startet der Host-Helfer.

### Changed
- `hostexec.py`: kein `nsenter` mehr; nur noch Pfade, `host_available()`, `legacy_privileged()`, `read_source_file()` (Quellen nur lesend unter `/srv/rimperio`).
- `containers`, `stacks`, `container_config`, `updater`, `selfupdate`, `dbswitch`, `discovery`, `diagnostics`, `mail`: Host-Zugriffe über hostd-Aktionen (`compose.run`, `env.read/set`, `secret.write`, `override.*`, `update.*`, `dbswitch.*`, `host.security`, `net.info`, `host.facts`, `install.info`, `docker.*`), Docker lesend über `dockerapi`.
- `container_config`: Prüfen, Sichern und Schreiben der Anpassungsdatei macht hostd (`override.check`/`override.write`, inkl. Sicherheitsregeln); `COMPOSE_FILE` pflegt hostd.
- `onboard`, `main` (`/api/agents/installer/linux.sh`): Installer aus `/srv/rimperio/agent` statt über den Host.
- `routes/settings` Neustart: hostd `reboot` (polkit) statt SysRq/nsenter.
- `routes/network`: Host-DNS über `net.info`; `/etc/resolv.conf` ist schreibgeschützt – manueller DNS-Modus meldet 409 mit Hinweis.
- `shell`: Terminal nur noch mit `RIMPERIO_LEGACY_PRIVILEGED=true` (Notfall-Overlay).
- `diagnostics.check_host_access`: Host-Helfer und Docker-Version; Warnung bei aktivem Notfall-Overlay. `check_containers` über den Proxy; der Einmal-Dienst `hostd-bootstrap` gilt beendet (Exit 0) nicht als Fehler.
- `containers.local_digests` und `env_version` lesen das Image über den Proxy (`dockerapi.image_inspect`, `image_digests` mit `Descriptor`).
- `caddy_admin.SOCKET_LISTEN`: `unix//caddy-admin/admin.sock|0666` (das Backend ist nicht mehr root).
- `Dockerfile`: Konto `rimperio` (10020), `ENTRYPOINT entrypoint.sh`, Bytecode beim Bauen, ohne `busybox-static`.

### Removed
- `hostexec.run_host`, `spawn_host`, `read_host_file`, `write_host_file`, `nsenter_available`; SysRq-Neustart; `updater._install_script`.

## 0.45.0 — Smarte Aufbewahrung von Sicherungen

### Added
- `retention.py`: Aufbewahrungsregel (`keep_last`, `keep_days`, Generationen `daily`/`weekly`/`monthly`/`yearly`, `max_days`, `max_gb`, `min_free_pct`), `plan()` rechnet ohne Datenbank, was bleibt und was geht (mit Gründen); die neueste bleibt immer. Vorlagen `PRESETS`, Vorgabe `SMART_DEFAULT`.
- `backup_jobs.retention` (JSON, `ALTER TABLE … ADD COLUMN IF NOT EXISTS`): Generationen und harte Grenzen je Auftrag; `keep_last`/`keep_days` bleiben eigene Spalten.
- `backupjobs.policy_for`, `retention_plan`, `prune_all`, `daily_prune` (einmal am Tag ab 5 Uhr: alle Aufträge und `/backups`).
- API: `GET /api/backups/retention/presets`, `POST /api/backups/jobs/{id}/retention/preview|apply`; `GET|PUT /api/backup/retention`, `POST /api/backup/retention/preview`. `JobIn.retention`; Aufträge liefern `retention`, `retention_summary`, `retention_managed`. Fähigkeit `backup-retention` für die App.
- `backup.get_retention`/`set_retention` (Einstellung `backup.local_retention`), `prune_policy`, `prune_auto`; Vorgabe aus `RIMPERIO_KEEP_BACKUPS` plus 7/4/6 und 10 % freier Platz.
- Tests: `tests/test_backup_retention.py`.

### Changed
- `backupjobs.prune` arbeitet mit `retention.plan` und vermerkt im gelöschten Lauf den Grund.
- Neue Aufträge ohne Angabe zur Aufbewahrung bekommen *Smart*; mit `keep_last`/`keep_days` (ältere Apps) bleibt es bei „letzte n“. Beim Ändern ohne `retention` bleibt die bisherige.
- Nach einer Sicherung (`/api/backup/create`, Sicherung vor Eingriffen) räumt `prune_auto` nach der gespeicherten Regel auf; ein Fehler dabei stoppt den Eingriff nicht.

## 0.44.0 — Image-Prüfung, Einstellungen im Browser

### Fixed
- `containers.check_image`: `_check_cache` hält nur noch die Registry-Antwort (Abdruck, Fehler, Plattform-Abdrücke); `local_digests` wird bei jeder Prüfung frisch gelesen. Vorher konnte eine Prüfung, die während `pull_and_recreate` lief, ihr Ergebnis mit dem alten lokalen Abdruck nach dem Leeren des Speichers ablegen („Update verfügbar“ bis zu 1 h nach dem Update). `pull_and_recreate` leert den Speicher nicht mehr.
- `local_digests`: zusätzlich `.Descriptor.Digest` (containerd-Image-Speicher), Rückfall ohne `.Descriptor` für ältere Docker-Versionen.
- Aktuell ist auch, wer lokal den Abdruck eines Plattform-Manifests aus dem Index trägt (`remote_platform_digests`, nur bei Abweichung abgefragt und mitgespeichert).

### Added
- `containers.env_version`, `ENV_VERSIONS`: installierte Version von PostgreSQL (`PG_VERSION`) und Caddy (`CADDY_VERSION`) aus der Image-Umgebung.
- `containers.CONFIGURABLE`, `can_configure` je Container in `/api/containers` (Weboberfläche); `container_config.EDITABLE` verweist darauf.
- Tests: `tests/test_image_check.py`.

### Changed
- `remote_digest` über `_manifest_request` (HEAD/GET mit derselben Token-Logik).
## 0.43.1 — FRITZ!Box-Oberfläche auf eigenem Port

### Security
- `fritzweb_site.py`: hängt beim Anwenden jeder Caddy-Konfiguration (`caddy_admin.enforce_admin`, vor dem Cluster-Umbau) einen eigenen Listener an (`FRITZWEB_PORT`, Standard 8444; je HTTPS-Site mit demselben `tls`, sonst `:8444`), der nur `/api/fritzbox/web/*` weiterreicht und `X-Rimperio-Listener: fritzweb` setzt; die normalen Sites setzen `main`. Ein vom Client gesendeter Kopf wird überschrieben.
- `routes/fritzbox.py`: Start, Sitzung und Proxy der Box-Seiten nur über diesen Listener (sonst 404); `web/open` liefert die absolute Startadresse auf dem eigenen Port (`fritzweb_site.origin`, `FRITZWEB_URL` als feste Adresse), 409 bei `FRITZWEB_PORT=0`.
- `main.py`: Auf dem eigenen Listener beantwortet die API alles außerhalb von `/api/fritzbox/web/` mit 404.

## 0.43.0 — Analyse-Chat im Hintergrund

### Added
- `chat.prepare` / `chat.answer` (bisher in `chat.ask`): Lagebericht in der Anfrage (Datenbank, Mandanten), KI-Frage getrennt.
- `chat.start_job` / `chat.get_job`: Fragen im Hintergrund, nur im Speicher, je Benutzer höchstens 3 gleichzeitig, fertige Antworten 15 min abholbar.
- Routen `POST /api/app/chat/jobs` (202, `job`) und `GET /api/app/chat/jobs/{job}` (`running` | `done` mit `result` | `error` mit `error`); fremde Aufträge → 404.
- Fähigkeit `ai-chat-jobs` (`/api/app/bootstrap`).

### Fixed
- `claude_code.run`: bei Abbruch von aussen (Obergrenze) den Prozess beenden.
- Analyse-Chat: Gesamtgrenze `ANSWER_DEADLINE` (300 s) um die KI-Anfrage (`asyncio.wait_for`) – die httpx-Grenze gilt je Lesevorgang und griff bei OpenRouter-Lebenszeichen nie; die Anfrage hing, bis ein Proxy davor mit 504 abbrach. Meldung mit Hinweis auf kostenlose OpenRouter-Modelle.
## 0.42.0 — Gemini direkt

### Added
- `app/ai.py`: Anbieter `gemini` – Googles OpenAI-kompatible Schnittstelle (`…/v1beta/openai/chat/completions`), Bearer-Schlüssel, Vorgabemodell `gemini-helium`, Schlüssel-Link Google AI Studio; in `ask`, `chat`, `ask_text` und `test_connection`. Modellliste über `…/v1beta/openai/models`, Vorsatz `models/` entfernt, nur Text-Modelle (`_gemini_text_model`: ohne TTS, Bild, Live, Einbettung …). Keine Websuche.
- Tests: `tests/test_ai_gemini.py`.

### Fixed
- `_json_or_error`: Fehler als Liste (`[{"error": {...}}]`, so bei Google) warf `AttributeError` statt der Meldung des Anbieters; „API key not valid“ (Google, HTTP 400) bekommt den Hinweis auf den Schlüssel.

## 0.41.0 — KI-Weg „Claude-Abo“

### Added
- `app/claude_code.py`: Anbieter `claude_code` – startet das offizielle Claude Code kopflos (`claude -p --output-format json`) mit `CLAUDE_CODE_OAUTH_TOKEN` (Token aus `claude setup-token`) statt der API. Ohne Werkzeuge (`--tools ""`, `--strict-mcp-config`, `--disable-slash-commands`, `--permission-mode dontAsk`), nur bei angeforderter Websuche `--tools WebSearch`. Eigenes `HOME` (`/app/data/claude-code/home`), leerer Arbeitsordner je Lauf, schlanke Umgebung ohne Backend-Geheimnisse; höchstens zwei Läufe gleichzeitig. Gespräche mit Verlauf werden zu einer Eingabe zusammengefasst. Fehler (Token falsch/abgelaufen, Abo-Limit, Modell) mit Hinweis.
- `ai.py`: `claude_code` in `PROVIDERS`, `list_models` (feste Liste: sonnet, opus, haiku, volle Namen), `ask`, `chat`, `ask_text`, `supports_native_web_search`, `test_connection` (mit Version von Claude Code); `save_config` lehnt API-Schlüssel (`sk-ant-api…`) und fremde Schlüssel für diesen Weg ab.
- `Dockerfile`: Claude Code aus Anthropics signiertem apt-Repository (`downloads.claude.ai`, Kanal stable); ohne Verbindung baut das Image trotzdem.
- Tests: `tests/test_ai_claude_code.py`.

### Changed
- `_json_or_error`: Anthropic „credit balance is too low“ → Hinweis auf den Weg „Claude-Abo“.
## 0.40.0 — VMware vCenter/ESXi

### Added
- `hvvmw.py`: eigener schlanker vSphere-Client (SOAP über httpx, kein pyVmomi) – direkt oder über `relay.transport` (Agent am Standort); PropertyCollector mit ContainerView (Hosts, VMs, Datastores, Cluster), `triggeredAlarmState`, `LicenseManager.licenses`, `QueryEvents` (Fehler/Warnungen, 24 h), `QueryPerf` (Echtzeit: Netz/Platte), Appliance-Zustand über REST (`/api` bzw. `/rest`); fehlende optionale Eigenschaften (`InvalidProperty`) → Abfrage ohne sie, Hinweis unter „Nicht lesbar“.
- Tabelle `vmware_hosts` (`VmwHost`: url, verify_tls, secret_id, via_agent_id, enabled, kind, version, last_ok_at, last_error); `hypervisor.ensure_schema` legt sie samt Tresor-Tabellen an.
- `hypervisor.poll_vmw`: Quelle `vmw:<id>`, Alarm-Präfix `hv:vmw<id>:`; Fehlversuche → „nicht erreichbar“; `tick` fragt Proxmox und VMware ab und räumt verwaiste Stände auf.
- `evaluate`: Sensoren (`sensor:<host>:<name>`), Host-Zertifikat, VMware-Server-Zertifikat (`cert:server`), Konsolidierung, vCenter-Alarme (ohne quittierte und ohne `DUPLICATE_ALARMS`), Lizenzen (`license_days`), Appliance (`vcsa:<teil>`); Einstellungen `license_days`, `vcenter_alarms`.
- Routen `GET/POST /api/hypervisors/vmware`, `POST …/vmware/test`, `PUT/DELETE …/vmware/{id}`; `refresh` auch für `vmw:<id>`; nur Betreiber-Admin (`tenancy.TENANT_DENY`), `vmware_hosts` mandantenfähig.
- `routes/vault`: System `vmware` in `/api/vault/systems/{kind}/{id}` (+ `/suggest`), Anmeldung vorher am vCenter geprüft; `vault.usage` kennt „VMware x“; Backup-Umfang `nas_backup` mit `vmware_hosts`.
- Fähigkeit `hypervisors-vmware` (`/api/app/bootstrap`).
- Tests: `tests/test_hvvmw.py`.

### Fixed
- `hypervisor._parse_time`: Bruchteile von Sekunden mit Zeitzonen-Versatz (`…1234567+01:00`) wurden samt Versatz als Ziffern gelesen.
## 0.39.0 — Compose-Einstellungen der Zusatzdienste

### Added
- `app/container_config.py`: Abschnitt `services.<dienst>` in `docker-compose.override.yml` (Installationsordner, gitignored) lesen, prüfen (`docker compose config --quiet` mit Prüfdatei unter `data/`), speichern (voriger Stand nach `data/compose-overrides/`, höchstens 20) und anwenden (`up -d --no-deps`, danach Zustand/Health; sonst alter Stand zurück und erneut `up`). YAML mit `!override`/`!reset` bleibt erhalten; `container_name`, `profiles` und `de.rimperio.*`-Labels gesperrt; nur `EDITABLE` (fremde Dienste). `COMPOSE_FILE` in der `.env` bekommt die Datei angehängt bzw. wieder gestrichen.
- API: `GET`/`PUT /api/containers/{component}/config`, `POST …/config/check`; für die App `GET`/`PUT /api/app/server/containers/{component}/config`, `POST …/config/check`; `can_configure` je Eintrag, App-Fähigkeit `container-config`.
- Systemtagebuch: `container.config.saved`, `container.config.applied`, `container.config.failed`.
- Tests: `tests/test_container_config.py`.

### Changed
- `containers.start_job`: gemeinsamer Hintergrundauftrag für Update (`kind="update"`) und Einstellungen (`kind="config"`), höchstens einer je Container.
- `requirements.txt`: `PyYAML` ausdrücklich (kam bisher nur über `uvicorn[standard]`).
## 0.38.0 — Schwachstellen automatisch beheben

### Added
- `app/vulnfix.py`: Katalog `AUTO` (PowerShell-Behebungen für Windows, Neustart im Wartungsfenster für Windows und Linux) und `MANUAL` (mit Begründung), `plan()`, Ablauf je Rechner `process_agent()` (Auftrag → frische Inventur `software_inventory` → Nachprüfung; Fehlversuch → erneut nach 2 h, höchstens 3 in 7 Tagen; offline 45 min nach Behebung → `fix.offline`), `cve_plan()` (Stand des Updates aus `patch_items`, Eskalation nach `kev_grace_hours`/`cve_grace_hours` oder bei fehlgeschlagenem Update), Patch-Suche höchstens alle 6 h, `fix_now()`, Takt `loop()` (2 min).
- `POST /api/rmm/agents/{uid}/vulns/fix` (Admin); `GET /api/rmm/vulns` mit `fix_status` und `autofix_catalog`.
- `vuln_config`: `autofix`, `autofix_skip`, `kev_grace_hours`, `cve_grace_hours`.
- App-Fähigkeit `rmm-vulns-autofix`.
- Tests: `tests/test_vulnfix.py`.

### Changed
- `vulns.alert_findings(…, fix, platform, settings)`: mit eingeschalteter Behebung nur Alarme, die einen Menschen brauchen; neuer Alarm `vuln:fix:offline` (kritisch). `apply_all_alerts()` setzt alle `vuln:*` neu und beendet Alarme zu noch bestehenden, jetzt automatisch behandelten Befunden ohne Entwarnung.
- `vulns.summarize`: `fixing`, `fixed`, `fix_failed`, `manual`, `escalated`, `offline_after_fix`, `needs_you`.
- `vulns.public`/`fleet_row`: `fix` je Prüfung und je Lücke; `config.at` (Zeit der Bewertung).

## 0.37.1 — Keine Geräteübernahme über den Namen

### Security
- `tokens.may_adopt`: Ein vorhandenes Gerät gleichen Namens übernimmt eine Anmeldung nur mit Generalschlüssel, mit einem an dieses Gerät gebundenen Schlüssel oder – gleicher Mandant – von einer bekannten Absenderadresse (`ip_address`, `public_ip`, `last_used_ip` gültiger Geräteschlüssel); sonst 409.
- `POST /api/agents/enroll`: prüft `may_adopt` (statt den Schlüssel des Geräts zurückzuziehen); legt ein neues Gerät gleich an und bindet den Geräteschlüssel daran (Merker `awaiting_first_delivery`, die erste Lieferung setzt die IP).
- `POST /api/rmm/agent/enroll`: `may_adopt` auch für Geräte ohne RMM-Agent; speichert die Absenderadresse als `public_ip`.
- Beide Anmeldungen: Einladung des Betreibers sucht nur unter Geräten ohne Mandant (`tenancy.UNASSIGNED`).
- `POST /api/agent-tokens`: `agent_id` nur für ein sichtbares Gerät desselben Mandanten wie der Schlüssel.
- Tests: `tests/test_enroll_takeover.py`.

## 0.37.0 — Proxmox-Login im Tresor

### Changed
- `pve_hosts.secret_id` (Referenz auf `stored_secrets`); `pve_hosts.secret` nur noch Altbestand, leer nach dem Umzug.
- `pve.login_for(host)`: Zugang bei jeder Verbindung live über `vault.get` (eigene Sitzung); Art aus dem Benutzer (`!` = API-Token, sonst Ticket-Anmeldung); `PveClient` nutzt es, `PveClient.auth_headers()` für die Konsole (`pveterm`).
- `pve.store_login` / `forget_login` / `move_logins_to_vault` (beim Start und nach `POST /api/vault/unlock`); `routes/patching`: Anlegen, Verbinden (neuer Token), Ändern und Entfernen schreiben bzw. räumen den Tresor-Eintrag; schlägt der Tresor fehl → 422, kein halber Host.
- `routes/vault`: System `pve` in `/api/vault/systems/{kind}/{id}` (+ `/suggest`, Adresse aus der URL, Wörter „proxmox“, „pve“); vor dem Speichern `pve.test` mit dem neuen Zugang; `vault.usage` kennt „Proxmox x“.
- `public_host`: `secret_id`, `secret_in_vault`.
- Fähigkeit `system-access-pve` (`/api/app/bootstrap`).
- Tests: `tests/test_pve_vault.py`.

## 0.36.1 — Sicherheitsdurchsicht

### Security
- `sso`: `ENTRA_MULTI_TENANT` (`common`, `organizations`, `consumers`) in `save_config` und `begin` abgelehnt; `verify_id_token` verlangt bei Ausstellern mit `{tenantid}` (Entra) `tid` == eingetragene Verzeichnis-ID.
- `tenancy.TENANT_DENY`: `/api/rmm/vulns/config`, `/api/backups/hidrive/setup`, `/api/backups/cloud/…`.
- `routes/webhooks`: `token` in `GET /api/webhooks` und `/{id}` nur für Admins (`_visible`).
- `routes/settings`: `GENERAL_KEYS` für Nicht-Admins (`_readable`); geschützt zusätzlich `vault_*`, `billing_*`, `license_*`, `self_update*`, `agent_update*`, `tenancy`.
- `POST /api/auth/app-token/exchange`: Prüfen und Verbrauchen in einem `UPDATE … RETURNING`.
- `mail.render_postfix_env`: CR/LF/NUL aus allen Werten; `stacks.write_env_values`: Werte mit Zeilenumbruch → `ValueError`.
- `dsmpackage.source_spk`: höchstens `SOURCE_CACHE_MAX` (4) Server-Adressen im Zwischenspeicher.
- `ingest.rejected` ohne Hostname im Drossel-Schlüssel; `enroll.denied` (RMM) gedrosselt (`_enroll_denied_due`, 10 min je Absender und Grund).
- Tests: `tests/test_security_review.py`.

## 0.36.0 — Hypervisor-Überwachung (Proxmox VE, Hyper-V)

### Added
- `app/hypervisor.py`: gemeinsames Datenmodell aller Hypervisoren, Auswertung (`evaluate`) mit Gedächtnis („lief beim letzten Mal“), Alarme `hv:<schlüssel>` (Hyper-V, am Rechner) bzw. `hv:pve<id>:<schlüssel>` (Proxmox, ohne Rechner, Betreff = Host), Verlauf `hv_samples` (14 Tage), Einstellungen `hypervisor_monitor`, Takt `loop()` (Proxmox je `interval`, Aufräumen ausgeschalteter/gelöschter Hosts).
- `app/hvpve.py`: Proxmox-Abfrage – `/cluster/resources`, `/cluster/status`, HA, Tasks (letzte vzdump je Knoten), `backup-info/not-backed-up`, je Knoten `status`, `disks/list`, `disks/zfs`, `certificates/info`, `replication`; Snapshots alle 30 min; Raten aus Zählern; nicht lesbare Knoten in `unread` (keine falsche Entwarnung).
- Tabellen `hv_states` (Mandant wie Host/Rechner) und `hv_samples` (über den Stand).
- API `routes/hypervisors.py`: `GET /api/hypervisors`, `GET /api/hypervisors/{key}`, `GET …/history`, `POST …/refresh`, `GET`/`PUT /api/hypervisors/settings`.
- Check-in nimmt `hypervisor` an (Hyper-V-Bericht des Agents, bis 4 MB).
- Ereignis `rmm_hypervisor` („Hypervisor: Problem“), Alarm-Kategorie `hypervisor`, App-Fähigkeit `hypervisors`.
- Tests: `tests/test_hypervisor.py`.

### Changed
- Alarm von Hand schließen: Gast „läuft nicht mehr“ wird vergessen (`hypervisor.forget`).
- Erinnerungen an Alarme ohne Rechner nutzen bei Hypervisor-Alarmen das richtige Ereignis und den Link.

## 0.35.0 — Cloud-Orte: SharePoint, OneDrive, Google Drive, Dropbox

### Added
- Neue Ort-Arten `sharepoint`, `onedrive_biz`, `onedrive`, `gdrive`, `dropbox` (`app/backupcloud.py`): Ablegen, Holen, Löschen, freier Platz über Microsoft Graph (Upload-Sitzung in 10-MB-Stücken), Google Drive API v3 (fortsetzbarer Upload, Ordner nach ID) und Dropbox API v2 (Upload-Sitzung); Token-Erneuerung mit Wiederholung bei 401/429/5xx. `Store` reicht diese Arten an `backupcloud` weiter; `store_for` erneuert Refresh-Tokens vorab und speichert einen gedrehten Token im Tresor.
- Assistent `app/backupcloud_setup.py` mit `/api/backups/cloud/…` (`routes/backupcloud.py`): `start`, Status (Gerätecode Microsoft/Google), `code` (Dropbox PKCE), `browse` (Websites, Bibliotheken, Benutzer, OneDrive eines Benutzers, Ordner, geteilte Ablagen), `create` (Teamwebsite als Microsoft-365-Gruppe, Bibliothek, Ordner, geteilte Ablage), `finish`, Abbrechen.
- SharePoint/OneDrive for Business: App-Registrierung mit Logo (`set_app_logo`), Dienstprinzipal, Geheimnis, vorläufig `Sites.FullControl.All`/`User.Read.All`/`Group.ReadWrite.All` zum Auswählen; beim Abschluss `Sites.Selected` + Website-Recht `write` (Rückfall `Files.ReadWrite.All`), vorläufige Rechte entfernen, `requiredResourceAccess` anpassen, frühere App des Orts löschen. Halb angelegte Apps werden bei Fehler, Abbruch und Ablauf entfernt.
- OneDrive privat: öffentliche App (`AzureADandPersonalMicrosoftAccount`, `Files.ReadWrite offline_access`) per Admin-Anmeldung, dann Gerätecode am `/consumers`-Endpunkt.
- Tests: `tests/test_backup_cloud.py` (nachgestellte Anbieter, Assistent-Regeln, SharePoint-Ablauf).

### Changed
- `TargetIn.kind` kennt die Cloud-Arten; anlegen nur per Assistent, `PUT` ändert bei ihnen nur Name und *aktiv*.

## 0.34.0 — Proxmox-VMs an einen Ort sichern

### Added
- Backup-Aufträge `pve` mit `target_id`: nach `vzdump` startet `_pve_send` über die Knoten-Shell (`pveterm.run_on_node`) einen losgelösten `curl`-Upload (`pve_upload_command`) an `/api/backup-upload/{run}` mit Einmal-Schlüssel; der Lauf wartet (`waiting`) wie bei Rechner-Sicherungen.
- `receive_upload`: Name und Inhalt aus dem Lauf (`upload_name`/`upload_ext`, vzdump-Dateiname), Größenprüfung gegen Proxmox.
- `check_waiting`: für Proxmox-Läufe höchstens alle 5 min den Upload-Stand auf dem Knoten lesen (`_pve_upload_failed`, `curl_hint`).
- `_pve_cleanup` in `_finish`: Kopie in Proxmox löschen, sobald die Sicherung am Ort ist (außer `source.keep_on_pve`).
- `pve.file_storages`, `pve.find_backup_item`; Fähigkeit `pve-offsite-backup`; Tests `tests/test_pve_offsite.py`.

### Changed
- `pve`-Aufträge mit Ort: Verschlüsselung und Aufbewahrung wie bei anderen Arten (`_keeps`), `prune` greift.

## 0.33.0 — Ein Gerät auf mehrere Orte

### Added
- `POST /api/backups/jobs` mit `target_ids`: ein Auftrag je Ort (Name „… → Ort“), Antwort als Liste; erst alle prüfen, dann anlegen.
- Gemeinsame Abfrage je Gerät (`source_key`, `_from_source`): FRITZ!Box- und NAS-Konfiguration werden je Gerät nur von einem Lauf zur Zeit geholt; Läufe nach Zeitplan übernehmen eine Abfrage der letzten 15 Minuten (`SOURCE_REUSE_SECONDS`), „Jetzt sichern“ holt frisch.
- Tests: `tests/test_backup_multi.py`.

### Changed
- `run_fritz_config_before_update` / `run_nas_config_before_update` (`_run_before_update`): alle aktiven Aufträge des Geräts nacheinander; Fehler nur, wenn keiner geklappt hat.

## 0.32.1 — HiDrive: Menüweg in den Meldungen

### Changed
- HiDrive-Meldungen (`_dav_diagnose`, `_sftp`, `hidrive_setup`) nennen über `hidrive_rights_path()` den Weg *Verwaltung → Nutzer → Stift → Zugriffsrechte und Protokolle*; Benutzername-Hinweis auf *Nutzerdaten → Benutzername* statt Protokoll-Paket.
## 0.32.0 — Snapshots zuverlässig löschen, mehrere auf einmal

### Fixed
- `patchmgmt._delete_snapshot`: setzt `deleted_at` nicht mehr gleich nach dem DELETE, sondern merkt sich den Task (`delete_upid`); `_confirm_delete` prüft Task und Snapshot-Liste (`pve.snapshot_names`, `pve.backup_exists`), bei Fehler (z. B. „VM is locked“) neuer Versuch nach 1 h, ab dem 3. Fehlversuch eine Meldung. Knoten über `pve.current_node` (`/cluster/resources`) – nach Migration richtig; VM nicht mehr vorhanden = gelöscht.
- Löschfrist für alle fertigen Läufe (`failed`, `rolled_back` bisher ohne `delete_after` – die Sicherung blieb für immer).
- Aufräumen (`cleanup_snapshots`) in eigener Sitzung; ein Fehler in Suche/Fenster (Schritt 3, jetzt je Rechner abgefangen) verhindert es nicht mehr. Je Gast höchstens eine Löschung gleichzeitig.
- Nachprüfung alter Löschungen (ohne `delete_verified`, 5 je Takt): liegt der Snapshot noch da, wird er erneut gelöscht.
- Zurückrollen wird abgelehnt, wenn der Snapshot gelöscht ist oder gerade gelöscht wird.

### Added
- `POST /api/patching/snapshots/delete` und `POST /api/app/patching/snapshots/delete` `{run_ids, force}` (`pm.delete_snapshots`): vormerken, gelöscht wird im Takt. `GET /api/app/patching/snapshots`, `snapshot_state` in `/api/app/patching/runs`. Fähigkeit `snapshot-bulk-delete`.
- `POST /api/pve/manage/{id}/guests/{node}/{type}/{vmid}/snapshots/delete` `{names}` und `GET /api/pve/manage/{id}/snapshot-jobs/{job}` (`pvemanage.start_snapshot_bulk_delete`): Snapshots eines Gasts nacheinander löschen, Patch-Läufe werden nachgezogen (`pm.mark_deleted_by_name`).

## 0.31.0 — HiDrive-Assistent

### Added
- `POST /api/backups/hidrive/setup` (`bj.hidrive_setup`): probiert WebDAV und SFTP (bevorzugter Weg zuerst) mit Benutzer (klein geschrieben) und Passwort, legt den Ordner an, testet Schreiben/Lesen/Löschen und speichert bzw. aktualisiert den Ort nur bei Erfolg (Weg, Übertragungsoptionen, freier Platz). Bei vorhandenem Ort und leerem Passwort gilt das hinterlegte. Antwort: `steps` (✓/✗ je Weg), `protocol`, `where` bzw. `todo`.

### Fixed
- WebDAV `_dav_mkdirs`: tiefsten vorhandenen Ordner von unten suchen (auch mit `/` am Ende), dann per MKCOL anlegen – HiDrive sperrt `/users` für normale Benutzer (403), daran scheiterte 0.30.1. Diagnose prüft zuerst den eigenen Bereich `/users/<benutzer>`.

### Changed
- S3-Vorlage `hidrive` heißt „STRATO HiDrive S3 (Objektspeicher, nicht das normale HiDrive)“.

## 0.30.1 — HiDrive: Verbindungstest mit klaren Ursachen

### Fixed
- WebDAV (`_dav_mkdirs`): 403 auf PROPFIND eines fehlenden Ordners gilt wie 404 – Ordner wird per MKCOL angelegt. PROPFIND sendet einen ausdrücklichen Rumpf (`resourcetype`).
- HiDrive-Diagnose (`_dav_diagnose`): schlägt das Anlegen fehl, listet RIMPERIO `/users` (Depth 1) und meldet falschen Benutzernamen (mit den sichtbaren Ordnern) oder gesperrtes WebDAV.
- SFTP (`_sftp`): schließt der Server den SFTP-Kanal gleich nach der Anmeldung („EOF during negotiation“), folgt ein zweiter Versuch ohne großes Fenster, danach eine verständliche Meldung (Protokollrechte, Benutzername).
- Tests: HiDrive-Verhalten (403 statt 404, falscher Benutzer, SFTP-Abbruch) in `tests/test_hidrive.py`.

## 0.30.0 — STRATO HiDrive, Übertragung in Teilen, Zeitfenster

### Added
- **Backup-Orte `hidrive` und `webdav`** (`backupjobs.Store`): WebDAV über `httpx` (PROPFIND, MKCOL, PUT mit fester Länge, GET, DELETE, freier Platz per `quota-available-bytes`); HiDrive per WebDAV (`webdav.hidrive.strato.com`) oder SFTP (`sftp.hidrive.strato.com`), Pfade relativ zu `/users/<benutzer>`. S3-Vorlage `hidrive` (`s3.hidrive.strato.com`, `eu-central-1`, Pfad-Adressierung).
- **Übertragung in Teilen** (HiDrive immer, WebDAV/SFTP mit `part_mb` oder Fenster): Datei unter `/backups/staging` bereitlegen, Teile `<name>.partNNN` parallel (`streams`, HiDrive 4) hochladen, je Teil zwei Wiederholungen; `get`/`delete` setzen Teile wieder zusammen bzw. entfernen sie (WebDAV und SFTP). Nur IPv4 für HiDrive, SFTP mit 32-MB-Fenster.
- **Zeitfenster** (`options.window`, `window_start`, `window_end`): nach Fensterende kein neuer Teil, Lauf-Status **`paused`**; der Takt (`resume_paused`) setzt im nächsten Fenster fort. Drei Fenster ohne Fortschritt → Fehler. Kleine Dateien (ein Teil) gehen sofort (`small_now`). Je Ort eine Übertragung zur Zeit.
- Agent-Uploads mit Teil-Übertragung antworten sofort, die Übertragung übernimmt der Takt.
- Beim Start: Läufe mitten in einer Teil-Übertragung werden `paused` statt `error`.
- Tests: `tests/test_hidrive.py` (eigener WebDAV-Server im Test, Fenster über Mitternacht, Fortsetzen, Pausieren).

### Changed
- `POST/PUT /api/backups/targets`: Arten `hidrive`, `webdav`; Optionen je Art (`TARGET_OPTIONS`); HiDrive-Benutzer muss klein geschrieben sein. `public_target` liefert `transfer` (Teilgröße, Verbindungen, Fenster).
- Ein Auftrag startet nicht neu, solange sein letzter Lauf pausiert ist; Herunterladen/Prüfen nur für vollständige Läufe; Löschen eines pausierten Laufs bricht ab und räumt Teile und Zwischendatei weg.

## 0.29.2 — Logo für die Entra-Apps

### Added
- **`mail_m365.set_app_logo`:** lädt `app/assets/entra-logo.png` (215 × 215, < 100 KB) per `PUT /applications/{id}/logo` hoch; aufgerufen von der automatischen Einrichtung für Mailversand (`mail_m365`) und Anmeldung (`sso_m365`). Fehler brechen nichts ab und stehen im Schritt „App-Registrierung anlegen“.
- Tests: `tests/test_entra_logo.py`.

## 0.29.1 — 4 GB Arbeitsspeicher

### Changed
- **`config.RAM_RECOMMENDED_MB = 4096`** und `RAM_SLACK_MB = 300` (eine VM mit 4 GB meldet etwas weniger).
- **`diagnostics.check_memory`:** Warnung „Nur x GB – empfohlen sind 4 GB“, wenn der Server zu klein ist; volle Belegung bleibt kritisch.
- **`stacks.capacity_check`:** Grundbedarf von RIMPERIO 4096 statt 1024 MB.
- Tests: `tests/test_ram_requirement.py`.

## 0.29.0 — Konzept: Failback, Agent-Knoten, rollierendes Update, Backup-Regeln

### Added
- **`PUT /api/cluster/failback`** (`on`/`off`/`now`, Admins, Systemtagebuch); Bitte `failback` an den Hostdienst.
- **`cluster.agent_endpoints`:** Adressen beider Knoten (Knoten 1 zuerst, im Netzmodus `dns` die öffentlichen); der Agent-Check-in (`routes/rmm.py`) liefert sie als `cluster.nodes`.
- **Meldungen je Art:** `takeover`, `failback`, `switchover` mit eigenem Text und eigener 30-min-Sperre; gespeichert als `{"sent": {art: zeit}}`, das alte Format (`sent_at`) wird weiter gelesen. Tagebuch `cluster.<art>`.
- **`main.adopt_initial_backup_key`:** übernimmt `RIMPERIO_BACKUP_KEY_INITIAL` (aus `install.sh`, einmal angezeigt) als Backup-Schlüssel des Servers, wenn noch keiner existiert.
- Tests: `tests/test_backup_rules.py`, Ergänzungen in `tests/test_cluster.py`.

### Changed
- **`updater.start_run`:** im Cluster löst *Aktualisieren* das rollierende Update aus (`rolling-update`, nur Tag oder Commit); *Zurückrollen* ist im Cluster gesperrt.
- **`cluster.write_request`:** Werte je Bitte fest geprüft (`sync-mode`, `failback`, `rolling-update`).
- **`backup.compare_versions`:** andere Hauptversion → gesperrt; neuere Sicherung → gesperrt; Zeitstempel-Versionen gelten als älter.
- **`backup.restore_backup`:** gesperrt ist gesperrt – `force_version_mismatch` bleibt nur aus Kompatibilität und wirkt nicht mehr.
- **`backup.create_backup`:** ohne Passwort verschlüsselt mit dem Backup-Schlüssel des Servers (`key_hint: backup_key`) – unverschlüsselte Sicherungen werden nicht mehr angelegt; Backup-Aufträge ohne „Verschlüsseln“ ebenso.
- **`backupjobs.default_key`:** optional vorgegebenes Passwort.

### Grundlage: Cluster aus zwei Knoten

### Added
- **`app/cluster.py`:** Leader = eigene Datenbank ist Primary (`pg_is_in_recovery()` über `RIMPERIO_CLUSTER_LOCAL_DB`, 1,5 s zwischengespeichert). `leader_watch` startet die Hintergrundaufgaben erst auf dem Leader und beendet den Prozess (SIGTERM, Docker startet neu), wenn der Knoten ~9 s nicht mehr Leader ist – nichts läuft doppelt. `read_state` liest `state.json` des Hostdienstes.
- **Caddy-Umbau** (`transform_caddyfile`, eingehängt in `caddy_admin.enforce_admin`, nur mit `RIMPERIO_CLUSTER=true`): `/api/*` zum Leader (`backend:8000` und `cluster-peer:18000`, `lb_policy first`, Health-Check `/api/cluster/leader`, `lb_try_duration 20s`), `/api/agents/ingest`, `/api/health`, `/api/cluster/leader` lokal; Prüfport `:8099` nur mit den zwei Prüfpfaden; PROXY-Protokoll nur von den Knoten-IPs, der Cluster-IP und dem Docker-Gateway (`trusted_sources`). Idempotent; ergänzt einen vorhandenen `servers`-Block.
- **Einmalige Meldung bei Übernahme** (`_notify_takeover`): neues Ereignis `cluster_failover`; gemerkt in der Einstellung `cluster_takeover_notified` (repliziert), höchstens eine Meldung je 30 min, weitere nur im Systemtagebuch (`cluster.takeover`).
- **`routes/cluster.py`:** `GET /api/cluster/leader` (ohne Anmeldung, 200/503, ohne Einzelheiten), `GET /api/cluster/status`, `POST /api/cluster/sync`, `PUT /api/cluster/sync-mode` (Admins; legen nur feste Bitten `requests/*.req` für den Hostdienst ab).
- Tests: `tests/test_cluster.py`.

### Changed
- **`main.start_background_tasks`:** im Cluster über `cluster.leader_watch`; dort läuft auch `caddy.watch_caddy` (die Caddy-Config hängt an den Knoten-Adressen).
- **`routes/caddy.py`:** im Cluster ohne gespeicherte Config die Grundkonfiguration laden (Leader-Routing und Prüfport auch ohne eigene Einstellungen).
- **`config.database_is_external`:** im Cluster `False` (Liste aus eigenem Container und Partner-Tunnel).
- **`POST /api/database/switch`:** im Cluster `409` – der Umzug würde den Cluster auflösen.
## 0.28.0 — Schwachstellen

### Added
- **`app/vulns.py`:** CVE-Abgleich der Paketliste mit OSV (`/v1/querybatch`, `/v1/vulns/{id}`), Zwischenspeicher
  `osv_cache`, CVSS-3-Rechner, Auswertung (`parse_vuln`, `build_items`: nur Lücken mit Fix, Sicherheitsmeldungen wie
  DSA/USN nur ergänzend), CISA KEV, Support-Ende (`os_support`), Prüfungen des Agents, fehlende Sicherheitsupdates,
  Kennzahl (`summarize`), Alarme `vuln:kev|critical|eol|cfg:*` (Ereignis `rmm_security`). Hintergrund-Abgleich
  alle 12 h bzw. bei geänderter Paketliste.
- **API:** `GET /api/rmm/agents/{uid}/vulns`, `GET /api/rmm/vulns`, `POST /api/rmm/vulns/scan` (Admin),
  `PUT /api/rmm/vulns/config` (Admin); `/summary` zählt `vuln_problems`; Inventur bewertet die Sicherheitslage neu.
- App-Fähigkeit `rmm-vulns`. **Tests:** `tests/test_vulns.py`.

## 0.27.0 — Hardware-Zustand und Asset-Liste

### Added
- **`app/hwhealth.py`:** wertet den Hardware-Bericht des Agents aus (`evaluate`, Alarm-Art `hw:<art>:<schlüssel>`,
  höchstens 128 Zeichen), entwarnt nur, wenn die Quelle gelesen wurde (`covered_by`). Gespeichert in
  `agents.hwhealth`/`hwhealth_at`. `fleet_row` für die Asset-Liste.
- **API:** `GET /api/rmm/agents/{uid}/hardware` (Specs + Zustand), `GET /api/rmm/specs` (Asset-Liste);
  Check-in-Feld `hwhealth`; `/summary` zählt `hardware_problems`; `agent_public` enthält `hardware`.
- **Ereignis `rmm_hardware`** (Hardware-Fehler, Standard an); App-Fähigkeit `rmm-hardware`.
- **Tests:** `tests/test_hwhealth.py`.

## 0.26.0 — Proxmox komplett verwalten

### Added
- **`app/pvemanage.py`:** Übersicht (`/cluster/resources`, `/cluster/status`), Knoten (`/nodes/{n}/status`, Speicher,
  Dienste, Tasks) und Knoten-Aktionen (reboot, shutdown, startall, stopall), Gast-Detail (Status, aufbereitete
  Konfiguration mit Laufwerken und Netzwerk, Snapshots, Sicherungen aller Backup-Speicher des Knotens, Tasks, IPs),
  Ein/Aus (`status/{start|shutdown|reboot|stop|reset|suspend|resume}`), Snapshots, vzdump, Wiederherstellen
  (`qmrestore`/`pct restore` über `POST /nodes/{n}/{qemu|lxc}`), Sicherung löschen, Konfiguration (Positivliste je Typ,
  Grenzen, leere Texte/Tags → `delete`), `resize`, `migrate`, `clone`, `destroy` (`purge`, `destroy-unreferenced-disks`),
  Tasks mit Protokoll und Abbrechen. Alle Pfadteile (Knoten, Typ, VM-ID, Speicher, Snapshot, Laufwerk, volid, UPID)
  werden vor dem Aufruf geprüft.
- **`app/routes/pvemanage.py`:** `/api/pve/manage` (siehe Kopf der Datei). Bestätigungswörter serverseitig: `STOP`,
  `RESET`, `ROLLBACK`, `RESTORE` (Überschreiben), `DELETE` (Sicherung), `SHUTDOWN`/`REBOOT`/`STOPALL` (Knoten), VM-ID
  (Löschen). Journal `pve.*` in Kategorie `rmm`. Ausgeschaltete Hosts → 409.
- **`app/pve.py`:** `PveClient.put`, `delete` mit Parametern, `PveClient.transport` für Tests.
- **App:** Fähigkeit `pve-manage`.

### Tests
- `tests/test_pve_manage.py` gegen ein nachgebautes Proxmox (`httpx.MockTransport`): Pfadprüfung, Snapshot-Namen, UPID,
  Konfigurationsänderungen, Ein/Aus mit Bestätigungswort, Knoten, Snapshots, vzdump mit Standard-Speicher,
  Wiederherstellen (neu/überschreiben), Sicherung löschen, Löschen nur gestoppt, Migration, Klonen, Vergrößern,
  Gast-Detail, Task-Protokoll, Wege, Fähigkeit, Mandanten.

## 0.25.0 — RAID-Überwachung, quittierbare Alarme

### Added
- **`app/raid.py`:** wertet den RAID-Bericht des Agents aus (`evaluate`): kritisch bei `failed`/`degraded` und bei
  verschwundenen Verbünden (nur wenn die Quelle gelesen wurde), Warnung bei `rebuilding`/`unknown` und für Controller
  ohne Werkzeug (`raid-gap:…`). `ingest` setzt/entwarnt Alarme (Art `raid:<quelle>:<name>`, höchstens 128 Zeichen),
  `forget` vergisst einen bewusst entfernten Verbund. Gespeichert in `agents.raid` (Bericht, bekannte Verbünde,
  Kurzfassung) und `agents.raid_at`.
- **Check-in:** Feld `raid` (höchstens 512 KB), Fehler bei der Auswertung brechen den Check-in nicht ab.
- **Quittieren:** `rmm_alerts` bekommt `acknowledged_at`, `acknowledged_by`, `ack_note`, `updated_at`, `notified_at`,
  `resolved_by`, `detail`; `kind` wird `VARCHAR(128)`. `rmm.raise_alert`: bei höherer Schwere Quittung zurücksetzen und
  „Verschlechtert: …“ melden. `rmm.is_open`, `rmm.acknowledge`, `rmm.reminder_due`, `rmm.remind_unacknowledged`
  (im Offline-Wächter, Schwelle `remind_hours`, Vorgabe 12, 0 = aus). SNMP-Alarme (`snmpmon._alert`) ebenso.
- **API:** `GET /api/rmm/alerts?state=open|unacknowledged|acknowledged|resolved|all&agent_uid=&category=` (alt:
  `active=`), `GET /api/rmm/alerts/counts`, `POST /api/rmm/alerts/{id}/ack|unack`, `POST /api/rmm/alerts/ack`
  (ids oder `all_open`), `POST /api/rmm/alerts/{id}/resolve` schließt mit Quittung und vergisst ggf. den Verbund,
  `GET /api/rmm/agents/{uid}/raid`, `GET /api/rmm/raid`. `/summary` liefert `alerts_unacknowledged`, `raid_problems`;
  `agent_public` die RAID-Kurzfassung.
- **Meldeart `rmm_raid`** („RAID defekt oder eingeschränkt“), ab Werk an, App-Kategorie `rmm`.
- **App-Fähigkeit `rmm-alerts`.**

### Tests
- `tests/test_raid_alerts.py`: Zustände → Schwere, Fortschritt, verschwundene Verbünde, Quelle nicht gelesen,
  Controller ohne Werkzeug, Länge der Art, Kurzfassung, Vergessen, offen/quittiert, Erinnerungen, Kategorien.

## 0.24.4 — PyJWT statt python-jose

### Security
- **`requirements.txt`:** `python-jose[cryptography]==3.5.0` → `PyJWT[crypto]==2.15.1`. python-jose ≤ 3.5.0: CVE-2026-85394 / GHSA-3qf3-8w2g-rqmx (Algorithmus-Verwechslung mit DER-Schlüsseln), keine korrigierte Version.
- **`app/auth.py`:** `jwt.encode`/`jwt.decode` aus PyJWT, Fehler `PyJWTError`. Tokens bleiben HS256 mit `JWT_SECRET` – bestehende Sitzungen gelten weiter.
- **`app/sso.py`:** `verify_id_token` bindet den JWK mit `jwt.PyJWK(key, algorithm=alg)` an das Verfahren; PyJWT prüft dann zusätzlich, dass das Token genau dieses nutzt. `leeway=ID_TOKEN_LEEWAY` (60 s). `verify_at_hash` entfällt (PyJWT prüft `at_hash` nicht).
- **`app/mail_m365.py` / `app/sso_m365.py`:** `unverified_claims()` statt `jwt.get_unverified_claims()` – nur für `tid`/`roles` aus selbst geholten Microsoft-Tokens.

### Tests
- `tests/test_jwt.py`: Sitzungs-Token (Ablauf, `alg: none`), ID-Token gültig, falsche Zielgruppe/nonce, abgelaufen, HS256 mit öffentlichem Schlüssel (PEM und DER), Verfahren passt nicht zum Schlüssel; `unverified_claims`.

## 0.24.1 — FRITZ!Box-Sicherung mit TOTP ohne Tastendruck

### Changed
- **`app/fritzprobe.py`:** `export_with_box` greift mit TOTP nicht mehr auf die Bestätigung an der Box (`X_AVM-DE_Auth`, Taste/*11581) zurück, sondern meldet den Fehler sofort. `confirm_totp`: erst `tfa_googleauth_info` (eingerichtet?), dann `tfa_start`, `tfa_googleauth` (bei `err` im nächsten Fenster noch einmal), `tfa_active` bis zu 10× abfragen. `_export_totp` versucht einen zweiten Weg („Aktion zuerst“): im nächsten TOTP-Fenster zuerst `firmwarecfg`, dann bestätigen, dann `firmwarecfg` erneut.
- **Antworten der Box in der Meldung:** `FritzBox.tfa_trace` sammelt die letzten 12 Antworten der Weboberfläche (`_scrub`: `sid`, `token`, `tfa_googleauth` und Code unkenntlich; `_snippet`: Titel und Text der HTML-Antwort, höchstens 120 Zeichen). Die Fehlermeldung des Laufs enthält sie als „Antworten der Box: …“.

### Tests
- `tests/test_fritzprobe.py`: falsches TOTP → Fehler statt Tastendruck (kein `SetConfig`, kein Hinweis „Bitte bestätigen“), Box mit an die Aktion gebundener Bestätigung (Weg 2), keine Sicherung trotz Bestätigung → Meldung mit Antworten, ohne SID.
## 0.24.0 — Zusatzdienste selbst aktualisieren (Open WebUI & Co.)

### Added
- **`app/containers.py`:** Versionen je fremdem Image – `probe_version` (Open WebUI `/api/version`, Portainer `/api/status`), sonst Label `org.opencontainers.image.version` (nur, wenn es nach einer Version aussieht); `latest_release` (GitHub `releases/latest`, `GITHUB_TOKEN` wenn gesetzt, 6 h Zwischenspeicher); `version_info` vergleicht nur bei mitlaufenden Tags (`main`, `latest`, `2-alpine` …). Inventar trägt `version_label`, `source_repo`, `jobs`; `check_updates` füllt `version`.
- **Aufträge:** `start_update` (Sicherung → `pull_and_recreate` im Hintergrund, nie zwei gleichzeitig je Container), `jobs`, `job`.
- **`GET /api/containers/jobs`**, `routes/containers.begin_update` (gemeinsam für Web und App).
- **App:** `GET /api/app/server/containers`, `POST /api/app/server/containers/{component}/update`, `GET …/jobs`, `GET …/{name}/logs`; Fähigkeit `server-containers`.
- Tests: `tests/test_container_updates.py`.

### Changed
- **`POST /api/containers/{component}/update`** antwortet sofort mit `202` und dem Auftrag statt nach dem Pull; Sicherung läuft im Auftrag. Ohne Antwort auf die Sicherungsfrage weiter `400`.
- **`POST /api/containers/check`** schreibt nur noch mit `force=true` ins Systemtagebuch.

## 0.23.0 — Provider-Check

### Added
- **`app/linecheck.py`:** Provider-Check je Modem. `sync_defaults` legt für jede FRITZ!Box und jedes SNMP-Gerät mit Vorlage `dsl` einen Check an; `tick` misst im Intervall (Standard 30 min, höchstens 4 gleichzeitig, ein Test je Agent). Erwartung: Vertragswerte, sonst Leitung laut Modem (FRITZ!Box nur bei DSL/Kabel/Glasfaser; SNMP: VDSL2-/ADSL-LINE-MIB), gedeckelt auf die Anbindung des messenden Rechners laut FRITZ!Box-Heimnetz. Messwert: das Höhere aus Agent und Byte-Zählern der Box (`GetAddonInfos`, 64 Bit, sonst 32 Bit mit Überlauf). Bewertung `assess`: Beobachtung ab der ersten zu langsamen Messung, Störung nach `window_hours` (4 h) mit ≥ 3 gültigen Messungen und ≥ 75 % zu langsam, Entwarnung nach zwei guten Messungen; Fehler/übersprungen zählen nicht. Meldung `provider_fault` mit Klartext für den Anbieter, Entwarnung über `recovered`, Systemtagebuch. Messungen 90 Tage.
- **`app/routes/linecheck.py`:** `/api/linechecks` – Liste, Übersicht, Agents, Detail mit Messungen, anlegen (ohne Modem), ändern, jetzt messen, entfernen (nur ohne Modem).
- **`app/relay.py`:** `speedtest()` und `speedtest_capable()` – Geschwindigkeitstest über die Warte-Verbindung (Art `speedtest`); gemeinsames `_submit` für Weiterleitung und Test.
- **`app/models.py`:** `LineCheck`, `LineSample` (`LINE_TABLES`); Mandanten-Trennung über das Modem (`tenancy.py`).
- **`app/snmp_templates.py`:** Vorlage `dsl` („DSL-Leitung“: `xdsl2ChStatusActDataRate`, `adslAtucChanCurrTxRate`, `adslAturChanCurrTxRate`); `snmpmon.probe` schlägt Vorlagen auch über `descr` (sysDescr/sysName) vor.
- **`app/alerts.py`:** Ereignis `provider_fault` (Standard an, App-Kategorie `fritzbox`).
- **Tests:** `tests/test_linecheck.py`.

### Changed
- **`routes/rmm.py` `/wait`:** liefert Aufträge auch an Agents, die nur `speedtest` ankündigen (`relay=off`).

## 0.22.0 — FRITZ!Box-Sicherung mit TOTP repariert, Vaultwarden nur noch als Referenz und live

### Fixed
- **`app/fritzprobe.py`:** `FritzBox.confirm_totp` las `tfa_active` falsch: `{"done": true, "active": false}` heißt „Vorgang abgeschlossen“, nicht „abgelehnt“. RIMPERIO brach nach einer **angenommenen** Bestätigung ab, wich auf die Taste aus und lief in die Sperre 867. Ob der Code passt, entscheidet jetzt allein `err` der Antwort auf `tfa_googleauth`; danach direkt `/cgi-bin/firmwarecfg`. Kurze Pause nach `tfa_start` (wie die Oberfläche der Box).
- **`export_with_box`:** Sperrt die Box schon (867), kein Ausweichen auf die Taste mehr – jeder weitere Versuch verlängert die Sperre (AVM: bis zu 60 Minuten).
- **`app/vault.py`:** Einträge mit **eigenem Schlüssel** (Feld `key`, neuere Bitwarden-Clients) fehlten still in der Auswahl und waren nicht lesbar – `item_key` entschlüsselt sie, `vault_update` behält den Schlüssel. `vault_list` ohne Grenze von 200; nicht entschlüsselbare Einträge werden gezählt (`stats`), `GET /api/vault/items` liefert `total`, `unreadable` und einen Hinweis.
- **Kein Zwischenspeicher mehr:** `vault_get` liest jeden Eintrag bei jedem Gebrauch per HTTPS (bisher bis zu 5 Minuten zwischengespeichert – ein geändertes Passwort galt nicht sofort). `CACHE_SECONDS` entfällt; `fresh` bleibt nur aus Kompatibilität.

### Changed
- **Nur eine verschlüsselte Referenz:** Für Zugänge in Vaultwarden speichert RIMPERIO nur noch die Cipher-ID, mit secretbox verschlüsselt (`StoredSecret.external_id`, jetzt `VARCHAR(512)` per `SCHEMA_SQL`). Benutzer, Adresse und der Name des zugeordneten Eintrags werden nicht mehr kopiert. `reencrypt_all` schreibt Altbestand beim Start um; `unreadable` meldet unlesbare Referenzen. Neu: `ref`, `find_ref`, `ref_map`.
- **`vault.put`:** Ist Vaultwarden aktiv, zieht ein bisher lokaler Zugang beim Ändern nach Vaultwarden – lokal bleibt nichts.
- **`routes/vault.py`:** `GET /api/vault/systems/{art}/{id}` liefert zusätzlich live `entry_name`, `uri`, `read_at`.
- **`routes/backupjobs.py`:** Benutzer eines Backup-Orts in Vaultwarden wird für die Liste live gelesen; leerer Benutzer beim Speichern = unverändert.

### Added
- **`GET /api/vault/systems/{fritzbox|nas}/{id}/suggest`:** passende Vaultwarden-Einträge (Adresse, Name des Systems, Gerätetyp, bei der FRITZ!Box TOTP) mit Begründung; `best`, wenn einer klar vorne liegt – zum Bestätigen in der App, änderbar. `vault.rank`.
- Tests: Eintragsschlüssel, keine Grenze, unlesbare gezählt, live lesen, verschlüsselte Referenz, Vorschlag; FRITZ!OS-Antwort `done/active:false` nach angenommenem Code.

## 0.21.4 — Tägliche Backup-Aufträge

### Fixed
- **`app/backupjobs.py`:** `next_run` wertet `schedule.days` nur bei `weekly` aus (bisher auch bei `daily` – mit `days: [6]` aus der Weboberfläche lief „täglich“ nur sonntags). `expected_hours`: tägliche Aufträge wieder 30 h statt 8 Tage. `tick` rechnet einen gespeicherten `next_run_at` neu, der bei `daily` mehr als 25 h voraus liegt.

## 0.21.3 — FRITZ!Box-Sicherung: TOTP auch aus anderem Vaultwarden-Eintrag, Grund für die Taste

### Added
- **`app/vault.py`:** `vault_find_totp` / `find_totp` – Anmelde-Eintrag mit TOTP für ein Gerät suchen (gleicher Benutzer, Host in einer Adresse, sonst Name im Eintrag; eindeutig oder gar nicht; der eigene Eintrag des Systems und der Papierkorb zählen nicht). Fehler der Suche halten den Lauf nicht an.
- **`app/fritzprobe.py`:** `totp_for_export` (TOTP des Zugangs, sonst aus Vaultwarden; liefert Hinweis und Quelle), `FritzBox.confirm_note` (warum keine Bestätigung per Einmalkennwort). `export_config` ruft `on_confirm(how, why)`; die Meldung `fritzbox_confirm` und die Fehlermeldung ohne TOTP nennen den Grund.

### Changed
- **`app/backupjobs.py`:** Hinweis am laufenden FRITZ!Box-Auftrag (`detail.confirm`) mit Grund, zusätzlich `detail.confirm_why`.

## 0.21.1 — OpenRouter kostenlos

### Changed
- **`app/ai.py`:** OpenRouter-Vorgabemodell `openrouter/free`. Modellliste: Feld `free`, kostenlose zuerst (`openrouter/free` ganz oben), Modelle mit Audio-Ausgabe (Lyria) entfallen. `supports_native_web_search()` bei OpenRouter nur für bezahlte Modelle. Hinweis bei HTTP 402 nennt kostenlose Modelle.

### Fixed
- `_openrouter_label`: Router mit Preis `-1` (z. B. `openrouter/auto`) galten als „kostenlos“ – jetzt „Preis je nach Modell, braucht Guthaben“.

## 0.21.0 — Zugang ändern, Vaultwarden-Eintrag zuordnen, FRITZ!Box-2FA per TOTP

### Added
- **`app/vault.py`:** `vault_list` (Anmelde-Einträge ohne Passwort/TOTP, Suche in Name/Benutzer/Adresse/Ordner, ohne Papierkorb), `link` (vorhandenen Eintrag als Zugang, `StoredSecret.linked`), `usage` (wer benutzt welchen Zugang, jetzt auch FRITZ!Box und ihre Sicherung), `totp_for` (Base32/otpauth://, lesbare Fehlermeldung), `get(..., fresh=True)`. Verknüpfte Einträge: `put` schreibt nur Zugangsdaten (nie Name/Notizen), `remove` legt sie nicht in den Papierkorb.
- **`StoredSecret.linked`** (Spalte per `vault.SCHEMA_SQL` in `ensure_schema` von NAS, Backup und FRITZ!Box).
- **`routes/vault.py`:** `GET /api/vault/items?q=`, `GET/PUT /api/vault/systems/{fritzbox|nas}/{id}` (Zugang anzeigen; ändern oder `cipher_id` zuordnen; FRITZ!Box: Anmeldung vorher prüfen; bisheriger eigener Eintrag wird aufgeräumt, wenn ihn nichts mehr benutzt).
- **`app/fritzprobe.py`:** `FritzSecondFactor` (UPnP 866/867/868 mit `code`), `FritzBox.confirm_totp` (`twofactor.lua`: `tfa_start`, `tfa_googleauth_info`, `tfa_googleauth`, `tfa_active`; ein zweiter Versuch im nächsten Zeitfenster), `FritzBox.export_config_web` (`/cgi-bin/firmwarecfg`), `export_with_box` (mit TOTP: TR-064 ohne Warten, bei 866 Einmalkennwort über die Weboberfläche, scheitert das, die Bestätigung an der Box aus 0.19.1; ohne TOTP wie 0.19.1 plus Hinweis auf TOTP), `FritzBox.export_config(confirm=False)`, `check_login`. `export_config` liest den Zugang frisch.
- **App-Fähigkeit `system-access`**.
- Tests: `tests/test_vault_link.py`, 2FA-Ablauf in `tests/test_fritzprobe.py`.

## 0.20.0 — Härtung Geheimnis-Speicher

### Added
- **`secretbox`:** Schlüssel aus `RIMPERIO_SECRET_KEY_FILE` (vor `RIMPERIO_SECRET_KEY`, vor `<DATA_DIR>/secret.key`), Altschlüssel nur zum Lesen (alte `secret.key`, früheres JWT-Derivat), `needs_rewrap`, `rewrap`, `status`, `reset_cache`, `retire_legacy_file`; `RIMPERIO_SECRETBOX_STRICT`.
- **`vault.reencrypt_all`** (beim Start und nach dem Zurückspielen), **`vault.unreadable`**, **`vault.count_foreign`**; `test_connection` liefert `foreign_ciphers` und `warning`.
- **`GET /api/vault/key`, `POST /api/vault/key/reencrypt`, `POST /api/vault/key/retire-legacy`.**
- **Entsperren nach dem Neustart:** `vault_config.unlock_on_boot` – Master-Passwort nur im RAM (`vault._RAM`, `storable`, `apply_ram`, `is_locked`, `locked`, `paused`, `unlock_ram`, `lock`, `VaultLocked`). **`POST /api/vault/unlock`** (Master-Passwort + eigener Zweitfaktor, 5/min), **`POST /api/vault/lock`**; `PUT /api/vault/config` mit `unlock_on_boot`, `mfa_code`. `public_config.locked`. Ereignis **`vault_locked`** (`vault.locked_notice` nach dem Start). `backupjobs.tick`, `nas.tick`, `fritzprobe.tick` pausieren bei gesperrtem Tresor.
- **`backup.has_sensitive`**, Manifest-Feld `key_hint`, Ergebnis `secret_key_missing` beim Zurückspielen.
- Tests: `tests/test_secret_hardening.py`.

### Changed
- **Sicherung:** `nas_backup` ohne `secret.key`; sensible Bereiche nur mit Passwort (≥ 8 Zeichen) bzw. bei Backup-Aufträgen nur mit „Verschlüsseln“; `guard` nimmt ohne Passwort den Backup-Schlüssel des Servers. PBKDF2 600 000 Runden (`backup.KDF_ITERATIONS`, `backupjobs.KDF_ITER`).
- **`scripts/rimperio-update.sh`:** legt `secrets/secret_key` an, wenn er fehlt.

### Removed
- Stiller Rückfall `sha256(JWT_SECRET)` in `secretbox` – jetzt `SecretBoxError`.
## 0.19.1 — Konfigurationssicherung von FRITZ!Box und Synology

### Fixed
- **`app/fritzprobe.py`:** Zusätzliche Bestätigung an der Box (2FA) nach AVM „TR-064 Support – Authentication“: `FritzBox.soap(token=…)` setzt `<avm:token>` in den SOAP-Kopf, `soap_confirmed()` holt bei 866 die Bestätigung ein (`second_factor()`: `X_AVM-DE_Auth#SetConfig(start)`, `GetState` mit Token bis `authenticated`, höchstens `CONFIRM_WAIT` = 120 s, sonst `SetConfig(stop)`) und wiederholt die Aktion mit Token. `confirm_hint()` macht aus `NewMethods` („button,dtmf;*18136“) eine Anweisung. `export_config()` nutzt das, meldet `fritzbox_confirm` und läuft je Box nacheinander (Sperre). Fehler aus SOAP tragen ihren UPnP-Code (`exc.code`).
- **`app/backupjobs.py`:** FRITZ!Box-Auftrag schreibt den Hinweis zur Bestätigung in `run.detail.confirm` (+ `confirm_until`) und ins Protokoll, solange er wartet.
- **`app/nas.py`:** `config_backup()` mit `SYNO.Backup.Config.Backup` Version 1: `start` → `task_id`, `status` bis `finish` (höchstens `CONFIG_BACKUP_WAIT` = 600 s), `download` mit `task_id`. Version 2 ohne Aufgabe ergab 103.

### Added
- **`app/alerts.py`:** Ereignis `fritzbox_confirm` („FRITZ!Box: Bestätigung an der Box nötig“, per Vorgabe an, auch in der App).
- Tests: Bestätigung mit Token im SOAP-Kopf, Zeitüberschreitung, `confirm_hint`; DSM-Konfigurationssicherung mit Aufgabe.
## 0.19.0 — OpenRouter als KI-Anbieter

### Added
- **`app/ai.py`:** Anbieter `openrouter` (OpenAI-Schnittstelle unter `https://openrouter.ai/api/v1`, Vorgabemodell `openrouter/auto`, Kopfzeile `X-Title: RIMPERIO`, kein `HTTP-Referer`). Modellliste aus `/api/v1/models` mit Preis je 1 Mio. Token (`_openrouter_label`). Gilt für `ask`, `chat`, `ask_text` und `test_connection`.
- **Websuche:** `supports_native_web_search()` auch für `openrouter`; `ask_text(web_search=True)` hängt das Plugin `web` an, Quellen aus `message.annotations` (`url_citation`).
- `_json_or_error`: Hinweis bei HTTP 402 (Guthaben).
- Tests: `tests/test_ai_openrouter.py`.

## 0.18.0 — Grundpatches, NAS nach Stufe, Agent-Update, Meldungsziel

### Added
- **`app/agentupdate.py`:** Agent-Update. Ziel = `settings.app_version`; Zustand je Agent in `extra_data["agent_update"]` (`queued` → `running` → `restarting` → `done`/`failed`), fertig erst bei Check-in mit der Zielversion (`CONFIRM_MINUTES`). Einstellung `agent_update` (`auto`, `only_changed`, `batch`, `window`), Zustand `agent_update_state` (`paused`). Automatik im Takt (`loop()`): Vorreiter (Arbeitsplatz vor Server), dann Gruppen; ein Fehlschlag der Automatik hält sie für diese Version an. „Geändert?“ per GitHub-Vergleich der Tags (nur `agent/`, ohne `*.md`), gemerkt in `agent_update_changes`; Release-Dateien werden vorher geprüft. Skripte: Linux `rimperio-helper agent-update`, Rückfall mit vollem sudo auf den Installer der Version; Windows MSI/exe mit Prüfsumme, Signatur gleich dem bisherigen Herausgeber, eingespielt über eine einmalige geplante Aufgabe (SYSTEM). Synology-Paket ausgenommen.
- **`routes/agentupdate.py`:** `GET /api/agent-update`, `PUT /config`, `POST /resume`, `POST /agents/{uid}`, `POST /all`. `GET /api/rmm/agents/{uid}` liefert `agent_update`.
- **Ereignis `agent_update_failed`** (Meldungen, App).
- **`app/nasplan.py`:** NAS-Updates nach Stufe (`classify`, `plan`, `firmware_step`), Freigaben je Stand (`_upd_approved`), Fehlschläge (`_upd_failed`) und geprüfte Stände (`_upd_verified`); `snapshot_from`/`compare` für den Dienste-Check. `AUTOMATION_REV = 2`: `notify` → `auto`.
- **`nas.py`:** Dienste-Check vor/nach jedem Paket-, Container- und DSM/TrueNAS-Update (`service_check`, `check_minutes`), Ergebnisse je Auftrag (`results`); `update_plan`, `approve`; eine Freigabe-Meldung je Stand (`nas_approve`). **`POST /api/nas/{id}/approve`**.
- **`notify.target_of`** und `target` in jeder Meldung (auch `/api/app/push`); `nas_id`, `fritz_id`, `agent_uid`/`link` in den Meldungsdaten von NAS, FRITZ!Box, RMM-Alarmen und Patch-Meldungen.
- **App-Fähigkeiten `agent-update`, `notification-target`**.
- **`patchmgmt`:** `DEFAULTS_REV = 2` mit `upgrade_defaults` (unveränderte alte Standardregeln und `approve_on` umstellen), `systems.baseline_first`, `baseline_only`.
- Tests: `tests/test_agent_update.py`, `tests/test_nas_tiers.py`, Grundpatches in `tests/test_patch_tiers.py`.

### Changed
- **Stufe `normal` = Grundpatch:** Sicherheitsupdates, Windows-Sicherheits-/kritische Updates und Rollups, Defender, MSRT, Edge/WebView2, Zeitzonen/Zertifikate. Läuft ohne KI-Prüfung (`review`) und eskaliert nur bei `failed_elsewhere`. `important.approve_on` Vorgabe `ai_risk`, `failed_elsewhere`; `ai_risk` nur bei Risiko „hoch“ oder Empfehlung „zurückhalten“.
- **NAS:** Automatik je Bereich `auto` statt `notify`; `refresh()` behält interne Zustände (`_…`) – die Update-Meldung kam bisher bei jeder Abfrage neu.

## 0.17.0 — Automatisch patchen, weniger Eigenbau, KI aus der App

### Added
- **`app/selfupdate.py` (Autopilot):** `images_now` (fremde Images alle 6 h statt im Wartungsfenster), `base_images` (Basis-Images der eigenen Container: `FROM` der Dockerfiles gegen die Registry, bei neuem Stand `updater.start_run("refresh")`), `host_reboot` (Neustart nach Kernel-Updates zu Beginn des Wartungsfensters). `host_security` jetzt per Vorgabe an: unattended-upgrades + needrestart bzw. dnf-automatic (Sicherheit, anwenden, Neustart bei Bedarf); einmalige Umstellung bestehender Installationen (`DEFAULTS_REV`, `HOST_SECURITY_REV`), erneuter Versuch nach 24 h bei Fehlschlag.
- **`scripts/rimperio-update.sh refresh`:** eigene Images als `:previous` markieren, `compose build --pull`, bei neuem Stand `up -d` und Gesundheitsprüfung, sonst Rückfall auf `:previous`.
- **`app/patchmgmt.py`:** `tiers.critical.security_auto` (Sicherheitskorrektur ohne Versionssprung → *Wichtig*) und `urgency.immediate.security_platforms` (Vorgabe `linux`, `docker`: Sicherheitsupdates ohne Neustart sofort).
- **App-Fähigkeit `ai-connect`** (`/api/app/bootstrap`): KI-Anbindung aus der App einrichten.
- **`.github/dependabot.yml`** und **`.github/workflows/dependabot-release.yml`** (Zusammenführen bei grüner CI und Smoke, Patch-Release, Auto-Release).
- Tests: Sicherheits-Dringlichkeit und -Herabstufung, Autopilot-Vorgaben und `FROM`-Erkennung, Anbieterwechsel ohne alten Schlüssel.

### Changed
- **`app/ai.py`:** Wechselt der Anbieter und kommt kein neuer Schlüssel mit, wird der alte gelöscht (statt ihn an die neue Gegenstelle zu schicken); `POST /api/ai/models` nimmt den gespeicherten Schlüssel nur für denselben Anbieter. Claude-Vorgabemodell `claude-opus-5-5`.
- **`app/stacks.py`, `app/containers.py`:** Tugtainer gilt als abgelöst (Nachfolger: Autopilot).
- `routes/about.py`: FAQ „Aktualisiert sich RIMPERIO von selbst?“ – ja, über den Autopiloten.

### Removed
- Ungenutzte Funktionen (`backupjobs.read_header`, `diskguard._low_level_days`, `pve.list_snapshots`, `tenancy.unscoped`, `vault.vault_list`, `secretbox.reset_cache`, `ai.list_openwebui_models`) und ungenutzte Importe.

## 0.16.0 — FRITZ!Box: Weboberfläche, Protokolle, Einstellungen, Konfigurationssicherung

### Added
- **`app/fritzweb.py` – Weboberfläche der Box im Browser:** Sitzung je Klick (`POST /api/fritzbox/{id}/web`: Anmeldung an der Box mit dem hinterlegten Benutzer, Schlüssel in der Adresse, Einmal-Code), `GET /api/fritzbox/web/{schluessel}/__rimperio/start` tauscht den Code gegen ein Cookie nur für diesen Pfad (HttpOnly, SameSite=Strict). Alles unter `/api/fritzbox/web/{schluessel}/…` geht über die Sonde an die Box; Service Worker (`__rimperio/sw.js`) und Umschreiben von HTML/CSS/JS legen Verweise mit `/` in den Sitzungspfad, `Location` ebenso, Cookies der Box bleiben am Server. Statische Dateien je Box und FRITZ!OS-Stand im Zwischenspeicher (64 MB, 1 h). 30 min ohne Anfrage bzw. 8 h, dann Abmeldung an der Box. CSP der Box-Seiten: Verbindungen und Formulare nur zu RIMPERIO.
- **`app/fritzprobe.py`:** `parse_scpd()` und `FritzBox.catalog()` (alle Dienste und Aktionen aus den SCPD-Beschreibungen), `call()` für jede beschriebene Aktion (nur bekannte Eingaben), `export_config()` (`DeviceConfig#X_AVM-DE_GetConfigFile`, Datei über die Sonde, Ersatzadresse wenn die Box ihre eigene IP nennt), `call_list()` (`X_AVM-DE_OnTel#GetCallList`), Portfreigaben (`GetGenericPortMappingEntry`, `AddPortMapping`, `DeletePortMapping` auf dem verbundenen WAN-Dienst), WLAN (`GetInfo`, `GetChannelInfo`, `GetBeaconAdvertisement`, `GetSecurityKeys`, `SetSSID`, `SetSecurityKeys`, `SetChannel`, `SetBeaconAdvertisement`, `SetEnable`).
- **API:** `GET /{id}/logs`, `GET /{id}/calls`, `GET|PUT /{id}/wlan[/{n}]`, `GET|POST /{id}/ports`, `POST /{id}/ports/delete`, `GET|POST /{id}/tr064`, `POST /{id}/export`, `GET /{id}/export-password`, `GET /{id}/backups`, `POST|GET|DELETE /{id}/web`.
- **App-Fähigkeit `fritzbox-full`** (`/api/app/bootstrap`): die App zeigt Oberfläche, Protokolle, Einstellungen, Sicherung und alle Funktionen nur, wenn der Server sie kann.
- **Backup-Auftrag `fritz_config`** (`app/backupjobs.py`): Konfiguration als `.export` an den Ort des Auftrags; `run_fritz_config_before_update()` vor `action("update")`.
- **Spalte `fritz_devices.export_secret_id`** (Kennwort der .export-Dateien im Tresor, `ALTER TABLE … ADD COLUMN IF NOT EXISTS` in `fritzprobe.ensure_schema`). Bleibt beim Entfernen der Box im Tresor – alte Sicherungen brauchen es.
- **Tests:** `tests/test_fritzweb.py` (SCPD, Anrufliste, Export mit Ersatzadresse, Portfreigaben, WLAN, Umschreiben, Sitzung mit Einmal-Code und Cookie, Zwischenspeicher, Wege im echten FastAPI).

### Changed
- **`SecurityHeadersMiddleware`:** unter `/api/fritzbox/web/` `X-Frame-Options: SAMEORIGIN` statt `DENY` und die eigene `Referrer-Policy` der Box-Seiten.
- **`FritzBox.soap()`:** UPnP-Fehler 713/714 (Ende einer Liste) nur noch als Info im Log.

## 0.15.2 — FRITZ!Box: SOAP-Fehler mit Code und Originaltext

### Fixed
- **`app/fritzprobe.py`:** UPnP-Fehler 401 ist „Invalid Action“, nicht „keine Berechtigung“ – wird jetzt als gewöhnlicher `FritzError` gemeldet (bisher `FritzAuthError`, das in `read_state` den ganzen Zustand abbrach statt nur den einen Teil). `FritzAuthError` nur noch für 606 und 866–868.

### Changed
- **`soap_error()`:** Meldung = unsere Deutung + `[Box: Fehler <code> „<errorDescription>“, Benutzer „…“]`; Code und Originaltext gehen nicht mehr verloren. Zusätzlich Warnung im Log mit Dienst, Aktion und Steueradresse.
- **`connect_box()`:** Scheitert `GetInfo`, hängt die Meldung an, welche Box geantwortet hat (`FritzBox.who()`: Modell, Version, Adresse) – falls unter der Adresse ein Repeater oder eine andere Box sitzt.
- **Tests:** `tests/test_fritzprobe.py` (606 mit Code, Text, Benutzer und Box; 401 kein Anmeldefehler; unbekannter Code behält den Text der Box).

## 0.15.1 — Rückweg in die App ohne Zwischenseite

### Changed
- **`GET /api/auth/sso/callback` (App):** Mit `Sec-Fetch-User: ?1` (der Navigation ging ein Fingertipp voraus) antwortet `_back_to_app()` mit `302` direkt auf `de.phytech.rimperio://sso?code=…` (bzw. `?error=…`), `Cache-Control: no-store`. Ohne Fingertipp wie bisher die Seite mit meta refresh und Knopf *Zur App* – Browser sperren den Sprung in ein fremdes Schema ohne Tipp.
- **Tests:** `tests/test_sso_app.py` (302 mit Fingertipp, Code danach einlösbar).

## 0.13.0 — FRITZ!Box über den Agent als Sonde

### Added
- **FRITZ!Box über einen Agent im selben Netz** (`app/fritzprobe.py`, Tabelle `fritz_devices`): TR-064 mit Digest-Anmeldung (Steueradressen aus `/tr64desc.xml`) für System, FRITZ!OS-Update, Internet, WLAN und Heimnetz; Weboberfläche (`login_sid.lua`, PBKDF2 bzw. MD5) für das Ereignisprotokoll mit Ereignis-ID, Ersatz `GetDeviceLog`. Alles über `app/relay.py` – dieselbe Weiterleitung wie beim NAS, Agent ab 0.5.0.
- **Ereignisprotokoll in die Logs** über `logingest.store_events` unter einer eigenen Gerätezeile (`device_type = "fritzbox"`), Einstufung `app/fritzbox.py`, Duplikate über den Duplikatschlüssel.
- **Takt** (60 s, je Box `poll_interval_sec`, Standard 300 s); ohne verbundene Sonde keine Abfrage, nach 15 min *nicht erreichbar*.
- **API** `/api/fritzbox`: Liste, `probes`, `search`, `connect`, Detail, `PUT`, `DELETE`, `refresh`, `action` (`reboot` mit `NEUSTART`, `update` mit `UPDATE`, `wake`).
- **Meldungen** `fritzbox_problem` (Standard an) und `fritzbox_update_available`; App-Kategorie `fritzbox`; App-Fähigkeit `fritzbox`.
- **Mandanten:** `fritz_devices` gehört einem Mandanten (der der Sonde), `/api/fritzbox` für Mandanten-Konten freigegeben.
- **Tests:** `tests/test_fritzprobe.py` (Anmeldeverfahren mit den AVM-Testwerten, Parser, kompletter Durchlauf über einen nachgebauten Agent mit Digest-Box).

### Changed
- Netzwerksuche: Hinweis zur FRITZ!Box zeigt auf die Sonde statt nur auf den n8n-Sammler.

## 0.12.0 — Ausgeschaltet ist nicht ausgefallen

### Added
- **`POST /api/rmm/agent/goodbye`** (`app/routes/rmm.py`, Agent-Token): `{"reason": "shutdown"|"sleep"|"stop"}` setzt `agents.goodbye_at`/`goodbye_reason`. Ein Check-in danach hebt die Abmeldung auf (30 s Überschneidung erlaubt).
- **Rolle je Rechner** (`app/rmm.py`): `device_role()` (Windows ohne „Server“ und macOS = Arbeitsplatz, sonst Server), `offline_mode()` mit Übersteuerung `agents.offline_alert` (`auto|server|workstation|never`, `PATCH /api/rmm/agents/{uid}`), `power_state()` (`online|off|offline`), `offline_alarm()`.
- **Schwellen:** `reboot_grace_minutes` (Standard 30) und `workstation_offline_hours` (Standard 0 = nie).
- **Ausgabe:** `power_state`, `role`, `offline_alert`, `offline_mode`, `goodbye_at`, `goodbye_reason`, `offline_expected` in `/api/rmm/agents`; `agents_off` in `/api/rmm/summary`; `power_state` in `/api/app/devices`.
- **Tests:** `tests/test_offline_power.py`.

### Changed
- **Offline-Wächter** (`sweep_once`): Arbeitsplätze, die sich abgemeldet haben, nie; Server nach Abmeldung erst nach der Neustart-Frist; Alarme, die keine mehr sind, werden still beendet (`resolve_alert(quiet=True)`, keine Entwarnung). Meldetexte sagen, ob sich der Rechner abgemeldet hat.
- `agents_offline` in `/api/rmm/summary` zählt nur noch Rechner, deren Schweigen ein Alarm ist.

## 0.11.1 — Live-Sitzung: Einrichtung repariert

### Fixed
- **`POST /api/remote/{uid}/live/prepare`** (`app/remote.py`, `LIVE_SETUP_PS`): kein `tvnserver -controlservice -shutdown` mehr (Meldungsfenster in Sitzung 0 ließ das Skript hängen) – stattdessen `Stop-Service`/`Start-Service`; Starttyp „Automatisch“.
- Download ohne Fortschrittsbalken (`$ProgressPreference`, sonst unter PowerShell 5.1 sehr langsam), Zeitlimit 180 s; `msiexec` mit Protokoll (`/l*v`), Exitcodes 3010/1641 gelten als Erfolg, bei Fehlern kommen Code, Hinweis und die Fehlerzeilen des Protokolls in die Ausgabe.
- Reparieren installiert neu, wenn der Dienst da ist, `tvnserver.exe` aber fehlt; legt den Registry-Schlüssel an, falls er fehlt.
- Jeder Schritt schreibt eine Zeile; Fehler enden mit `FEHLER: …` und Exitcode 1. Portprüfung per `TcpClient` mit Wiederholung statt `Test-NetConnection`.
- Test `tests/test_live_setup.py`.

## 0.11.0 — Remotedesktop repariert

### Fixed
- **RDP/Live-Sitzung brach nach 15 s ab** (`app/routes/remote.py`): Guacamole-JS gibt nach 15 s ohne Nachricht auf („Server timeout.“), der Server wartet aber bis zu 40 s auf den Tunnel des Agents und danach auf guacd. Bis die Verbindung steht, bekommt der Browser jetzt alle 5 s ein `nop` – und am Ende die echte Fehlermeldung statt eines Zeitlimits.
- **Verwaiste RDP-Verbindungen:** Hatte der Browser schon aufgegeben, baute das Backend die Verbindung trotzdem auf (guacd meldete sich mit den Zugangsdaten am Rechner an) und ließ Port und guacd-Verbindung offen. Jetzt wird abgebrochen und der Tunnel zum Rechner geschlossen; auch ein fehlgeschlagener guacd-Handschlag lässt nichts mehr offen.
- **Umlaute im Datenstrom** (`app/remote.py`): Daten von guacd werden schrittweise als UTF-8 dekodiert – ein auf zwei Pakete verteiltes Zeichen (Zwischenablage, Fenstertitel) zerbrach vorher die Längenangaben und beendete die Sitzung.
- **„Remotedesktop einschalten“** (`POST /api/remote/{uid}/rdp/enable`): wartet bis zu 30 s auf Port 3389 (der Listener braucht nach dem Einschalten ein paar Sekunden), Test über `TcpClient` statt `Test-NetConnection`. Klare Meldung, wenn eine Gruppenrichtlinie RDP verbietet, RDP an eine einzelne Netzwerkkarte gebunden ist oder auf einem anderen Port lauscht (typisch auf Windows Server).
- **RDP-Link für die App** (`GET /api/app/remote/{uid}/rdp`): `uri` im Schema von Microsoft (`rdp://full%20address=s:host:3389&username=s:…`); vorher `Name:Typ:Wert` wie in der .rdp-Datei, das die Windows App nicht auswertet.
- **Tests:** `tests/test_remote_guac.py`.

## 0.11.0 — Sicherheitsdurchsicht

### Security
- **Branding nur durch den Betreiber** (`app/branding.py`, `app/tenancy.py`): `PUT /api/branding/config`, `POST /api/branding/upload/*` und `POST /api/branding/reset` verlangen jetzt `auth.get_operator_admin` (Admin ohne Mandant). Vorher reichte jeder Admin – auch der eines Mandanten, der so das Branding (samt Custom-CSS) für Betreiber und alle anderen Mandanten ändern oder löschen konnte. `/api/branding` steht für Mandanten zusätzlich nur noch lesend in der Positivliste.
- **API-Doku hinter Anmeldung** (`app/main.py`): FastAPI liefert Doku und Schema nicht mehr selbst aus. Eigene Routen für `/api/docs`, `/api/redoc`, `/api/openapi.json` nehmen ein Ticket (Zweck `api-docs`, wie es die Oberfläche unter „Über“ schon schickte – geprüft wurde es bisher nicht), ein Doku-Cookie (`rimperio_docs`, HttpOnly, SameSite=Strict, Pfad `/api`, 1 h) oder einen Bearer-Token eines Betreiber-Admins. Ohne: 401.
- **Einmal-Tickets** (`app/auth.py`): Tickets tragen eine `jti`; `admin_from_token` löst jede nur einmal ein (Merkliste im Speicher bis zum Ablauf). Ein abgelehntes Ticket (falscher Zweck/Benutzer) wird dabei nicht verbraucht.
- **Tests:** `tests/test_security_hardening.py`.
- **Server-Installer** (`install.sh`): die `.env` (Datenbank-Passwort, JWT-Secret, Startpasswort) entsteht mit Rechten 600 – vorher kurz mit den Vorgaberechten (meist 644) geschrieben und erst danach eingeschränkt.

## 0.11.0 — Dienste-Status, API-Doku

### Added
- **`GET /api/health/services`** (`app/status.py`, angemeldet): Dienste-Status mit `overall` (ok/warn/fail), je Dienst `status`, `summary`, `detail`, `latency_ms`. Proben: API, Datenbank (`SELECT 1`), Log-Eingang und Hintergrundaufgaben (Wachhund), Server-Ressourcen, Caddy (Admin-Socket), Weboberfläche, Syslog (TCP 514), guacd (TCP 4822), Agents (Schwelle „offline nach“ der RMM-Einstellungen). Alle gleichzeitig, je 3 s Zeitlimit (`STATUS_PROBE_TIMEOUT`), 10 s zwischengespeichert (`STATUS_CACHE_SECONDS`), `?force=true` misst sofort. Ausfall von guacd oder fehlende Agents färben nur gelb.
- **ReDoc** unter `/api/redoc` (Admin-Ticket wie Swagger); `GET /api/openapi.json` nimmt auch den Admin-Login im `Authorization`-Kopf (für die API-Referenz der Oberfläche). Titel „RIMPERIO API“ mit Beschreibung der Anmeldung; `/api/docs-mode` für die Oberfläche.
- **App-Fähigkeit `service-status`** in `/api/app/bootstrap`.
- **Tests:** `tests/test_api_docs.py`, `tests/test_service_status.py`.

### Fixed
- **API-Doku wieder nur für Administratoren:** Der Schutz aus „Angriffsfläche Teil 2“ (`RIMPERIO_API_DOCS`) war bei einer Zusammenführung verloren gegangen – `/api/docs` und `/api/openapi.json` waren seitdem ohne Anmeldung offen.

## 0.11.0 — Agent per Active Directory (GPO)

### Added
- **`POST /api/rmm/gpo-package`** (`app/routes/rmm.py`, nur Administratoren): ZIP für den Domänencontroller mit `rimperio-agent.msi` (aus dem Release, 12 h zwischengespeichert; fehlt es, lädt das Einrichtungsskript es), `Install-RimperioAgent.ps1`, `Deploy-RimperioGpo.ps1`, `rimperio-gpo.json` und `LIESMICH.txt`. Legt eine eigene Einladung an („GPO <Name>“, Standard 365 Tage / 500 Rechner, optional nur aus bestimmten Netzen); GPO- und Ordnername werden auf harmlose Zeichen geprüft, Server-Adresse ohne Leerzeichen/Anführungszeichen. Eintrag im Systemtagebuch (`gpo.package`), Kopf `X-Rimperio-Msi`.
- **`app/gpopackage.py`** baut das Paket; die Skripte liegen unverändert unter `app/assets/gpo/` (UTF-8 mit BOM für Windows PowerShell 5.1), Eingaben nur in der JSON-Datei.
- **Tests:** `tests/test_gpopackage.py` (Inhalt, Konfiguration, BOM, kein Schlüssel in den Skripten, Paket ohne MSI, Namensprüfung).

## 0.11.0 — Container auf dem NAS

### Added
- **`app/nascontainers.py`:** Container auf dem NAS über dessen Web-API. Synology (`SYNO.Docker.Container|Image|Project`, Container Manager bzw. Docker-Paket): Container, Images (`upgradable`), Projekte lesen; Start/Stopp/Neustart (`name` JSON-kodiert wie die DSM-Oberfläche, sonst zweiter Versuch); Update: erst Container Manager selbst (`Image.upgrade_start`), sonst `Image.pull_start` und Neuerzeugen über das Projekt (`Project.stop_stream`/`start_stream`) bzw. – nur mit `automation.container_recreate` – Einstellungen exportieren (`Container.Profile.export`, im Vorgang aufbewahrt), löschen, neu anlegen; Compose-Datei lesen/ersetzen (`Project.get`/`update`). Ohne `upgradable` fragt RIMPERIO die Registry (`containers.remote_digest`) und vergleicht mit dem `digest` des Images. TrueNAS SCALE: `GET /app`, `/app/start|stop`, `/app/upgrade`, `/app/pull_images` (mit `redeploy`), Warten auf den Job.
- **Zustand und Updates:** `state.containers` bei jeder Abfrage, `updates.containers` (anstehend), `updates_summary.containers`; tote/ständig neu startende Container unter *Probleme*; Prüfliste beim Einrichten nennt die Container.
- **Automatik:** `automation.containers` (`off`/`notify`/`auto`, Standard `notify`), `container_exclude`, `container_recreate` (Standard aus). Im Wartungsfenster nach den Paketen; Hinweis auf neue Images einmal je Stand.
- **API:** `POST /api/nas/{id}/update` mit `what: "containers"`; `GET /api/nas/{id}/containers`; `POST /api/nas/{id}/containers/{name}/action`; `POST /api/nas/{id}/projects/{pid}/action`; `GET|PUT /api/nas/{id}/projects/{pid}`. Alles als NAS-Vorgang (`container_update`, `container_action`, `project_action`, `project_save`) mit Protokoll, Systemtagebuch und Meldung.
- **Tests:** `tests/test_nas_containers.py` (Lesen, Registry-Abgleich, Aktionen mit zweiter Schreibweise, Update über Container Manager, über das Projekt, nur Laden, Neuerzeugen mit gesichertem Profil, kein Eingriff ohne Profil, Paket-Container, TrueNAS-Apps).

## 0.11.0 — Windows per WinRM einbinden

### Added
- **Windows-Rechner per IP einbinden** (`app/onboard_win.py`): PowerShell Remoting über WinRM (`pypsrp`, Negotiate/NTLM). Ablauf wie beim Linux-Weg: Erreichbarkeit und Zertifikat ohne Anmeldung prüfen, Administratorrechte, PowerShell ≥ 4 und 64 Bit prüfen, `install-agent.ps1` vom Server (nicht aus dem Netz) nach `%TEMP%` schreiben, mit einer Einladung (1 h, einmalig, `windows_agent`) in einem eigenen `powershell.exe` ausführen und wieder löschen, Dienst `rimperio-agent` prüfen, auf Anmeldung und erste Logs warten. Einladung und Standort gehen als Parameter, nie in den Skripttext; in Meldungen ist die Einladung geschwärzt. Zugangsdaten nur für den Vorgang (`Credentials.wipe()`), Tagebuch `onboard.ok`/`onboard.failed`.
- **Zertifikatsbindung:** Bei HTTPS (5986) bestätigt der Administrator das Zertifikat (SHA-1-Fingerabdruck wie in `winrm enumerate winrm/config/listener`, dazu SHA-256); die Verbindung erwartet danach genau dieses Zertifikat (urllib3 `assert_fingerprint`) – ein anderes bricht ab, bevor Zugangsdaten fließen. Selbstsignierte Zertifikate gehen damit. HTTP (5985) nur mit `accept_http` (Inhalt per NTLM verschlüsselt, Gegenstelle nicht nachweisbar).
- **API:** `GET /api/discovery/devices/{id}/winrm` (offene WinRM-Wege, Zertifikat), `POST /api/discovery/devices/{id}/onboard-windows` (`username`, `password`, `transport`, `cert_sha256`, `accept_http`, `site`); Fortschritt wie bisher über `GET …/onboard`. Verbindungsfehler mit Abhilfe (Anmeldung abgelehnt, kein Admin/`LocalAccountTokenFilterPolicy`, WinRM aus, Firewall, Zertifikat abweichend).
- **Abhängigkeit:** `pypsrp==0.8.1`.
- **Tests:** `tests/test_onboard.py` (Linux: welcher Installer mit welcher Einladung; Windows: Ablauf mit nachgebauter Sitzung, kein Admin, alte PowerShell, 32 Bit, fehlgeschlagener Installer ohne Einladung in der Meldung, Dienst steht; Zertifikat lesen und Bindung gegen einen echten TLS-Server, passend und abweichend).

### Changed
- **Linux per SSH** (`app/onboard.py`): Mit RMM-Agent wird nur noch der RIMPERIO-Agent (`install-agent.sh`) eingerichtet und nur eine Einladung erzeugt. Vorher lief zuerst der frühere Log-Agent, den `install-agent.sh` seit 0.7.1 gleich wieder ablöste. Ohne RMM-Agent wie bisher nur der Log-Agent; python3 wird nur dafür verlangt.

## 0.11.0 — Analyse-Chat

### Added
- **Analyse-Chat** (`app/chat.py`): Frage in Alltagssprache, RIMPERIO stellt den Lagebericht selbst zusammen – in der Frage genannte Geräte (Name, Kurzname, IP), Logzeilen (Gerät, Stichworte, Warnungen/Fehler; höchstens `max_logs`), Häufungen über alle Zeilen im Zeitraum, aktive Alarme, fehlgeschlagene Prüfungen, offline Rechner, NAS mit Problemen, fehlgeschlagene Patch-Läufe, offene Meldungen, für Betreiber das Systemtagebuch. Zeitraum 24 h oder aus der Frage. Antwort „Das hier könnte es sein: …“ mit Belegen `[#ID]`; die belegten Zeilen kommen als `evidence` zurück. Mandanten-Trennung wie überall.
- **`POST /api/app/chat`**, **`GET /api/app/chat/status`** (`app/routes/chat.py`): für App (und Kunden-Konten); Verlauf schickt die App mit. Fähigkeit `ai-chat`.
- **`POST /api/webhook/{id}/chat?token=…`**: Analyse-Chat für n8n mit dem Token eines Webhooks; Verlauf je `conversation` eine Stunde im Speicher, `reset`; Hostnamen-Filter des Webhooks gilt; 20/min.
- **Telegram nativ** (`app/telegram_chat.py`): derselbe Bot wie für Meldungen beantwortet Fragen (Long-Polling, kein offener Port). Einstellung `channels.telegram.chat_enabled`/`chat_ids` (leer = `chat_id`); nicht freigeschaltete Chats bekommen nur ihre ID. `/neu`, `/stunden N`, `/id`, `/hilfe`. Liegengebliebene Nachrichten älter als 15 min werden übersprungen. Ein Webhook am Bot (n8n) wird nicht gelöscht – der Konflikt steht in `GET /api/alerts/config` → `telegram_chat`. Jede Frage im Systemtagebuch (`ai`/`chat.telegram`).
- **`ai.chat()`**: Gespräch mit mehreren Runden für alle Wege (Claude, OpenAI, Open WebUI, Ollama, OpenAI-kompatibel, n8n mit `kind: "chat"`). Neuer Anweisungsbereich `chat` mit Vorlagen.
- **Tests:** `tests/test_chat.py` (Stichworte, Zeitraum, Geräte, Verlauf, Telegram-Aufteilung, n8n-Payload; Lagebericht gegen SQLite, wenn `aiosqlite` da ist).

### Security
- `server/n8n/telegram-chat-flow.json` enthielt eine echte Webhook-Adresse mit Token – durch den Platzhalter ersetzt.

## 0.15.0 — Installer je Mandant

### Added
- **Installer-Katalog** (`app/installers.py`): PowerShell, MSI, Linux, Synology-Paket. Je Mandant Auswahl, Standort und Linux-sudo-Stufe in `tenants.installers` (JSON, Spalte kommt beim Start per `ALTER TABLE`); leer = alle, „Standard“, `limited`. Der Betreiber bekommt immer alle.
- **API:** `GET /api/agent-tokens/installers?tenant_id=` – angebotene Installer, Standort, sudo-Stufe und (für den Betreiber) die wählbaren Mandanten. Mandanten-Admins bekommen immer ihren eigenen.
- **`installers`** in `POST|PUT /api/tenants` und in jeder Mandanten-Antwort.
- **Tests:** `tests/test_installers.py`.

### Changed
- **`POST /api/agent-tokens`:** `tenant_id = 0` heißt ausdrücklich „Betreiber“, auch wenn die Ansicht auf einen Mandanten zeigt (bisher bekam der Schlüssel dann den Mandanten der Ansicht).
- **`POST /api/nas/dsm-package`** nimmt `tenant_id` wie die Zugangsschlüssel. **`POST /api/nas/{id}/install-package`** legt die Einladung für den Mandanten des NAS an statt für den der Ansicht.

## 0.10.0 — RDP-App des Handys durch den Agent-Tunnel

### Added
- **`POST /api/app/remote/{uid}/rdp/tunnel`** (`app/routes/mobile.py`, Admin): legt eine rohe Tunnel-Sitzung zu `127.0.0.1:3389` an (Auftrag `tunnel`, `kind: tcp`) – ohne Zugangsdaten, ohne guacd. Antwort mit `ws`. Eintrag im Systemtagebuch (`app.remote.rdp_tunnel`). Fähigkeit `rdp-tunnel` in `/api/app/bootstrap`.
- **`WS /api/remote/sessions/{id}/tcp`** (`app/routes/remote.py`, Ticket `console`): binäre Nachrichten = Bytes der RDP-Verbindung in beide Richtungen; Text nur zur Steuerung (`ready`, `error`, `closed` an die App, `close` von ihr). Was die App vor `ready` schickt, wartet in der Warteschlange zum Agent. Nur für rohe Sitzungen des eigenen Kontos, je Sitzung genau eine Verbindung.
- **`open_tunnel()`** (`app/routes/remote.py`): Sitzung + Tunnel-Auftrag an einer Stelle, für Browser und App.
- **Tests:** `tests/test_remote_tunnel.py` (App ⇄ Server ⇄ Agent über beide WebSockets, Bytes vor dem Agent, Fehler des Agents, falsches Ticket, fremdes Konto, Guacamole-Sitzung nicht roh abgreifbar und umgekehrt, nur eine Verbindung je Sitzung, Auftrag an den Agent, `rdp://`-Format).

### Changed
- **`Session.raw` / `client_attached`** (`app/remote.py`): rohe Sitzungen gehen nicht über `/guac`, Guacamole-Sitzungen (mit RDP-Kennwort) nicht über `/tcp`; eine zweite Verbindung auf dieselbe Sitzung wird abgelehnt.

### Fixed
- **`GET /api/app/remote/{uid}/rdp`:** `uri` im Format der Microsoft-RDP-Apps (`rdp://full%20address=s:host:3389&username=s:…`); vorher fehlte das `=`.

## 0.15.0 — RDP im Browser repariert

### Fixed
- **Tests:** `tests/test_guacd_compose.py` prüft, dass guacd bei `read_only: true` ein beschreibbares `/home/guacd` hat (sonst scheitert jede RDP-Verbindung).

## 0.9.0 — Systemliste vor Updates

### Added
- **Systemliste je Rechner** (`app/systemlist.py`, Tabelle `system_lists`): Der Agent erkennt über `health_snapshot` laufende Dienste und Container; auf Proxmox-Knoten kommen die laufenden VMs/LXC des Knotens dazu. Die Liste wird einmal bestätigt (einzelne Einträge herausnehmbar), Meldung `confirm_systems` an Glocke und App, Einträge im Systemtagebuch (`systems.detect|confirm|revoke`).
- **API:** `GET /api/patching/systems`, `GET /api/patching/agents/{uid}/systems`, `POST …/systems/detect`, `POST …/systems/confirm`, `POST …/systems/revoke`; `POST /api/patching/runs/{id}/snapshot/delete?force=true`.
- **Richtlinie `systems`:** `require_confirmation`, `check_before_delete` (Standard beide an).
- **Tests:** `tests/test_systemlist.py`.

### Changed
- **Updates erst nach bestätigter Systemliste** (`app/patchmgmt.py`): `install_now` (Weboberfläche, App, RMM) antwortet mit Hinweis statt Lauf; Wartungsfenster- und Sofort-Läufe starten nicht. Die erste Erkennung läuft mit der Patch-Suche von selbst an.
- **Prüfung nach dem Update** schließt die bestätigten Systeme ein (ohne Liste: Gesundheitsbild vorher).
- **Sicherung löschen erst nach Prüfung aller Systeme:** nach Ablauf der Frist und bei „jetzt löschen“ ein frisches Gesundheitsbild; fehlt ein System, bleibt die Sicherung (`keep`) mit kritischer Meldung, antwortet der Rechner nicht, neuer Versuch in 6 h. Ergebnis in `snapshot.final_check`.

## 0.8.2 — Live-Shell in der App

### Added
- **Fähigkeit `live-shell`** in `/api/app/bootstrap` (`app/routes/mobile.py`): Die App öffnet die Shell auf Rechnern mit Agent jetzt live über denselben Tunnel wie die Weboberfläche (`POST /api/remote/{uid}/sessions` mit `kind=shell`, dann `WS /api/remote/sessions/{id}/shell` mit Ticket `console`). Ohne die Fähigkeit bleibt die App bei den Einzelbefehlen (`/api/app/remote/{uid}/exec`), die weiter bestehen.
- **Smoke-Test:** Live-Shell über den Agent-Tunnel (`.github/scripts/live_shell.py`) – Sitzung anlegen, WebSocket öffnen, tippen, Antwort als Dienstkonto `rimperio` binnen 30 s.

## 0.8.1 — Tägliche Erinnerung an Server-Updates

### Added
- **Tägliche Update-Erinnerung per App-Push** (`app/selfupdate.py`): Liegt auf GitHub ein neuerer Server-Stand (`updater.version_check`, jeder Kanal), legt der Autopilot einmal am Tag ab `reminder_time` (Standard 09:00, Zeitzone des Wartungsfensters) eine Meldung im Eingang an – die App holt sie über `/api/app/push` und zeigt sie als Benachrichtigung. Gilt auch bei ausgeschaltetem Autopilot. Keine Erinnerung, solange das Update läuft oder gleich startet, und nicht für übersprungene Versionen. Die Erinnerung vom Vortag wird als gelesen markiert. Wartet die Version auf eine Freigabe, trägt die Erinnerung `action = rimperio_update` (Freigeben direkt in der App). Nur Eingang/App, keine tägliche Mail.
- **Einstellungen:** `daily_reminder` (Standard: an) und `reminder_time` (HH:MM) in `GET|PUT /api/updates/auto`; Zustand `last_reminder`.
- **Tests:** `tests/test_selfupdate.py` (`reminder_due`).

## 0.8.0 — Single Sign-on für die App

### Added
- **`GET /api/auth/sso/start?app_challenge=<…>`** (`app/routes/sso.py`): Anmeldung aus der App. `app_challenge` ist `base64url(SHA-256(Prüfwert))` wie bei PKCE; der Merkzettel (`app/sso.py`, `flows`) merkt ihn sich. Rückadresse bei Microsoft unverändert (`/api/auth/sso/callback`).
- **Rückweg in die App:** Der Callback antwortet bei App-Anmeldungen mit einer kleinen Seite (eigene CSP ohne Skript, `no-store`), die per `meta refresh` und Knopf auf `de.phytech.rimperio://sso?code=<Einmal-Schlüssel>` bzw. `?error=<Text>` weiterleitet – auch Fehler und Abbrüche landen in der App statt auf der Web-Anmeldeseite.
- **`POST /api/auth/sso/app/exchange`** (`{code, verifier}`, 20/min): löst den Einmal-Schlüssel (2 min, einmalig, nur im Arbeitsspeicher) gegen ein Access-Token ein – nur mit dem passenden Prüfwert. Ein abgefangener Schlüssel ist ohne ihn wertlos; über `/api/auth/app-token/exchange` ist er nicht einlösbar. Eintrag `sso.login` (`client: app`) im Systemtagebuch.
- **`GET /api/auth/sso/status`** liefert `app: true`; **`/api/app/bootstrap`** nennt `user.auth_source` (`sso`, `ldap`, `local`).
- **Tests:** `tests/test_sso_app.py`.

### Changed
- **Zweitfaktor bei Single Sign-on:** Die SSO-Anmeldung der App verlangt – wie der Web-Weg – keinen RIMPERIO-Zweitfaktor; die MFA liegt beim Anbieter (Entra ID).

## 0.7.1 — Logs über den Agent

### Added
- **`POST /api/rmm/agent/logs`** (`app/routes/rmm.py`): Logzeilen vom RIMPERIO-Agent, angemeldet mit seinem persönlichen Token – kein eigener Log-Schlüssel. Bis 5000 Einträge, bei voller Platte 503 mit Retry-After.
- **Check-in liefert `logs`** (`enabled`, `min_level`); Einstellung `rmm_agent_logs` (Standard: an, ab Info), `PUT /api/rmm/settings/logs`, in `GET /api/rmm/settings`. Je Gerät abschaltbar über `extra_data.agent_logs = "off"`.
- **`POST /api/pve/hosts/{id}/nodes/{node}/install-agent`** (`app/routes/pveconsole.py`): installiert den RIMPERIO-Agent auf dem Proxmox-Knoten über die Knoten-Shell (termproxy, ohne SSH); Schlüssel und Standort werden auf harmlose Zeichen geprüft, Eintrag im Systemtagebuch.
- **Tests:** `tests/test_agent_logs.py`.

### Changed
- **Abmelden/Entfernen des Agents:** Ein Gerät bleibt nur stehen, wenn es Logs aus anderen Quellen hat (Syslog, früherer Log-Agent, Sammler) oder einen eigenen Log-Schlüssel. Die eigenen Logs des Agents halten es nicht – sie bleiben nach dem Löschen ohne Gerätebezug in der Suche.
- **`app/logingest.py`:** die Verarbeitung einer HTTPS-Lieferung (Sperrregeln, Dubletten, Wiederholungen, Duplikatschlüssel, Einfügen in Stücken) aus `main.py` herausgelöst – `/api/agents/ingest` und `/api/rmm/agent/logs` nutzen denselben Weg. `extra_data.ingested_via` ist `https` bzw. `agent`.

## 0.7.0

### Added
- **Paketquelle für das Synology-Paketzentrum** (`app/routes/dsmsource.py`, ohne Anmeldung): `GET|POST /api/dsm/packages` liefert die Paketliste im Format der Synology-Paketquellen (`packages`, `keyrings`), `GET /api/dsm/packages/<datei>.spk` das Paket, `icon_72.png`/`icon_256.png` die Symbole. Das Paket der Quelle trägt keine Einladung (Updates behalten die Anmeldung; eine Neuinstallation fragt sie im Assistenten ab), Server-Adresse aus `public_url`. Je Adresse eine Stunde zwischengespeichert; 60 bzw. 20 Abrufe je Minute.
- **Reproduzierbare Pakete** (`app/dsmpackage.py`): fester Zeitstempel in tar und gzip, `md5` im Ergebnis – gleiche Eingaben ergeben dieselbe Datei (Prüfsumme in der Paketliste passt zum Download).
- **Tests:** `tests/test_dsmpackage.py` (Paketliste per GET und POST, Download mit passender Prüfsumme und Größe, keine Einladung im Paket, Symbol, unbekannte Datei, gleiche Prüfsumme bei gleichem Inhalt).

## 0.6.0

### Added
- **DSM-Paket mit App im Hauptmenü** (`app/dsmpackage.py`): `ui/config` (App `com.rimperio.agent`, nur Administratoren), `ui/index.cgi` (übergibt an `rimperio-agent dsm-ui`; ist das Programm zu alt oder fehlt es, eine Hinweisseite), Symbole; INFO `dsmuidir`/`dsmappname`.

### Fixed
- **INFO des Pakets:** Entwickler und Herausgeber „Phydran6“ wie beim Windows-Agent (vorher „RIMPERIO“), Links aufs GitHub-Profil (`maintainer_url`), aufs Repository (`distributor_url`) und auf die NAS-Anleitung (`support_url`), `description_ger`, Beschreibung nennt die App und den Weg für Updates; ein `"` im Wert wird ersetzt (würde die INFO-Zeile für DSM zerbrechen).
- **Startskript des Pakets:** startete den Agent mit `run` (Weg über einen Dienstmanager) statt `foreground`; Eingabe jetzt `/dev/null`, Stopp wartet bis 10 s, neu `restart`.
- **Tests:** `tests/test_dsmpackage.py` (Aufbau, App, Start/Status/Neustart/Stopp und `index.cgi` mit nachgebautem Agent).

## 0.5.2

### Fixed
- **NAS-Paket-Updates (Synology):** `extra_values` geht jetzt als JSON-Zeichenkette (`"{}"`) an DSM; als Objekt (`{}`) lehnte `Installation.install` mit `{"name": "extra_values", "reason": "type"}` ab. Betrifft die Installation der geladenen Datei (Ausweichweg nach 4501 bei `upgrade`) und die direkte Installation des RIMPERIO-Pakets. Neuer Zwischenversuch `upgrade` mit `path` der geladenen Datei; der Versuch mit JSON-kodierter `task_id` entfällt (brachte am NAS dasselbe 4501).

## 0.5.1

### Fixed
- **NAS-Paket-Updates (Synology):** `Installation.upgrade` scheiterte mit 4501, obwohl der Download „fertig“ war. Jetzt: Status-Antwort mit `success: false` gilt als Fehler; `Download.check` liefert Version und Datei – passt die Version nicht (liegengebliebener Download eines früheren Versuchs), wird er gelöscht (`Installation.delete`) und neu geladen; `Installation.check` vorab (Volume). Lehnt DSM `upgrade` ab, folgen `upgrade` mit JSON-kodierten Angaben und zuletzt `install` der geladenen Datei (`path`, `volume_path`, `force`) wie bei einer manuellen Installation. Danach wird die installierte Version nachgeprüft (bis 3 min); „Erfolg“ ohne neue Version gilt als Fehler. Das Protokoll nennt Download-Dauer, geprüfte Datei und jeden abgelehnten Versuch; Paketzentrum-Fehler tragen ihre Nummer.
- **Backup-Aufträge:** `keep_last` = 0 wurde mit 422 abgelehnt (`ge=1`), obwohl die Oberfläche 0 anbot. 0 heißt jetzt „nur nach `keep_days`“, die neueste Sicherung bleibt immer; sind `keep_last` und `keep_days` beide 0, kommt eine verständliche Meldung.
- **Tests:** `tests/test_nas_dsm.py` (4501 → Installation der Datei, liegengebliebener Download, Versionsprüfung).

## 0.5.0

### Added
- **HTTPS-Weiterleitung über einen Agent** (`app/relay.py`): Warteschlange je Agent im Speicher, `forward()` stellt eine HTTP-Anfrage über den Agent und wartet auf die Antwort (Zeitgrenze + `REPLY_SLACK`), `AgentTransport` als httpx-Transport – der NAS-Code bleibt unverändert. Fehlerarten des Agents (`connect`, `timeout`, `tls`, `denied`) werden zu httpx-Fehlern mit Klartext. `peer_certificate()` holt das Zertifikat vom Agent aus gesehen.
- **Agent-Schnittstelle:** `POST /api/rmm/agent/wait` nimmt `{"caps": [...]}` an und liefert neben `commands` auch `relay` (Anfragen für Agents mit der Fähigkeit `relay`); neu `POST /api/rmm/agent/relay-results`. Ältere Agents merken nichts.
- **NAS an einem anderen Standort:** Spalte `nas_devices.via_agent_id` (FK `agents`, `ON DELETE SET NULL`, beim Start nachgezogen). `probe`, `certificate`, `Synology`, `TrueNas`, `connect`, `refresh`, Updates und `_await_back` laufen damit über den Agent. Prüfliste mit Eintrag „Weg“. SNMP: Das SNMP-Gerät bekommt den Agent als Abfragepunkt (`poller = agent_uid`), keine Prüfung vom Server aus. Gleiche Adresse (`127.0.0.1`) an mehreren Standorten zählt je Weg als eigenes NAS bzw. SNMP-Gerät.
- **API:** `GET /api/nas/relay-agents` (Agents mit `ready`, `live`, `capable`, `on_nas`, `appliance`, letzter Antwortzeit); `via_agent_id` bei `POST /api/nas/probe`, `POST /api/nas/connect` und `PUT /api/nas/{id}` (nur wenn angegeben; `null` = direkt). Liste und Detail tragen `via_agent_id`, `relay` und `via_agent`. Nur Agents, die der Benutzer sieht (Mandant).
- **Tests:** `tests/test_nas_relay.py` (Hin- und Rückweg, DSM über den Agent, Fehlerarten, Zeitüberschreitung, fremde und unbekannte Antworten, verfallene Anfragen, Zertifikat).

## 0.4.0

### Added
- **Fernzugriff** (`app/remote.py`, `app/routes/remote.py`): Sitzungen `shell|rdp|vnc` je Administrator, WebSocket des Agents unter `/api/rmm/agent/tunnel/{id}` (Agent-Token), Browser unter `/api/remote/sessions/{id}/shell` bzw. `/guac` (Ticket `console`). Guacamole-Relais mit Handschlag zu guacd; guacd verbindet sich mit einem Port des Backends, der in den Tunnel führt. `POST /api/remote/{uid}/rdp/enable`, `POST /api/remote/{uid}/live/prepare` (TightVNC nur localhost, Passwort je Rechner aus dem Server-Geheimnis abgeleitet).
- **Autopilot** (`app/selfupdate.py`): Releases je Stufe (PATCH/MINOR automatisch, MAJOR bzw. `[Freigabe]`/`BREAKING` nur mit Freigabe), Sicherheits-Releases ohne Wartungsfenster, fremde Images, `unattended-upgrades` auf dem Host. Meldung mit Aktion `rimperio_update`. API `GET|PUT /api/updates/auto`, `POST /api/updates/auto/{approve,skip,check}`, `GET|POST /api/app/server/autopilot`.
- **Docker-Stacks** (`app/compose.py`, `app/routes/compose.py`): `GET /api/rmm/docker-hosts`, `GET|PUT /api/rmm/agents/{uid}/stacks/{project}`, Aktionen und Sicherungen; Prüfung mit `docker compose config` vor dem Schreiben, Sicherung `.rimperio-<zeit>.bak`, Zurückholen bei fehlgeschlagenem Ausrollen.
- **S3 als Backup-Ort** (boto3, Multipart), Spalte `backup_targets.options`; Vorlagen für bekannte Anbieter.
- **DSM-Paket** (`app/dsmpackage.py`): `.spk` (noarch, DSM 7) mit vorbelegter Einladung; `POST /api/nas/dsm-package`, `POST /api/nas/{id}/install-package`.
- **KI:** Anbieter `ollama` und `openai_compatible`, `POST /api/ai/models` für alle Anbieter (auch ungespeichert), Anweisungen je Bereich (`prompts`, `ai.prompt_for`), `verify_tls`.
- **Raspberry Pi:** `POST /api/rmm/agents/{uid}/reboot`, `POST /api/rmm/agents/{uid}/pi-check`; `/api/nas/special` mit Hinweisen, offenen Updates und `log_only`.

### Changed
- Backup: neue Orte nur außerhalb des Servers; Aufträge (RIMPERIO, Ordner, NAS-Konfiguration) brauchen einen solchen Ort; Läufe auf „Ordner am Server“ werden abgelehnt.
- DSM: eigener Sitzungsname je Verbindung, erneute Anmeldung bei Code 106/107/119, Paketzentrum-Fehler als Klartext.
- Open WebUI ohne interne Vorgabe-Adresse; Adressen werden normalisiert.

### Fixed
- `pve.install_via_guest_agent`: Tupel-Liste als `data` → TypeError → HTTP 500.
- DB-Probelauf: Bereitschaft über TCP und PID 1 statt Init-Server; Vergleich gegen Zählung direkt vor/nach dem Abzug; `*_FILE`-Geheimnisse; Image-Variablen nicht übernommen.
- `POST /api/rmm/agent/enroll`: Zugriff auf abgelaufenes Objekt nach Rollback → HTTP 500 statt 409.
- Verbindungstests der Backup-Orte mit Zeitlimit.

## 0.3.0

### Added
- **Mandanten lizenzierbar und abrechenbar** (Nutzung bleibt frei): `licensing.real_tenants()` liefert die aktiven Mandanten; Lizenzmodell `per_tenant` zählt mit eingeschalteter Mandantenfähigkeit diese (auch ohne Geräte), `max_tenants` vergibt die Plätze in Anlage-Reihenfolge, Betreiber-Geräte belegen keinen.
- **Abrechnung:** `billing_config.tenant_fee` – Grundgebühr je Mandant und Monat für jeden angelegten Mandanten, auch ohne Geräte; je Mandant überschreibbar (`flat_fee` leer = Standard). Mandanten ohne Geräte stehen mit Grundgebühr/Mindestbetrag auf der Abrechnung.
- **Tests:** Lizenz- und Abrechnungsfälle in `tests/test_tenancy.py`.

## 0.2.1

### Added
- **Herausgeber-Schlüssel `rimperio-2026`** in `app/license_keys.py` (`TRUSTED_KEYS`). Ab dieser Version prüfen Instanzen Lizenzen aus dem Lizenz-Repository `Phydran6/RIMPERIO-Licenses`, einem eigenen Lizenz-Endpunkt oder hochgeladene Dateien; vorher blieb jede Instanz Community.

## 0.2.0

### Added
- **Mandanten** (`app/tenancy.py`, `app/routes/tenants.py`): Tabelle `tenants`, Spalte `tenant_id` an `users`, `agents`, `agent_tokens`, `pve_hosts`, `notifications`, `snmp_devices`, `snmp_credentials` (genau ein Mandant) und `scripts`, `checks`, `patch_policies`, `snmp_templates` (leer = für alle). Angelegt als erster Start-Schritt (`ensure_tenant_schema`).
- **Trennung in der Datenbankschicht:** `do_orm_execute` hängt an jede ORM-Abfrage je Tabelle die Bedingung (`with_loader_criteria`); Logs, Telemetrie, Befehle, Alarme, Check-Ergebnisse, Patch-Items/-Läufe, Proxmox-Zuordnungen und DB-Updates über `agent_id`, SNMP-Werte über `device_id`, App-Geräte/Passkeys/MFA über `user_id`. Massen-UPDATE/DELETE nie auf gemeinsame Zeilen. `before_flush` setzt den Mandanten an neuen Zeilen und verweigert Änderungen an fremden oder gemeinsamen Zeilen (`TenantViolation` → 403).
- **Wer gilt:** `auth.get_current_user` setzt den Mandanten des Kontos bzw. für Betreiber den Kopf `X-Rimperio-Tenant` (`0` = nur ohne Mandant). Agents: Mandant des Schlüssels (Ingest, Anmeldung RMM und Log-Agent, Abmelden) bzw. des Geräts (RMM-Check-in). App-Hintergrundabfrage: Mandant des Kontos.
- **Positivliste für Mandanten-Konten** (`tenancy.TENANT_PATHS`, Ausnahmen `TENANT_DENY`, nur lesen: Update-Quellen, Proxmox-Verbindungen). Tickets nur für `console`. Gesperrter Mandant: 403.
- **API:** `GET /api/tenants/context`, `GET|POST /api/tenants`, `PUT|DELETE /api/tenants/{id}`, `POST /api/tenants/enable`, `GET /api/tenants/assignable`, `POST /api/tenants/assign`. `tenant_id` an Benutzern (anlegen, ändern – nur Betreiber) und Zugangsschlüsseln; je Mandant ein eigener Generalschlüssel möglich. App: `bootstrap.tenancy`, Fähigkeit `tenants`.
- **Meldungen je Mandant:** `notify.push` leitet den Mandanten aus Gerät, Lauf, DB-Update oder SNMP-Gerät ab; optional zusätzliche Empfänger je Mandant (`tenants.alert_emails`).
- **Patch-Richtlinien:** eine Richtlinie eines Mandanten gilt nur für dessen Geräte; bei gleichem Geltungsbereich schlägt sie die gemeinsame.
- **Schalter:** Einstellung `tenancy` (`enabled`, `env_seen`); `RIMPERIO_MULTITENANT=true` schaltet beim ersten Start oder beim ersten Start nach dem Setzen ein.
- **Instanzname** `RIMPERIO_NAME` (Vorsilbe der Container; `settings.container()`), genutzt für Zusatzdienste, Datenbank-Umzug und Hinweise.
- **NAS und Sicherungen:** `tenant_id` an `nas_devices`, `backup_targets`, `backup_jobs`; `nas_jobs` und `backup_runs` über ihr Eltern-Objekt. Mandanten sehen, aktualisieren und sichern; Anlegen, Verbindungen, Herunterladen und Zurückspielen bleiben beim Betreiber. Die Sicherung von RIMPERIO selbst lässt sich keinem Mandanten zuordnen.
- **Lizenz und Abrechnung:** `licensing.tenant_of()` nimmt den Namen des Mandanten (Geräte ohne Mandant weiter nach Standort); die Geräte-Erkennung zählt immer über alle Mandanten, auch in einer umgeschalteten Ansicht.
- **Tests:** `tests/test_tenancy.py`.

### Changed
- Eindeutigkeit von Geräten je Mandant: Index `idx_agents_hostname_ip_tenant` (Hostname, IP, Mandant) ersetzt `idx_agents_hostname_ip`.
- Log-Zahlen (`/api/logs`, `/api/logs/stats`, App-Übersicht): mit Mandant exakt gezählt statt der Instanz-Schätzung; Zwischenspeicher je Ansicht, `Cache-Control: private`, `Vary: Authorization, X-Rimperio-Tenant`.
- Proxmox-Vorgänge und -Läufe (im Speicher) nur für sichtbare Hosts. SNMP über den Server ist Mandanten verwehrt (eigener Agent als Abfragepunkt).

## 0.1.0

### Added
- **Lizenz (`app/licensing.py`, `app/license_keys.py`):** Der Server bleibt lizenzfrei (Community, `COMMUNITY_FEATURES` leer – die Überwachung ist nie eine Funktion). Lizenzmodelle `per_device` (optional `max_devices`), `per_instance`, `per_tenant` (optional `max_tenants`); Funktionen `billing`, `billing_api`, `tenants`. Lizenzdatei `rimperio-license/1`: Ed25519-signiert über kanonisches JSON, öffentliche Schlüssel nur im Code (`TRUSTED_KEYS`). Prüft Instanz-ID, Status (`active`/`suspended`/`revoked`), `valid_from`/`valid_until`, Kulanz `grace_days`; Rollback auf älteres `issued_at` derselben Lizenz wird ignoriert.
- **Lizenzquellen** (Einstellung `license_source`): `github` (`<repo>/<branch>/<pfad>/<instanz-id>.json`, raw bzw. API mit `RIMPERIO_LICENSE_GITHUB_TOKEN`/`GITHUB_TOKEN` für private Repositories), `url` (eigener Lizenz-Endpunkt: POST mit Instanz-ID, Version, Nutzung; optional Bearer-Token), `manual` (Upload). Online bezogene Lizenzen müssen sich innerhalb von `grace_days` bestätigen, sonst Community. Instanz-ID in `license_instance`, Zustand in `license_state`.
- **Geräte lizenzieren sich selbst:** Tabellen `license_devices`, `license_device_days`. Takt alle 5 min (`licensing.loop`): Rechner/Log-Quellen (`agents`), SNMP-Geräte, Proxmox-Hosts erkennen, Klasse (`windows_server`, `windows_client`, `linux`, `macos`, `network`, `hypervisor`, `log_source`, `other`) und Mandant (`tenant_of`: heute Standort, später `tenant_key`/`tenant`/`tenant_id`) bestimmen, Plätze verteilen (`allocate`: wer einen Platz hat, behält ihn; inaktiv nach `release_after_days` gibt ihn frei; „nicht abrechnen“ belegt keinen), aktive Tage festhalten. Über Kontingent: Systemtagebuch + Meldung `license`, Überwachung läuft weiter.
- **Abrechnung (`app/billing.py`):** Preise in `billing_config` – Standard, je Klasse, je Mandant (Standard, Klassenpreise, Grundgebühr, Mindestbetrag, Rabatt, Inklusiv-Geräte, nicht abrechnen), je Gerät; Klassen abschaltbar; Steuer. Zählweisen `month` (ab `min_days`), `prorata`, `peak`. Monatsabrechnung je Mandant, Festschreiben in `billing_statements` (automatisch am Monatsersten mit Lizenz), CSV (`;`, Dezimalkomma, BOM) je Position oder je Gerät. Nachweis 800 Tage.
- **API `/api/license/*`:** `summary` (alle), `status`, `request`, `source`, `check`, `upload`, `remove` (ENTFERNEN), `instance/regenerate` (NEU), `sync`, `devices` (+ PATCH), `billing/config`, `billing/report`, `billing/report.csv` (Ticket-Zweck `license-export`), `billing/statements[/{monat}]`, `api-keys`. **Abrechnungs-API** `/api/license/v1/status|devices|usage` mit Schlüssel `rbk_…` (nur Prüfsumme gespeichert), 60/min. Enterprise-Funktionen antworten ohne Lizenz mit 402.
- **Werkzeug `licensing/rimperio_license.py`** (`keygen`, `new`, `sign`, `sign-dir`, `verify`) und Vorlage für das Lizenz-Repository mit Signier-Action (`licensing/repo-template/`).
- Systemtagebuch-Kategorie `license`, Meldungsereignis `license`.
- **Tests:** `server/backend/tests/test_licensing.py` (Signatur Werkzeug ↔ Server, Bewertung, Kontingent, Preise, Zählweisen, CSV).

## 2026.11.27.14.00.00

### Added
- **`app/versioning.py`:** liest und vergleicht Versionen an einer Stelle — SemVer 2.0.0 samt Vorab-Rangfolge (`1.0.0-alpha` < `1.0.0-rc.1` < `1.0.0`, Build-Angabe zählt nicht) und das alte Zeitstempel-Schema. Jede SemVer-Version ist neuer als jeder Zeitstempel; eine vierstellige Jahreszahl vorne ist immer das alte Schema (`v2026.11.25` wäre formal gültiges SemVer).
- **Tests:** `tests/test_versioning.py`.

### Changed
- `updater.compare`, die „noch ohne Release“-Prüfung und `backup.compare_versions` nutzen `versioning`. Ohne das hätte ein Server auf `2026.11.25…` das Release `0.0.1` als Rückschritt gesperrt.
- **Kanal „Stabil“ nimmt das höchste Release** (`pick_latest`, nach Version) statt des zuletzt angelegten — ein Wartungs-Release `1.2.4` nach `1.3.0` zieht den Kanal nicht mehr zurück. SemVer-Vorab-Tags (`-rc.1`) zählen nicht als stabil, auch ohne Prerelease-Haken auf GitHub.

## 2026.11.26.22.00.00

### Added
- **`app/vault.py` – Zugangsdaten in Vaultwarden per HTTPS.** Bitwarden-Protokoll selbst umgesetzt: Prelogin, Master-Schlüssel (PBKDF2-SHA256 oder Argon2id, Paket `argon2-cffi`), Anmelde-Hash, HKDF-Strecken, EncString Typ 2 (AES-256-CBC + HMAC-SHA256), Organisationsschlüssel Typ 4 (RSA-OAEP-SHA1). Anmeldung mit persönlichem API-Schlüssel (`client_credentials`, umgeht 2FA) oder E-Mail + Master-Passwort (TOTP einmalig, danach „Gerät merken“-Token). Einträge im Ordner *RIMPERIO* oder in einer Sammlung (`/api/ciphers`, `/api/ciphers/create`, `encryptedFor`), Löschen in den Papierkorb. Einheitliche Schnittstelle `put/get/set_field/remove` mit lokalem Ersatz (Tabelle `stored_secrets`), `migrate_local`. Gegen einen echten Vaultwarden getestet (persönlich, API-Schlüssel, Organisation).
- **`app/secretbox.py`:** AES-256-GCM für lokal gehaltene Geheimnisse; Schlüssel aus `RIMPERIO_SECRET_KEY` oder `<DATA_DIR>/secret.key` (0600, wird angelegt).
- **`app/nas.py` – NAS per HTTPS.** Synology DSM: Erkennung ohne Anmeldung (`SYNO.API.Info`), Anmeldung mit `otp_code` und Geräte-Token (`enable_device_token`/`device_id`), Notfall-Code aus hinterlegtem TOTP-Geheimnis; Zustand (System, Auslastung, `SYNO.Storage.CGI.Storage`, Pakete, SNMP, Auto-Update-Einstellungen, Hyper-Backup-Aufgaben, Zertifikat); Bewertung (Platten, S.M.A.R.T., Pools, Volumes ≥ 80/95 %, Temperatur, Hyper Backup); Prüfliste beim Einrichten; SNMP v1/v2c einschalten (`SYNO.Core.SNMP`, zufällige Community), von RIMPERIO aus prüfen, SNMP-Gerät mit Vorlagen anlegen; Paket-Updates (`SYNO.Core.Package.Server` → `Installation.install/status/upgrade`); DSM-Updates (`SYNO.Core.Upgrade.Server.check`/`Download`/`PreCheck`/`SYNO.Core.Upgrade.start`, Neustart abwarten, Version vergleichen); Konfigurationssicherung (`SYNO.Backup.Config.Backup`); Hyper Backup starten/Status. TrueNAS (REST v2.0, API-Schlüssel): Info, Pools, Alarme, Update. Takt `nas.loop()` (Zustand je Intervall, Updates alle 12 h, Automatik im Wartungsfenster mit `off|notify|auto` je DSM/Pakete, Hauptversionen nur auf Wunsch, Ausschlussliste, vorher Konfiguration sichern). Tabellen `nas_devices`, `nas_jobs`.
- **`app/backupjobs.py` – Backup-Bereich.** Orte (`backup_targets`: lokal, SMB mit Port, SFTP, FTP/FTPS; schreiben/lesen/löschen-Test), Aufträge (`backup_jobs`: `rimperio`, `files`, `nas_config`, `nas_task`, `pve`; Zeitplan täglich/Tage/stündlich/manuell, Aufbewahrung letzte n + Mindesttage, „überfällig“), Läufe (`backup_runs` mit Ort, Größe, SHA-256, Protokoll). Verschlüsselung im Strom-Format `RIMPBAK1` (AES-256-GCM je 1-MB-Block, PBKDF2 310 000, AAD mit Kopf-Hash, Blocknummer und Endkennung – Abschneiden fällt auf); Standard-Backup-Schlüssel automatisch in Vaultwarden. Rechner-Sicherungen: Skript an den Agent (Linux über `rimperio-helper backup-tar`, Windows `tar.exe`/`curl.exe`), Upload an `PUT /api/backup-upload/{lauf}` mit Einmal-Schlüssel, Verschlüsselung beim Empfang. Herunterladen (entschlüsselt oder roh), Probe-Wiederherstellung, RIMPERIO-Sicherung unter *Sicherung* bereitlegen. Takt `backupjobs.loop()`.
- **API:** `/api/nas/*`, `/api/backups/*`, `/api/backup-upload/{id}`, `/api/vault/*` (siehe docs/rmm/nas.md, docs/backup/jobs.md, docs/integrations/README.md). App-Fähigkeiten `nas`, `backup-jobs`, `vault`.
- **Meldungen:** `nas_problem`, `nas_update_available`, `nas_update`, `nas_update_failed`, `backup_failed`, `backup_overdue`, `backup_done` (App-Kategorien `nas`, `backup`).
- **Netzwerksuche:** nach dem Speichern `nas.annotate_discovered()` – Systeme mit Port 5000/5001 werden nach DSM gefragt (`details.nas`, Art `nas`, Empfehlung `nas_api`); Raspberry Pis an der MAC-OUI erkannt.
- **Sicherung:** neuer Bereich `nas_backup` (Tabellen + `secret.key`), standardmäßig dabei.
- **Tests:** `tests/test_nas_backup_vault.py` (Format, Manipulation, Notfall-Skript, Zeitplan, Agent-Skript, Vaultwarden-Krypto, NAS-Bewertung, SNMP-Parameter, Wartungsfenster).

## 2026.11.25.22.00.00

### Added
- **Stufe und Dringlichkeit je Update** (`app/patchmgmt.py`, Spalten `patch_items.tier` und `patch_items.urgency` per `ALTER TABLE`): Stufe `normal` (immer automatisch; bei KI-Risiko „hoch“ oder Fehlschlag auf einem anderen Rechner hochgestuft, `tiers.normal.escalate`), `important` (automatisch, Freigabe nur bei Warnsignal: `tiers.important.approve_on` ⊂ `ai_risk`, `known_issues`, `major`, `failed_elsewhere`), `critical` (immer Freigabe). Dringlichkeit `immediate` (CISA KEV, Regel oder KI), `soon`, `low`; Rückstellung je Dringlichkeit (`urgency.soon|low.defer_days`, Standard 0/3 Tage).
- **Sofort-Läufe:** installierbare Updates mit `immediate` starten außerhalb des Wartungsfensters einen Lauf (`trigger = urgent`, Neustart nach `urgency.immediate.reboot`), je Update und Version höchstens einmal in 24 h; abschaltbar mit `urgency.immediate.outside_window`. Meldung `notify.urgent_run`.
- **Neue Standardregeln:** kritisch sind zusätzlich Webserver/Reverse-Proxys und Anmeldung/Zugang (Linux-Pakete und Container-Images: nginx, Apache, Caddy, HAProxy, Traefik, NPM, cloudflared; openssh-server, PAM, SSSD, LDAP, Kerberos, Samba, VPN; Keycloak, Authentik, Authelia, Vaultwarden, oauth2-proxy …); wichtig sind Sicherheitsupdates, Kernel, systemd/libc/OpenSSL/Bootloader/sudo, Docker-Engine, Windows-Sicherheitsupdates, Treiber, Vorschau-Updates.
- **Fehlschlag hält Geschwister an** (`_hold_siblings`): schlägt ein Lauf fehl, warten dieselben Updates (gleicher Abdruck) auf den anderen Rechnern auf eine Freigabe statt automatisch zu laufen; Meldung `patch_approval`.
- **DB-Vorbereitung vor der Freigabe** (`_prepare_db`, `tiers.critical.prepare_db`): kritische Datenbank-Container bekommen im Wartungsfenster ein DB-Update ohne automatische Ausführung (Analyse, Sicherung, Probelauf). `dbmigrate.from_patch_items` gibt ein vorbereitetes DB-Update mit der Freigabe des Patch-Updates frei – außer bei Hauptversion (bleibt bei `MIGRATE`) oder unsauberem Probelauf. `dbmigrate.approve` setzt das zugehörige Patch-Update auf „wird installiert“.
- **KI:** liefert zusätzlich `urgency` und `urgency_reason`; sie darf die Dringlichkeit anheben, nie senken.
- **API:** `GET /api/patching/items?tier=&urgency=` (sortiert: sofort/kritisch zuerst), `overview` mit `by_tier`/`by_urgency`, `policies/defaults` mit `tiers`, `urgencies`, `signals`; Items mit `tier`, `tier_label`, `tier_rule`, `escalated`, `urgency`, `urgency_label`, `db_migration_id`. App: `_app_item` ebenso, `/patching/summary` mit `needs_approval_critical`, `needs_approval_important`, `needs_approval_immediate`, `immediate_open`; Fähigkeit `patch-tiers`.
- **Tests:** `server/backend/tests/test_patch_tiers.py` (Einstufung ohne Datenbank), in der CI.

### Changed
- Regeln haben `tier` + `urgency` statt `action`; alte Werte werden gelesen (`auto` → normal, `approve` → critical), `fallback` ebenso. `defer_days` entfällt (alter Wert gilt für zeitnah/irgendwann). Richtlinien mit den unveränderten alten Standardregeln bekommen beim Start die neuen (`_migrate_tiers`), danach werden offene Updates neu eingestuft.
- Freigeben (`decide approve`) hebt eine Rückstellung auf. Freigabe-Meldungen getrennt: „sofort“ als `critical`, sonst `warning`, mit Stufe im Text.
- `major_change` erkennt Datumsversionen (tzdata 2024a → 2025a) und abgeschnittene Image-Abdrücke nicht mehr als Versionssprung.
- Felder, die RIMPERIO selbst am Update führt (`db_migration_id`, Regelstufe, Sofort-Versuch), überleben den nächsten Scan.

## 2026.11.23.21.00.00

### Added
- **`app/pvepatch.py`:** rollierender Patch-Lauf über die Knoten eines Proxmox-Hosts (apt update → `pveterm.start_node_upgrade` → Neustart je nach `reboot` = never | kernel | always → warten auf „online“), Quorum-Prüfung vor dem Neustart, Abbruch beim ersten Fehler. Zeitplan je Host in der Einstellung `pve_patching` (Tage, Beginn, Dauer, Zeitzone, Knoten, `only_security`, `refresh`), Takt `pvepatch.loop()` (einmal je Fenster), Verlauf in `pve_patch_history`. Meldung `patch_done`/`patch_failed`, Systemtagebuch `pve.patch.*`.
- **API:** `GET /api/pve/patching`, `PUT /api/pve/patching/hosts/{id}`, `POST /api/pve/hosts/{id}/patch` (Bestätigung `UPGRADE`, optional `reboot`, `refresh`, `only_security`, `nodes`), `GET /api/pve/patching/runs/{id}`. App-Fähigkeit `pve-patching`.

### Changed
- Links in Meldungen zu Proxmox-Upgrades zeigen auf `/devices/proxmox/patching`.

## 2026.11.23.06.00.00

### Added
- **`app/logexplain.py`:** Klartext, Themenbereich, Hinweis und Rausch-Kennzeichen je Logzeile (regelbasiert, ~50 Muster + Windows-Ereignis-IDs); `template()` für Vorlagen ohne Zahlen/IPs/IDs. `logparse.parse` liefert zusätzlich `category`, `category_label`, `explain`, `original`; die Zusammenfassung ist der Klartext, wenn es einen gibt.
- **`app/loghandling.py` + `/api/log-handling/*`:** Rausch-Bericht (`/noise`), Themenbereiche (`/categories`, `/category/{key}`), Sperrregeln (`log_rules`: drop | downgrade, contains | regex | template; `/rules`, `/rules/from-log`, `/rules/preview`, `/rules/{id}/purge`), Aufbewahrung je Stufe (`log_retention_tiers`, `/tiers`), Dubletten-Fenster (`log_dedup`, `/dedup`), KI-Erklärung einer Zeile (`/explain/{id}`). Sperrregeln und Dubletten greifen im HTTPS-Ingest; `diskguard.enforce_retention` setzt die Stufen durch (ersetzt `log_retention_days_info`, das als Vorgabe für Info/Hinweis weiter gilt).
- **Meldungen für neue kritische/Fehler-Logzeilen** (`log_critical`, `log_error`), gebündelt je Gerät mit Sperrfrist.
- **App-Weg in `alerts.dispatch`:** jedes Ereignis landet zusätzlich im Eingang (`notifications`), mit eigener Auswahl `config.app`.
- **Geräteschlüssel:** `app_devices`, `POST /api/app/devices/register`, `GET /api/app/devices`, `DELETE /api/app/devices/{id}`, `GET /api/app/push` (Header `X-Device-Key`, nur Meldungen).
- **`app/dbmigrate.py` + `/api/db-updates/*`:** DB-Updates mit Analyse, Sicherung, Probelauf, Vergleich, KI-Prüfung, Anpassungen, Freigabe, Ausführung (gleiche Hauptversion: Container-Update; Hauptversion: Abzug/Archiv/Neuaufbau/Einspielen) und Rückweg (Compose mit Override-Datei bzw. Docker-API). Tabelle `db_migrations`. Patch-Läufe (`install_now`, Zeitplan) leiten Datenbank-Container dorthin um; `install_now` gibt dann `None` zurück.
- **`app/pveterm.py` + `/api/pve/*`:** termproxy/vncwebsocket-Client; Knoten-Updates (`/updates`, `/hosts/{id}/nodes/{node}/updates[/refresh]`, `/upgrade` mit Bestätigung `UPGRADE`, `/reboot` mit `REBOOT`, `/jobs`), Befehle und Agent-Installation in LXC per `pct exec` (`/hosts/{id}/lxc/{vmid}/exec|install-agent`), Konsole als WebSocket `/api/pve/console/ws` (Ticket-Zweck `console`).
- **App-API Level 4:** `/api/app/logs?exclude_low=&levels=`, `repeat`/`category`/`has_hint` je Zeile; `/patching/open`, `/patching/install-all`, `/patching/scan`, `/patching/runs/{id}`; `/server/update` (+`/log`); `/remote/{uid}/exec` (Linux als `rimperio`, Windows PowerShell, Arbeitsverzeichnis wandert mit), `/remote/commands/{id}`, `/remote/{uid}/rdp`, `/remote/{uid}/enable-rdp`; Geräte mit `agent_uid`/`platform`.

### Fixed
- **Freigaben erschienen nicht:** Eine fehlschlagende Websuche in der KI-Prüfung brach die Einschätzung ab; die Updates blieben dauerhaft `review`. Websuche abgesichert, `release_stuck_reviews` löst Prüfungen nach 2 h auf, Rollback der Sitzung nach Fehlern im Takt.
- App-Meldungen: Offline-Rechner, Checks, Plattenwächter, Watchdog usw. erzeugten keinen Eintrag im Eingang – die App konnte davon nichts melden.

## 2026.11.21.02.00.00

### Added
- **Proxmox mit Login verbinden:** `POST /api/patching/pve/hosts/connect` (Adresse, Benutzer — Standard `root@pam` —, Passwort, optional `host_id`). `app/pve.py:connect_with_login` meldet sich per Ticket an, legt den API-Token `<benutzer>!rimperio` mit `privsep=0` an (ein vorhandener gleichen Namens wird ersetzt), prüft ihn und speichert nur den Token. Gibt es den Host mit derselben Adresse schon, wird er repariert statt doppelt angelegt. Danach werden die Gäste gelesen und zugeordnet.

### Fixed
- **Proxmox-Adresse ohne Port lief auf 443 und scheiterte mit „All connection attempts failed“.** Adressen werden jetzt normalisiert (`pve.normalize_url`): ohne Schema https, ohne Port 8006, Pfade/Anker der Weboberfläche fallen weg — auch für vorhandene Hosts.
- Verbindungsfehler zu Proxmox nennen Host:Port und die wahrscheinliche Ursache (keine Verbindung, Zeitüberschreitung, Name nicht auflösbar, Zertifikat); Fehler bei der Ticket-Anmeldung wurden bisher gar nicht abgefangen. Zwei-Faktor (`NeedTFA`) wird erkannt und erklärt.

## 2026.11.21.01.00.00

### Added
- **Sofort-Zustellung von Aufträgen:** `POST /api/rmm/agent/wait` (Long-Poll, bis 25 s). Wird ein Auftrag eingereiht, weckt `app/agentwake.py` die wartende Anfrage; ohne Weckruf schaut sie alle 5 s selbst nach. Die Datenbankverbindung wird während des Wartens freigegeben. Aufträge werden mit `FOR UPDATE SKIP LOCKED` vergeben, damit Check-in und Warte-Anfrage nie denselben bekommen. Die Deinstallation läuft weiter nur über den Check-in. `GET /api/rmm/agents[/uid]` liefert `live`.
- `POST /api/patching/sources/refresh-all`: alle eingeschalteten Quellen abrufen (vier gleichzeitig). `GET /api/patching/sources` liefert je Quelle `matched_open` und Gesamtzahlen unter `usage`.

### Fixed
- Meldet ein Agent nach einem Neustart `restarted`, werden seine noch als „läuft“ geführten Aufträge sofort als abgebrochen markiert, statt bis zum Ablauf der Frist (bis zu 45 min) hängen zu bleiben.

## 2026.11.20.23.00.00

### Fixed
- **Update-Prüfung verschwieg ein fertiges Update, wenn das GitHub-API-Limit erreicht war** (60 anonyme Abfragen pro Stunde je öffentlicher IP, geteilt mit allem hinter derselben Leitung). `app/updater.py` liest dann die VERSION-Datei über `raw.githubusercontent.com` (fällt nicht unter das Limit) und vergleicht damit. Nur der Commit fehlt, und ein Hinweis (`remote.note`) sagt das.

## 2026.11.20.22.00.00

### Fixed
- **Automatisch einbinden (SSH) richtete nur den Log-Agent ein.** Ein so eingebundenes System erschien nur als Log-Quelle, Patchen, Checks und Befehle gab es nicht. `app/onboard.py` installiert jetzt nach dem Log-Agent auch den RMM-Agent (`agent/installer/linux/install-agent.sh`) mit einer eigenen Einladung (einmalig, 1 h) und unter demselben Dienstkonto, prüft das Konto beider Dienste und meldet, ob sich der RMM-Agent angemeldet hat. Abschaltbar mit `with_rmm: false` in `POST /api/discovery/devices/{id}/onboard`. Vorab wird geprüft, ob curl oder wget da ist (der RMM-Agent lädt sein Programm aus dem GitHub-Release).
- **Abbrüche beim Einbinden standen nicht im Container-Log.** Sie landeten nur in der Oberfläche und im Tagebuch, `docker logs rimperio-app-backend` blieb leer. Jetzt als Warnung, bei einem fehlgeschlagenen Installer mit dessen Ausgabe.
- Die Installer werden bei jedem Einbinden frisch vom Host gelesen statt einmal pro Backend-Lauf gemerkt.

### Changed
- **Linux per SSH einbinden — Agent nicht mehr als root** (`app/onboard.py`, `POST /api/discovery/devices/{id}/onboard`): neues Feld `service_user` (Standard `rimperio`; root und ungültige Namen gibt es als 422). Der Installer richtet den Log-Agent unter diesem Konto ein, alles unter `/opt/RMM/rimperio`; die Schrittliste meldet danach, unter welchem Konto der Dienst läuft (root wäre eine Warnung). Im Tagebuch steht das Konto bei `onboard.ok`.

### Fixed
- **Log-Agent neben dem Fernwartungs-Agent wurde abgewiesen (403).** Die Anmeldung (`/api/agents/enroll`) bindet den Geräteschlüssel über den Hostnamen an das vorhandene Gerät, die Lieferung (`/api/agents/ingest`) suchte das Gerät aber über Hostname *und* IP. Meldet der Log-Agent eine andere IP als der Fernwartungs-Agent (der eine die Richtung zum Server, der andere die Standardroute — über VPN, Proxy oder auf dem Server selbst), entstand eine zweite Gerätekarte, für die der Schlüssel nicht liefern durfte. Jetzt gilt: Ein gebundener Geräteschlüssel mit passendem Hostnamen liefert für sein Gerät.

## 2026.11.07.23.00.00

### Fixed
- **HTTPS hinter einem externen Proxy (Nginx Proxy Manager, Traefik, Firewall) wurde nicht zuverlässig erkannt.**
  - Neue zweite Erkennung über die Adresse im Browser (`Origin`/`Referer`): steht dort https, kommt bei Caddy aber http an, beendet jemand dazwischen TLS. Das greift auch ohne `X-Forwarded-Proto` und bei handgeschriebenen Caddyfiles.
  - Alte gespeicherte Caddyfiles bekommen die Erkennungs-Kopfzeilen jetzt in jeder Schreibweise (vorher nur bei wörtlich gleichem Text).
  - CGNAT `100.64.0.0/10` (Tailscale, VPN) zählt als eigenes Netz, auch in der Vorgabe für vertraute Proxys.
  - **Automatische Übernahme:** Öffnet ein Administrator die Oberfläche über den Proxy, stellt RIMPERIO Caddy auf „HTTPS über externen Proxy“ um und vertraut nur der IP dieses Proxys (`POST /api/caddy/external-proxy/auto`). Das passiert nur, solange Caddy selbst reines HTTP spricht, und nie ohne angemeldete Administrator-Sitzung. Abschalten mit `RIMPERIO_AUTO_EXTERNAL_PROXY=false`.
- **QR-Code für die App nannte `http://`.** Die Adresse kam aus `X-Forwarded-Proto`, und das überschreibt Caddy für nicht vertraute Proxys mit `http`. Neu ist `app/public_url.py` als eine Regel für alle (SITE_URL → gespeicherte Adresse → Adresse im Browser → korrigierte Kopfzeilen). Mit `prefer_https` nimmt der QR-Code die über den Proxy bekannte https-Adresse, auch wenn das Admin-Fenster über die LAN-IP offen ist. Ist die Adresse trotzdem kein https, sagt die Antwort das (`warning`). `expires_at` trägt jetzt eine Zeitzone.
- SSO-Rückadresse, Passkey-Herkunft (ohne `Origin`), HSTS, Agent-Befehle der Netzwerksuche, Update-Webhook und Meldungstexte nutzen dieselbe Regel.
- `SITE_URL=https://deine-domain.de` (Platzhalter aus der Beispiel-`.env`) wird ignoriert statt in QR-Codes zu landen.

### Added
- **Öffentliche Adresse in der Oberfläche** (`PUT /api/caddy/public-url`, Einstellung `caddy_public_url`). Bisher ging das nur über `SITE_URL` in der `.env`, obwohl Meldungen auf „Einstellungen → Netzwerk“ verwiesen. `SITE_URL` behält Vorrang.

## Unveröffentlicht — Angriffsfläche, Teil 2

### Security
- **Caddy-Admin-API nicht mehr im Netz.** Sie lauschte ohne Anmeldung auf `0.0.0.0:2019` im Docker-Netz, also auch erreichbar für n8n, Open WebUI, Portainer und Postfix. Ein HTTP-Knoten in einem n8n-Workflow genügte, um den Proxy umzubauen. Jetzt lauscht sie auf einem Unix-Socket im Volume `caddy_admin`, das nur Caddy und das Backend sehen (`app/caddy_admin.py`). Jede Caddyfile bekommt vor dem Laden die richtige Admin-Adresse (`enforce_admin`): Eine alte gespeicherte Zeile `admin 0.0.0.0:2019` öffnet den Port nicht wieder, und `admin off` sperrt RIMPERIO nicht aus. Rückfall ohne Socket: `CADDY_ADMIN_URL` wie bisher.
- **API-Dokumentation nur für Administratoren.** `/api/docs` und `/api/openapi.json` waren für jeden offen, also ein vollständiger Lageplan aller Endpunkte. Jetzt nur noch mit Ticket (Zweck `api-docs`), geöffnet aus „Über RIMPERIO“. `RIMPERIO_API_DOCS=public` stellt das alte Verhalten her, `off` schaltet die Doku ab.
- **„Nur HTTPS“ (optional).** Neu im Reverse-Proxy-Dialog und als `install.sh --https-only` (`RIMPERIO_HTTPS_ONLY`): Port 80 leitet dann per 308 auf HTTPS weiter, statt die Oberfläche auszuliefern. Adressen mit eigenem Zertifikat bleiben beim selben Namen, alles andere geht auf den FQDN. Standard bleibt wie bisher (Port 80 als Rettungsweg).

### Fixed
- **HTTPS ging nach einem Caddy-Neustart verloren.** Caddy liest beim Start nur die statische `Caddyfile` (HTTP); die gespeicherte Konfiguration spielte das Backend nur bei seinem eigenen Start ein, und zwar ohne zu warten, obwohl Caddy laut `depends_on` erst danach startet. Neu: Das Laden beim Start wartet bis zu 2 Minuten auf Caddy (im Hintergrund, die API ist sofort da), und ein Wächter vergleicht alle 30 s die laufende mit der gespeicherten Konfiguration (Caddys eigenes `/adapt`-JSON) und spielt sie bei Abweichung wieder ein.

## Unveröffentlicht — Sicherheitsdurchsicht

### Security
- **Geheimnisse über `GET /api/settings` lesbar.** Jeder angemeldete Benutzer (auch ohne Adminrechte) bekam alle Einstellungen im Rohzustand: SSO-Client-Secret, LDAP-Bind-Passwort, SMTP-Passwort, KI-API-Schlüssel, Telegram-Bot-Token. Einstellungen mit eigener Verwaltung (`PROTECTED_KEYS`) sind über die allgemeinen Endpunkte jetzt weder lesbar noch schreibbar; alles, was nach Geheimnis aussieht, wird zusätzlich geschwärzt (auch im Systemtagebuch).
- **RMM-Geräteübernahme per Einladung.** `POST /api/rmm/agent/enroll` gab jedem Gerät mit gleichem Hostnamen einen neuen Agent-Token. Wer eine Einladung hatte, konnte so ein fremdes, schon angemeldetes Gerät übernehmen, dessen Befehle empfangen und Ergebnisse fälschen. Jetzt: 409, außer mit Generalschlüssel oder einem an genau dieses Gerät gebundenen Schlüssel. Zusätzlich: Check-Status nur aus `pass/fail/warn/unknown`, Inventur höchstens 4 MB.
- **SSO:** Der Signaturalgorithmus kam aus dem (unsignierten) Token-Kopf, jetzt gilt eine feste Liste asymmetrischer Verfahren. Die `nonce` ist jetzt Pflicht (vorher wurde die Prüfung übersprungen, wenn sie fehlte). Bei mandantenübergreifenden Entra-Apps wird der Aussteller mit dem `tid` aus dem Token geprüft statt gar nicht. `next` nach der Anmeldung nur noch als lokaler Pfad (keine offene Weiterleitung).
- **Sitzungs-Token nicht mehr in Adressen.** Terminal (WebSocket), Ereignisströme (SSE) und Backup-Download nehmen in `?token=` nur noch ein Ticket aus `POST /api/auth/ticket` an: 60 s gültig, nur für den genannten Zweck. Vorher stand der volle 24-h-Token in Proxy-Protokollen und im Browserverlauf.
- **Passwortänderung beendet alte Sitzungen.** Jeder Token trägt einen Abdruck des Passwort-Hashes (`pv`); nach einer Änderung sind vorher ausgestellte Tokens sofort ungültig. Einmalige Folge des Updates: alle müssen sich neu anmelden.
- **Login verrät keine Benutzernamen mehr über die Antwortzeit** (bcrypt läuft auch bei unbekanntem Namen). Kaputte Hashes führen zu „falsch“ statt zu HTTP 500.
- **Startpasswort statt `admin`/`admin`.** `install.sh` erzeugt `RIMPERIO_ADMIN_INITIAL_PASSWORD`; beim Start wird das Standardpasswort damit ersetzt (ein geändertes bleibt). Ohne den Wert gibt es beim Start eine kritische Warnung.
- **JWT-Secret:** Ein bekannter Standardwert (`change-me` …) bricht den Start ab (vorher nur mit `RIMPERIO_ENV=production`). Notausstieg für Tests: `RIMPERIO_ALLOW_WEAK_SECRET=true`. `install.sh` erzeugt neu 64 Zeichen.
- **Caddyfile-Injektion** über die Let's-Encrypt-E-Mail (Zeilenumbruch) verhindert; der Update-Bezugspunkt (`ref`) wird geprüft, damit er nicht als git-Option (`--upload-pack=…`) ankommt.
- **SVG-Logos** werden mit `Content-Security-Policy: sandbox` ausgeliefert (kein Skript mit der Herkunft des Servers). API-Antworten tragen `Content-Security-Policy: default-src 'none'` und bei Anmeldung `Cache-Control: no-store`. Caddy setzt Schutz-Kopfzeilen für die Oberfläche und verschweigt `Server`.
- **Abhängigkeiten:** `python-jose` 3.4.0 (CVE-2024-33663, CVE-2024-33664), `python-multipart` 0.0.20 (CVE-2024-24762, CVE-2024-53981), `fastapi` 0.115.6 / Starlette 0.41 (CVE-2024-47874). Frontend: `npm audit fix` (source-map-js, GHSA-68fv-2mgg-jv7q).

### Changed
- `docker-compose.yml`: `no-new-privileges` für PostgreSQL, Syslog, Frontend und Caddy; Healthcheck für das Backend. Das Backend-Image wirft `gcc` nach dem Bauen der Pakete wieder raus.

## 2026.11.07.20.00.00

### Changed
- **Netzwerksuche erkennt Hostnamen** (`hostnames.py`): statt nur Rückwärts-DNS über den Docker-Resolver werden parallel gefragt: PTR beim Resolver des Containers, PTR direkt bei den Nameservern des Hosts (`/run/systemd/resolve/resolv.conf`, `/etc/resolv.conf`) und beim Standard-Gateway, mDNS-Unicast (Port 5353) und NetBIOS-Statusabfrage (Port 137). Vorrang DNS → DNS des LANs → mDNS → NetBIOS → SNMP-sysName. Automatische Provider-Namen und IPs als Name werden verworfen.
- `discovered_devices.details` enthält `hostname_source` und `names` (alle gemeldeten Namen je Quelle); ein bekannter Name bleibt stehen, wenn eine spätere Suche keinen findet.
- `GET /api/discovery/devices` liefert `hostname_source`/`hostname_source_label`; ohne gefundenen Namen wird der Hostname des zugeordneten Agents gezeigt. Der Abgleich mit den Agents nutzt alle gemeldeten Namen, nicht nur den angezeigten.
- Zusammenfassung des Suchlaufs: `name_servers`, `named`.

## 2026.11.07.18.00.00

### Added
- **Mail über Microsoft 365** (`mail_m365.py`): Admin meldet sich per Gerätecode an (öffentliche App „Microsoft Graph Command Line Tools“). RIMPERIO legt dann die App-Registrierung mit `Mail.Send` an, erteilt die Admin-Zustimmung und erzeugt das Client-Geheimnis. Versand über Graph `sendMail` mit Client Credentials. Eine frühere RIMPERIO-App wird gelöscht, halb angelegte Apps werden bei Fehlern wieder entfernt.
- **Mail-Anbieter-Vorlagen** (`mail_providers.py`): Google, GMX, WEB.DE, T-Online, IONOS, STRATO, iCloud, Yahoo, Posteo, mailbox.org mit festem Server/Port/Verschlüsselung und Vorbereitungsschritten.
- Endpunkte `POST /api/mail/verify` (Anmeldung prüfen, ohne zu speichern), `POST /api/mail/m365/start`, `GET /api/mail/m365/status/{flow}`, `DELETE /api/mail/m365/{flow}`. `GET /api/mail/config` liefert `providers` und `m365_restrict_command`.

### Changed
- `mail.py`: neue Betriebsart `m365`, Feld `provider`, `merge_config` (gemeinsame Prüfung für Speichern und Verify), `send()` wählt den Weg selbst.
- Nach dem Speichern der Mail-Einstellung wird der Zwischenstand der Benachrichtigungen sofort erneuert, nicht erst durch den Wachhund.

## 2026.11.07.12.00.00

### Added
- **Patchmanagement** (`patchmgmt.py`, `routes/patching.py`): Richtlinien (global/Standort/Rechner) mit täglichem Scan, Wartungsfenster, Freigaberegeln, Rückstellung, Neustart-Vorgabe; Updates als eigene Zeilen (`patch_items`) mit Zustand, Regel, Begründung; Läufe (`patch_runs`) mit Proxmox-Snapshot/vzdump, Gesundheitsbild vorher/nachher, Prüfung, Löschfrist, Zurückrollen.
- **KI-Einschätzung je Update** (`ai.ask_text`): Claude mit Websuche (`web_search_20260209` bzw. `_20250305`, `pause_turn`, `fallbacks: "default"` für Modelle mit Ausweichmodell), OpenAI, Open WebUI, n8n; Ergebnis je Update zwischengespeichert (`patch_knowledge`).
- **Update-Quellen** (`advisories.py`): MSRC, Born, BleepingComputer, USN, DSA, Proxmox, moby, CISA KEV; eigene RSS/Atom/RDF; GitHub-Releases automatisch für Container-Images; Websuche über SearXNG/Brave. Zuordnung über KB, CVE, Paketname.
- **Proxmox VE** (`pve.py`): API-Token oder Ticket, Gäste mit MAC-Adressen, automatische Zuordnung, Snapshot/Rollback/Löschen, vzdump samt Aufräumen.
- **Eingang** (`notify.py`, `/api/notifications`), neue Meldungsarten `patch_approval`, `patch_failed`, `patch_done`, `snmp_alert`.
- **SNMP-Überwachung** (`snmpmon.py`, `snmp_templates.py`, `routes/snmp.py`): Geräte, Zugangsdaten, 11 Vorlagen, Probe mit Vorlagen-Vorschlag, Raten aus Zählern, Schwellen je Wert, Alarme, Verlauf (14 Tage), Agent als Poller.
- `snmp.py`: SNMP v1 und v3 (USM: MD5/SHA/SHA-2, DES/AES-128), geprüft mit den Testvektoren aus RFC 3414 und gegen einen echten Agent.
- App-API Level 3: Eingang, Freigaben, Sofort-Installation, Läufe, Zurückrollen, SNMP.
- Sicherungsbereiche `patching` und `snmp`.

### Changed
- `/api/rmm/agents/{uid}/patches/apply` installiert über das Patch-Center (mit Sicherung und Prüfung) statt blind alles.
- Offline-Wächter schweigt während eines Patch-Laufs (`agents.maintenance_until`).
- Befehle ohne Ergebnis werden nach Zeitlimit + 20 min als `timeout` markiert.

## 2026.10.18.22.00.00

### Fixed
- `_apply_caddyfile` sendet `Cache-Control: must-revalidate` an `/load` — ohne erzwang Caddy bei unveränderter Config kein Neuladen, ein ausgetauschtes `custom.crt` blieb unbenutzt.
- `POST /api/caddy/certificates` lädt Caddy sofort neu, wenn die gespeicherte Config `custom.crt` nutzt, und prüft vorher Zertifikat/Key (`_check_cert_and_key`: PEM gültig, Key passt, kein Passwort). Antwort enthält `reloaded` und `not_after`.

## 2026.10.11.21.00.00

### Fixed
- `update_status(force=True)` holte die Release-Liste nicht neu (`resolve_target_ref`/`latest_release` ohne `force`) — ein gerade veröffentlichtes Release war bis zu 15 min unsichtbar. Der Beobachter (`version_check`) bleibt absichtlich beim Zwischenspeicher (GitHub-Limit 60/h ohne Token).

## 2026.10.11.20.00.00

### Fixed
- **Ingest-Limit pro Agent statt pro IP** (`limiter.agent_key`, Abdruck des Schlüssels): hinter NAT/Proxy teilten sich alle Agents 600 Anfragen pro Minute.
- **Aufbewahrung je Gerät** (`_enforce_agent_retention`) löscht in Häppchen mit Commit je Häppchen statt mit einem DELETE über alle Zeilen.
- **Abgewiesene Lieferungen** (401/403) werden je Absender/Gerät/Grund höchstens alle 10 Minuten ins Tagebuch geschrieben, mit Zähler der unterdrückten.
- **Update-Skript** (`scripts/logbot-update.sh`): Datenbank-Abzug wird übersprungen, wenn weniger als halbe Datenbankgröße + 1 GB frei ist; `prune_backups` läuft auch nach Fehlschlägen (die neueste Sicherung bleibt immer).
- Ungültige Escape-Sequenz in einem Docstring (`routes/logs.py`, Warnung ab Python 3.12).

## 2026.10.10.23.30.00

### Fixed
- `GET /api/updates/releases` lieferte aus dem Zwischenspeicher keine `channels` (und kein `source`/`error`) — die Kanalauswahl der Update-Seite war dann leer.

## 2026.10.10.23.00.00

### Fixed
- **Update-Prüfung verschwieg neuere Stände ohne Release.** Beim Kanal „Stabil“ (= neuestes Release) meldete `/api/updates/status` „entspricht GitHub“, auch wenn auf dem Zweig längst mehr lag. Neu: `unreleased` (Version auf dem Zweig, eigener kleiner Zwischenspeicher über die `VERSION`-Datei, damit der Release-Cache nicht verdrängt wird).
- Update-Protokoll: Zeitstempel tragen jetzt ihre Zeitzone (`%Z`) — vorher Serverzeit ohne Angabe, scheinbar zwei Stunden neben der Anzeige im Browser.

## 2026.10.10.22.00.00

### Added
- **Wachhund** (`app/watchdog.py`): prüft jede Minute Datenbank, Platte, jüngsten Log (Funkstille), Flut je Gerät und verstummte Geräte. Zustand in `/api/health`.
- **Meldungen nach außen** (`app/alerts.py`, `routes/alerts.py`, `/api/alerts/*`): Mail (über System → Mail), Telegram (Bot-Token + Chat-ID, ohne Zusatzdienst) und Webhook (JSON-POST, z. B. n8n, optional `X-LogBot-Secret`). Sperrfrist je Meldung, Entwarnung bei Behebung. Einstellungen gespiegelt nach `data/alerts.json` (0600), damit Meldungen auch ohne Datenbank rausgehen; Rückfall per `ALERT_TELEGRAM_BOT_TOKEN`/`ALERT_TELEGRAM_CHAT_ID`/`ALERT_WEBHOOK_URL`.
- **`/api/health/ready`**: 200 nur, wenn LogBot wirklich sammelt, sonst 503 — für Uptime Kuma & Co.
- **Notreserve** (`DISK_RESERVE_MB`, Standard 1024, max. 5 % der Platte): wird ab `DISK_RESERVE_RELEASE` (97 %) gelöscht, damit Postgres weiterläuft; neu angelegt, sobald wieder unter 75 %.
- **Annahme-Stopp** ab `DISK_INGEST_STOP` (95 %): `/api/agents/ingest` antwortet 503 mit `Retry-After`.
- **Wiederholungen zusammenfassen** (`LOG_REPEAT_WINDOW`, 60 s): gleiche Meldung (Stufe, Quelle, Text) innerhalb einer Lieferung → eine Zeile mit `extra_data.repeat`/`repeat_last`. FRITZ!Box ausgenommen (Dedup über den Puffer). Logliste liefert `repeat` mit.
- **Kürzere Aufbewahrung für debug/info/notice** (Einstellung `log_retention_days_info`).
- Update-Seite: `command` und `install_dir` in `/api/updates/status` (genau die Zeile, die auf dem Host läuft — eine Quelle über `build_command`).

### Fixed
- **`/api/health` meldete immer „healthy“** — auch während die Datenbank 17 Tage stand. Jetzt `status`, `database`, `last_log_at`, `problems`. Der Statuscode bleibt 200 (das Update-Skript wartet darauf).
- **Aufbewahrung wurde nur unter Platzdruck durchgesetzt** (ab 80 %). Jetzt stündlich (`LOG_RETENTION_INTERVAL`).
- **Plattenwächter halbierte die Aufbewahrung bei 80–88 % jede Minute weiter** bis auf 24 h, weil ein gewöhnliches VACUUM keinen Platz ans System zurückgibt. Stufe 2 jetzt erst ab der hohen Stufe und pro Lauf nur ein Schritt (außer kritisch).
- **Mail-Benachrichtigungen hatten keinen Aufrufer** — `mail.notify` wurde nie benutzt. Die Haken werden in die neuen Meldungen übernommen.
- **Halb gebaute Indizes** nach abgebrochenem `CREATE INDEX CONCURRENTLY` blieben ungültig liegen; beim Dedup-Index scheiterte danach jede Lieferung mit Zeitstempel. Werden beim Start erkannt und neu gebaut.
- **Ingest:** NUL-Zeichen (500), zu lange Quellnamen (422 für die ganze Lieferung) und Lieferungen über ~2.700 Einträge (asyncpg-Parametergrenze, 500) brachten Sammler in Wiederholschleifen. Jetzt bereinigt, gekürzt bzw. in Stücken zu 1.000 gespeichert.
- **Ingest 403 wurde zu 500** (Nachladen nach Rollback in der async-Session).
- **JSON-Felder wurden an Ort und Stelle geändert** und deshalb nicht gespeichert: Mail-Einstellungen (`notify_on`), Archivierungs-Verlauf, „Gerät stilllegen“.
- Archivierung: fehlendes Rollback nach DB-Fehler.
- SSE: abgehängte Verbindung lief mit Herzschlägen weiter und bekam nie wieder ein Ereignis.
- Systemtagebuch: Aufräumen erst nach 24 h Laufzeit — bei häufigen Neustarts nie.
- `update.log` wurde nie geleert (wächst endlos, Live-Ansicht begann mit dem alten Lauf) — wird pro Lauf rotiert (`update.log.1`).
- `/api/health/detailed` rechnete die Plattenbelegung anders als der Plattenwächter.

## 2026.10.08.22.00.00

### Added
- **Linux-Systeme per SSH selbst einbinden** (`app/onboard.py`, `/api/discovery/devices/{id}/onboard`). Der Server verbindet sich mit einem *normalen* Benutzer (sudo, nicht root), prüft System und Rechte, überträgt den Installer direkt über die SSH-Verbindung (das Ziel braucht dafür weder Internet noch Zugriff auf den Server), führt ihn mit einer frisch erzeugten Einladung aus und meldet „eingebunden“, sobald die erste Logzeile ankommt. Der SSH-Hostschlüssel wird vorab zur Bestätigung angezeigt (`GET …/fingerprint`) und beim Verbinden gegengeprüft — gegen einen Mittelsmann. **Zugangsdaten leben nur für den einen Vorgang:** nie in der Datenbank, nie im Tagebuch, am Ende überschrieben.
- **Installer vom Server** (`GET /api/agents/installer/linux`). Liefert `agents/install-linux.sh` aus, damit der Einzeiler auch ohne GitHub-Zugang funktioniert: erst GitHub, sonst dieser Server.
- **Netzwerksuche** (`app/discovery.py`, `/api/discovery/*`). Findet die Systeme im Netz und beantwortet für jedes: liefert es schon Logs, und wenn nicht, wie bindet man es ein? Gesucht wird in den eigenen Subnetzen des Hosts (gelesen per `hostexec`, weil der Container nur sein Docker-Netz sieht), in eingetragenen Bereichen und **subnetzübergreifend über Router**: das Standard-Gateway und eingetragene Router werden per SNMP nach ARP-, Adress- und Routingtabelle gefragt. Abgetastet wird mit Ping (eigener ICMP-Socket, ohne externes Programm) und TCP-Verbindungsversuchen auf typische Ports; danach liefert die ARP-Tabelle des Hosts auch Geräte, die jede Anfrage verwerfen. Rückwärts-DNS, SSH-Kennung und SNMP-`sysDescr` ergänzen die Erkennung. Der Abgleich mit `agents` (MAC → IP → Hostname) passiert beim Lesen, nicht beim Suchen — ob ein Gerät liefert, ändert sich mit jeder Logzeile.
- **Kleiner SNMPv2c-Client** (`app/snmp.py`), nur GET und GETBULK, ohne neue Abhängigkeit. pysnmp wäre ein großer Brocken mit wechselnder API, nur um drei Tabellen zu lesen.
- **Automatische Suche**: einmal kurz nach dem ersten Start, danach alle 24 Stunden (abschaltbar). Jeder Lauf steht im Systemtagebuch, neue Kategorie `discovery`.
- Die Parallelität der Suche richtet sich nach dem Dateilimit des Prozesses: das weiche Limit wird angehoben, reicht es trotzdem nicht, wird langsamer gesucht statt mit „Too many open files“ abzubrechen.

## 2026.09.23.10.00.00

### Security
- **Agent-Schlüssel waren für jedes angemeldete Konto im Klartext lesbar.** `GET /api/agent-tokens` hing an `get_current_user` statt an `get_current_admin` und gab die Schlüssel unverändert heraus — ein Konto mit reinen Leserechten auf die Logs kam damit an den Generalschlüssel und konnte neue Schlüssel anlegen und vorhandene löschen. Alle Endpunkte unter `/api/agent-tokens` sind jetzt Administratoren vorbehalten, ebenso `DELETE /api/agents/{id}` und die Aufbewahrung je Gerät.
- **Ein Schlüssel für alle Geräte ist vorbei.** Neues Modul `app/tokens.py` mit drei Arten (`global`, `agent`, `enroll`). Jeder Agent bekommt beim Installieren über `POST /api/agents/enroll` einen eigenen Schlüssel, der nur für sein Gerät liefern und nur sich selbst abmelden darf. Wird ein Rechner übernommen, entwertet man genau diesen einen — die anderen laufen weiter.
- **Kein Schlüssel liegt mehr im Klartext in der Datenbank.** Gespeichert wird nur ein SHA-256-Abdruck (`token_hash`), angezeigt wird der Schlüssel genau einmal nach dem Erzeugen. Bestehende Schlüssel funktionieren unverändert weiter: beim Start wird ihr Abdruck nachgetragen, und die Oberfläche bietet das Überführen an. SHA-256 statt bcrypt, weil diese Werte 256 Bit Zufall sind und kein Passwort — es gibt nichts zu raten, aber jede gelieferte Logzeile muss den Schlüssel prüfen.
- **Der Generalschlüssel ist bewacht:** es gibt nur einen, er lässt sich nicht löschen (nur neu würfeln), optional auf Absenderbereiche (CIDR) eingrenzen und mit einem Ablaufdatum versehen. Jede Benutzung wird mit Zeit und IP vermerkt, jeder Fehlversuch landet im Systemtagebuch.
- **Ein Geräteschlüssel konnte jedes beliebige Gerät abmelden** — samt Logs. `POST /api/agents/decommission` prüft jetzt die Zuständigkeit; beim Abmelden wird der Schlüssel des Geräts entwertet.
- **Jeder angemeldete Benutzer konnte Webhooks anlegen.** Ein Webhook gibt Logdaten *ohne Anmeldung* heraus — der Token in der Adresse genügt. Ein Konto mit reinen Leserechten konnte sich damit einen dauerhaften, offenen Abgriff auf den Logbestand bauen, der auch nach dem Sperren des Kontos weiterlief. Anlegen, Ändern, Neu-Würfeln und Löschen sind jetzt Administratoren vorbehalten; lesen darf die Liste weiterhin jeder Angemeldete.
- **Das eigene Passwort ließ sich ohne Kenntnis des alten ändern.** Eine gültige Sitzung genügte. Wer sich einen Token beschafft hatte — unbeaufsichtigter Rechner, gestohlene Sitzung —, konnte damit das Passwort setzen und den rechtmäßigen Besitzer aussperren. `PUT /api/users/{id}` verlangt für das eigene Konto jetzt `current_password`. Administratoren, die ein *fremdes* Passwort zurücksetzen, brauchen es weiterhin nicht — sie kennen es ja nicht.
- **Nicht-Administratoren konnten `is_active` an ihrem Konto setzen.** Ohne Nutzen für irgendwen, aber ein Supportfall. Rolle und Aktiv-Zustand setzt jetzt nur noch ein Administrator.
- **CORS stand ab Werk auf `*`.** Ohne Eintrag in `CORS_ORIGINS` wird die Middleware gar nicht mehr eingehängt — Oberfläche und API liegen hinter demselben Caddy, also derselben Herkunft.
- `Strict-Transport-Security` wird gesetzt, sobald die Anfrage über HTTPS kam. Auf einer reinen HTTP-Installation bewusst nicht, sonst sperrt man sich selbst aus.
- Ingest, Anmeldung und Abmeldung von Agents sind rate-limitiert.

### Fixed
- **Der Plattenwächter versagte genau ab 95 % — also dann, wenn man ihn braucht.** Die alte Fassung wartete bis 90 % und rief `VACUUM FULL logs`. Das schreibt die Tabelle komplett neu und braucht dafür noch einmal so viel freien Platz, wie sie groß ist; bei 90 % Belegung ist der nicht da. Der Lauf brach ab oder trieb die Belegung sogar über 95 %, und ab dort half nur noch `TRUNCATE` — alle Logs weg. Dazu kam der erste Blick auf die Platte erst fünf Minuten nach dem Start, ein voller Server lief nach einem Neustart also erst einmal weiter voll.

  Neues Modul `app/diskguard.py`. Was sich ändert: Nachsehen im Minutentakt und sofort nach dem Start; Messung wie `df` (`statvfs` mit `f_bavail` statt `used/total` — die alte Rechnung zählte die für root reservierten Blöcke als frei und meldete deshalb zu wenig); Aufräumen ab 80 % statt ab 90 %; Löschen in Häppchen von 50.000 Zeilen mit eigenem Commit statt in einer Riesentransaktion, die das Transaktionslog aufbläht und die Platte während des Aufräumens noch voller macht; gewöhnliches `VACUUM` nach jedem Häppchen und `VACUUM FULL` nur dann, wenn der freie Platz dafür wirklich reicht. Ein automatisches „alles weg“ gibt es nicht mehr: die letzten 24 Stunden bleiben immer stehen (`DISK_MIN_KEEP_HOURS`), und `DISK_ALLOW_TRUNCATE` ist ab Werk aus.
- **Hintergrundaufgaben konnten stillschweigend verschwinden.** `asyncio.create_task()` ohne gehaltene Referenz darf vom Garbage Collector eingesammelt werden — ein Fehler, der sich erst Wochen später als „der Wächter läuft nicht mehr“ zeigt. Die Aufgaben werden jetzt festgehalten.
- `POST /api/settings/retention/execute` löscht ebenfalls häppchenweise statt in einer Transaktion über Millionen Zeilen, und `POST /api/settings/logs/compact` bricht nicht mehr blind los, wenn der Platz für `VACUUM FULL` fehlt.
- Der Systemcheck rechnete die Plattenbelegung mit derselben zu optimistischen Formel wie der alte Wächter und benutzt jetzt dieselbe Messung.

### Added
- **Systemtagebuch** (`app/journal.py`, `GET /api/journal`). Jeder Eingriff wird festgehalten: Update, Rückfall, Sicherung, Aufräumlauf, Container-Aktion, Terminal-Sitzung, Anmeldung und abgewiesene Anmeldung, geänderte Einstellung, erzeugter oder zurückgezogener Schlüssel. Bewusst eine eigene Tabelle `system_events` — ein Aufräumlauf, der `logs` kürzt, darf ausgerechnet den Eintrag „Aufräumlauf hat 4,2 Mio. Zeilen gelöscht“ nicht mitnehmen. `GET /api/journal/stream` liefert neue Einträge live.
- **Live-Ausgabe beim Update** (`GET /api/updates/log/stream`). Ein Fortschrittsbalken sagt „43 %“; er sagt nicht, woran es hängt, und bei einem Fehler sagt er gar nichts. Jetzt läuft mit, was das Wartungsskript auf dem Server tatsächlich ausgibt.
- **Container-Verwaltung** (`app/containers.py`, `/api/containers`). Sortiert jeden Container danach, *wie* er aktualisiert wird: aus dem Quellcode gebaut (`source`) oder fertiges Image (`image`). Die Update-Prüfung fragt die Registry direkt nach dem Abdruck des Tags und vergleicht ihn mit dem lokalen Image — ohne Herunterladen und ohne Zusatzdienst. Eingespielt wird nur auf Klick, mit Sicherungsfrage und Eintrag im Tagebuch.
- **Single Sign-on über Microsoft 365** (`app/sso.py`, `/api/auth/sso/*`). OpenID Connect mit Authorization Code Flow und PKCE, geprüfter ID-Token-Signatur gegen die JWKS des Mandanten, Prüfung von Aussteller, Empfänger, Laufzeit und `nonce`. Bewusst OIDC statt SAML: SAML für eine eigene, nicht gelistete Anwendung verlangt bei Microsoft einen kostenpflichtigen Entra-Plan, eine OIDC-App-Registrierung ist in jedem Microsoft-365-Tarif enthalten. Administratorrechte über Gruppen-Objekt-IDs oder eine App-Rolle, Domänen-Einschränkung möglich. Andere Anbieter (Keycloak, Authentik, Google Workspace, Okta) gehen über dieselbe Einstellung.
- **Open WebUI als KI-Anbieter** (`app/ai.py`). Spricht dieselbe Schnittstelle wie OpenAI, kann dahinter aber ein lokales Modell (Ollama) haben — dann verlässt bei der Auswertung keine Logzeile den Server. `GET /api/ai/models` holt die verfügbaren Modelle, damit der Name nicht geraten werden muss.
- **Der Anzeige-Parser wirkt jetzt auch in der Logliste.** `GET /api/logs?readable=true` liefert je Zeile Zusammenfassung, erkannte Felder und die wichtigsten Angaben als Abzeichen; die Rohzeile kommt unverändert mit. Bis 300 Zeilen pro Seite — darüber kostet das Zerlegen mehr, als es beim Überfliegen bringt.
- **Herkunft und FAQ** (`GET /api/about`): was LogBot ist, woher es kommt, unter welcher Lizenz es steht, wo der Quellcode liegt — und die Fragen, die immer wieder kommen.
- `GET /api/settings/disk/status` und `POST /api/settings/disk/cleanup` machen den Plattenwächter sichtbar und von Hand auslösbar.

### Changed
- **Die Konsole ist ab Werk an** (`LOGBOT_WEBSHELL`, Vorgabe `true`). Der Schalter davor klang vorsichtig, war es aber nicht: Wer die Oberfläche als Administrator erreicht, kann ohnehin Updates einspielen, Container neu bauen und den Host neu starten — also in jedem Fall Code auf diesem Server ausführen. Er hat keinen Angreifer aufgehalten, nur den Betreiber. Jede Sitzung steht mit Benutzer, IP, Uhrzeit und Dauer im Systemtagebuch. Abschalten: `LOGBOT_WEBSHELL=false`.
- Die Fußzeile sagt nicht mehr „All rights reserved“. Das war bei einer MIT-Lizenz schlicht falsch — die Rechte sind eingeräumt, nicht vorbehalten.

## 2026.09.15.20.00.00
### Fixed
- **HTTPS-Agents bekamen die IP von Caddy statt der Geräte-IP** (z. B. `172.18.0.3`). Das Backend hängt hinter Caddy und nahm `request.client.host`. Neue Funktion `client_ip()` in `app/limiter.py`: Sie liest den letzten Eintrag aus `X-Forwarded-For`, den Caddy setzt und den ein Client nicht fälschen kann. Vorrang hat weiterhin eine vom Agent gemeldete `ip_address`.
- **Altbestand wird übernommen, nicht verdoppelt.** Findet der Ingest kein Gerät mit Hostname + echter IP, aber eines mit Hostname + Caddy-IP, bekommt dieser Eintrag die richtige IP und Geräteart. So entsteht keine zweite Karte, und die Logs bleiben am Gerät.
- **Linux-Agents erschienen als „Windows-Agent“.** Ohne `device_type` im Payload und mit untypisiertem Token (z. B. `global-agent`) galt stur `windows_agent`. Jetzt gilt diese Reihenfolge: Payload → Token-Typ → User-Agent (`Python-urllib` = Linux-Agent, `PowerShell` = Windows-Agent) → `unknown`. Eine vom Agent gemeldete Geräteart überschreibt einen gespeicherten falschen Wert.

### Security
- **Rate-Limits griffen für alle Nutzer gemeinsam.** slowapi zählte pro Caddy-IP. Damit konnten zehn Fehlversuche irgendeines Nutzers den Login für alle sperren, und ein Angreifer sah das Limit nur als Summe aller Nutzer. Das Limit zählt jetzt pro echter Client-IP.
## 2026.09.10.20.00.00
### Fixed
- **Der Kanal „stabil" konnte ein Downgrade als Update anbieten.** `compare()` verglich
  installierten und entfernten Stand nur auf *Ungleichheit*, nicht auf *Reihenfolge*.
  Zeigt der Kanal auf ein Release, das älter ist als der installierte Stand — was
  passiert, sobald für den aktuellen Stand noch kein Release angelegt wurde —, meldete
  die Oberfläche „Update verfügbar", und das Einspielen fuhr den Server in Wahrheit
  zurück.
  `compare()` ordnet Versionen jetzt (`parse_version`) und gibt zusätzlich das
  Verhältnis zurück: `behind` (echtes Update), `same`, `ahead` (Server ist neuer als
  der Kanal) oder `unknown`. Bei gleicher Version entscheidet weiterhin der Commit —
  ein weitergelaufener Zweig ohne angehobene VERSION-Datei bleibt damit ein Update.
- `POST /api/updates/apply` weist einen Rückschritt mit HTTP 409 ab und nennt beide
  Auswege (Release anlegen oder Kanal wechseln). Wer den Rückschritt wirklich will,
  setzt `allow_downgrade` oder gibt ein `ref` von Hand an.
- Die Update-Seite zeigt bei diesem Zustand **„Server ist voraus"** statt eines
  Update-Knopfs, dazu eine Erklärung, was zu tun ist. Der Knopf bleibt aus, statt nur
  eine Fehlermeldung zu erzeugen.
- `import re` fehlte in `app/updater.py` — fiel erst beim Test der neuen
  Versionsordnung auf.

## 2026.09.09.22.00.00
### Added
- **Sicherung und Wiederherstellung** (`app/backup.py`, `routes/backup.py`): ZIP-Datei mit
  aussen liegendem, immer lesbarem `manifest.json` und innen liegender Nutzlast — wahlweise
  im Klartext (`payload.zip`) oder AES-256-GCM-verschlüsselt (`payload.bin`, PBKDF2-HMAC-SHA256
  mit 210 000 Runden). Sechs Bereiche einzeln wählbar, beim Sichern wie beim Zurückspielen.
  Tabellen liegen als `jsonl.gz` und werden in Blöcken von 5000 Zeilen gelesen und geschrieben,
  damit die `logs`-Tabelle den Speicher nicht sprengt.
  *Warum das Manifest aussen liegt:* Beim Zurückspielen muss **vor** der Passwortabfrage
  erkennbar sein, von welcher Version die Sicherung stammt — sonst fällt ein Versionskonflikt
  erst auf, wenn die Daten halb in der Datenbank stehen.
- **Versionsprüfung beim Zurückspielen**: gleich / älter / unlesbar / **neuer als der Server**.
  Der letzte Fall blockiert und lässt sich nur ausdrücklich übergehen.
- **Pflicht-Rückfrage vor Systemeingriffen** (`app/guard.py`): Update, Rückfall, Zurückspielen
  und das Schalten eines Zusatzdienstes verlangen im Rumpf ein `backup`-Objekt. Fehlt es,
  gibt es HTTP 400 — die Rückfrage lässt sich also nicht durch Weglassen der Oberfläche
  umgehen. Scheitert die Sicherung, startet der Eingriff nicht.
- **Ereignisverteiler** (`app/events.py`): Server-Sent Events an alle offenen Oberflächen,
  mit gemerktem letztem Stand je Ereignistyp und Lebenszeichen alle 20 s. Bewusst kein
  WebSocket — es fliesst nur in eine Richtung und läuft so durch jeden Reverse Proxy.
- **Update-Beobachter** (`updater.watch_task`): fragt GitHub im kurzen Takt ab und meldet
  einen neuen Stand genau einmal. Dazu **GitHub-Webhook** (`POST /api/updates/webhook`) mit
  HMAC-Prüfung; ohne gesetztes `LOGBOT_WEBHOOK_SECRET` wird nichts angenommen.
- **Release-Kanäle**: `stable`, `edge`, `pinned`. `remote_state()` prüft gegen den Kanal,
  `start_run()` gibt `--ref` an das Wartungsskript weiter.
- **Anzeige-Parser** (`app/logparse.py`): zerlegt Rohzeilen in Zusammenfassung, benannte
  Felder und Abzeichen. RFC 5424/3164, UniFi Netconsole und MAC/Modell, Cisco IOS,
  `key=value`, JSON, journald, Netfilter. Ändert nie Daten — reine Anzeige.
- **App-Schnittstelle** (`routes/mobile.py`) unter `/api/app`: Cursor-Blättern (`before_id`),
  Nachlaufen (`since_id`), kompakte Antworten, `bootstrap` mit `api_level`/`capabilities`.
- **KI-Auswertung** (`app/ai.py`, `routes/ai.py`): Anthropic, OpenAI, n8n extern, n8n lokal.
  Mit Vorschau des Sendeinhalts und Verbindungstest gegen eine erfundene Logzeile.
- **Zusatzdienste** (`app/stacks.py`, `routes/stacks.py`): Compose-Profile schalten, Zugangs-
  daten anzeigen und neu setzen, Protokolle lesen, Kapazität prüfen.
- **Mailversand** (`app/mail.py`, `routes/mail.py`): erzeugt die vollständige
  Postfix-Konfiguration und verschickt über SMTP — Container oder vorhandener Server.
- **Terminal** (`app/shell.py`, `routes/shell.py`): PTY auf dem Host über WebSocket. Nur
  Administratoren, nur mit `LOGBOT_WEBSHELL=true`, mit Sitzungsgrenze, Leerlauf-Abbruch und
  Protokollierung.
- `auth.admin_from_token()` für die beiden Wege ohne Kopfzeile (SSE, WebSocket).
- `GET /api/logs/{id}/parsed` und `agent_id` in der Antwort von `/api/agents/ingest`.

### Changed
- `POST /api/updates/apply` und `/rollback` verlangen zusätzlich zum Bestätigungswort die
  beantwortete Sicherungsfrage; `/apply` nimmt `ref` für ein bestimmtes Release entgegen.
- `POST /api/agents/decommission` ordnet vom Genauesten zum Ungenauesten zu (`agent_id`,
  MAC, Hostname+IP, Hostname) und meldet in `matched_by`, welcher Weg gegriffen hat.
  `all_for_hostname` räumt zusätzlich alle weiteren Einträge desselben Hostnamens ab.

### Fixed
- **Zurückspielen scheiterte an Zeitstempeln.** JSON kennt keinen Datumstyp, asyncpg verlangte
  beim Einfügen aber `datetime`-Objekte. Jeder Wert geht jetzt als Text und wird per
  `CAST(CAST(:x AS text) AS <typ>)` von PostgreSQL umgewandelt — der innere Cast legt den
  Parametertyp fest, der äussere den Zieltyp. ID-Zähler werden danach per `setval` nachgezogen.

## 2026.08.14.12.00.00
### Added
- **Systemcheck** (`app/diagnostics.py`, `routes/diagnostics.py`): prüft das System in einem
  Durchlauf und sagt bei jedem Fund, *was* nicht geht, *woran* das gemessen wurde und *was zu
  tun ist*. 24 Prüfungen in fünf Bereichen:
  - **Kern**: Backend, Datenbankverbindung samt Antwortzeit, vollständiges Schema (Tabellen
    *und* die per Startup-Migration nachgezogenen Spalten), Indizes, Platte, Speicher, CPU.
  - **Dienste**: Weboberfläche, Caddy-Admin-API, Syslog-Empfänger auf 514, Zustand aller
    `logbot-*`-Container (über den Host).
  - **Sicherheit**: `JWT_SECRET` noch auf `change-me`, Standardpasswörter auf Admin-Konten
    (bcrypt-Vergleich gegen `admin`/`password`/`logbot`), HTTPS aktiv, TLS zur externen
    Datenbank.
  - **Betrieb**: Logeingang (Alter des neuesten Eintrags), stille Geräte, gesetzte
    Aufbewahrung, Archivierung (letzter Lauf), LDAP-Erreichbarkeit — beides nur, wenn
    eingeschaltet.
  - **Netz & Updates**: DNS, GitHub, Aktualität, Host-Zugriff.
  Jede Prüfung läuft einzeln abgesichert und mit eigenem Zeitlimit (20 s): fällt eine aus,
  bleibt der Rest des Berichts brauchbar. `GET /api/diagnostics/last` liefert den letzten
  Bericht ohne neue Messung, `POST /api/diagnostics/run` misst neu (nur Admin).
- **Patchmanagement** (`app/updater.py`, `routes/updates.py`, `scripts/logbot-update.sh`):
  - `GET /api/updates/status` vergleicht den installierten Commit bzw. die `VERSION`-Datei mit
    dem Stand auf GitHub (`api.github.com`, Ergebnis 15 Minuten zwischengespeichert — anonym
    sind nur 60 Abfragen pro Stunde erlaubt; `GITHUB_TOKEN` hebt das an).
  - `POST /api/updates/apply` spielt den neuen Stand ein, `POST /api/updates/rollback` fällt auf
    eine Sicherung zurück. Beide verlangen ein Bestätigungswort im Rumpf, damit ein
    versehentlicher Klick nichts auslöst.
  - Das eigentliche Update läuft als Skript auf dem **Host**, nicht im Container — der
    Container kann sich nicht selbst ersetzen. Gestartet wird es über `systemd-run`, damit der
    Lauf den Neubau der Container überlebt (ein per `nsenter` gestarteter Kindprozess läge in
    der Control-Group des Containers und würde mitgetötet).
  - Ablauf: sichern (Dateien + optional `pg_dump`) → `git fetch`/`reset --hard` bzw. frischer
    Clone → `docker compose build && up -d` → warten, bis `/api/health` wieder antwortet.
    Schlägt ein Schritt fehl, spielt das Skript die Sicherung **selbsttätig** zurück.
  - Fortschritt und Ergebnis stehen in `<install>/data/update-state.json`, das ausführliche
    Protokoll in `<install>/data/update.log` (`GET /api/updates/log`). Bewusst Dateien auf dem
    Host und keine Tabelle: während des Updates ist die Datenbank zeitweise weg.
- `app/hostexec.py`: gemeinsamer Helfer für Befehle auf dem Host (`nsenter`), inklusive
  Dateien lesen/schreiben und dem Start langlaufender Vorgänge.
- `VERSION` im Projektwurzelverzeichnis als eindeutiger Versionsstand für den Abgleich.

### Changed
- Neue Umgebungsvariablen (alle mit sinnvollen Vorgaben): `LOGBOT_INSTALL_DIR` (`/opt/logbot`),
  `LOGBOT_REPO_SLUG`, `LOGBOT_BRANCH`, `GITHUB_TOKEN`.

## 2026.08.02.20.00.00
### Fixed
- **Backend startete nicht mehr, jede Anfrage endete mit HTTP 502.** `app/branding.py` lag als
  Windows-1252 statt UTF-8 auf der Platte: das „ü" in „Backend für Whitelabel-System" war ein
  einzelnes Byte `0xFC`. Python liest Quelldateien immer als UTF-8 und brach beim Import ab
  (`SyntaxError: (unicode error) 'utf-8' codec can't decode byte 0xfc`). Der Container lief
  damit in eine Neustartschleife, und Caddy meldete für Oberfläche, Login **und** den
  Agenten-Ingest 502.
  Ursache war ein Reparaturlauf gegen doppelt kodierte Umlaute, der bei dieser Datei aus
  korrektem UTF-8 wieder Windows-1252 gemacht hat. Alle übrigen Quell- und
  Konfigurationsdateien wurden byteweise geprüft und sind gültiges UTF-8.

## 2026.08.02.18.00.00
### Added
- **Passkeys / WebAuthn** (`routes/passkey.py`): Anmeldung mit Windows Hello, Face ID,
  Fingerabdruck oder Sicherheitsschlüssel statt Passwort und Einmalcode.
  - Registrieren (angemeldet): `POST /register/options` → `POST /register/verify`;
    verwalten über `GET/PUT/DELETE /credentials`.
  - Anmelden (offen): `POST /login/options` → `POST /login/verify` liefert das Zugangstoken.
    Ohne Benutzernamen sucht der Browser selbst einen passenden Passkey; ein unbekannter
    Benutzername liefert trotzdem gültige Optionen, damit sich darüber keine Konten ausspähen
    lassen.
  - Herkunft und Domäne für die Signaturprüfung kommen aus `SITE_URL`, ersatzweise aus dem
    `Origin`-Header. Jede Challenge gilt genau einmal und läuft nach 5 Minuten ab.
  - Neue Tabelle `webauthn_credentials` (Startup-Migration und `db/init.sql`), `sign_count`
    wird fortgeschrieben — er entlarvt geklonte Schlüssel.
  - Bewusst **kein** zusätzlicher MFA-Schritt nach dem Passkey: er ist bereits Gerätebesitz
    plus Entsperrung durch PIN oder Biometrie.
- Neue Abhängigkeit: `webauthn`.

### Security
- **Webhook-Abruf ohne Bremse**: `GET /api/webhook/{id}/call` ist ohne Anmeldung erreichbar
  (Token als Parameter) und liefert Logdaten — jetzt auf 60 Aufrufe pro Minute begrenzt.

### Performance
- `GET /api/database/status` schätzt die Zeilenzahl über `pg_class.reltuples`, statt
  `count(*)` über die gesamte `logs`-Tabelle laufen zu lassen (bei Millionen Zeilen ein
  Sekunden-Scan bei jedem Aufruf der Systemzustand-Seite).

## 2026.08.02.16.00.00
### Added
- **Externe Datenbank** (`app/config.py`): neue Umgebungsvariablen `DATABASE_URL` (komplette
  Verbindung, hat Vorrang) und `DB_SSLMODE` (`require`/`verify-ca`/`verify-full`). `postgresql://`
  wird automatisch auf den async-Treiber gehoben, Benutzer/Passwort werden URL-sicher kodiert.
  Der Syslog-Dienst versteht dieselben Variablen (`syslog/syslog_server.py`).
- **`GET /api/database/status`** (Admin): zeigt Verbindungsziel ohne Zugangsdaten, ob die
  Datenbank extern liegt, ob TLS aktiv ist, PostgreSQL-Version, Größe, Verbindungen und
  Antwortzeit. Jede Kennzahl einzeln abgesichert, damit fehlende Rechte auf einer verwalteten
  Datenbank nicht die ganze Auskunft kippen.
- **Anmeldung gegen LDAP / Active Directory** (`app/ldap_auth.py`, `routes/ldap.py`), optional
  und über die Oberfläche einzurichten:
  - Schlägt die lokale Anmeldung fehl, wird zusätzlich das Verzeichnis gefragt. Lokale Konten
    funktionieren unverändert weiter.
  - Passwortprüfung immer über einen **zweiten Bind mit dem DN des Benutzers** — die reine
    Suche beweist gar nichts. Leere Passwörter werden abgelehnt, weil LDAP-Server sie als
    anonyme Anmeldung akzeptieren und Erfolg melden würden.
  - Eingaben werden nach RFC 4515 escaped (sonst ließe sich der Suchfilter umschreiben).
  - Gruppen → Rollen (`admin_group`), optionale Pflichtgruppe, Benutzer werden auf Wunsch beim
    ersten Anmelden angelegt. Neue Spalte `users.auth_source` (`local`/`ldap`) samt
    Startup-Migration; ein bereits vorhandenes **lokales** Konto gleichen Namens wird nie
    übernommen, sonst könnte ein gleichnamiges Verzeichniskonto den lokalen Admin kapern.
  - `POST /api/ldap/test` spielt eine echte Anmeldung durch und zeigt DN, Gruppen und die
    daraus abgeleitete Rolle — auch bevor LDAP scharf geschaltet ist.
- **Archivierung alter Logs** (`app/archiving.py`, `routes/archiving.py`): schreibt Logs älter
  als N Tage als `.ndjson.gz` und überträgt sie per **SFTP, FTPS, FTP, SMB** oder in einen
  eingebundenen Ordner. Zeitplan (täglich zur eingestellten Stunde, Hintergrund-Task ohne
  zusätzlichen Dienst), Verbindungstest mit echter Testdatei, Historie der letzten 20 Läufe.
  Das Löschen nach der Übertragung läuft über die **gemerkten Zeilen-IDs**, nicht über den
  Zeitstempel — sonst könnten zwischenzeitlich eingetroffene Einträge mit altem Datum
  ungesichert verschwinden.

### Changed
- Neue Abhängigkeiten: `ldap3` (LDAP), `paramiko` (SFTP), `smbprotocol` (SMB).

## 2026.08.02.14.00.00
### Security
- **Branding-Endpunkte waren ohne Anmeldung beschreibbar** (`app/branding.py`). `PUT /config`,
  `POST /upload/logo`, `POST /upload/favicon` und `POST /reset` hingen an keiner Prüfung —
  wer den Server erreichte, konnte Farben, Firmenname und vor allem **`custom_css`** setzen,
  das die Oberfläche bei jedem Besucher ungefiltert in ein `<style>`-Element schreibt, und
  beliebige Dateien ablegen. Alle vier verlangen jetzt einen Admin (`get_current_admin`).
- **Pfad-Ausbruch beim Asset-Abruf**: `GET /assets/{filename}` reichte den Namen direkt an
  `os.path.join` weiter — `../../etc/passwd` hätte damit jede lesbare Datei des Containers
  ausgeliefert. Der Name muss jetzt exakt dem Muster der eigenen Upload-Routine entsprechen,
  zusätzlich wird der aufgelöste Pfad gegen den Asset-Ordner geprüft.
- **Uploads ohne Größenbegrenzung** konnten die Platte füllen: jetzt stückweises Schreiben
  mit Abbruch bei 5 MB (`MAX_UPLOAD_BYTES`) und Aufräumen der angefangenen Datei.

### Changed
- Neue Standard-Farbschemata passend zum überarbeiteten Design. Damit bestehende
  Installationen nicht beim alten Aussehen hängen bleiben, hebt `_migrate_legacy_schemes`
  die gespeicherte Konfiguration **nur dann** auf die neuen Werte, wenn dort exakt die alten
  Standardfarben stehen — selbst gewählte Farben bleiben unangetastet.

## 2026.08.02.13.30.00
### Fixed
- **Ingest lehnte große Lieferungen ab.** Die FRITZ!Box liefert ihren kompletten Puffer auf
  einmal — beobachtet wurden 800 Einträge, das Limit lag bei 500 („List should have at most
  500 items"). Obergrenze jetzt **5000**. Zusätzlich stückelt der n8n-Workflow die Einträge
  in Pakete zu 400, damit die Größe des Puffers keine Rolle mehr spielt.

## 2026.07.31.23.30.00
### Added
- **Ingest für Sammler erweitert** (`POST /api/agents/ingest`). Bisher konnte ein Agent nur
  eigene Logs melden — Hostname kam aus dem Payload, die IP war die des Absenders, ein
  Zeitstempel war nicht vorgesehen. Neu sind optional:
  - `ip_address` / `device_type` im Request: ein Sammler (z. B. n8n) meldet die Logs eines
    *anderen* Geräts, das dann mit **eigener IP, eigenem Hostnamen und eigener Geräteart**
    in der Geräteliste steht statt unter der IP des Sammlers.
  - pro Eintrag `timestamp`, `event_id`, `group`, `facility` sowie optionales `level`/`source`
    (bisher Pflicht mit Default). Ohne `timestamp` gilt weiterhin die Empfangszeit.
  - Paketgröße von 50 auf 1000 Einträge angehoben (die FRITZ!Box liefert ~500 auf einmal).
- **Duplikate werden verworfen statt gespeichert.** Einträge mit eigenem `timestamp` bekommen
  einen `dedup_key` (SHA256 aus Hostname, Zeit, Ereignis-ID und Text); der Insert läuft mit
  `ON CONFLICT DO NOTHING` gegen einen partiellen Unique-Index. Damit darf dieselbe Quelle
  beliebig oft ihren kompletten Puffer schicken — gespeichert wird nur, was neu ist. Die
  Antwort enthält jetzt `accepted` **und** `duplicates`. Doppelte innerhalb einer Lieferung
  werden schon vor dem Insert zusammengefasst.
- **Einstufung von FRITZ!Box-Ereignissen** (`app/fritzbox.py`): die Box liefert keinen
  Schweregrad, nur eine Ereignis-ID. Bekannte IDs werden über eine Tabelle eingestuft
  (z. B. 503 „Anmeldung gescheitert" → `warning`, 122 „VPN-Fehler" → `error`, 121
  „VPN getrennt" → `warning`), unbekannte über Stichwörter im Meldungstext. Zusätzlich
  entsteht ein Dienstname aus der Gruppe (`fritzbox-net`, `fritzbox-wlan`, `fritzbox-sys`,
  `fritzbox-auth`, `fritzbox-audit`). Greift nur bei `device_type: "fritzbox"`.
- **Log-Kategorien erweitert** (`routes/logs.py`): die FRITZ!Box-Dienstnamen zählen zu
  „Anmeldung & Rechte", „Netzwerk", „System & Dienste" und „Audit" — die vorhandenen
  Logtyp-Filter greifen also ohne Zusatzarbeit.

## 2026.07.31.23.00.00
### Fixed
- **Reverse Proxy sperrt sich nicht mehr aus.** Die erzeugte Caddyfile leitete Port 80
  bisher komplett auf `https://<FQDN>` um — bei fehlerhaftem Zertifikat oder DNS war die
  Oberfläche danach über *keinen* Weg mehr erreichbar. Jetzt bleibt `:80` in jeder Vorlage
  ein vollwertiger Zugang, IP- und FQDN-Zugriff funktionieren parallel auf 80 und 443.
- **Manuelle Änderungen im Caddyfile-Editor werden nicht mehr verworfen.** `POST /api/caddy/apply`
  baute die Datei aus `mode` neu, sobald ein Modus mitkam — der Editor-Inhalt wurde ignoriert
  („Einstellungen werden falsch übernommen"). Das Frontend schickt jetzt nur noch den Editor-Inhalt.
- **DNS-Prüfung bricht nicht mehr ab.** Ein im Container nicht auflösbarer FQDN führte zu
  HTTP 400; jetzt ist es eine Warnung im Ergebnis (der Container-Resolver ist oft ein anderer
  als der im restlichen Netz).

### Added
- **Vorab-Validierung**: jede Konfiguration geht zuerst durch Caddys `/adapt` — Syntaxfehler
  werden gemeldet, ohne den laufenden Zustand anzufassen.
- **Automatischer Rollback**: schlägt `/load` fehl oder antwortet Caddy danach nicht mehr,
  wird die zuvor laufende Konfiguration wiederhergestellt.
- **Modus `internal`**: Zertifikat aus Caddys eigener CA — HTTPS ohne Internet und ohne
  Let's Encrypt (Browser warnt einmalig).
- **`extra_hosts`**: zusätzliche Adressen (IPs oder interne Namen), die per HTTPS erreichbar
  sein sollen; erhalten ein internes Zertifikat, da es für IPs keine öffentlichen gibt.
- **`POST /api/caddy/reset`**: Notausstieg zurück auf reines HTTP.
- Startet die App mit einer gespeicherten Konfiguration, die nicht lädt, wird jetzt die
  HTTP-Grundkonfiguration geladen statt gar nichts.
- Zertifikat-Upload prüft auf PEM-Format und setzt `chmod 600` auf den Key.
- **`CADDY_FORCE_HTTP=true`** (Umgebungsvariable): Notausstieg ohne Web-UI — beim Start wird
  auf reines HTTP zurückgesetzt und die gespeicherte Konfiguration verworfen. Für den Fall,
  dass TLS klemmt und man deshalb gar nicht mehr an die Oberfläche kommt.

## 2026.07.31.22.10.00
### Added
- **Filter nach Logtypen** für `GET /api/logs` und den Export (`routes/logs.py`):
  - `min_severity` — Schweregrad-Gruppe, z. B. `warning` = Warnungen *und alles Dringendere*.
    Abbildung über `SEVERITY_ORDER` inkl. Kurzformen (`err`, `warn`, `crit`, `emerg` …).
  - `category` — fachliche Kategorien (`auth`, `kernel`, `network`, `firewall`, `container`,
    `cron`, `mail`, `system`, `audit`); Treffer über Syslog-Facility **oder** Dienstnamen.
  - `facility` — Syslog-Facility 0–23.
  - `device_type` — Geräteart des sendenden Systems (Subquery über `agents`, nutzt `idx_logs_agent_id`).
- `GET /api/logs/filter-options` liefert zusätzlich `severities`, `categories`, `facilities`
  und `device_types`. Die Logtyp-Listen sind fest hinterlegt — ein `DISTINCT` über die
  Millionen Zeilen der `logs`-Tabelle wäre dafür zu teuer.
- Startup-Migration `ensure_log_indexes` legt `idx_logs_facility` an (`CREATE INDEX
  CONCURRENTLY`, blockiert also keine Schreibzugriffe); für Neuinstallationen auch in `db/init.sql`.

### Changed
- `hostname_exact` vergleicht per `ilike` ohne Wildcards statt `lower(hostname) = …` —
  gleiches Ergebnis, nutzt aber den vorhandenen Trigramm-Index.

## 2026.07.31.21.10.00
### Added
- **`GET /api/logs/export`** (`routes/logs.py`): Export der aktuell gefilterten Logs als
  **CSV** oder **JSON**, gestreamt (kein Vollpuffer im RAM), `limit` bis 500.000 Zeilen.
  Der Endpoint fehlte bisher komplett — die Export-Buttons im Frontend liefen ins Leere.
  Er steht bewusst **vor** `GET /api/logs/{log_id}`, sonst schluckt die ID-Route den Pfad.
- **`hostname_exact`**-Parameter für `GET /api/logs` und den Export: vergleicht den Hostnamen
  exakt (case-insensitiv) statt als Teilstring — die Geräte-Ansicht braucht das, damit
  z. B. `srv1` nicht auch die Logs von `srv10` mitzieht.

### Security
- CSV-Export entschärft Werte, die mit `=`, `+`, `-` oder `@` beginnen (Formel-Injection in
  Excel/LibreOffice), und schreibt ein UTF-8-BOM für korrekte Umlaute in Excel.

### Hinweis
- Der Streaming-Export öffnet bewusst eine **eigene** DB-Session: ab FastAPI 0.106 ist die per
  `Depends` injizierte Session beendet, bevor der Response-Body gesendet wird.

## 2026.07.18.16.00.00
### Changed
- **Ingest `device_type` dynamisch aus dem Agent-Token** (`/api/agents/ingest`): `linux` → `linux_agent`, `windows` → `windows_agent`, sonst Bestandsverhalten `windows_agent`. Vorher hart `windows_agent` – Linux-HTTPS-Agenten erschienen dadurch fälschlich als Windows. Für korrekte Anzeige ein Token mit Typ `linux` verwenden.

## 2026.07.11.13.03.42
### Added
- **Netzwerk-DNS-Verwaltung** (`routes/network.py`): `GET/PUT /api/network/dns` und `POST /api/network/dns/test`. Standard = per DHCP vergebener System-DNS des Hosts (gelesen aus `/proc/1/root/.../resolv.conf`), optional eigene Server + Such-Domains; wird auf `/etc/resolv.conf` des Backend-Containers angewendet und beim Start erneut gesetzt.

### Changed
- Behebt „FQDN nicht auflösbar" im Reverse-Proxy-Check auf jedem Netz, ohne hartes `extra_hosts` in `docker-compose.yml` (entfernt).

## 2026.05.30.18.02.35
### Added
- Ausgangsbasis dieses Changelogs. Aktueller Funktionsstand u.a.: HTTPS-Log-Ingest (`/api/agents/ingest`), Agent- & Token-Verwaltung, MFA/TOTP, Caddy-Management (Reverse Proxy & TLS), Disk-Monitoring und Retention-Housekeeping.

_Änderungen vor Einführung des Changelogs wurden nicht einzeln erfasst._
