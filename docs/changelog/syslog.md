# Changelog — Syslog-Server

Syslog-Empfang & Parsing (`syslog/`). Versionsformat: [Semantic Versioning](README.md#versionsschema) ab `0.0.1`, davor `YYYY.MM.DD.HH.MM.SS`.


## 0.64.0 — Rauschfilter, übersteht Ausfälle der Datenbank

### Added
- **Rauschfilter** (`lognoise.py`, `lognoise.json`, Kopien aus dem Backend) vor den Sperrregeln; Einstellung aus `settings.log_noise_filter`, Zähler in `log_noise`.
- `SYSLOG_BUFFER_MAX` (50.000): so viele Zeilen warten im Speicher, wenn die Datenbank weg ist. Die Grenzen für TCP lassen sich jetzt über die `.env` setzen – die Compose-Datei reichte sie nicht durch.

### Changed
- Annehmen und Schreiben sind getrennt; Annehmen wartet nie. Bei vollem Puffer bremst TCP den Absender, UDP verwirft und meldet die Anzahl. Samt Rauschfilter rund ein Sechstel weniger CPU als vorher.
- Wiederholungen werden über die ID der Zeile nachgetragen statt über eine Suche nach dem Text.
- TCP versteht Meldungen mit Längenangabe (RFC 6587).

### Fixed
- Datenbank kurz weg oder `docker stop`: Zeilen gingen verloren (4 Sekunden Ausfall: 2.049 von 6.000 kamen an, jetzt alle).
- Ein Gerät, dessen Zeilen alle verworfen werden, galt als offline.
- Mehrzeilige BSD-Meldungen verloren Stufe und Programm; strukturierte Daten mit Leerzeichen landeten im Text; `warn` in JSON galt als Hinweis.

## 0.58.0 — Kurzlebiges Konto auch im Cluster

### Changed
- Mit `RIMPERIO_DB_SOURCE=openbao` und `DATABASE_URL` (Cluster: beide Knoten in der URL) nimmt der Empfänger die Hosts aus der URL und das Konto aus OpenBao (`syslog.json`), statt das Passwort aus der URL.

## 0.53.0 — Eigenes kurzlebiges Konto

### Security
- Mit `RIMPERIO_DB_SOURCE=openbao` meldet sich der Empfänger mit einem eigenen, kurzlebigen Konto aus OpenBao an (Datei vom Backend im tmpfs-Volume `dbcreds`), statt mit dem Passwort der Besitzerrolle. Das Konto darf nur Geräte und Logs schreiben, keine Benutzer, Zugänge oder Schlüssel lesen und keine Logs löschen. Ein neues Konto übernimmt er im laufenden Betrieb.

## 0.11.0 — Grenzen für TCP

### Security
- **Verbindungsgrenzen** (`syslog_server.py`): TCP-Syslog nimmt höchstens `SYSLOG_TCP_MAX_CONNECTIONS` (Standard 1000) Verbindungen an, je Absender `SYSLOG_TCP_MAX_PER_SOURCE` (50). Eine Verbindung ohne Zeile in `SYSLOG_TCP_IDLE_TIMEOUT` Sekunden (900) wird geschlossen. Vorher konnte jeder im Netz mit vielen still gehaltenen Verbindungen (Slowloris) die Dateideskriptoren des Empfängers aufbrauchen – dann konnten auch echte Geräte nicht mehr liefern. Abgewiesene Verbindungen stehen höchstens einmal pro Minute im Protokoll.

## 2026.11.23.06.00.00

### Added
- **Sperrregeln beim Empfang:** liest `log_rules` alle 30 s aus der Datenbank (`drop` = verwerfen, `downgrade` = als `debug` speichern); Treffer werden zurückgeschrieben. Fehlt die Tabelle, läuft alles wie bisher.
- **Dubletten über Stapel hinweg:** Info/Hinweis/Debug-Meldungen mit derselben Vorlage (Zahlen, IPs, IDs egal) innerhalb des Fensters aus `settings.log_dedup` (Standard 300 s) werden nicht neu gespeichert, sondern an der jüngsten Zeile hochgezählt (`extra_data.repeat`, `repeat_last`, `repeat_similar`).
## 2026.10.11.20.00.00
### Fixed
- **UDP-Aufgaben ohne Grenze:** bei langsamer Datenbank stauten sich je Meldung eine Aufgabe im Speicher. Jetzt höchstens `SYSLOG_UDP_MAX_INFLIGHT` (5.000), darüber wird verworfen und einmal pro Minute gezählt gemeldet; Aufgaben werden referenziert (vorher konnte der Garbage Collector sie einsammeln).
- Geräte-Zwischenspeicher wird ab 10.000 Einträgen um abgelaufene ausgedünnt.

## 2026.10.10.22.00.00
### Added
- **Annahme-Stopp bei voller Platte** (`DISK_INGEST_STOP`, 95 %): Meldungen werden verworfen (mit Zähler im Protokoll) statt die Datenbank zu ersticken. UDP kennt kein „später nochmal“ — aber eine Datenbank, die an voller Platte stirbt, verliert alles.
- **Wiederholungen zusammenfassen:** gleiche Meldung desselben Geräts innerhalb eines Stapels → eine Zeile mit `extra_data.repeat`.

### Fixed
- **Ein einziger kaputter Wert ließ den ganzen COPY-Stapel scheitern** (bis zu 100 Meldungen fremder Geräte): zu lange Felder, NUL-Zeichen, Zahlen statt Text in JSON-Feldern. Neu: `sanitize()`.
- JSON-Logs mit numerischem Level (pino/bunyan: `"level": 30`) gingen verloren, bei TCP samt Verbindung.
- TCP: eine schlechte Zeile beendete still die ganze Verbindung.
- Gelöschtes Gerät im Cache ließ jeden Stapel bis zu 5 min am Fremdschlüssel scheitern.

## 2026.05.13.20.58.33
### Added
- Ausgangsbasis dieses Changelogs. Unterstützte Formate: RFC 5424, RFC 3164 (BSD), UniFi Netconsole & MAC/Model, Cisco IOS, Fortinet `key=value`, JSON.

_Änderungen vor Einführung des Changelogs wurden nicht einzeln erfasst._
