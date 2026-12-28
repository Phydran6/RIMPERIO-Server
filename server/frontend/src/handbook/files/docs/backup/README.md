# Sicherung und Wiederherstellung

*RIMPERIO-Server → Sicherung* — nur für Administratoren.

← [Übersicht](../../README.md) · [Alle Dokumente](../README.md)

> **Neu: der Backup-Bereich.** Sicherungen nach Zeitplan an andere Orte (NAS per SMB, SFTP, FTP,
> Cloud-Speicher S3, WebDAV, [STRATO HiDrive](hidrive.md), [SharePoint, OneDrive, Google Drive, Dropbox](cloud.md)),
> verschlüsselt, auch von Rechnern, Raspberry Pis, NAS-Konfigurationen, Hyper Backup und Proxmox-VMs –
> siehe [Backup-Bereich: Aufträge, Orte, Verlauf](jobs.md). Diese Seite beschreibt die Sicherung von
> RIMPERIO selbst vor Eingriffen.
>
> **Etwas zurückholen?** [Wiederherstellen: Schritt für Schritt](restore.md) – für jede Sicherungsart.

---

## Der Grundsatz

**Vor jedem Systemeingriff steht dieselbe Frage: vorher sichern — ja oder nein?**

Update, Rückfall, Zurückspielen, Zusatzdienst ein- oder ausschalten: Überall
erscheint derselbe Dialog. Er lässt sich nicht wegklicken, nur beantworten —
und „Nein“ ist eine gültige Antwort, die man aber bewusst wählen muss.

Das hängt nicht an der Oberfläche, sondern am Endpunkt: Ohne ausgefüllte
Entscheidung antwortet der Server mit HTTP 400. Auch ein Skript, das den Dialog
umgehen will, muss die Entscheidung mitschicken.

Scheitert die Sicherung, **läuft der Eingriff nicht an**. Genau dafür ist sie da.

---

## Was in eine Sicherung kommt

Die Bereiche, jeder einzeln wählbar — beim Sichern wie beim Zurückspielen:

| Bereich | Inhalt | Standard |
|---------|--------|:--------:|
| **Einstellungen** | Allgemeines, Aufbewahrung, Archivierung, KI, Mail | ✓ |
| **Erscheinungsbild** | Farben, Texte, hochgeladenes Logo und Favicon | ✓ |
| **Benutzer & Anmeldung** | Konten, Rollen, MFA-Geheimnisse, Passkeys | ✓ |
| **Geräte & Agent-Token** | bekannte Geräte samt Regeln, Agent-Token | ✓ |
| **Webhooks** | Definitionen inklusive Token | ✓ |
| **NAS, Backup & Zugangsdaten** | NAS-Anbindungen, Backup-Orte und -Aufträge, Zugänge (aus OpenBao, lokal verschlüsselt bzw. Verweise auf Vaultwarden) – **ohne** den Schlüssel der lokalen Verschlüsselung (separat sichern, siehe unten) | ✓ |
| **Mobilgeräte (MDM)** | Geräte, Richtlinien, Regeln, Zertifizierungsstelle, Push-Zertifikat und Token – **ohne** eigene App-Dateien (`.ipa`, danach neu hochladen) und ohne die [Sicherungen der Handys](../mdm/README.md#zweite-kopie-an-anderen-orten) | ✓ |
| **Logdaten** | die eigentlichen Logzeilen — mit Abstand der größte Teil | — |

Logdaten sind absichtlich nicht vorausgewählt: Vor einem Update will man die
Konfiguration retten, nicht zehn Gigabyte Logs kopieren. Wer sie will, hakt sie
an.

### Geheimnisse aus OpenBao (ab 0.56)

Seit 0.52 stehen Passwörter aus den Einstellungen (Mail, SSO, KI, LDAP,
Alarmkanäle …) und die Zugänge nicht mehr in der Datenbank, sondern in
[OpenBao](../security/openbao.md); in der Datenbank steht nur `@openbao`. Eine
Sicherung der Tabellen allein trüge also nur Verweise.

Darum nehmen **Einstellungen** und **NAS, Backup & Zugangsdaten** den Inhalt
aus OpenBao mit – im ohnehin verschlüsselten Payload
(`openbao/settings.json`, `openbao/nas_backup.json`). Das Manifest zählt nur,
wie viele Einträge dabei sind (`openbao`), und nennt, was OpenBao beim Sichern
nicht hergab (`openbao_unreadable`; die Oberfläche zeigt es an).

Beim Zurückspielen kommen sie dorthin, wo der Server Geheimnisse ablegt: nach
OpenBao, wenn es läuft, sonst lokal verschlüsselt in die Datenbank (etwa im
Cluster). Im Modus *Ergänzen* bleibt ein Eintrag, der in OpenBao schon steht.
Zeigt danach noch etwas ins Leere – Sicherungen aus 0.52 bis 0.55 tragen nur
die Verweise –, nennt das Ergebnis die betroffenen Einträge
(`openbao_missing`); diese Zugangsdaten bitte neu eingeben.

Nicht dabei sind die Einrichtung von OpenBao selbst (Zertifizierungsstellen,
SSH-CA, Datenbank-Rollen – legt der Host-Helfer auf jedem Server neu an) und
das JWT-Geheimnis (gehört zum Server; nach dem Umzug ist eine neue Anmeldung
nötig). Das holt ab 0.61 der ganze Tresor (unten).

### Der ganze Tresor (ab 0.61)

Mit dem Bereich **Einstellungen** steckt ab 0.61 auch der ganze Tresor in der
Sicherung (`openbao/vault.json`): ein Raft-Snapshot von OpenBao, den nur der
**Wiederherstellungsschlüssel** öffnet, der beim Sichern galt – das Passwort
der Sicherung allein reicht nicht. Im Manifest steht nur, ob er dabei ist, von
wann und wie viele Teile nötig sind (`openbao_vault`), oder warum nicht (kein
Wiederherstellungsschlüssel, Cluster, kein OpenBao).

Beim Zurückspielen ist er eine eigene Wahl: „Auch den ganzen Tresor
zurückspielen“ und die Teile eingeben. Er kommt **vor** den Tabellen zurück –
passen die Teile nicht, ändert sich nichts. Danach gibt es einen neuen
Wiederherstellungsschlüssel, der einmal angezeigt wird und sich gleich ablegen
lässt. Einzelheiten: [OpenBao](../security/openbao.md#der-ganze-tresor-in-der-sicherung-ab-061).

---

## Der Dateiaufbau

Eine Sicherung ist eine ganz normale ZIP-Datei:

```
rimperio-backup-20260909-120000-a1b2c3.zip
├── manifest.json     ← IMMER unverschlüsselt lesbar
└── payload.zip       ← die Daten
    oder payload.bin  ← dieselben Daten, AES-256-GCM verschlüsselt
```

**Warum das Manifest außen und im Klartext liegt:** Beim Zurückspielen muss man
*vor* der Passwortabfrage sehen können, von welchem Server und welcher Version
die Sicherung stammt. Sonst fällt ein Versionskonflikt erst auf, wenn die Daten
schon halb in der Datenbank stehen.

Im Manifest steht kein Inhalt — nur Version, Commit, Zeitpunkt, Umfang,
Zeilenzahlen und Prüfsummen.

Innen liegt jede Tabelle als `jsonl.gz`. Das komprimiert Logzeilen deutlich
besser als das ZIP allein und lässt sich zeilenweise einlesen, statt Millionen
Datensätze auf einmal in den Speicher zu holen.

---

## Verschlüsselung

Immer: mit dem Passwort, das du angibst, sonst mit dem Backup-Schlüssel des Servers.

- **AES-256-GCM** für den Inhalt
- **PBKDF2-HMAC-SHA256**, 600 000 Runden (OWASP 2023), zufälliges Salz. Ältere Sicherungen tragen ihre
  Rundenzahl im Manifest und bleiben lesbar.
- **Ohne eigenes Passwort** wird mit dem **Backup-Schlüssel des Servers** verschlüsselt („RIMPERIO ·
  Backup-Schlüssel“ in Vaultwarden). Das Manifest vermerkt `key_hint: backup_key`; beim Zurückspielen auf
  diesem Server darf das Passwortfeld leer bleiben.
- **Hochgeladene und bereitgelegte Sicherungen** legt RIMPERIO nur verschlüsselt ab. Ist der Inhalt offen (das
  Innere einer `.rimpbak`, sehr alte ZIP-Dateien), verschlüsselt es ihn vorher mit dem Backup-Schlüssel dieses Servers.
  Was aus der Zeit vor 0.90 noch offen im Volume liegt, trägt in der Liste *Nicht verschlüsselt* und den Knopf
  **Jetzt verschlüsseln**.
- **Backup-Aufträge** (*RIMPERIO-Server*) mit sensiblen Bereichen nur mit „Verschlüsseln“ (RIMPBAK1).

> **Der Schlüssel für lokal verschlüsselte Zugangsdaten ist nicht in der Sicherung.** `secret.key` /
> `secrets/secret_key` / `RIMPERIO_SECRET_KEY` gehört separat aufbewahrt (Passwortmanager). Sonst hätte, wer
> eine Sicherung erbeutet, auch das Vaultwarden-Master-Passwort. Fehlt er beim Zurückspielen, meldet RIMPERIO
> „Schlüssel fehlt, bitte hinterlegen“ und nennt die betroffenen Zugänge; alles andere ist zurück. Ältere
> Sicherungen, die `secret.key` noch enthalten, lassen sich weiterhin zurückspielen – **solche Sicherungen
> am Ziel löschen** oder nur verschlüsselt aufbewahren.
- Das Manifest bleibt lesbar, damit die Versionsprüfung vor der Passwortabfrage
  läuft.

> **Ohne das Passwort ist die Sicherung nicht mehr zu öffnen.** Es gibt keinen
> Ersatzweg, keine Hintertür und keine Wiederherstellung. Das ist der Sinn der
> Sache — aber es heißt auch: Passwort verloren, Sicherung verloren.

Ein falsches Passwort wird beim Entschlüsseln erkannt (GCM prüft die
Unversehrtheit mit), nicht erst beim Einlesen. Zusätzlich wird die SHA-256-Summe
des entpackten Inhalts geprüft — eine unterwegs beschädigte Datei fällt auf,
bevor sie in die Datenbank geht.

---

## Zurückspielen

Zweistufig, mit Absicht:

**1. Nachsehen** (`/inspect`) — was steckt drin, wie viele Datensätze pro
Bereich, von welcher Version, passt sie zu diesem Server?

**2. Auswählen und zurückspielen** — welche Bereiche, und wie:

| Modus | Wirkung |
|-------|---------|
| **Ersetzen** | Vorhandene Daten in den gewählten Bereichen werden verworfen |
| **Ergänzen** | Nur hinzufügen, was fehlt — Vorhandenes bleibt |

Nur die Tabellen der gewählten Bereiche werden angefasst. Wer nur die Benutzer
zurückholt, behält seine Logs.

Nach dem Einspielen werden die ID-Zähler nachgezogen — sonst vergäbe die nächste
Einfügung eine Nummer, die es schon gibt. Danach kommen die Geheimnisse zurück
nach OpenBao (siehe oben). Mit den Teilen des Wiederherstellungsschlüssels
kommt vorher auf Wunsch der ganze Tresor zurück (`vault_shares`).

---

## Versionsprüfung

Vor jedem Zurückspielen wird die Version der Sicherung mit der des Servers
verglichen:

| Fall | Einstufung | Folge |
|------|-----------|-------|
| gleiche Version | **ok** | läuft |
| Sicherung **älter** | *Hinweis* | läuft — das ist der Normalfall, dafür gibt es Sicherungen |
| Version unlesbar | *Warnung* | läuft, aber ungeprüft |
| Sicherung **neuer** als der Server | **gesperrt** | erst den Server aktualisieren |
| **andere Hauptversion** (1.x ↔ 2.x) | **gesperrt** | geht nur innerhalb derselben Hauptversion |

**Gesperrt heißt gesperrt**, erzwingen lässt es sich nicht: Eine neuere Sicherung
kann Daten enthalten, die der ältere Server nicht kennt. Sicherungen aus der Zeit
der Zeitstempel-Versionen gelten als älter und laufen.

Ist die Formatversion der Datei neuer, als der Server lesen kann, bricht er ebenfalls ab.

---

## Auf einen anderen Server umziehen

> Ausführlich, auch mit einer Sicherung aus einem Backup-Auftrag und mit allen Schlüsseln:
> [Wiederherstellen → Auf einem neuen Server](restore.md#auf-einem-neuen-server).

1. Auf dem alten Server: Sicherung anlegen, Bereiche wählen, **herunterladen**.
2. Auf dem neuen Server: **hochladen** — sie wird geprüft, aber noch nicht
   eingespielt. Auch `.rimpbak` aus einem Backup-Auftrag geht, dazu den Backup-Schlüssel des alten Servers eingeben.
3. Nachsehen, was drinsteckt und ob die Version passt.
4. Zurückspielen. Ohne eigenes Passwort gemacht? Dann den Backup-Schlüssel des **alten** Servers eingeben, und
   den alten `secrets/secret_key` bereithalten.

Beim Hochladen gilt eine Obergrenze von 1,5 GB, auch für den entschlüsselten Inhalt. Größere Bestände gehen besser
über die [Archivierung](../operate/README.md#aufbewahrung-und-archivierung) oder
einen `pg_dump`.

---

## Wo die Sicherungen liegen

In einem eigenen Docker-Volume (`backup_data`, im Container unter `/backups`) —
sie überstehen damit einen Neubau der Container, und genau dafür sind sie da.

### Aufbewahrung

Unter *Sicherung → Aufbewahrung* einstellbar, wie bei den
[Backup-Aufträgen](jobs.md#aufbewahrung-was-bleibt-was-geht): die letzten *n*, je Tag / Woche / Monat /
Jahr eine, Höchstalter, Speichergrenze – und hier zusätzlich **mindestens frei auf der Platte**: Fällt der
freie Platz darunter, gehen die ältesten Sicherungen, bis wieder genug frei ist.

Solange dort nichts gespeichert ist, gilt: die letzten *n* aus `RIMPERIO_KEEP_BACKUPS` (`.env`, Vorgabe 10),
dazu 7 Tage, 4 Wochen und 6 Monate je eine, und mindestens 10 % frei.

RIMPERIO räumt nach jeder neuen Sicherung und einmal am Tag selbst auf. *Alte aufräumen* macht dasselbe von
Hand, *Speichern und aufräumen* nach einer geänderten Regel. Die Vorschau zeigt vorher, was gelöscht würde.
**Die neueste Sicherung bleibt immer.**

**Wichtig:** Eine Sicherung auf demselben Server ist gegen einen Fehlgriff gut,
nicht gegen einen Plattenausfall. Was zählt, ist die heruntergeladene Kopie
woanders.

---

## Auf der Kommandozeile

Die klassischen Wege bleiben:

Datenbank sichern:

```bash
sudo docker compose exec postgres pg_dump -U rimperio rimperio > backup.sql
```

Datenbank einspielen:

```bash
sudo docker compose exec -T postgres psql -U rimperio rimperio < backup.sql
```

---

## Weiter

- [Updates](../updates/README.md) — dort wird die Sicherungsfrage gestellt
- [Datenbank](../../server/db/README.md) — Schema und Migration
- [Betrieb](../operate/README.md) — Archivierung als Dauerlösung
