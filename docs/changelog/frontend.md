# Changelog — Frontend

Vue-3-Weboberfläche (`frontend/`). Versionsformat: `YYYY.MM.DD.HH.MM.SS`.

## 0.101.0 — MDM RIMPERIO als Beta

### Changed
- `MdmAndroid.vue`, `MdmDevice.vue`: „Beta“, solange MDM RIMPERIO unter 2.0.0 ist (`isBeta` in `utils/mdmBeta.js`).

## 0.100.0 — Releases mit dem Passkey freigeben

### Added
- `ReleaseApproval.vue` auf der Seite *Updates*: Passkey anlegen, wartendes Release mit Änderungen ansehen, freigeben.

## 0.98.0 — Live zusehen

### Added
- `Live.vue` (`/live`), `LiveLog.vue` (Protokoll, das mitläuft), `LiveStrip.vue` („Läuft gerade“, auf den Seiten der Geräte, Backups, Updates, Container …), `utils/live.js`.
- `Layout.vue`: Zahl der laufenden Vorgänge in der Kopfzeile.

## 0.97.0 — Aufräumen, das wirklich Platz schafft

### Added
- `Storage.vue`: *Was belegt den Platz?* und *Alle Logs löschen*.

## 0.96.0 — Ablageort für die Sicherungen der Handys

### Added
- `MdmSetup.vue`: *Ablageort*. `MdmBackups.vue`: wo das Gesicherte liegt, was noch unterwegs ist und was klemmt.

## 0.95.0 — MDM RIMPERIO läuft nur bei Bedarf

### Changed
- `MdmSetup.vue`: Vorgabe `android_live` statt `android_instant`, mit den Folgen für „Sperren“ und „Verloren“.

## 0.94.3 — Apps umbenannt: „MDM RIMPERIO“ / „MGMT RIMPERIO“

### Changed
- Oberfläche (MDM-Komponenten, MDM-/Familien-Ansichten, `AppQR.vue`) und
  Handbuch nennen die Apps jetzt „MDM RIMPERIO“ bzw. „MGMT RIMPERIO“.

## 0.93.0 — SMS pausiert

### Changed
- `MdmBackups.vue`: sagt, dass SMS vorerst nicht dabei sind.

## 0.92.0 — SMS ohne zweite App

### Changed
- `MdmBackups.vue`, `MdmAndroid.vue`: Die Zusatz-App „RIMPERIO SMS“ entfällt.

## 0.91.0 — Gefundene Sicherungen öffnen

### Added
- `Backup.vue`: *Gefunden, noch verschlossen* mit Feld für den Backup-Schlüssel des alten Servers.

## 0.90.0 — `.rimpbak` hochladen

### Added
- `Backup.vue`: nimmt `.zip` und `.rimpbak`, mit Feld für den Backup-Schlüssel des anderen Servers; passt er nicht, bleibt die Datei gewählt. *Nicht verschlüsselt* und *Jetzt verschlüsseln* für offenen Altbestand.
- `stores/auth.js`: Fehler aus `api()` tragen den HTTP-Status (`err.status`).

### Fixed
- `Backup.vue`: *Zurückspielen* blieb gesperrt, wenn das Passwortfeld bei Sicherungen mit dem Backup-Schlüssel leer war.

## 0.89.0 — RIMPERIO-MGMT und RIMPERIO-MDM

### Changed
- Neue Namen der beiden Apps in allen Texten.

## 0.88.0 — Module RMM, MDM und LogM

### Added
- `ModuleSettings.vue` unter *Einstellungen → Module*, `moduleStore.js`. `navigation.js`: Bereiche und Einträge tragen `modules`; Menü und Seitenwächter richten sich danach.
- `AgentInstall.vue`: Installationsbefehl unter *Zugangsschlüssel*, wenn RMM aus ist.
- `Dashboard.vue`: Kachel *Mobilgeräte*; Kacheln und Listen nur für eingeschaltete Module.

### Changed
- `RmmAlerts.vue`: ohne RMM nur Alarme und Erinnerung.

## 0.87.2 — Volle Verwaltung, ohne Konten abzumelden

### Changed
- `MdmUnlockHelp.vue`: Konten bleiben angemeldet, die App pausiert nur kurz deren Apps.

## 0.87.1 — Handbuch richtig dargestellt

### Fixed
- `utils/markdown.js`: Links mit Code im Text waren leer (rund 30 Stellen). Hervorhebungen und Links gehen jetzt auch über Zeilen, Folgezeilen eines Listenpunkts bleiben im selben Absatz, Code-Blöcke in Listen stehen ohne überzählige Einrückung.

### Tests
- `tests/markdown.test.js` (`npm test`, ohne Pakete): Darstellung und ein Durchlauf über alle Kapitel. Läuft in `check.sh frontend` und in der CI.

## 0.87.0 — SMS sichern

### Changed
- `MdmBackups.vue`: SMS und die Zusatz-App „RIMPERIO SMS“ erklärt. `MdmTransfer.vue`: nennt den Grund, wenn etwas nicht mitkann.
- `MdmAndroid.vue`: Stand der Zusatz-App; *Datei hochladen* nimmt beide Apps an.

## 0.86.0 — Handy komplett sichern, Umzug auf ein neues Handy

### Added
- `MdmData.vue`: Kontakte, Kalender, Anrufliste, Hintergrundbild und Einstellungen je Handy – Zustand, Stände, zurückholen, löschen. `MdmTransfer.vue`: alles auf ein anderes Handy, mit Verlauf und Abbrechen.
- `MdmBackups.vue`: *Alles sichern*, was am Handy noch nicht erlaubt ist, laufende Übertragungen.
- `MdmSetup.vue`: Formular *Sicherungen* mit allen Dateien und den persönlichen Arten. `MdmMedia.vue`: Filter für Bilder oder andere Dateien.

### Changed
- „App-Sicherungen“ heißen jetzt „Sicherungen“. `BackupJobs.vue`, `BackupRuns.vue`, `MdmDeviceJobs.vue`: nennen, was ein Auftrag für ein Handy enthält.

### Fixed
- `BackupRuns.vue`: *Zurückholen* bot nur vollständig verwaltete Handys an.

## 0.85.0 — Handy-Einstellungen aus der Ferne

### Added
- `MdmControls.vue`, `MdmControl.vue`: Reiter *Einstellungen* am Android-Gerät – ändern, festhalten, Vorgabe aufheben, suchen, auf andere Handys übertragen. Beim Öffnen fragt die Seite das Handy nach dem aktuellen Stand.
- `MdmUnlockHelp.vue`: Anleitung zum Freischalten am Handy und mit einem Computer. `MdmRawValues.vue`: alle übrigen Werte.

### Fixed
- `MdmAppControl.vue`: Das Symbol zum Schließen fehlte.

## 0.84.0 — Einladung per E-Mail, Family nie mit Arbeitsprofil

### Added
- `MdmEnroll.vue`: *Erneut schicken* / *Neuer Link* an offenen Einladungen, Frage „Familie oder Enterprise?“, solange nichts gewählt ist; Umstellen über `?replaces=`.
- `MdmDevice.vue`: Name des Geräts (Android), Hinweis *Jetzt umstellen* bei einem Arbeitsprofil in Family. `MdmProgress.vue`: wann die E-Mail hinausging.

### Changed
- `MdmEnroll.vue`: Die Auswahl der Geräte kommt vom Server (`/api/mdm/enrollments/options`), dieselbe wie in der App.

## 0.83.0 — Wiederherstellen dokumentiert

### Added
- `BackupRuns.vue`: Link auf das Handbuch-Kapitel `backup/restore`; das Kapitel steht in `ORDER`.

## 0.82.0 — Android ohne Arbeitsprofil

### Added
- `MdmEnroll.vue`: „Android, in Benutzung“ (Family, statt Arbeitsprofil) und „Android ohne Arbeitsprofil“ (Enterprise).
- `MdmAppControl.vue`: Bei diesen Geräten nur Anbieten und Löschen.

## 0.81.0 — Mobilgeräte: Bilder und ganzes Gerät

### Added
- `components/mdm/MdmMedia.vue`: gesicherte Bilder ansehen, Gelöschtes zurückholen. `components/mdm/MdmDeviceJobs.vue`: Backup-Aufträge des Geräts.
- `BackupJobs.vue`: Art *Mobilgerät*. `BackupRuns.vue`: *Zurückholen* für Mobilgeräte. `MdmSetup.vue`: Bildersicherung einstellen.

### Changed
- `MdmDevice.vue`: *Sicherungen* gibt es für Administratoren bei jedem Gerät.

## 0.80.0 — Gäste

### Added
- `components/GuestPanel.vue` (*Benutzer → Gäste*), `views/Invite.vue`, `views/MfaSetup.vue`.
- Gäste mit mehreren Mandanten bekommen den Umschalter in der Kopfzeile (`tenantStore.canSwitch`).

## 0.79.0 — RAID

### Added
- `RaidPanel.vue`: Seriennummer je Platte, *Nicht überwachen* / *Wieder überwachen* (Administratoren).
- `Hypervisors.vue`: Schalter „SMART der Platten mit abfragen“. `HypervisorDetail.vue`: Hinweis, wenn SMART nicht abgefragt wird.

## 0.78.0 — Provider-Checks löschen und zuordnen

### Changed
- `LineCheckCard.vue`: *Check entfernen* bei jedem Check, *Wieder anlegen*, Auswahl des Mandanten. `Tenants.vue`: FRITZ!Boxen und Provider-Checks.

## 0.76.0 — Raspberry Pis richtig verwalten

### Changed
- `SpecialSystems.vue`: Kennzahlen, Karten je Board mit Patch-Stand und *Updates suchen*, eine Liste für Pis ohne Fernwartung.
- `Discovery.vue`: Status „Nur Logs“ und *Per SSH nachrüsten*; `?ip=…&onboard=1` öffnet die Einrichtung direkt.

### Fixed
- `Discovery.vue`: Der Linux-Einzeiler richtet den RIMPERIO-Agent ein. Der Fortschritt bleibt nach dem Einbinden stehen.

## 0.75.0 — Container-Rückweg mit Daten

### Changed
- `RmmPolicies.vue`: Der Schalter sagt, dass Daten mit zurückgehen; Obergrenze der Sicherung je Container.

## 0.74.0 — QEMU-Gastagent

### Added
- *Rechner*: Schalter für die automatische Installation und die VM-Option in Proxmox; am Rechner Stand, Grund und *Jetzt installieren*, solange etwas offen ist.

## 0.73.0 — Dienste nach Wichtigkeit

### Changed
- `RmmPatches.vue`, Reiter *Systeme*: Vorauswahl nur für Wichtiges, Herkunft (Regel, KI, von Hand) und Begründung je Dienst.

## 0.72.0 — Snapshots mit Proxmox abgleichen

### Added
- `RmmProxmox.vue`, Reiter *Snapshots*: „Weitere RIMPERIO-Snapshots in Proxmox“ mit Löschen.

## 0.71.0 — Einzelne Apps steuern

### Added
- `components/mdm/MdmAppControl.vue`: Dialog „Verwalten“ an jeder App eines Android-Geräts.

## 0.70.0 — Enterprise und Family, App-Sicherungen

### Added
- `views/mdm/MdmBackups.vue`, `components/mdm/MdmAppBackups.vue`: App-Sicherungen aller Geräte und je Gerät, mit Wiederherstellen.
- *Geräte* mit den Reitern *Familiengeräte* und *Kindersicherung*, *Registrieren* mit „Für wen?“.

### Changed
- Der Bereich *Mobilgeräte* richtet sich nach der Betriebsart (`homeTitle`, `homeGroup` in `navigation.js`). *Familie* heißt jetzt *Kindersicherung* und steht dort.

## 0.69.0 — Gerätedaten und Logs von Android

### Added
- `components/mdm/MdmDetails.vue`, `components/mdm/MdmLogs.vue`: Reiter *Alle Daten* und *Logs* am Gerät; *Apps* mit Herkunft und Rechten; Schalter in *Einrichtung*.

## 0.68.0 — Stand der Anmeldung

### Added
- `components/mdm/MdmProgress.vue`: Stand einer Einladung; in *Registrieren* (Tabelle und frische Einladung, alle 5 s) und unter *Geräte* („Noch nicht angemeldet“).

## 0.67.0 — Familie (Kindersicherung)

### Added
- `views/family/*`, `components/family/*`: Übersicht mit einer Karte je Kind und Schnellknöpfen, Seite je Kind (Heute, Regeln, Geräte, Verlauf), Bildschirmzeit als Balken je Tag.
- Menüpunkt *Familie* nur zu Hause oder wenn es Kinder gibt (`when` in `navigation.js`).

## 0.66.0 — Mobilgeräte: Android

### Added
- Android in allen Seiten unter *Mobilgeräte*: Registrieren (QR-Code für den Startbildschirm, Befehle fürs USB-Kabel, Arbeitsprofil), Richtlinien-Editor mit eigenem Katalog, Apps aus Google Play und `.apk`, Update-Pläne mit Zeitfenster und Sperrzeiten, Gerätedetail mit Sicherheitsstand und Netz.
- `components/mdm/MdmAndroid.vue`: Stand der Verwaltungs-App in der Einrichtung.

### Changed
- Das Push-Zertifikat von Apple ist kein Pflichtschritt mehr, wenn nur Android verwaltet wird. „iOS-Updates“ heißt jetzt „Updates“.

## 0.65.0 — Mobilgeräte (MDM)

### Added
- Bereich **Mobilgeräte** (`views/mdm/*`): Übersicht mit Einrichtungsliste, Geräte und Gerätedetail, Registrieren (Link, QR-Code), Richtlinien samt Editor, Apps, Gruppen, Regeln, Updates, Freigaben, Einrichtung (Firma/Zuhause, Push-Zertifikat, Apple Business).
- `components/mdm/MdmField.vue`/`MdmFields.vue` zeichnen jede Einstellung aus dem Katalog des Servers; „nicht festgelegt“ ist ein eigener Zustand.

## 0.64.3 — Abfragen nur bei sichtbarer Seite

### Added
- `utils/poll.js`: `every(load, ms)` ruht im Hintergrund, lädt beim Zurückkommen nach, ohne Überlappung. Neue Seiten bitte damit statt mit `setInterval` nachladen.

### Fixed
- `PveUpdates`, `RmmDbUpdates`, `RmmSnmpDevice`: Zeitgeber startete erst nach dem Laden und blieb nach schnellem Verlassen stehen.
- `Updates.vue`: Verlauf des Autopiloten in Ortszeit.

## 0.64.1 — Archivierung

### Changed
- `ArchivingSettings.vue`: nennt Stufen, die vor der Archivierung gelöscht werden.

## 0.64.0 — Rauschfilter

### Added
- `LogHandling.vue`: Reiter *Rauschfilter* mit Stufe, Regeln je Bereich (Beispiel, weggelassene Zeilen, an/aus) und den lautesten Geräten. In der Liste *Rauschen* ist gekennzeichnet, was der Filter schon abdeckt.

### Changed
- `LogTable.vue`: Liste und Trefferzahl getrennt geladen; eine verspätete Antwort überschreibt die neuere nicht mehr.

### Fixed
- `utils/time.js`: Zeitangaben ohne Zone sind UTC. Alle Seiten lesen Serverzeiten darüber.

## 0.63.2 — Schwachstellen: wer ist dran?

### Added
- `SecurityPanel.vue`: Lücken nach Stand filtern (fehlgeschlagen, braucht dich, läuft automatisch, abgelehnt).

## 0.63.0 — FRITZ!Box: Alle Funktionen verständlich

### Changed
- `FritzTr064.vue`: nach Themen gruppiert, Titel, Erklärungen und Feldnamen vom Server, Filter Alle/Ansehen/Ändern, jetziger Stand vorausgefüllt, Kennwortfelder verdeckt, Warnung in der Rückfrage. Technische Namen unter „Technische Angaben“.

## 0.62.3 — Zusatzdienste: docker-proxy und guacd

### Fixed
- `Containers.vue`: Images ohne Versionsnummer zeigen das Baudatum statt „unbekannt“.

## 0.62.2 — Datenbankserver auf Englisch

### Changed
- `DbServers.vue`: Texte in `i18n/de.js` und `en.js`.

## 0.62.1 — Datenbankserver: Nachträge

### Added
- `DbServers.vue`: Warnung, wenn die letzte Sicherung älter als 36 Stunden ist.

### Fixed
- `DockerStacks.vue`: erkennt auch `pgvector`, `timescaledb-ha`, `bitnami/postgresql`, `percona-server` und `mongodb` als Datenbank.

## 0.62.0 — Datenbankserver

### Added
- **`DbServers.vue`** (*Geräte → Datenbankserver*): Server hinzufügen mit Anleitung, Datenbanken anlegen und verwalten, Zugang mit CA-Datei, Sicherungen. Ein laufender Auftrag ist nach dem Neuladen wieder da.

## 0.61.0 — Tresor aus der Sicherung

### Added
- `Backup.vue`: im Dialog *Zurückspielen* „Auch den ganzen Tresor zurückspielen“ mit Feldern für die Teile (so viele, wie die Sicherung braucht); danach der neue Wiederherstellungsschlüssel einmal – mit `OpenBaoRecovery.vue` (`given`) gleich ablegen und prüfen.

## 0.60.0 — Assistent für den Wiederherstellungsschlüssel

### Added
- `OpenBaoRecovery.vue`: je Teil „Ablegen und prüfen“ – Backup-Ort, privates GitHub-Repository (verschlüsselt), rclone-Ziel oder selbst (mit Vermerk); „Fertig“ geht, sobald alle abgelegt sind. Der Zustand nennt je Kennung den Ort.
- **`components/SealedUnseal.vue`** auf der Anmeldung: Ist OpenBao versiegelt und RIMPERIO startet deshalb nicht, Felder für die Teile; danach lädt die Seite, sobald RIMPERIO läuft.

## 0.59.0 — Wiederherstellungsschlüssel

### Added
- **`components/OpenBaoRecovery.vue`** in der OpenBao-Karte (Zugangsdaten): Ablage (TPM, Host-Schlüssel, Datei), letztes Entsperren, Wiederherstellungsschlüssel. Erzeugen (Modell wählen, Zweitfaktor) zeigt die Teile einmal – kopieren, als Datei, drucken, QR-Code. Ist OpenBao versiegelt: Felder für die Teile.

## 0.56.0 — Sicherung mit OpenBao

### Changed
- Sicherung: Hinweis, wenn beim Anlegen Einträge aus OpenBao nicht lesbar waren, und nach dem Zurückspielen, welche Zugangsdaten in OpenBao fehlen und neu einzugeben sind.

## 0.55.0 — SSH-Härtung

### Added
- Rechner → Sicherheit (Linux): Karte *SSH-Härtung* – Stand von sshd (Passwort, root, Konten mit Schlüssel, SSH-CA aus OpenBao), Stufe wählen, härten, nach dem Härten *Anmeldung klappt – bestätigen* oder *Sofort zurücknehmen* (sonst Rückfall auf dem Rechner zur angezeigten Uhrzeit), zurücknehmen. Hinweisfarbe `rmm-note is-warning`.

## 0.54.0 — mTLS zum Host-Helfer

### Added
- Tresor → OpenBao: Zeilen *Host-Helfer* (mTLS mit Zertifikat bis …, Token abgeschaltet) und *Terminal (SSH-CA)* (in OpenBao oder auf dem Host).

## 0.53.0 — Kurzlebige Datenbank-Konten

### Added
- `views/VaultSettings.vue`: Zeile *Datenbank* in der OpenBao-Karte und Knopf *Datenbank auf kurzlebige Konten umstellen*.

### Changed
- `views/Settings.vue` (*Datenbank*): mit Konten aus OpenBao kein Passwortfeld mehr, sondern ein Hinweis.

## 0.52.0 — OpenBao

### Added
- `views/VaultSettings.vue`: Karte *OpenBao (Tresor des Servers)* mit Stand, Zählern und *Jetzt nach OpenBao umziehen*; Ablage der Zugänge als *OpenBao* / *lokal (verschlüsselt)*.
- **Handbuch:** neue Seite *OpenBao* (`docs/security/openbao.md`).

## 0.51.0 — Mehrere KIs, KI je Bereich

### Added
- `components/AiConnectionEditor.vue`: weitere KI anlegen, bearbeiten, testen, entfernen (Weg, Adresse, Schlüssel, Modelle laden).
- **KI-Auswertung:** Karten *Weitere KIs* und *KI je Bereich* (allgemeine Ausweich-Reihenfolge, je Bereich KI + Ausweichen + Vorlage + Anweisung, „Fragt: Claude → Ollama“); Name der Haupt-KI; Auswahl der KI bei *Fragen*.
- **KI-Chat:** Auswahl *KI: automatisch* / *nur …*, Anzeige der Reihenfolge, wer geantwortet hat und ob ausgewichen wurde.

### Changed
- `ClaudeLimitBanner.vue`: springt eine andere KI ein, Info „Claude-Limit erreicht … Bis dahin antwortet …“ statt Sperre.
- `LogTable.vue`: „KI erklärt“ zeigt, welche KI geantwortet hat.
- Anweisungen je Bereich aus der Karte der Haupt-KI in *KI je Bereich* verschoben.

## 0.50.0 — Konsole über SSH

### Added
- `components/TerminalSecurity.vue`: Terminal-Konto, SSH-Härtung (mit Rückfrage ohne persönliche Schlüssel), zweiter Faktor für sudo (QR-Code, Bestätigen, Abschalten mit Code).

### Changed
- `views/Terminal.vue`: Hinweis vom Server (Konto, sudo), Bereich *Anmeldung und Absicherung*.
- **Handbuch:** neue Seite *Terminal im Browser* (`docs/security/terminal.md`).
## 0.49.0 — Claude-Abo-Assistent, KI-Chat

### Added
- **KI-Chat** (`views/AiChat.vue`, `/chat`, oben im Menü): Analyse-Chat im Browser über `/api/app/chat/jobs`, mit Zeitraum, Vorschlägen, Belegen und Nutzungslimit.
- `components/ClaudeAboCard.vue`: Anmelde-Assistent („Mit Claude-Konto anmelden“ → Anmeldeseite → Code einfügen), Token gültig bis / noch N Tage, Hinweis bei abgelehntem Token.
- `components/ClaudeLimitBanner.vue`: Limit erreicht (mit Zeitpunkt), Warnung, Auslastungsbalken.

### Changed
- **KI-Anbieter** (`AiSettings.vue`): beim Claude-Abo der Assistent statt des Token-Felds; das Feld bleibt unter „Token lieber von Hand einfügen“.
## 0.48.0 — Backup: ein Auftrag je System

### Changed
- **Backup → Aufträge:** *Wohin* als Liste zum Ankreuzen auch beim Bearbeiten (ein Auftrag, mehrere Orte); Spalte *Wohin* mit Stand je Ort, *Letzter Lauf* mit Gesamtstand („teilweise“, „2/3 Orte ok“); Hinweis mit *Zu einem Auftrag zusammenführen* für mehrere Aufträge desselben Systems; beim Anlegen Hinweis auf einen vorhandenen Auftrag des Systems. Knopf *Kopieren* entfällt. `?edit=<id>` öffnet einen Auftrag.
- **Backup → Verlauf:** Spalte *Ort* mit dem Namen des Orts je Lauf.
- **FRITZ!Box → Sicherung:** *Weiteres Ziel hinzufügen* öffnet den vorhandenen Auftrag; alle Orte je Auftrag.

## 0.47.0 — Container-Isolation

### Changed
- **Handbuch** (`handbook/index.js`): neue Seite *Container-Isolation* (`docs/security/userns.md`) unter *Betrieb & Updates*.

## 0.46.0 — Rechte des Servers

### Changed
- **Handbuch** (`handbook/index.js`): neue Seite *Rechte des Servers* (`docs/security/hostd.md`) unter *Betrieb & Updates*.
- Konsole, Update-Seite und Systemcheck zeigen die neuen Meldungen des Backends (Host-Helfer statt Host-Zugriff) – ohne Änderung an der Oberfläche.

## 0.45.0 — Aufbewahrung von Sicherungen

### Added
- `components/RetentionEditor.vue`: Vorlagen (Smart, Sparsam, Langes Archiv, Einfach, Eigene), Einzelwerte, Höchstalter, Speichergrenze, freier Platz (nur am Server), Kurzfassung mit Obergrenze und Vorschau „bleiben / würden gelöscht (welche?)“.
- `Backup.vue`: Karte *Aufbewahrung* mit *Speichern* bzw. *Speichern und aufräumen*; *Alte aufräumen* meldet die Anzahl.

### Changed
- `BackupJobs.vue`: Aufbewahrung über den Editor statt zwei Zahlenfeldern, Vorschau beim Ändern, nach dem Speichern auf Wunsch gleich aufräumen; die Liste zeigt die Kurzfassung (`retention_summary`). Neue Aufträge starten mit *Smart*.

## 0.44.0 — Einstellungen der Zusatzdienste

### Added
- `Containers.vue`: Knopf *Einstellungen* bei fremden Diensten (`can_configure`). Dialog mit Reitern *Anpassung* (YAML, Tab rückt ein) und *Wirksam*; *Prüfen*, *Nur speichern*, *Speichern und anwenden*, *Anpassungen entfernen*; Rückfrage bei ungespeicherten Änderungen. Anwenden startet einen Auftrag (`kind: config`), der wie ein Update mit Fortschritt erscheint („Einstellung wird angewendet…“ / „übernommen“ / „nicht übernommen“).
## 0.43.1 — FRITZ!Box-Oberfläche auf eigenem Port

### Changed
- **FRITZ!Box-Detail** (`FritzBoxDetail.vue`): *Oberfläche öffnen* öffnet die Box-Seiten unter der eigenen Adresse, ohne Verweis zurück auf das RIMPERIO-Fenster (`opener = null`, Ersatzlink mit `noopener noreferrer`).

## 0.42.0 — Gemini direkt

### Added
- **KI-Auswertung:** Anbieter *Gemini (Google) — direkt* erscheint über den Katalog des Backends (Schlüssel, Modellliste, Hinweis zur kostenlosen Stufe).

## 0.41.0 — KI-Weg „Claude-Abo“

### Changed
- **KI-Auswertung** (`AiSettings.vue`): beim Weg „Claude-Abo (Pro/Max)“ heißt das Feld „Abo-Token (claude setup-token)“; Weg, Hinweise und Modellliste kommen vom Server.
## 0.40.0 — VMware vCenter/ESXi

### Added
- **Hypervisoren** (`Hypervisors.vue`): *VMware verbinden* (Name, Adresse, Benutzer, Passwort, Weg direkt oder über Agent, Zertifikat prüfen, *Verbindung prüfen*), Liste der VMware-Anbindungen mit *Ändern*, *Zugang* (`SystemAccess` mit `kind="vmware"`) und *Entfernen*; Schwellen Lizenz-Vorwarnung und vCenter-Alarme.
- **Detailseite** (`HypervisorDetail.vue`): Reiter Hosts/VMs/Datastores bei VMware; Host-Sensoren, Konfigurationshinweise, Hardware, Wartungsmodus; Cluster-Tabelle mit HA/DRS; VMs mit VMware Tools, IP, Betriebssystem, aktivem RAM, Konsolidierung; Datastores mit Überbuchung; neuer Reiter *Alarme & Lizenzen* (vCenter-Alarme, Lizenzen, Appliance-Zustand); Link zum vSphere Client.
- `SystemAccess.vue`: VMware (ohne TOTP, „vorher an VMware prüfen“).
## 0.38.0 — Schwachstellen automatisch beheben

### Added
- **Schwachstellen** (`RmmVulns.vue`): Kacheln *wird automatisch behoben*, *automatisch behoben (7 Tage)*, *braucht dich*; Spalte *Automatisch* je Rechner; Reiter *Automatische Behebung* (an/aus, je Prüfung, Fristen für aktiv ausgenutzte und kritische Lücken).
- **Sicherheit am Rechner** (`SecurityPanel.vue`): Stand der Behebung je Prüfung (läuft, wird nachgeprüft, behoben, fehlgeschlagen, braucht dich) mit *Jetzt beheben* bzw. *Jetzt neu starten*; je Lücke der Stand des Updates; Hinweis, wenn der Rechner nach einer Behebung nicht zurückkam.

## 0.37.1 — Einladung für ein Gerät

### Added
- **Zugangsschlüssel** (`AgentTokens.vue`): Bei Einladungen optional „Für ein vorhandenes Gerät“ (Suche nach Hostname/IP) – nötig, wenn ein Gerät von einer anderen Adresse aus neu installiert wird.

## 0.37.0 — Proxmox-Login im Tresor

### Added
- **Proxmox-Hosts** (`RmmProxmox.vue`): Knopf *Zugang* (🔒 = Login im Tresor) öffnet `SystemAccess` mit `kind="pve"`; Hinweis im Formular, dass Token/Passwort im Tresor liegen.
- `SystemAccess.vue`: Proxmox – Token-ID/Benutzer, Geheimnis, ohne TOTP, „vorher an Proxmox prüfen“.

## 0.36.1 — Sicherheitsdurchsicht

### Changed
- **Webhooks** (`Webhooks.vue`): ohne Adminrechte statt der Adresse ein Hinweis, dass nur Administratoren Adresse und Schlüssel sehen; *Testen* nur mit Schlüssel.

## 0.36.0 — Hypervisor-Überwachung

### Added
- **Überwachung → Hypervisoren** (`Hypervisors.vue`): Kacheln (Hypervisoren, Knoten online, Gäste, Probleme), Karte je Hypervisor mit Plattform, Cluster, CPU/RAM, Stand; Schwellen für Betreiber-Admins.
- **Detailseite** (`HypervisorDetail.vue`): offene Probleme, Reiter Knoten, Gäste (Suche, Filter, aufklappbar mit Prüfpunkten/Snapshots, Platten, Netz, Verlauf), Speicher (mit ZFS-Pools, physischen Platten, Switches), Replikation & Sicherung (HA, vzdump, ohne Sicherung), Ereignisse/Tasks; *Jetzt abfragen* für Proxmox.
- `HvChart.vue`: Verlauf je Knoten, Gast, Speicher (CPU, RAM, Belegung, Netz, Platten-IO; 6 h – 14 Tage); `utils/hypervisor.js`.
- Alarme: Kategorie „Hypervisor“, Link auf den Hypervisor bei Alarmen ohne Rechner.

## 0.35.0 — Cloud-Orte per Assistent

### Added
- **Backup → Orte:** Arten *SharePoint*, *OneDrive for Business*, *OneDrive (privat)*, *Google Drive*, *Dropbox* mit Assistent (`components/CloudTargetWizard.vue`): Gerätecode bzw. Dropbox-Code, Fortschritt Schritt für Schritt, Auswahl und Anlegen von Website, Bibliothek, Benutzer, geteilter Ablage und Ordner (Pfadleiste), Anleitungen für Google-Client und Dropbox-App. Ortskarte zeigt *Recht der App* und Ablauf des Geheimnisses; *Neu einrichten (Assistent)* beim Bearbeiten.

## 0.34.0 — Proxmox-VMs an einen Ort sichern

### Added
- **Backup → Aufträge:** Proxmox-VM/-Container mit *Wohin* (ein oder mehrere Orte, keiner = nur Proxmox-Speicher), Verschlüsselung und Aufbewahrung, *Kopie zusätzlich in Proxmox behalten*, *Zertifikat von RIMPERIO nicht prüfen*; *Kopieren* auch für Proxmox-Aufträge.

## 0.33.0 — Ein Gerät auf mehrere Orte

### Added
- **Backup → Aufträge:** *Wohin* beim Anlegen als Liste zum Ankreuzen (mehrere Orte = je Ort ein Auftrag), Kennzeichen „schon vorhanden“, Vorschlag des ersten freien Orts; Knopf *Kopieren* je Auftrag (gleiche Quelle und Zeitplan, anderer Ort).
- **FRITZ!Box → Sicherung:** *Weiteres Ziel hinzufügen*, sobald es einen Auftrag gibt.

## 0.32.0 — Mehrere Snapshots auf einmal löschen

### Added
- **Proxmox VE → Snapshots:** Auswahlkästchen (auch „alle“), *Ausgewählte löschen* / *ohne Prüfung löschen* über `/api/patching/snapshots/delete`; Spalte zeigt „wird gerade gelöscht …“ bzw. „Systeme werden geprüft …“, die Liste lädt sich dabei von selbst nach.

### Changed
- **Patch-Center → Läufe:** „wird gerade gelöscht …“, Zurückrollen währenddessen gesperrt.

## 0.31.0 — HiDrive-Assistent

### Added
- **Backup → Orte → STRATO HiDrive:** nur noch Benutzer, Passwort und *nur nachts übertragen* (Vorgabe an, 22:00–06:00); Knopf *Automatisch einrichten* ruft `/api/backups/hidrive/setup` und zeigt die Schritte mit ✓/✗ sowie *Noch zu tun*. Weg, Ordner, Verbindungen, Teilgröße, IPv4 unter *Erweitert*.

### Changed
- Bei *Cloud-Speicher (S3) → STRATO HiDrive S3* ein Hinweis „eigenes Produkt“ mit Knopf *zu „STRATO HiDrive“ wechseln*; Art heißt „STRATO HiDrive (Benutzer + Passwort)“, HiDrive S3 nicht mehr in der S3-Bezeichnung.

## 0.30.0 — HiDrive, Nachtfenster, Handbuch

### Added
- **Hilfe → Handbuch** (`views/Handbook.vue`, Route `/help/docs/<seite>`): die Dokumentation aus `docs/` (Kopie unter `src/handbook/files`, `scripts/handbook.sh sync`), Bereiche in der linken Leiste, Volltextsuche über alle Abschnitte, Inhaltsverzeichnis, interne Links bleiben im Handbuch, andere gehen zu GitHub. Eigener Markdown-Renderer `utils/markdown.js` (maskiert alles, Links nur http(s)/mailto/Handbuch). Verweis auf der FAQ-Seite; auch für Mandanten sichtbar.
- **Backup → Orte:** Arten *STRATO HiDrive* (Weg WebDAV/SFTP, Benutzer klein, nur IPv4) und *WebDAV*; Abschnitt *Übertragung* für HiDrive/WebDAV/SFTP (Zeitfenster von/bis, kleine Sicherungen sofort, Verbindungen, Teilgröße); Karte zeigt Teilgröße, Verbindungen und Fenster.
- **Backup → Verlauf / Aufträge:** Status *pausiert – nächstes Fenster*, Fortschritt *x / y Teile am Ort*, *Abbrechen* für pausierte Läufe.

## 0.29.0 — Cluster nach Konzept, Sicherung immer verschlüsselt

### Added
- **Cluster:** Netzmodus (Cluster-IP oder DNS-Name samt Ziel, TTL, Anbieter; Warnung, wenn der Name falsch zeigt), Knotennummern, eigene Adresse je Netzmodus, Karte *Ausfall und Rückkehr zu Knoten 1* (Failover-Zeit, *Automatisch*/*Aus*, *Jetzt zu Knoten 1 zurück* mit Rückfrage, Stand des Aufholens), Warnung bei fehlender Zeitsynchronisierung oder Abweichung ≥ 2 s, Art des letzten Rollenwechsels.

### Changed
- **Sicherung:** „Verschlüsseln“ heißt jetzt *Eigenes Passwort verwenden* – ohne wird mit dem Backup-Schlüssel des Servers verschlüsselt. Die Option *Trotz neuerer Version zurückspielen* entfällt; gesperrte Sicherungen tragen das Zeichen *gesperrt*.

### Grundlage: Cluster

### Added
- **RIMPERIO-Server → Cluster** (`views/Cluster.vue`, nur Admins): Gesamtzustand, beide Knoten (eigene Adresse als Link, Cluster-IP, Datenbankrolle, Replikation, Version, Erreichbarkeit), Abgleich *Automatisch*/*Von Hand* und *Jetzt abgleichen*, letzte Übernahme, Ereignisse; ohne Cluster ein Hinweis zur Einrichtung. Lädt alle 10 s neu.
## 0.28.0 — Schwachstellen

### Added
- **`views/RmmVulns.vue`** (*Überwachung → Schwachstellen*): Zähler, Ansicht nach Rechner (Kennzahl, Lücken,
  Konfiguration, Support) und nach Lücke (betroffene Rechner), Abgleich starten.
- **`components/SecurityPanel.vue`**, Reiter *Sicherheit* in `RmmAgentDetail.vue`.

## 0.27.0 — Hardware

### Added
- **`components/HardwarePanel.vue`:** Zustand (Probleme), Platten mit SMART, alle Specs (System, BIOS, CPU,
  RAM-Riegel, Grafik, Netzwerk, Betriebssystem, Sicherheit).
- **`views/RmmHardware.vue`** (*Überwachung → Hardware*): Asset-Liste mit Suche, Sortierung, CSV-Export und Zählern.
- **`RmmAgentDetail.vue`:** Reiter *Hardware* und Hinweis im Kopf; Seitenleiste zählt Rechner mit Hardware-Problem.

## 0.25.0 — Alarme quittieren, RAID

### Added
- **`components/AlertList.vue`:** Alarmliste mit Filter (offen, nicht quittiert, quittiert, erledigt, alle) und Art,
  Quittieren mit Notiz, Auswahl, „Alle offenen quittieren“, Zurücknehmen, Schließen (Admin).
- **`components/RaidPanel.vue`**, **`views/RmmRaid.vue`** (*Überwachung → RAID*): Verbünde mit Platten, Wiederaufbau,
  verschwundene Verbünde, Controller ohne Werkzeug.
- **`RmmAgentDetail.vue`:** Reiter *Meldungen* und *RAID*, Hinweis im Kopf bei RAID-Problemen.
- **`RmmAgents.vue`:** Spalte RAID. **`RmmAlerts.vue`:** neue Liste, Schwelle `remind_hours`.
- **Menü/Dashboard:** Zähler nicht quittierter Alarme und Rechner mit RAID-Problem.

## 0.24.0 — Zusatzdienste selbst aktualisieren

### Fixed
- **Container:** *Auf Updates prüfen* schickt POST (bisher GET → HTTP 405).

### Added
- **Container:** Version läuft/erschienen, Link zur Veröffentlichung, *Was ist neu?*; Update als Auftrag mit Fortschritt (alle 3 s), danach neue Prüfung; beim Öffnen der zuletzt geprüfte Stand.
- **Zusatzdienste:** Knopf *Version & Update* je eingeschaltetem Dienst.

## 0.23.0 — Provider-Check

### Added
- **Geräte → Provider-Check** (`views/LineChecks.vue`): alle Leitungen mit Status, letzter Messung gegen die Erwartung und messendem Agent; Detail je Leitung; *Leitung ohne Modem* anlegen.
- **`components/LineCheckCard.vue`:** Status, Störungstext, letzte Messung, Median 24 h, Leitung laut Modem, Verlauf Download/Upload (7 Tage), letzte Messungen, *Jetzt messen*, Einstellungen (Vertrag, Schwelle, Dauer, Intervall, Messdauer, Agent, Speedtest-Dienst).
- **FRITZ!Box:** Reiter *Provider-Check*; **SNMP-Gerät:** Karte bei Vorlage „DSL-Leitung“.

## 0.21.4 — Tägliche Backup-Aufträge

### Fixed
- **Backup → Aufträge:** Wochentage werden nur bei „wöchentlich“ gespeichert.

## 0.21.1 — OpenRouter kostenlos

### Changed
- **Update-Quellen → Websuche:** Hinweis, dass die OpenRouter-Websuche nur bei bezahlten Modellen läuft.

## 0.21.0 — Zugang ändern, Vaultwarden-Eintrag zuordnen

### Added
- **`components/SystemAccess.vue`:** Zugang eines Systems – anzeigen, Vaultwarden durchsuchen und Eintrag zuordnen, Benutzer/Passwort/TOTP ändern (FRITZ!Box: vorher an der Box prüfen).
- **FRITZ!Box-Detail:** Reiter *Zugang*. **NAS-Detail:** aufklappbarer Abschnitt *Zugang*.
- **Vaultwarden:** Abzeichen *zugeordnet*, Arten *FRITZ!Box-Anmeldung*/*-Sicherung*, Hinweis auf das Zuordnen.

## 0.20.0 — Härtung Geheimnis-Speicher

### Added
- **Vaultwarden:** Schalter *Master-Passwort nicht speichern*, Karte *Tresor gesperrt* (Entsperren mit Master-Passwort und eigenem Zweitfaktor), *Jetzt sperren*. Hinweis „Eigenes Konto nur für RIMPERIO“, Warnung bei fremden Einträgen im Konto, Karte *Schlüssel für lokale Geheimnisse* (Quelle, unlesbare Einträge, *Neu verschlüsseln*, *Alten Schlüssel entfernen*).

### Changed
- **Sicherung:** sensible Bereiche erzwingen Verschlüsselung und Passwort; Zurückspielen mit Server-Backup-Schlüssel ohne Passwort; Meldung „Schlüssel fehlt“. *Vorher sichern?* erklärt den Server-Backup-Schlüssel.
- **Backup-Aufträge:** *verschlüsseln* bleibt bei sensiblen Bereichen an.
## 0.19.1 — Bestätigung an der FRITZ!Box

### Added
- **Backup → Aufträge** und **FRITZ!Box → Sicherung:** Wartet ein Lauf auf eine Bestätigung an der Box, steht der Hinweis (Taste drücken / Code wählen) am Auftrag bzw. Lauf; beim Herunterladen ein Hinweis, dass die Box nachfragen kann.
## 0.19.0 — OpenRouter

### Changed
- **KI-Auswertung:** Anbieter *OpenRouter* erscheint über den Katalog des Backends (Schlüssel, Modellliste mit Preisen).
- **Update-Quellen → Websuche:** „über die KI“ nennt jetzt Claude und OpenRouter.

## 0.18.0 — Grundpatches, NAS nach Stufe, Agent-Update

### Added
- **RMM → Rechner:** Karte *Agent-Update* (Zielversion, Zustände, automatisch an/aus, nur bei Änderungen, Gruppengröße, Zeitfenster, *veraltete jetzt aktualisieren*, *Automatik fortsetzen*) und Spalte *Agent* mit Version und Zustand. Detailseite: Zustand und Knopf *Agent aktualisieren*.
- **NAS-Detail:** Update-Plan mit Stufe, *Freigeben* / *Alle freigeben*, Ergebnis des Dienste-Checks je Auftrag; Automatik „nach Stufe installieren“, Dienste-Check, Prüfzeit, „nach Fehlschlag Freigabe“. Liste: Abzeichen *Freigabe nötig*.
- **Patch-Richtlinien:** *Grundpatches auch vor der Bestätigung der Systemliste*.

### Changed
- Stufe *Normal* heißt *Grundpatch* („läuft immer von selbst – keine Freigabe“).

## 0.17.0 — Autopilot und Patch-Richtlinien

### Added
- **Updates → Autopilot:** Schalter *Fremde Images sofort*, *Basis-Images der eigenen Container*, *Sicherheitsupdates des Hosts* (neuer Text) und *Neustart im Wartungsfenster*; Lauf „Auffrischen der Basis-Images“ in der Liste.
- **Patch-Richtlinien:** *Kritisch: Sicherheitskorrekturen ohne Versionssprung automatisch* und Plattformen für sofortige Sicherheitsupdates.

### Changed
- `Dockerfile`: Build auf `node:24-alpine` (aktuelle LTS).

## 0.16.0 — FRITZ!Box: Oberfläche, Protokolle, Einstellungen, Sicherung

### Added
- **FRITZ!Box-Detail:** Knopf *Oberfläche der Box öffnen* (neues Fenster, Weg über RIMPERIO und die Sonde); Reiter *Protokolle* (`components/fritz/FritzLogs.vue`: Ereignisprotokoll mit Filtern, Anrufliste), *Einstellungen* (`FritzSettings.vue`: WLAN, Portfreigaben), *Sicherung* (`FritzBackup.vue`: herunterladen, Kennwort, Aufträge und Läufe, Wiederherstellen), *Alle Funktionen* (`FritzTr064.vue`: alle TR-064-Aktionen der Box mit Formular). Reiter auch über `?tab=`.
- **Backup → Aufträge:** Art *FRITZ!Box-Konfiguration (.export)*, vorbelegt über `?new=fritz_config&fritz=<id>`.
- **`main.js`:** Springt eine Seite der Box auf eine Adresse ohne Sitzungspfad (`/index.lua`, `/?lp=…`), geht es zurück in die Sitzung dieses Fensters.

## 0.13.0 — FRITZ!Box über den Agent als Sonde

### Added
- **Geräte → NAS, FRITZ!Box & Spezialsysteme → FRITZ!Box:** Übersicht mit Status, Internet, Sonde, Heimnetz und Update; Assistent (Sonde wählen, im Netz der Sonde suchen, anmelden); Detail mit System, Internet, WLAN, Ereignisprotokoll (Link zu den Logs der Box), Geräte im Heimnetz mit „Aufwecken“, Neustart und Update mit Bestätigungswort, Einstellungen (Sonde wechseln, Abfrage, Protokoll, neu anmelden, entfernen).
- **Netzwerksuche:** bei einer FRITZ!Box „Als FRITZ!Box anbinden“.

## 0.12.0 — Ausgeschaltet ist nicht ausgefallen

### Added
- **Rechner-Detail:** „Offline melden“ (Automatisch / Arbeitsplatz / Server / Nie melden); Zustand „ausgeschaltet“, „im Ruhezustand“, „Agent gestoppt“.
- **Rechner-Alarme → Schwellen:** Neustart-Frist für Server, Frist für Arbeitsplätze ohne Abmeldung.

### Changed
- Grauer statt roter Punkt für Rechner, deren Schweigen kein Alarm ist; das Dashboard listet unter „Rechner offline“ nur noch die, die wirklich fehlen.

## 0.11.1 — Live-Sitzung: Einrichtung repariert

### Fixed
- **Fernzugriff → Live-Sitzung / Remotedesktop einschalten:** Während der Auftrag läuft, steht die letzte Zeile der Ausgabe als Fortschritt da; bei Fehlern zeigt die Meldung Status, Exitcode und das Ende der Ausgabe („keine Ausgabe vom Rechner“ statt einer leeren Meldung). Die Einrichtung der Live-Sitzung wartet bis zu 16 Minuten (Zeitlimit des Auftrags); danach Hinweis auf „Aufträge“ bzw. darauf, dass der Agent den Auftrag nicht abgeholt hat.

## 0.11.0 — Remotedesktop repariert

### Fixed
- **Remotedesktop** (`RemoteSession.vue`): ohne Benutzer wird nicht mehr verbunden (Windows prüft die Anmeldung mit NLA schon beim Verbindungsaufbau); abgelehnte Anmeldung (769) und fehlendes RDP-Recht (771) mit verständlicher Meldung; ein späterer Tunnel-Fehler überschreibt die eigentliche Ursache nicht mehr.

## 0.11.0 — Sicherheitsdurchsicht

### Security
- **`src/utils/safeUrl.js`** (global als `$safeUrl`): Links, deren Ziel nicht aus der Oberfläche selbst stammt, nur noch mit `http:`, `https:` oder `mailto:`. Vue filtert `javascript:` in `:href` nicht. Betroffen: Sicherheitshinweise und KI-Quellen (Patches, Quellen), NAS-Adresse, Docker-Stacks, Mail-Assistent, KI-Einstellungen, „Über“, HTTPS-Hinweis, Einstellungen. Das Microsoft-Anmeldefenster (SSO) wird nur noch auf http(s)-Adressen geschickt.

## 0.11.0 — Dienste & Endpunkte, API-Referenz

### Added
- **RIMPERIO-Server → Dienste & Endpunkte** (`views/ServiceStatus.vue`, `/status`): Gesamtzustand, Kacheln je Dienst, aufgeklappt Befund, Endpunkte (`components/RequestRunner.vue`: Ausführen mit der eigenen Anmeldung, Antwort roh mit Statuscode und Dauer, curl kopieren), Links in die Oberfläche und Prüfschritte (`components/CheckStep.vue`, Inhalte in `utils/serviceCatalog.js`). Alle 30 s neu (abschaltbar), Adressen für externe Monitore, Anleitung „Zugangstoken holen“ für curl.
- **Hilfe → API-Referenz** (`views/ApiReference.vue`, `/help/api`, nur Admins): alle Endpunkte aus `openapi.json` nach Bereichen, Suche, Filter nach Methode, je Endpunkt Parameter mit Eingabefeldern, Beispiel-Rumpf aus dem Schema, Antworten, „Ausprobieren“, curl; Knöpfe für Swagger UI, ReDoc und `openapi.json`.
- Icons `code`, `external`, `play`; Link „Dienste & Endpunkte“ auf *Systemzustand*; *Über RIMPERIO* verweist auf API-Referenz und Dienste-Status.

### Notes
- Die Referenz liegt bewusst unter `/help/api` und nicht unter `/api-…`: nginx und der Vite-Proxy schicken alles, was mit `/api` beginnt, ans Backend.

## 0.11.0 — Agent per Active Directory (GPO)

### Added
- **Geräte → Rechner → Agent hinzufügen:** neuer Abschnitt „Windows per Active Directory (GPO) – automatisch“: Standort (fest oder AD-Standort), Name der GPO, Ordner in NETLOGON, Gültigkeit und Anzahl der Rechner; unter *Erweitert* Netzbereiche, Aktualisieren per MSI, Domänencontroller auslassen, Zertifikatsprüfung. „GPO-Paket herunterladen“ und der Befehl für den DC zum Kopieren.

### Changed
- Der MSI-Befehl heißt jetzt „Windows per MSI (Intune, Softwareverteilung)“ – für GPO gibt es den eigenen Weg.

## 0.11.0 — Container auf dem NAS

### Added
- **NAS-Seite → Container** (Synology) bzw. **Apps** (TrueNAS): Zustand, Image, Projekt, Update; Neustart, Anhalten, Starten; ausgewählte Container aktualisieren. **Projekte (Compose):** starten, anhalten, neu starten, *Compose bearbeiten* (danach auf Wunsch neu starten).
- **Automatik & Wartungsfenster:** Container-Updates (aus/melden/im Fenster), Container nie automatisch, einzelne Container neu erzeugen.
- **NAS-Liste:** Anzahl Container mit neuem Image.

## 0.11.0 — Windows per WinRM einbinden

### Added
- **Systeme im Netz → Windows:** „Automatisch einbinden (WinRM)“ – Weg wählen (HTTPS empfohlen, HTTP nur mit Haken), Zertifikat mit Fingerabdruck bestätigen, Administratorkonto, Standort; Fortschritt Schritt für Schritt. Ist WinRM nicht erreichbar, steht dabei, wie man es einschaltet.

### Fixed
- **Windows-Einzeiler** in der Netzwerksuche: installierte noch den früheren Log-Agent (`agent/logship/install-windows.ps1`); jetzt der RIMPERIO-Agent (`agent/installer/windows/install-agent.ps1`), mit Hinweis auf das MSI für GPO/Intune.

### Changed
- **Linux per SSH:** Der Haken heißt „Den RIMPERIO-Agent einrichten“; ohne ihn nur der frühere Log-Agent (ohne Internet).

## 0.11.0 — Analyse-Chat

### Added
- **Meldungen → Telegram:** „Analyse-Chat: der Bot beantwortet Fragen“, erlaubte Chat-IDs, Zustand des Bots (läuft, Konflikt mit n8n-Webhook, Fehler).
- **KI-Auswertung → Anweisungen:** Bereich „Analyse-Chat“ mit Vorlagen.

## 0.15.0 — Mandant im linken Menü

### Added
- **Linkes Menü:** Mandanten-Umschalter unter dem Logo (eingeklappt als Symbol mit Tooltip), gleiche Auswahl wie oben rechts; Kunden-Konten sehen ihren Mandanten.

## 0.15.0 — RDP-Fehler verständlich

### Fixed
- **Fernzugriff → Remotedesktop:** gescheiterte Sicherheitsaushandlung, abgelehnte Anmeldung (769) und nicht erlaubte Anmeldung (771) mit eigener Meldung samt guacd-Text; die Tunnel-Meldung überschreibt die genauere guacd-Meldung nicht mehr.

## 0.15.0 — Installer je Mandant

### Added
- **Fernwartung → Rechner → Agent hinzufügen:** Auswahl „Für Mandant“ (Betreiber, Mandantenfähigkeit an); Wechsel lädt die Installer des Mandanten und erzeugt eine neue Einladung für ihn. Feld „Standort“, das in alle Befehle kommt. Synology-Paket als Download. Es erscheinen nur die Installer, die für den Mandanten freigegeben sind.
- **Benutzer → Mandanten:** Anlegen und Bearbeiten mit Installer-Auswahl, Standort und Linux-sudo-Stufe (`components/InstallerPicker.vue`); die Liste zeigt die Auswahl.

## 0.9.0 — Systemliste vor Updates

### Added
- **Patch-Center → Systeme:** je Rechner die erkannte Systemliste (Dienste, Container, Proxmox-Gäste) mit Häkchen, „Neu erkennen“, „Bestätigen“, „Bestätigung zurücknehmen“, letzte Prüfung; Kachel „Systemlisten unbestätigt“.
- **Läufe:** Ergebnis der Prüfung vor dem Löschen der Sicherung; „Ohne Prüfung löschen“ nach fehlgeschlagener Prüfung.
- **Patch-Richtlinien → Systemliste:** beide Schalter.

## 0.8.1

### Added
- **RIMPERIO-Server → Updates → Autopilot:** „Täglich per App-Push an ein offenes Server-Update erinnern“ mit Uhrzeit.

## 0.7.1 — Logs über den Agent

### Added
- **Proxmox → Hosts & Gäste:** Jeder Host zeigt seine Knoten mit Agent-Zustand und „Agent installieren“ (über die Knoten-Shell, ohne SSH). Beim Verbinden eines neuen Hosts ist „RIMPERIO-Agent auch auf den Knoten installieren“ vorgewählt – danach liefert der Knoten Logs, Messwerte und Inventur wie jeder Rechner.
- **Logs → Log-Handling → Aufbewahrung:** „Logs über den RIMPERIO-Agent“ an/aus und ab welcher Stufe.

## 0.7.0

### Added
- **NAS-Seite → „RIMPERIO auf dem NAS (Paket)“:** Adresse der Paketquelle zum Kopieren und Anleitung für automatische Updates.

## 0.6.0

### Changed
- **NAS-Seite → „RIMPERIO auf dem NAS (Paket)“:** nennt die App „RIMPERIO Agent“ im DSM-Hauptmenü.

## 0.5.1

### Fixed
- **Backup-Auftrag:** „Behalten (letzte n)“ erlaubt 0 (= nur nach Tagen); sind beide Werte 0, meldet das Formular das vor dem Speichern. Prüffehler der API laufen über `formatDetail()` in `stores/auth.js`.

## 0.5.0

### Added
- **NAS verbinden → Weg:** „Direkt vom RIMPERIO-Server“ oder „Über einen Agent am Standort“ mit Auswahl des Agents (`/api/nas/relay-agents`). Ein Agent auf dem NAS selbst setzt `127.0.0.1:5001` und den Standort; Knopf „Paket (.spk) herunterladen“ (Paket „RIMPERIO Agent“ vom Server, `POST /api/nas/dsm-package`).
- **NAS-Liste und -Seite:** Weg mit Zustand (verbunden / nicht verbunden / Agent zu alt, letzte Antwortzeit), Link zum Agent; ohne DSM-Link, wenn die Adresse nur im Netz des Agents gilt. **Einstellungen → Weg zum NAS** zum Umstellen; „Neu anmelden“ nimmt den Weg mit.

## 0.4.0

### Added
- **Fernzugriff** (`RemoteSession.vue`): Live-Shell mit xterm.js, RDP und Live-Sitzung mit guacamole-common-js; Knöpfe auf der Rechner-Seite.
- **Docker-Stacks** (`DockerStacks.vue`): Editor mit Zeilennummern, YAML-Prüfung (js-yaml), Image-Tag-Tabelle, Warnung bei Datenbank-Images.
- **Updates → Autopilot**: Einstellungen, Wartungsfenster, Freigabe, Verlauf.
- **Backup-Orte**: S3 mit Anbieter-Vorlagen; **NAS**: Karte „RIMPERIO auf dem NAS (Paket)“; **Raspberry Pi**: Aktionen und Zustandsprüfung; **KI**: Modellauswahl, Ollama, Vorlagen je Bereich.

### Fixed
- Untermenüs (z. B. Integrationen → Anmeldung) ließen sich nicht schließen, wenn die geöffnete Seite darin lag; Untermenüs mit nur einem Eintrag entfallen.
- Validierungsfehler der API erscheinen lesbar statt als „[object Object]“; Backup-Orte zeigen Speichern und Test getrennt an.

## 0.3.0

### Added
- **Abrechnung:** Feld „Grundgebühr je Mandant/Monat“; je Mandant „Standard“ als Vorgabe.
- **Benutzer → Mandanten:** Stand der Lizenz (je Mandant: belegt/Kontingent) mit Links zu Lizenz und Abrechnung.

## 0.2.0

### Added
- **Benutzer → Mandanten** (`views/Tenants.vue`, nur Betreiber-Admins): ein-/ausschalten, Mandanten anlegen (optional mit Übernahme des bisherigen Bestands), bearbeiten, sperren, löschen (Bestand an Betreiber oder anderen Mandanten), „Ansehen“; Zuordnen von Geräten, Schlüsseln, Proxmox-Hosts, SNMP, Skripten, Checks, Richtlinien.
- **Umschalter in der Kopfzeile** für Betreiber (alle / nur Betreiber / je Mandant), Kopf `X-Rimperio-Tenant` an jeder Anfrage (`stores/tenantStore.js`, `stores/auth.js`). Kunden-Konten sehen ihren Mandanten als Plakette.
- **Benutzer:** Spalte und Auswahl „Mandant“. **Zugangsschlüssel:** Mandant beim Anlegen, Anzeige in der Liste.

### Changed
- Menü und Router-Wächter: Kunden-Konten sehen nur, was ihren Mandanten betrifft (Geräte, Logs, Überwachung, Patchmanagement, Skripte, Benutzer, Mein Konto) – keine Server-, Integrations- und Instanz-Einstellungen (`navigation.js`: `TENANT_KEYS`, `tenantMayOpen`). Update-Meldung und Proxy-Übernahme nur für Betreiber-Admins.

## 0.1.0

### Added
- **Menü „Lizenz & Abrechnung“** (nur Administratoren) mit zwei Seiten:
  - **Lizenz & Geräte** (`/license`): Ausgabe (Community/Enterprise), lizenzierte Geräte mit Kontingent-Balken, Mandanten, Lizenznehmer; Instanz-ID und Lizenzanfrage zum Kopieren, neue Kennung; Lizenzquelle (GitHub-Lizenzbereich, eigener Lizenz-Endpunkt, von Hand) mit „Lizenz jetzt prüfen“; Lizenzdatei einfügen/hochladen/entfernen; gezählte Geräte mit Zustand, Mandant, Klasse, Preis – je Gerät „abrechnen“, eigener Preis, Mandant, Klasse, Notiz.
  - **Abrechnung** (`/billing`): Preise (Standard, Zählweise, Steuer, je Geräteklasse inkl. „abrechnen“), Mandanten mit eigenen Bedingungen, Monatsabrechnung als Rechnungsvorschau je Mandant, CSV und Gerätenachweis, Festschreiben, festgeschriebene Monate, Abrechnungs-API-Schlüssel mit Beispielaufrufen.
- **Kopfzeile:** Hinweis „Lizenz“ für Administratoren, wenn Geräte über dem Kontingent sind oder die Lizenz abläuft bzw. nicht mehr gilt.

## 2026.11.26.22.00.00

### Added
- **Geräte → NAS & Spezialsysteme:** `NasDevices.vue` (Übersicht mit Belegung, Updates, Problemen; Assistent: aus der Netzwerksuche übernehmen oder IP prüfen → Anmelden mit Zwei-Faktor-Code (Feld erscheint, wenn DSM ihn verlangt) → Prüfliste), `NasDetail.vue` (System, Speicher, Platten, DSM-/Paket-Updates mit Auswahl, Automatik & Wartungsfenster, Hyper Backup, Pakete, Prüfliste, Vorgänge mit Protokoll, neu anmelden), `SpecialSystems.vue` (Raspberry Pi & Co.: Modell, Temperatur, Drosselung; Pis ohne Agent → Netzwerksuche).
- **Neuer Bereich Backup:** `BackupJobs.vue` (Kennzahlen, Aufträge je Art mit Quelle, Ort, Zeitplan, Aufbewahrung, Verschlüsselung; jetzt sichern), `BackupTargets.vue` (Orte mit Test, NAS übernehmen), `BackupRuns.vue` (Verlauf, Herunterladen per Ticket, Prüfen, Zurückspielen, Protokoll). „RIMPERIO selbst sichern“ (bisher unter RIMPERIO-Server) steht jetzt hier.
- **Integrationen → Zugangsdaten → Vaultwarden:** `VaultSettings.vue` (Verbindung mit API-Schlüssel/Master-Passwort, TOTP bei Bedarf, Organisation/Sammlung, Stand, lokale Zugänge verschieben, Liste aller Zugänge mit Verwendung).
- **Netzwerksuche:** Empfehlung „Als NAS anbinden“ für erkannte Synology/TrueNAS; `?ip=` öffnet ein Gerät.

## 2026.11.25.22.00.00

### Added
- **Patch-Richtlinien:** Abschnitt „Stufen und Dringlichkeit“ (Normal: hochstufen bei Risiko; Wichtig: Auslöser für eine Freigabe; Kritisch: DB-Container vorbereiten; sofort: außerhalb des Fensters, Neustart; zeitnah/irgendwann: Rückstellung). Regeln mit Spalten „Stufe“ und „Dringlichkeit“, Standard je Plattform als Stufe. Meldung „Sofort-Update installiert“.
- **Patch-Center:** Kachel „sofort (offen)“, „brauchen Freigabe · n kritisch“; Freigabe-Karten und „Alle Updates“ mit Stufe (↑ = hochgestuft) und Dringlichkeit, Link zum vorbereiteten DB-Update, Fehlerhinweis; Filter nach Stufe und Dringlichkeit.

### Changed
- „Rückstellung (Tage nach Erscheinen)“ im Zeitplan entfällt – sie steht jetzt je Dringlichkeit.

## 2026.11.23.21.00.00

### Changed
- **Menü:** Proxmox VE unter **Geräte** (Untermenü *Proxmox VE*: Hosts & Gäste `/devices/proxmox`, Knoten patchen & Konsole `/devices/proxmox/patching`). **Integrationen** mit Untermenüs: *Anmeldung & Verzeichnisdienste* (Microsoft 365 / Entra ID, AD/LDAP), *E-Mail* (Mail-Versand), *KI*. „Benutzer & Anmeldung“ heißt jetzt „Benutzer“. Alte Proxmox-Adressen leiten weiter.
- **`navigation.js`:** Feld `group` je Eintrag, `rowsFor()`; `Layout.vue` zeigt Untermenüs aufklappbar (Zustand gemerkt, offen bei aktiver Seite und beim Suchen).

### Added
- **`PveUpdates.vue`:** „Alle Knoten patchen“ (rollierend), Zeitplan je Host, laufender/letzter Patch-Lauf mit Status je Knoten und Ablauf, Verlauf.
- **Patch-Center:** Kachel „Proxmox-Knoten-Updates“.

## 2026.11.23.06.00.00

### Added
- **Logs → Log-Handling & Rauschen** (`LogHandling.vue`): Rausch-Liste mit „Sperren“ (Gerät / alle / nur kurz), Sperrregeln (an/aus, Vorschau, eigene Regel, vorhandene löschen), Aufbewahrung je Stufe, Dubletten-Fenster, Themenbereiche.
- **Patchmanagement → DB-Updates** (`RmmDbUpdates.vue`): Datenbank-Container, „Prüfen & Probelauf“, Bericht (Tabellen/Zeilen, Fehler, KI), Anpassungen, Freigabe (`MIGRATE` bei Hauptversion), Rückweg, Verlauf.
- **Integrationen → Proxmox-Updates & Konsole** (`PveUpdates.vue`): Pakete je Knoten, auffrischen, Upgrade mit Ausgabe, Neustart, Shell.
- **Konsole für Proxmox:** `Terminal.vue` mit `?pve=…&node=…&kind=node|lxc|qemu&vmid=…`; Knopf „Konsole“ je Gast, „Automatisch per pct exec“ beim Einbinden von Containern.
- **Log-Ansicht:** Themenbereich und Hinweis je Zeile, „Diese Meldung sperren“ und „KI erklärt“ in der Detailansicht.
- **Meldungen:** eigene Spalte „📱“ für die Handy-App.

## 2026.11.21.02.00.00

### Changed
- **Proxmox-Host hinzufügen:** Standard ist jetzt „Mit Proxmox-Login verbinden“ — nur Adresse (IP/Name, Port optional), `root@pam` und Passwort; den API-Token legt RIMPERIO selbst an. „API-Token von Hand“ und „Benutzer + Passwort dauerhaft“ gibt es weiter. Der Name ist optional (Standard: Name des Knotens). Auch „Bearbeiten“ kann neu per Login verbinden.

## 2026.11.21.01.00.00

### Changed
- **Rechner-Detail neu gegliedert.** Reiter *Konsole*, *Skripte*, *Aufträge*, *Patches*, *Checks*, *Platten & Prozesse*, *Inventur*; der Reiter steht in der Adresse (`?tab=`).
- **Konsole:** Befehl eingeben, **Enter** schickt ab (Umschalt+Enter = neue Zeile, ↑/↓ = frühere Befehle). Die Ausgabe erscheint direkt darunter wie in einem Terminal; solange ein Befehl läuft, fragt die Seite alle 1,5 s nach. Oben steht, ob der Agent sofort erreichbar ist oder erst beim nächsten Check-in.
- **Shell nach System:** Auf Linux/macOS gibt es nur bash und sh, auf Windows nur PowerShell und cmd. Platzhalter passend zur Shell.
- **Skripte:** eigener Reiter mit den Skripten der Bibliothek, die zum System des Rechners passen; „Starten“ schickt sie ab, die Ausgabe steht in der Konsole.
- **Aufträge:** laufender Patch-Lauf mit den letzten Schritten und Link ins Patch-Center, darunter alle Aufträge (Filter: laufend, Patches & System, Befehle). Ausgaben sind lesbar: Patch-Suche als Tabelle, Installation als Zusammenfassung, JSON eingerückt (neue Komponente `CommandOutput.vue`).
- **Patches:** Tabelle mit installierter → verfügbarer Version, Kategorie, Sicherheit/Neustart. „Updates installieren“ springt danach zu *Aufträge*.
- **Checks:** direkt am Rechner anlegen, bearbeiten und löschen (Standard: nur dieser Rechner). Die Check-Typen liegen jetzt gemeinsam in `utils/rmm.js`.
- **Update-Quellen:** „Alle jetzt abrufen“, eine Erklärung, wie Quellen in die Bewertung einfließen, und die Spalte „Wirkt auf“ (wie viele offene Updates eine Quelle betrifft).
- **Patch-Center:** `?tab=runs&run=ID` öffnet den Lauf direkt.

### Fixed
- Aktionsspalten in Tabellen (Update-Quellen, Checks, Skripte, Richtlinien, Proxmox, SNMP, Patch-Center) verrutschten gegen die Zeile, weil die Zelle selbst `display:flex` bekam.

## 2026.11.20.23.00.00

### Fixed
- **Updates:** Konnte der Server nicht mit GitHub vergleichen, stand trotzdem „aktuell“ da. Jetzt „unbekannt“, dazu der Hinweis, wenn nur die VERSION-Datei verglichen wurde.

## 2026.11.20.22.00.00

### Changed
- **Systeme im Netz → Automatisch einbinden (SSH):** Haken „Auch den RMM-Agent einrichten“ (Standard an). Ohne ihn erscheint das System nur als Log-Quelle.
- **Systeme im Netz → Automatisch einbinden (SSH):** Feld „Dienstkonto für den Agent“ (Standard `rimperio`, root wird abgelehnt) mit Hinweis, dass der Agent nicht als root läuft und unter `/opt/RMM/rimperio` liegt. Der Einzeiler zum Kopieren nennt `--user`.
- **Fernwartung → Agent hinzufügen:** Linux-Einzeiler mit `--user rimperio`, darunter Dienstkonto, Verzeichnis und `--sudo`-Stufen erklärt.

### Fixed
- Die Einzeiler auf „Systeme im Netz“ (Linux und Windows) zeigten auf `…/main/agents/…`, das es seit der Neugliederung nicht mehr gibt — jetzt `agent/logship/`.

## 2026.11.07.23.00.00

### Changed
- **Oberfläche neu gegliedert, als RMM statt Log-Server.** Das linke Menü (`src/navigation.js`, eine Quelle für Menü, Seitentitel und Pfad) ist nach Arbeitsbereichen aufgeteilt: *Übersicht*, *Geräte* (Rechner, Netzwerkgeräte, Log-Quellen, Netzwerksuche, Zugangsschlüssel), *Überwachung* (Alarme, Checks, Logs), *Patchmanagement*, *Automatisierung* (Skripte, Webhooks, KI), *Benutzer & Zugang*, *Mein Konto* (Passwort, Anmeldesicherheit, App verbinden), *RIMPERIO-Server* (Zustand, Updates, Sicherung, Container, Konsole …) und *Einstellungen*. „Geräte“ gibt es nicht mehr doppelt, und das Menü hat nur noch zwei Ebenen.
- **Jeder Menüpunkt ist eine Seite.** Die Reiterleisten oben auf der Einstellungsseite und die Unter-Reiter bei „Netzwerk“ sind weg. *HTTPS & Adresse* und *DNS* sind eigene Menüpunkte. Reiter innerhalb eines Werkzeugs (Patch-Center, Rechner-Detail, SNMP) bleiben.
- **Menü:** Suchfeld (Strg+K oder `/`, Enter öffnet den ersten Treffer). Bereiche lassen sich einzeln zuklappen und bleiben so; der Bereich der offenen Seite geht von selbst auf. Zähler am Menüpunkt für aktive Alarme, Updates zur Freigabe und Rechner offline. Eingeklappt bleibt eine Icon-Leiste mit allen Seiten.
- **Übersicht** neu: Rechner online, aktive Alarme, Updates zur Freigabe, Netzwerkgeräte und Fehler-Logs als Kacheln. Darunter „Aktive Alarme“, „Rechner offline“ und der Patchstand, ganz unten die Logs. Lädt jede Minute neu.
- **Zugangsschlüssel** (Einladungen, Geräteschlüssel) sind wieder erreichbar: Die Seite gab es, sie war aber nirgends eingehängt. *Einstellungen → Agent-Token* zeigte stattdessen den alten Generalschlüssel und legte ihn bei jedem Öffnen der Einstellungen notfalls neu an. `/settings/agents` leitet jetzt auf `/agent-tokens`.
- Texte und Links in den Seiten verweisen auf die neuen Menüpfade.

### Fixed
- **App verbinden:** Der QR-Code nannte hinter einem externen HTTPS-Proxy `http://…`, und die App lehnte ihn ab, weil sie nur über https verbindet. Die Seite schickt jetzt ihre eigene Adresse mit und warnt deutlich, wenn die Adresse im Code kein https ist. Der Countdown zeigte in Deutschland sofort „abgelaufen“, weil er die UTC-Zeit als Ortszeit las. Er zählt jetzt ab der Gültigkeitsdauer.
- **HTTPS & Adresse:** neues Feld *Öffentliche Adresse* und ein Kasten, der in Klartext sagt, was RIMPERIO über den Weg vom Browser zum Server weiß. Das FQDN-Feld zeigt nicht mehr `rimperio.example.com` als Wert.

## Unveröffentlicht — Angriffsfläche, Teil 2

### Security
- **Content-Security-Policy** für die Oberfläche (nginx): Skripte nur von diesem Server, kein Inline-Skript, kein `eval`, Verbindungen nur zurück zu diesem Server. Ziel: Eine eingeschleuste Zeile kann den Anmelde-Token aus dem `localStorage` nicht lesen und nicht wegschicken. `index.html` kommt mit `Cache-Control: no-cache`, damit nach einem Update keine alte Kopie auf verschwundene Dateien zeigt.
- **Vite 6** (vorher 5): behebt die esbuild-Lücke im Dev-Server (GHSA-67mh-4wv8-2f99). `npm audit`: 0 Lücken.

### Added
- „Über RIMPERIO“ → **API-Dokumentation** (nur Administratoren, öffnet Swagger mit Ticket).
- Reverse Proxy → Haken **„Nur HTTPS“**.

## 2026.11.07.20.00.00

### Changed
- **Systeme im Netz**: Liste zeigt den Hostnamen (Tooltip: woher er stammt) oder „kein Name gefunden“ statt der IP doppelt. Detailansicht mit Zeile „Hostname“ samt Quelle und „Weitere Namen“, wenn DNS, mDNS, NetBIOS oder SNMP Abweichendes melden.

## 2026.11.07.18.00.00

### Changed
- **System → Mail** neu: oben der aktuelle Stand mit Probemail, darunter je Anbieter eine Kachel, die einen eigenen Assistenten öffnet (`components/MailWizard.vue`). Microsoft 365 mit Admin-Anmeldung und Live-Fortschritt, die Vorlagen mit Vorbereitungs-Links. Gespeichert wird erst nach geprüfter Anmeldung. Warnung 30 Tage vor Ablauf des M365-Geheimnisses.

## 2026.11.07.12.00.00

### Added
- Patch-Center (Übersicht, Freigaben mit KI und Quellen, alle Updates, Läufe, Docker), Patch-Richtlinien, Update-Quellen, Proxmox & Snapshots, SNMP-Geräte mit Assistent und Gerätedetail (Verlauf, Schwellen), Glocke für den Eingang.

## 2026.10.18.22.00.00

### Fixed
- Einstellungen → Caddy: Nach „Zertifikat speichern“ zeigt die Meldung, ob Caddy neu geladen wurde, und das Ablaufdatum.

## 2026.10.11.00.15.00

### Fixed
- Konsole: Rechtsklick bot kein „Einfügen“. Das Eingabefeld wird beim Rechtsklick jetzt synchron per `element.style` unter den Zeiger gelegt (vorher reaktiv über Vue — zu spät für das Kontextmenü). Direktes Einfügen nur, wenn die Clipboard-Freigabe nicht verweigert ist (`permissions.query`); nach einer Ablehnung kommt das Browsermenü.

## 2026.10.10.23.45.00

### Fixed
- **Konsole (`views/Terminal.vue`): Einfügen ging nicht.** Strg+V und Rechtsklick → Einfügen funktionieren auf einem fokussierbaren `div` nicht. Tastatur und Zwischenablage laufen jetzt über ein unsichtbares `textarea`; Rechtsklick fügt direkt ein (Clipboard-API, nur HTTPS/localhost), sonst öffnet das Browsermenü auf dem Eingabefeld. Zeilenumbrüche aus der Zwischenablage werden zu `\r`. Umschalt+Einfg, Strg+Umschalt+C, Eingabe über Handy-Tastaturen (`input`-Ereignis).

### Added
- Warnhinweis unter der Konsole: Updates nicht dort starten (die Sitzung läuft über den Container, den das Update neu baut).

## 2026.10.10.23.30.00

### Fixed
- Updates: Kanalauswahl hängt nicht mehr an der Release-Liste von GitHub (feste Rückfallliste); der gespeicherte Kanal wird aus dem Status angehakt, eine noch nicht übernommene Auswahl bleibt beim Nachladen stehen.

## 2026.10.10.23.00.00

### Fixed
- Updates: „Quelle …@main“ war falsch, wenn gegen ein Release geprüft wird — jetzt „Geprüft gegen …@&lt;Bezugspunkt&gt;“. Hinweis, wenn auf dem Zweig ein neuerer Stand ohne Release liegt.
- Updates: Sicherungen zeigen ihre Uhrzeit in Browserzeit (der Name ist Serverzeit/UTC) und „Stand davor“ statt nur der Version — man sah nicht, dass die Sicherung den *vorherigen* Stand enthält.

## 2026.10.10.22.00.00

### Added
- **System → Benachrichtigungen** (`views/Alerts.vue`): Zustand (Datenbank, letzter Log, Platte, Notreserve, Flut, verstummte Geräte), Wege Mail/Telegram/Webhook mit Probemeldung, Auswahl der Ereignisse und Schwellen.
- **Update-Konsole** (`views/Updates.vue`): Terminal mit der fertigen Befehlszeile; Enter → `[J/n]`-Sicherungsfrage → Update mit Live-Ausgabe, Schritt und Fortschritt in der Titelleiste, Verlauf des letzten Laufs beim Öffnen. Bewusst keine echte Shell (das Update baut den Container neu, in dem sie liefe).
- Logliste: Abzeichen **„×N“** für zusammengefasste Wiederholungen.
- Einstellungen → Aufbewahrung: Frist für INFO/DEBUG und ein eigener Speichern-Knopf (vorher nur über „Allgemein“ speicherbar).

### Changed
- Mail-Einstellungen: die wirkungslosen Haken „Benachrichtigen bei …“ sind ersetzt durch einen Verweis auf die neue Seite.

### Fixed
- Einstellungen: Erfolgsmeldung zeigte „âœ““ (doppelt kodiertes ✓).

## 2026.10.08.22.00.00

### Added
- **Linux automatisch einbinden** direkt aus der Detailansicht: Knopf „Automatisch einbinden (SSH)“, Bestätigung des Hostschlüssels, Eingabe von Benutzer und Passwort (sudo-Passwort optional), danach ein mitlaufender Fortschritt Schritt für Schritt. Die Passwörter werden nach dem Absenden sofort aus der Seite entfernt. Alternativ weiterhin der Einzeiler zum Kopieren — jetzt mit Rückfall auf den LogBot-Server, falls GitHub nicht erreichbar ist.
- **Systeme im Netz** (*Überwachung → Systeme im Netz*, nur Administratoren). Liste aller gefundenen Systeme mit Status (*liefert Logs*, *liefert nicht mehr*, *nicht eingebunden*, *nicht einbindbar*), Art, Subnetz und offenen Diensten. Ein Klick zeigt Details und die passende Anleitung: HTTPS-Agent für Linux und Windows (Einzeiler mit der Adresse dieses Servers), Syslog-Ziel samt Fundort der Einstellung für Netzwerkgeräte, Drucker und NAS, n8n-Sammler für die FRITZ!Box. Systeme lassen sich ausblenden und mit einer Notiz versehen. Die Suche läuft mit Fortschrittsanzeige; Bereiche, Router und Zeitplan stellt man auf derselben Seite ein.

## 2026.09.23.10.00.00

### Changed
- **Menüstruktur nach Fragen statt nach Technik.** Fünf Bereiche, jeder beantwortet einen: *Überwachung* (was ist im Netz passiert?), *Auswertung* (was mache ich damit?), *Verwaltung* (wer darf was, und wie lange bleiben Daten liegen?), *System* (womit läuft das hier?) und *Hilfe*. Die Trennlinie zwischen Verwaltung und System ist bewusst diese: Verwaltung handelt von Menschen und Daten, System von der Maschine. Vorher lagen Passwort, LDAP, Datenbank, Netzwerk und Erscheinungsbild alle im selben Reiterstapel unter „Einstellungen“ — richtig zu raten, wo etwas steckt, war Glückssache. Die Reiter der Einstellungsseite tragen jetzt dieselben Gruppenüberschriften wie das Menü, damit man nicht zweimal sucht.
- **Die Logliste ist lesbar.** Ein Schalter über der Tabelle zeigt statt der Rohzeile den Satz, den der Parser daraus macht, dazu die wichtigsten Angaben (Quell-IP, Ziel, Benutzer, Ergebnis) als Abzeichen. Die Rohzeile bleibt eine Zeile darunter stehen — liegt die Erkennung daneben, sieht man es sofort. Die Wahl bleibt gemerkt. Die Detailansicht zeigt zusätzlich alle erkannten Felder.
- **„Terminal“ heißt jetzt „Konsole“** — das Vorbild ist die Konsole in Proxmox VE, und genau danach sucht man.
- Die Fußzeile verweist auf „Über LogBot“ statt einen Rechtevorbehalt zu behaupten, den es bei einer MIT-Lizenz nicht gibt.
- Die App-Seite (QR-Code) hatte bisher gar keinen Menüpunkt und war nur über die Adresse erreichbar.

### Added
- **Container** (`/containers`): zeigt für jeden Container, *wie* er aktualisiert wird — LogBot-eigen (aus dem Quellcode, über System → Updates) oder fremdes Image (hier, auf Knopfdruck). Update-Prüfung gegen die Registry, Einspielen mit Sicherungsfrage, Protokollansicht, Aufräumen ungenutzter Images.
- **Systemtagebuch** (`/journal`): jeder Eingriff mit Zeit, Verursacher, Ziel und Ausgang. Filter nach Bereich, Stufe, Zeitraum und Freitext; neue Einträge laufen live mit.
- **Speicherplatz** (`/storage`): Belegung mit den Schwellen als Marken auf dem Balken, Größe von Logtabelle und Datenbank, eine Erklärung, wie aufgeräumt wird — und ein Knopf, um es sofort zu tun. Der Bericht danach sagt, was getan wurde und was bewusst nicht.
- **Single Sign-on** (`/sso`): Einrichtung für Microsoft 365 mit Rückadresse zum Kopieren und Schritt-für-Schritt-Anleitung fürs Entra-Portal. Auf dem Anmeldeschirm erscheint ein zusätzlicher Knopf; Benutzername und Passwort bleiben daneben bestehen, sonst würde ein Fehler beim Anbieter alle aussperren.
- **Über LogBot & FAQ** (`/about`): Herkunft, Lizenz, Verweise ins Repository und die Fragen, die immer wieder kommen — darunter, wie man prüft, dass hier wirklich das läuft, was auf GitHub steht.
- **Live-Konsole beim Update:** die Ausgabe des Wartungsskripts läuft im Fenster mit, statt dass nur ein Balken wandert.
- Neue Symbole: `shield`, `help`, `mobile`, `container`, `palette`.

### Security
- **Die Schlüsselverwaltung zeigte alle Agent-Schlüssel im Klartext, und zwar jedem angemeldeten Benutzer.** Neu geschrieben: nur für Administratoren, der Schlüssel wird genau einmal nach dem Erzeugen angezeigt, danach steht in der Liste nur noch die Kennung. Schlüssel aus früheren Fassungen sind als „liegt noch im Klartext“ markiert, mit einem Knopf zum Überführen.
- Das Passwortformular verlangt jetzt das **aktuelle** Passwort. Eine offene Sitzung allein reicht nicht mehr, um das Passwort zu setzen.
- Anlegen, Ändern und Löschen von Webhooks sind nur noch für Administratoren sichtbar — ein Webhook gibt Logdaten ohne Anmeldung heraus.

### Fixed
- Der Ersatzweg zur API im Frontend-Container (nginx) reichte weder das WebSocket-Upgrade noch ungepufferte Ereignisströme durch. Über Caddy fiel das nicht auf, beim direkten Zugriff auf den Container hätten Konsole und Live-Ausgabe aber nicht funktioniert.

## 2026.09.09.22.00.00
### Added
- **Sprachen** (`src/i18n/`): Deutsch und English, umschaltbar unten im Seitenmenü. Bewusst
  ohne `vue-i18n` — Wörterbuch, reaktive Auswahl und `t()` sind rund fünfzig Zeilen, und der
  Container baut so auch ohne Netz durch. Fehlende Schlüssel fallen auf Deutsch zurück; fehlt
  er auch dort, steht der Schlüssel selbst da und fällt beim Testen auf.
- **`BackupPrompt.vue`**: die Rückfrage vor jedem Systemeingriff. Nicht wegklickbar, zwei
  gültige Antworten — und „nein" muss man wählen.
- **Neue Seiten**: `Backup.vue` (sichern, herunterladen, hochladen, granular zurückspielen),
  `AiSettings.vue`, `Stacks.vue`, `MailSettings.vue`, `Terminal.vue`.
- **Terminal ohne xterm.js**: eigener schlanker Bildschirm mit Zeilenpuffer, ANSI-Farben und
  der Cursorsteuerung, die eine Shell im Alltag benutzt. 300 kB Abhängigkeit für ein
  Nebenwerkzeug wären zu viel; die Grenze (kein `top`, kein `vim`) steht in der Oberfläche.
- **Update-Hinweis in der Kopfleiste**, gespeist aus dem Ereignisstrom des Servers — erscheint
  ohne Neuladen, sobald etwas Neues da ist.
- **Release-Auswahl** auf der Update-Seite: Kanal wählen, Release festnageln.
- Icons für die neuen Bereiche in `AppIcon.vue`; LogBot-Zeichen als Standard-Favicon.

### Changed
- **Seitenmenü vollständig links, drei Ebenen.** Die Einstellungen haben ihre Unterpunkte im
  Baum statt in einer Reiterleiste rechts im Inhalt — vorher klickte man sich in den Bereich
  und musste dort weitersuchen. Alte Adressen wie `/settings/ldap` funktionieren weiter.
- Kopfleiste zeigt zusätzlich den Pfad im Baum („System · Einstellungen").

### Fixed
- **Einklappen klappte nur halb ein.** Vorher wurden einzelne Elemente per `md:hidden`
  ausgeblendet, Text und Unterpunkte blieben aber im Layout stehen. Jetzt entscheidet ein
  einziges `isCollapsed`, das die Breite umschaltet und die Beschriftungen gar nicht erst
  rendert — und es gilt nur am Desktop, weil die Sidebar auf dem Handy ein Overlay ist.
- **Der Einklapp-Pfeil war nur im ausgeklappten Zustand sichtbar** und lag im eingeklappten
  woanders. Er sitzt jetzt fest im Fussbereich, ist immer da und zeigt in die Richtung, in
  die es geht: nach links zum Einklappen, nach rechts zum Ausklappen.

## 2026.08.14.14.00.00
### Fixed
- **Systemzustand: die Kachel „Datenbank" war rot, obwohl die Datenbank verbunden war.**
  Alle vier Kacheln teilten sich dieselbe Farbregel `usageColor(percent)`, die für
  Auslastungswerte gedacht ist: ab 80 % rot. Die Datenbank-Kachel setzte bei *verbunden*
  aber 100 — gemeint als „voller Balken", gelesen als „kritisch voll". Ergebnis: ein
  vollflächig roter Balken über dem Wort „OK", während der Health-Check zu Recht meldete,
  dass alles läuft. Nur die Anzeige war falsch, der Zustand nie.
  Jede Kachel bringt ihre Farbe jetzt selbst mit: Auslastung wie bisher grün → gelb → rot,
  die Datenbank grün bei „Verbunden" und rot bei „Nicht erreichbar" — mit ausgeschriebenem
  Text statt „OK".

## 2026.08.14.12.00.00
### Added
- **Systemcheck** (`components/SystemCheck.vue`, eingebunden im *Systemzustand*): ein Knopf
  prüft das ganze System durch. Das Ergebnis steht nach Bereichen sortiert da; standardmäßig
  nur die Auffälligkeiten, aufgeklappt mit Messwert und Handlungsempfehlung. „Alle anzeigen"
  blendet die unauffälligen Prüfungen dazu. Beim Öffnen erscheint der letzte Bericht, ohne
  neu zu messen.
- **Updates** (`views/Updates.vue`, *System → Updates*): installierter Stand gegen GitHub,
  Update einspielen, Rückfall auf eine Sicherung, Fortschrittsanzeige und Protokoll.
  - Vor Update **und** Rückfall kommt eine Rückfrage, die ausdrücklich auf möglichen
    Datenverlust hinweist; erst ein gesetzter Haken gibt den Knopf frei. Beim Update lässt
    sich der Datenbank-Abzug an- und abwählen.
  - Während des Laufs ist der Server zeitweise weg — die Seite erkennt das, sagt es und
    verbindet sich von selbst wieder.
  - Der Einzeiler für die Kommandozeile steht mit Kopierknopf daneben.

### Changed
- **Linkes Menü aufgeräumt** (`views/Layout.vue`): sichtbar sind nur noch die drei Bereiche
  *Überwachung*, *Verwaltung*, *System*. Ein Klick klappt die Unterpunkte auf; der Bereich der
  gerade offenen Seite klappt selbsttätig auf. Vorher standen bis zu zehn Einträge untereinander.
- **System entwirrt** (`views/Settings.vue`): *Verzeichnis (LDAP)*, *Archivierung*,
  *Erscheinungsbild* und *Anmeldesicherheit* sind keine eigenen Menüpunkte mehr, sondern Reiter
  der Einstellungen — gruppiert nach *Betrieb*, *Infrastruktur*, *Konto & Anmeldung* und
  *Darstellung*. Geladen werden sie erst beim Öffnen des Reiters.
  Die Adresse zieht mit (`/settings/ldap`), damit sich ein Bereich verlinken lässt und die
  bisherigen Links weiter funktionieren. Der Reiter „System" heißt jetzt „Neustart" — das ist,
  was er tut.

### Removed
- **Impressum, Datenschutz und Cookie-Hinweis** ersatzlos entfernt (Ansichten, Routen,
  Fußzeilen-Links auf der Anmeldeseite und im Layout). LogBot ist ein internes Werkzeug und
  keine Website; die Seiten standen nur im Weg.

## 2026.08.02.18.00.00
### Added
- **Passkeys**: neue Ansicht `views/SecuritySettings.vue` (*System → Anmeldesicherheit*) zum
  Anlegen, Umbenennen und Entfernen eigener Passkeys, dazu ein Knopf **„Mit Passkey anmelden"**
  auf der Anmeldeseite. `utils/webauthn.js` übersetzt zwischen base64url und den Binärdaten,
  die der Browser erwartet, und übersetzt Browser-Fehler in verständliche Sätze
  (abgebrochen, bereits hinterlegt, kein HTTPS …).
- Fehlt HTTPS oder die Browser-Unterstützung, erscheinen die Passkey-Knöpfe gar nicht erst,
  sondern ein Hinweis, woran es liegt.

## 2026.08.02.16.00.00
### Added
- **Verzeichnis (LDAP)** — neue Ansicht `views/LdapSettings.vue` unter *System → Verzeichnis*:
  Server, Dienstkonto, Suchfilter, Attribute, Pflicht- und Admin-Gruppe. Dazu ein Testfeld, das
  eine echte Anmeldung durchspielt und DN, Gruppen und die daraus folgende Rolle anzeigt.
- **Archivierung** — neue Ansicht `views/ArchivingSettings.vue` unter *System → Archivierung*:
  Ziel (SFTP/FTPS/FTP/SMB/eingebundener Ordner), Zugangsdaten, Zielordner, Alter der Logs,
  Zeitplan und „nach Übertragung löschen". Knöpfe für Verbindungstest und sofortigen Lauf,
  darunter die Historie der letzten Läufe mit Menge, Größe und Dauer.
- **Systemzustand** (`views/Health.vue`) neu aufgebaut und um einen **Datenbank-Bereich**
  erweitert: lokal oder extern, Server, Verschlüsselung, PostgreSQL-Version, Größe,
  Verbindungen, Antwortzeit. Warnt ausdrücklich, wenn eine externe Datenbank ohne TLS
  angebunden ist.
- Router: Ansichten können `meta.admin` setzen — Nicht-Admins landen auf dem Dashboard statt in
  einer Ansicht, die ihnen nur Fehlermeldungen zeigen würde.

### Changed
- Branding-Store schickt bei Speichern, Uploads und Zurücksetzen den Anmelde-Token mit
  (die Endpunkte sind seit 2026.08.02.14.00.00 Admins vorbehalten).

## 2026.08.02.14.00.00
### Changed
- **Oberfläche neu gestaltet.** Grundlage ist ein Design-System in
  `assets/css/main.css`: Tokens für Radien, Schatten, Abstände und Zustandsfarben plus
  fertige Klassen (`.card`, `.btn`, `.input`, `.badge`, `.table`, `.stat-card`, `.modal`, …).
  Die Zustandsfarben (Hover, „soft"-Flächen, Fokusring) entstehen per `color-mix()` aus den
  Markenfarben — eine im Branding geänderte Primärfarbe zieht damit überall automatisch mit.
- **Farbschema**: dunkler, kontrastreicher Hintergrund (`#16161f`) statt des blaugrauen
  Vorgängers; hell entsprechend ruhiger. Bestehende Installationen, die die Farben nie
  angepasst haben, werden beim Start automatisch übernommen (siehe `CHANGELOG/backend.md`).
- **Seitenmenü**: Navigation in Gruppen (Überwachung / Verwaltung / System), eigene
  Icon-Komponente (`components/AppIcon.vue`, Inline-SVG statt Emoji), aktiver Eintrag mit
  Farbfläche und Markierungsbalken — auch im angedockten Zustand erkennbar. Marke, Theme-
  Umschalter und Benutzer sitzen in eigenen Bereichen; darüber liegt eine Kopfleiste mit
  dem Titel der aktuellen Seite.
- **Anmeldung**: zweispaltig mit Markenseite (Logo, Tagline) und Formular, Passwort ein-/
  ausblendbar, Fehler als Hinweisfeld statt roter Box, MFA-Schritt mit eigenem Code-Feld.
- **Dashboard**: Kennzahlen als Kacheln mit Icon und Einordnung, die in die passend
  gefilterte Log-Ansicht führen (z. B. „Fehler & kritisch" → `?min_severity=error`),
  dazu Verteilung nach Schweregrad und aktivste Quellen als Balken sowie Ladeskelette.
- **Geräte**: Karten mit Statuspunkt, Eckdaten als Definitionsliste und eigenen Knöpfen
  für Aufbewahrung/Löschen; Aufbewahrungs-Dialog auf die neue Modal-Klasse umgestellt.
- Log-Level-Abzeichen nutzen jetzt die Badge-Klassen des Design-Systems statt fester
  Tailwind-Farben (`bg-red-500` …) — dadurch im hellen Theme lesbar und brandingfähig.

### Fixed
- **Zoom auf Mobilgeräten war gesperrt** (`user-scalable=no` in `index.html`) — entfernt.
- Beim Start blitzte kurz ein weißer Hintergrund auf (`<body class="bg-gray-100">`);
  die Seite startet jetzt direkt im Theme-Hintergrund.
- Tastatur-Fokus ist durchgängig sichtbar (`:focus-visible`), Scrollbars folgen dem Theme.

### Performance
- Der globale Übergang `* { transition: … }` galt für **jedes** Element im Dokument und
  kostete bei Loglisten mit tausenden Zeilen spürbar Rechenzeit. Er gilt jetzt nur noch für
  die Bausteine, die beim Theme-Wechsel tatsächlich die Farbe wechseln; zusätzlich werden
  Animationen bei `prefers-reduced-motion` abgeschaltet.

## 2026.07.31.23.30.00
### Added
- Geräteart **FRITZ!Box** wird in Geräteliste, Geräte-Ansicht und Log-Filter mit Klarnamen
  angezeigt (statt `fritzbox`) und ist im Typ-Filter der Geräteliste auswählbar.

## 2026.07.31.23.00.00
### Added
- **Hinweis bei unverschlüsselter Verbindung** (`components/InsecureConnectionBanner.vue`):
  wird die Oberfläche über `http://` geladen, erscheint oben ein Balken mit Link auf HTTPS.
  Wegklickbar, die Entscheidung gilt bis zum Schließen des Tabs. Auf localhost erscheint er nicht.
- Reverse-Proxy-Einstellungen: Modus **selbstsigniert (interne CA)**, Feld für **zusätzliche
  HTTPS-Adressen** (mit „Aktuelle Adresse übernehmen"), Anzeige von Server-Warnungen und
  ein Knopf **„Zurück auf HTTP"** als Notausstieg.

### Fixed
- „Apply" wendet jetzt **exakt den Editor-Inhalt** an (vorher überschrieb der gewählte Modus
  serverseitig alle manuellen Änderungen).
- Beim Wechsel auf den HTTP-Modus wird die Seite **nicht mehr automatisch umgeleitet** und es
  öffnet sich kein neuer Tab mehr — es erscheint nur ein Hinweis mit Link. Die harte
  Weiterleitung riss die laufende Sitzung mitten im Speichern ab.
- Vorlagen werden beim Tippen im FQDN-Feld gebündelt nachgeladen (400 ms) statt bei jedem Zeichen.

## 2026.07.31.22.10.00
### Added
- **Logtyp-Filter im Filter-Panel** (`components/LogTable.vue`), oberhalb der bisherigen Felder:
  - **Schweregrad** als Knopfreihe (Alle / Nur kritisch / Fehler und dringender / …) —
    ein Klick statt Level-Dropdown, der aktive Knopf ist farbig.
  - **Kategorie** (Anmeldung & Rechte, Kernel, Netzwerk, Firewall, Container, Cron, Mail,
    System, Audit), **Syslog-Facility** und **Geräteart** als Auswahlfelder.
- Die neuen Filter erscheinen als Chips, landen in der URL und gelten auch für den Export.
- In der Geräte-Ansicht ist die Geräteart ausgeblendet (dort ist das Gerät bereits gesetzt).

## 2026.07.31.21.10.00
### Added
- **Log-Ansicht pro Gerät**: neue Route `/devices/:hostname` (`views/DeviceLogs.vue`) mit
  Steckbrief (Status, IP, MAC, Typ, erst-/zuletzt gesehen, gespeicherte Logs, Retention)
  und darunter der Logliste, fest auf dieses Gerät gefiltert (exakter Hostname-Vergleich).
- **Einstiege dorthin**: Klick auf eine Agent-Karte (`views/Agents.vue`), Klick auf einen
  Hostnamen im Dashboard oder in der allgemeinen Logliste, sowie ein Link im Log-Detail.
  Die Kachel „Hosts" im Dashboard führt zur Geräte-Übersicht.
- **`components/LogTable.vue`**: Filter, Tabelle, Pagination, Detail-Dialog und Export als
  eine wiederverwendbare Komponente — genutzt von der allgemeinen und der Geräte-Ansicht.
  `views/Logs.vue` ist dadurch nur noch ein dünner Rahmen.
- Filter der allgemeinen Log-Ansicht stehen jetzt in der URL (teilbare, reload-feste Links).
- **Ein-/ausklappbares Seitenmenü** (`views/Layout.vue`): Button im Sidebar-Kopf klappt die
  Navigation auf Desktop zu einer schmalen Icon-Leiste (`md:w-16`) zusammen und wieder auf.
  Beschriftungen erscheinen im eingeklappten Zustand als Tooltip (`title`).
- Zustand wird in `localStorage` (`logbot.sidebarCollapsed`) gemerkt und beim nächsten
  Reload wiederhergestellt; ohne verfügbaren `localStorage` gilt er nur für die Sitzung.
- Mobile: zusätzlicher **Schließen-Button** im Sidebar-Kopf (bisher nur Klick auf das Overlay).

### Fixed
- **CSV-/JSON-Export funktioniert wieder.** Die Buttons riefen `/api/logs/export` auf, das es
  im Backend nicht gab (die Anfrage landete auf `/api/logs/{log_id}` und schlug fehl).
  Der Download läuft jetzt über `fetch` + Blob, weil `window.open` keinen Auth-Header setzen kann.

### Changed
- Navigationseinträge kommen jetzt aus einer Liste (`navItems`) statt aus acht einzeln
  ausgeschriebenen `<li>` — Icons/Labels an einer Stelle pflegbar.
- Angezeigte Versionsnummer in der Sidebar kommt jetzt aus `package.json` (war fest auf
  einem alten Stand von 2026.05 verdrahtet und musste doppelt gepflegt werden).
- Footer sitzt jetzt immer am unteren Rand des Inhaltsbereichs (`flex flex-col` + `flex-1`).

## 2026.07.18.16.00.00
### Added
- **Agents:** Gerätetyp **Linux-Agent** (`linux_agent`) im Typ-Filter und in der Typ-Beschriftung ergänzt – passend zum neuen Linux-HTTPS-Agent.

## 2026.07.11.13.03.42
### Changed
- Einstellungen: Reiter **Reverse Proxy** ersetzt durch **Netzwerk** mit zwei Bereichen — **Reverse Proxy** (unverändert) und **DNS** (neu).

### Added
- **DNS**-Bereich: Umschaltung DHCP-automatisch / manuell, Anzeige der erkannten System-DNS, eigene Server + Such-Domains, aktive Nameserver und „Auflösung testen".

## 2026.05.30.18.02.35
### Added
- Ausgangsbasis dieses Changelogs.

_Änderungen vor Einführung des Changelogs wurden nicht einzeln erfasst._
