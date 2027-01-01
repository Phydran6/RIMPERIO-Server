# Datenbankserver

Eine eigene VM für PostgreSQL-Datenbanken: jede Datenbank läuft in einem eigenen Container (mit
[pgvector](https://github.com/pgvector/pgvector)), hat einen eigenen Namen und Port und ist nur per TLS und nur aus
erlaubten Netzen erreichbar. Einrichten und verwalten geht mit einem Skript, `rimperio-db` – oder im Browser unter
**Geräte → Datenbankserver** (ab 0.62), wo RIMPERIO dieselben Befehle über den Agent aufruft.

← [Dokumentation](../README.md) · [Fernwartung](../rmm/README.md) · [DB-Updates](../updates/db-updates.md)

> Gedacht für die Datenbanken *deiner* Anwendungen (Wiki, Nextcloud, n8n …). Die Datenbank von RIMPERIO selbst bleibt,
> wo sie ist.

## Einrichten

Eigene VM mit Ubuntu Server ([wie groß?](../install/requirements.md#cluster-datenbankserver-geräte)), dann:

```bash
curl -fsSLO https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/server/dbserver/rimperio-db.sh
sudo bash rimperio-db.sh install --domain db.example.com
```

Das installiert Docker (falls es fehlt), legt eine Zertifizierungsstelle an, den Befehl `rimperio-db`, die sudo-Regel für
den Agent und den nächtlichen Lauf. Mit `--dry-run` zeigt es nur, was es täte.

| Angabe | Wirkung |
|---|---|
| `--domain db.example.com` | Endung der Namen; die Datenbank `wiki` heißt dann `wiki.db.example.com`. Lässt sich nicht mehr ändern, sobald es Datenbanken gibt |
| `--ip 192.0.2.5` | Adresse der VM, falls die erkannte nicht stimmt |
| `--keep-days 14` | so lange bleiben nächtliche Sicherungen liegen |
| `--agent-user rimperio` | Konto, unter dem der RIMPERIO-Agent läuft |
| `--ca-cert`, `--ca-key`, `--ca-root` | eigenes Zwischenzertifikat samt Schlüssel und Root statt der eigenen Zertifizierungsstelle |

Ein zweiter Lauf von `install` aktualisiert das Skript, stellt die Zertifikate neu aus und behält, was nicht neu angegeben ist.

Danach noch:

1. **DNS:** `*.db.example.com` auf die VM zeigen lassen (Pi-hole/dnsmasq: `address=/db.example.com/192.0.2.5`).
2. **Browser:** den [RIMPERIO-Agent](../rmm/README.md#rechner-anbinden) auf der VM installieren und unter
   *Geräte → Datenbankserver → Server hinzufügen* auswählen. Wurde der Agent mit einem anderen Konto als `rimperio`
   eingerichtet, vorher `sudo rimperio-db install --agent-user <Konto>`.

## Benutzen

| Aufgabe | Konsole (`sudo`) |
|---|---|
| anlegen | `rimperio-db create wiki --allow 192.0.2.10/32` |
| ansehen | `rimperio-db list` |
| Zugang anzeigen | `rimperio-db credentials wiki` |
| neues Passwort | `rimperio-db rotate wiki` |
| erlaubte Netze ändern | `rimperio-db allow wiki 192.0.2.10/32,198.51.100.0/24` |
| starten, anhalten, neu starten | `rimperio-db start wiki` · `stop` · `restart` |
| sichern | `rimperio-db backup wiki` oder `--all` |
| zurückspielen | `rimperio-db backups wiki`, dann `rimperio-db restore wiki <Datei> --confirm wiki` |
| löschen | `rimperio-db delete wiki --confirm wiki` |

Datenbank und Benutzer heißen wie der Name; aus `-` wird `_`. Ohne `--allow` dürfen alle privaten Netze zugreifen – enger
ist besser. Nur IPv4.

**Verbinden:** `root.crt` (Dialog *Zugang* oder `/opt/docker/rimperio-db/ca/root.crt`) auf den Rechner der Anwendung legen und
mit `sslmode=verify-full` verbinden. Dann ist geprüft, dass am anderen Ende wirklich dieser Server sitzt.

## Sicherung

Ist die letzte Sicherung einer Datenbank älter als 36 Stunden, warnt die Seite *Geräte → Datenbankserver*.

Jede Nacht gegen 02:40 wird jede laufende Datenbank gesichert (`pg_dump`, Format *custom*) und die Sicherung einmal ganz
durchgelesen. Alte werden erst gelöscht, wenn die neue gelungen ist. Angehaltene Datenbanken werden übersprungen.

Die Dateien liegen unter `/opt/docker/rimperio-db/backups/<name>/` – **auf derselben VM**. Für eine Kopie außer Haus einen
[Backup-Auftrag](../backup/jobs.md) für diesen Ordner anlegen; der Agent darf ihn lesen.

**Zurückspielen** sichert zuerst den jetzigen Stand, spielt in eine neue Datenbank ein und tauscht erst dann. Geht etwas
schief, läuft die bisherige unverändert weiter.

**Löschen** entfernt den Container. Daten (`/opt/docker/rimperio-db/removed/`) und Sicherungen bleiben, bis sie jemand von
Hand entfernt.

## Sicherheit

- Anmelden darf sich nur der Benutzer der Datenbank, nur an seiner Datenbank, nur per TLS (ab 1.2) und nur aus den
  erlaubten Netzen. Der Superuser `postgres` geht nur im Container.
- Zertifikate gelten 397 Tage und werden 30 Tage vor Ablauf nachts erneuert, ohne Neustart.
- Das Dienstkonto des Agents darf per sudo nur die Befehle aus der Tabelle oben, nicht `install`. Wer Administrator in
  RIMPERIO ist, kann damit alle Datenbanken dieser VM verwalten und ihre Passwörter sehen; jeder Abruf steht im
  Systemtagebuch.
- Aufträge an Agents stehen samt Ausgabe in der Datenbank von RIMPERIO. Das Passwort geht deshalb nur verschlüsselt darüber,
  mit einem Schlüssel, den RIMPERIO je Abruf neu erzeugt und nicht speichert.

## Wenn etwas nicht geht

| Meldung | Abhilfe |
|---|---|
| *Der Agent darf rimperio-db nicht aufrufen* | `sudo rimperio-db install --agent-user <Konto des Agents>` |
| *Auf … läuft noch: …* | Der Agent arbeitet nacheinander. Warten, bis der Auftrag fertig ist |
| *… nicht rechtzeitig abgeholt* | Der Rechner war nicht erreichbar. Der Auftrag wurde verworfen, nichts ist passiert – neu anstoßen, wenn er wieder da ist |
| `pg_hba.conf rejects connection` | Absender liegt nicht in den erlaubten Netzen, oder die Verbindung ist ohne TLS |
| Nächtlicher Lauf fehlgeschlagen | `journalctl -u rimperio-db-nightly` |
