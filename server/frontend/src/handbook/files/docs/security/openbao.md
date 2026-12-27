# OpenBao: Zugangsdaten nicht mehr in der Datenbank

Ab **0.52** liegen alle Zugangsdaten, die RIMPERIO kennt, in
[OpenBao](https://openbao.org/), einem eigenen Tresor im Stack. Die Datenbank
merkt sich nur noch, *dass* es ein Geheimnis gibt (`@openbao`), nicht das
Geheimnis selbst. Eine Datenbank-Sicherung, ein `pg_dump` oder ein
gestohlenes Volume enthalten damit keine Passwörter mehr.

Das ist der vierte Schritt des Sicherheitsumbaus, nach
[Rechte des Servers](hostd.md), [Container-Isolation](userns.md) und
[Terminal im Browser](terminal.md).

← [Dokumentation](../README.md)

## Was in OpenBao liegt

| Wo | Was |
|----|-----|
| Mail-Versand | SMTP-Passwort, Relay-Passwort, Microsoft-365-Client-Secret |
| Single Sign-on | Client-Secret |
| KI | API-Schlüssel und Webhook-Header – der Haupt-KI und jeder weiteren KI |
| LDAP / Active Directory | Bind-Passwort |
| Alarme | Telegram-Bot-Token, Webhook-Geheimnis |
| Archivierung | Passwort des Ziels |
| Sicherheitshinweise | API-Schlüssel der Websuche |
| Vaultwarden-Anbindung | Master-Passwort, Client-Secret, Anmelde-Token |
| Gespeicherte Zugänge | alles, was nicht in Vaultwarden liegt (Geräte, Router, Drucker …) |

Bis 0.51 standen die Geheimnisse dieser Einstellungen **im Klartext** in der
Tabelle `settings`; nur die gespeicherten Zugänge waren verschlüsselt. Beim
ersten Start von 0.52 zieht das Backend alles von selbst um.

Ist Vaultwarden angebunden, bleiben die Zugänge dort – OpenBao ersetzt nur die
lokale Ablage.

## Wie es zusammenhängt

```
Backend ──(Netz "vault")──► OpenBao (Container, nur 127.0.0.1:18200 am Host)
   │                              ▲
   │ "bao.login"                  │ entsperren, einrichten
   ▼                              │
rimperio-hostd (Host) ────────────┘
   /etc/rimperio-hostd/openbao.json   Angaben, kein Geheimnis (ab 0.59)
   /etc/rimperio-hostd/openbao.cred   Entsperr-Teile, an den TPM gebunden
   /etc/rimperio-hostd/openbao-token.cred  Token des Helfers
```

1. **OpenBao** läuft als eigener Container: als Benutzer `openbao`, Dateisystem
   schreibgeschützt, ohne Capabilities, im eigenen Netz `vault`, in dem nur
   Backend und OpenBao hängen. Der Port ist nur auf `127.0.0.1` veröffentlicht
   – für den Host-Helfer. Speicher: Raft im Volume `bao_data`.
2. Der **Host-Helfer** (`rimperio-hostd`) richtet OpenBao beim ersten Mal ein
   (`bao-setup`): initialisieren, entsperren, KV-Speicher `rimperio/`,
   AppRole `backend`, Richtlinien. Danach wird das **Root-Token widerrufen**.
   Der Schlüssel zum Entsperren und ein eigenes Token des Helfers liegen ab
   0.59 mit `systemd-creds` verschlüsselt neben `openbao.json`, an den TPM
   gebunden ([Entsperren und Wiederherstellung](#entsperren-und-wiederherstellung-ab-059)).
3. Das **Backend** hat keinen Schlüssel auf Platte. Es fragt den Helfer
   (`bao.login`); der entsperrt OpenBao bei Bedarf (etwa nach einem Neustart)
   und gibt eine **eingepackte, einmal nutzbare** Secret-ID zurück
   (Response-Wrapping, 2 Minuten). Damit meldet sich das Backend per AppRole
   an; das Token hält es nur im Speicher und verlängert es alle 20 Minuten.

### Wer darf was

| Konto | darf | darf nicht |
|-------|------|------------|
| Backend (`rimperio-backend`) | `rimperio/data/*` lesen und schreiben, ein Client-Zertifikat auf den eigenen Namen holen (`pki/issue/rimperio-backend`) | OpenBao verwalten (`sys/*`), andere Rollen, Richtlinien, Server-Zertifikate, SSH-Schlüssel unterschreiben |
| Host-Helfer (`rimperio-hostd`) | entsperren, einrichten (Mounts, AppRole, Richtlinien), eigenes Server-Zertifikat holen, SSH-Schlüssel des Terminals unterschreiben lassen | **Geheimnisse lesen** (`rimperio/data/*` ist ausdrücklich gesperrt) |

Wer das Backend übernimmt, kommt also an die Geheimnisse – das lässt sich bei
einem Programm, das sie benutzen muss, nicht vermeiden –, aber nicht an den
Schlüssel des Tresors und nicht an die Verwaltung. Wer nur die Datenbank oder
eine Sicherung hat, bekommt nichts.

## Datenbank: kurzlebige Konten statt Passwort (ab 0.53)

Das feste Datenbank-Passwort und das `JWT_SECRET` stehen nicht mehr in der
`.env`. OpenBao verwaltet stattdessen die Datenbank-Konten selbst
(*database secrets engine*):

| Konto | gültig | darf | wer bekommt es |
|---|---|---|---|
| `v-…-backend-…` | 1 Stunde, wird alle 20 Min verlängert, höchstens 30 Tage | alles (wechselt beim Anmelden in die Besitzerrolle `rimperio`, damit Tabellen ihr gehören) | das Backend, direkt aus OpenBao |
| `v-…-syslog-…` | 24 Stunden, ebenso verlängert | `agents` und `logs` lesen/schreiben (kein Löschen), `settings` und `log_rules` lesen – **nicht** `users`, Zugänge, Schlüssel | der Syslog-Empfänger, über das Backend (Datei im Volume `dbcreds`, nur im Arbeitsspeicher) |
| `rimperio_bao` | – | Konten anlegen und widerrufen | nur OpenBao; das Passwort hat OpenBao selbst neu gesetzt (*rotate-root*) und kennt nur es |

- Die Besitzerrolle `rimperio` hat **kein Passwort** mehr; anmelden kann sie
  sich nur noch über den lokalen Socket im Container `postgres` (Sicherungen,
  Wartung, Host-Helfer).
- Läuft ein Konto ab oder wird es widerrufen (etwa nach einem Neustart des
  Backends), beendet OpenBao dessen Sitzungen und löscht das Konto.
- Das `JWT_SECRET` liegt in OpenBao (`config/jwt`); beim Umstellen wird der
  Wert aus der `.env` übernommen, Anmeldungen bleiben gültig.
- Wartungsskripte im Backend-Container (`docker compose exec backend python …`)
  nutzen das Konto des laufenden Backends (Datei in dessen `/tmp`, tmpfs, 0600).

**Umstellen** macht `install.sh` nach dem Start des Stacks und jedes Update,
*nachdem* der neue Stand gesund läuft (vorher könnte das Update noch
zurückrollen). Von Hand: *Tresor → OpenBao → Datenbank auf kurzlebige Konten
umstellen* oder als root `rimperio-hostd bao-setup`. Der Helfer stellt Backend
und Syslog um, wartet, bis sich das Backend mit einem Konto aus OpenBao
anmeldet, und nimmt sonst **alles zurück** (Passwort und `.env` wie vorher).
Erst wenn das Backend nachweislich mit einem Konto aus OpenBao angemeldet ist,
verliert `rimperio` sein Passwort.

**Nicht umgestellt** wird bei einer externen Datenbank (`DATABASE_URL`,
`DB_HOST`) und mit `RIMPERIO_DB_DYNAMIC=off` in der `.env`. Im **Cluster**
(ab 0.58) stellt `rimperio-cluster` selbst um, sobald es geht – siehe
[Im Cluster](#kurzlebige-datenbank-konten-im-cluster-ab-058).

**Zurück zum festen Passwort** (Notfall, Umzug auf eine externe Datenbank):

```bash
sudo /usr/local/lib/rimperio/rimperio-hostd db-static
```

setzt ein neues Passwort für `rimperio`, schreibt es mit einem neuen
`JWT_SECRET` (falls keines da ist) in die `.env`, setzt
`RIMPERIO_DB_DYNAMIC=off` und startet Backend und Syslog neu.

**Sicherung zurückspielen:** Das Update-Skript setzt beim Rückfall auf einen
alten Stand das Passwort aus der zurückgespielten `.env` wieder für
`rimperio`, damit der alte Stand an seine Datenbank kommt.

## Bedienung

*RIMPERIO-Server → Tresor* zeigt eine Karte **OpenBao (Tresor des Servers)**:
erreichbar, entsperrt, wie viele Zugänge und Einstellungen dort liegen, und ob
der Schlüssel auf dem Server liegt. **Jetzt nach OpenBao umziehen** zieht
sofort um, was noch lokal liegt (sonst macht das Backend es von selbst, sobald
OpenBao bereit ist).

Auf dem Server, als root:

```bash
/usr/local/lib/rimperio/rimperio-hostd bao-status   # Stand, nie Geheimnisse
/usr/local/lib/rimperio/rimperio-hostd bao-setup    # einrichten / entsperren / Datenbank umstellen
/usr/local/lib/rimperio/rimperio-hostd bao-setup --no-db   # ohne die Datenbank
/usr/local/lib/rimperio/rimperio-hostd db-static    # zurück zum festen Passwort
```

`install.sh` und jedes Update führen `bao-setup` von selbst aus
(`install-hostd.sh` mit `--no-db`).

## Zertifikate: mTLS zum Host-Helfer und SSH-CA (ab 0.54)

`bao-setup` legt zwei weitere Bereiche an:

- **`pki/`** – eine interne Zertifizierungsstelle („RIMPERIO intern“, EC P-256,
  10 Jahre). Rollen `rimperio-backend` (nur Client, 24 h, höchstens 72 h) und
  `rimperio-hostd` (nur Server, 30 Tage). Ausgestellte Zertifikate werden nicht
  gespeichert (`no_store`) – sie laufen ab. Damit sprechen Backend und
  Host-Helfer **mTLS** über den Socket; das bisherige Token verschwindet, sobald
  das Backend das einmal getan hat. Einzelheiten: [Host-Helfer](hostd.md#mtls-statt-token-ab-054).
- **`ssh/`** – die Zertifizierungsstelle des Terminals (Ed25519). Der private
  Schlüssel liegt **nur in OpenBao**; `/etc/ssh/rimperio_user_ca.pub` bekommt
  den öffentlichen, der alte Schlüssel auf dem Host wird gelöscht. Die Rolle
  `terminal` unterschreibt nur den Principal `rimperio-terminal`, höchstens
  10 Minuten, nur `permit-pty` und `source-address`; selbst der Host-Helfer
  bekommt dort nichts anderes. Einzelheiten: [Terminal](terminal.md).

Ist OpenBao nicht da, bleibt es beim Token und bei der Zertifizierungsstelle
auf dem Host.

## Im Cluster (ab 0.57)

Zwei Knoten, ein Tresor: beide OpenBao bilden einen Raft-Verbund durch den
SSH-Tunnel des Clusters (API `8200` und Raft `8201`, nur `127.0.0.1` auf jedem
Host). Raft braucht für eine Mehrheit drei Wähler; mit zwei Knoten gibt es
deshalb nie eine echte Mehrheit. RIMPERIO macht daraus bewusst ein
**Leader-mit-Spiegel**-Modell:

- **Wo die Datenbank Primary ist, führt OpenBao** – als *einziger Wähler*.
  Der andere Knoten folgt als dauerhafter **Nicht-Wähler** (`demote`): er
  bekommt jede Änderung sofort mit, kann aber nie selbst Leader werden.
- **Übernahme:** Wird der Standby zum Primary (Ausfall des Partners), schreibt
  der Host-Helfer `raft/peers.json` mit nur diesem Knoten als Wähler,
  startet OpenBao neu und entsperrt – danach führt er allein, mit dem Stand,
  den er zuletzt gespiegelt hat.
- **Geplanter Wechsel** (`rimperio-cluster switchover`, Failback): der alte
  Leader macht den Partner zum Wähler, tritt zurück und stuft sich selbst
  zum Nicht-Wähler herab – ohne Lücke und ohne Datenverlust.
- **Entsperr-Sperre:** Der Host-Helfer entsperrt nur, was zur Rolle der
  Datenbank in `/var/lib/rimperio-cluster/share/pg-role` passt. Ein Leader nur
  als Primary, ein Nicht-Wähler als Primary oder Standby. Abgeschottet
  (`fenced`) wird OpenBao versiegelt. Ein **alter Leader, der nach einem
  Ausfall zurückkommt, bleibt versiegelt**: er hätte mit seinem alten Stand
  den neuen Leader verdrängt (im Test nachgewiesen). Er tritt neu bei – seine
  alten Daten wandern beiseite (`.alt-<Zeit>` im Volume, die zwei neuesten
  bleiben).
- **Ein Schlüssel für beide:** Der beitretende Knoten holt `openbao.json` beim
  Primary (Fernbefehl `bao-key` über den Steuerschlüssel des Clusters, nur
  root). Ein eigener alter Schlüssel wandert nach `openbao.json.alt-<Zeit>`.
- **Namen:** Jeder Knoten meldet sich unter eigener Adresse (`openbao-1`,
  `openbao-2`, Raft verlangt das), der Tunnel-Container trägt im Netz `vault`
  den Namen des Partners. Die Nummer (`BAO_NODE` in der Cluster-Konfiguration)
  bleibt auch dann, wenn ein Knoten nach dem Entfernen des Partners zu
  Knoten 1 wird. Ein Einzelserver bleibt `rimperio-1` unter `openbao`.
- **Backend:** nutzt OpenBao im Cluster, sobald der Tresor auf dem Knoten im
  Verbund steht (`CLUSTER_OPENBAO_ADDR` in der `.env`, setzt
  `rimperio-cluster`). Bis dahin – und auf Clustern vor 0.57 – verschlüsselt
  es selbst (`sb1:`); die Geheimnisse ziehen danach um.

### Kurzlebige Datenbank-Konten im Cluster (ab 0.58)

Stehen beide OpenBao im Verbund und laufen beide Knoten mindestens 0.58,
stellt der Primary die Datenbank um wie ein Einzelserver
(`rimperio-hostd bao-setup --cluster`, aufgerufen von `rimperio-cluster`):

- Die Konten aus OpenBao sind **Rollen der Datenbank** – sie wandern per
  Replikation zum Standby mit. Die Verbindung von OpenBao zur Datenbank heißt
  auf jedem Knoten `postgres:5432`, ist also immer die eigene. Weil OpenBao nur
  dort führt, wo die Datenbank Primary ist, legt es Konten immer auf dem
  Primary an – auch nach einem Failover.
- `DB_PASSWORD` wird leer, `RIMPERIO_DB_SOURCE=openbao` kommt dazu; beides
  geht mit dem Abgleich sofort zum Partner, dessen Backend und Syslog danach
  ebenfalls kurzlebige Konten nutzen. Bei Abgleich *von Hand* stellt der
  Dienst nicht selbst um (das Backend des Partners hinge so lange am
  ungültigen Passwort); dann von Hand `bao-setup --cluster` und sofort
  `rimperio-cluster sync`.
- Backend und Syslog-Empfänger sprechen weiter beide Knoten an (Liste in der
  URL, genommen wird der schreibbare) – nur mit dem Konto aus OpenBao. Auch
  die Leader-Frage des Backends an die eigene Datenbank nutzt dieses Konto.
- `rimperio-cluster` selbst (Slots, `pg_rewind`, Split-Brain-Abgleich beim
  Partner) meldet sich ohne Besitzer-Passwort mit dem **Replikationskonto**
  an. Dafür bekommt es die vier Funktionen, die `pg_rewind` laut PostgreSQL
  braucht, und die Mitgliedschaft in der Besitzerrolle (Einspielen per
  `SET ROLE`). Viel mehr als vorher kann es damit nicht: Per Basissicherung
  durfte es schon alles lesen. Sein Passwort liegt wie bisher root-only unter
  `/etc/rimperio-cluster/pg/` – PostgreSQL braucht es für die Replikation.
- Das Update-Skript stellt im Cluster **nicht** nebenbei um (mitten im
  rollierenden Update wäre der Partner noch alt).

Den Zustand zeigt `rimperio-cluster status` (Zeilen *OpenBao* und *DB-Konten*) und ausführlich
`sudo rimperio-hostd bao-cluster status`. Von Hand braucht es die Befehle
normalerweise nicht; `rimperio-cluster` gleicht alle 30 s und nach jedem
Rollenwechsel an:

| Befehl | Wirkung |
|---|---|
| `bao-cluster status [--kv]` | Rolle, Verbund, Partner, Sperre |
| `bao-cluster lead [--force] [--drop-peer]` | hier führen (Primary); `--drop-peer` trägt den Partner aus |
| `bao-cluster follow` | dem Partner als Nicht-Wähler folgen (Standby) |
| `bao-cluster handover` | Führung geordnet an den Partner geben |
| `bao-cluster seal` | versiegeln |
| `bao-cluster key-export` / `key-import` | Schlüssel weitergeben (nur root, über `rimperio-cluster`) |

**Restrisiko:** Bleiben bei einer Trennung *beide* Datenbanken Primary (der
Fall, den der [Split-Brain-Abgleich](../cluster/README.md#split-brain-was-mit-daten-beider-seiten-passiert)
für die Datenbank auffängt), führen beide OpenBao. Beim Zusammenführen gewinnt
der Knoten, der Primary bleibt; was der andere in der Zeit in OpenBao
geschrieben hat (neue oder geänderte Zugangsdaten), geht verloren. Die
Abschottung beim Start und das Versiegeln beim Abschotten halten das Fenster
klein.

## Entsperren und Wiederherstellung (ab 0.59)

Fünfter Schritt des Sicherheitsumbaus. Entsperr-Teile und Token liegen nicht
mehr im Klartext; dazu kommt ein Wiederherstellungsschlüssel.

**Ablage mit `systemd-creds`.** `openbao.json` enthält nur noch Angaben ohne
Geheimnis (wo der Schlüssel liegt, Fingerabdruck, Modell des
Wiederherstellungsschlüssels). Die Geheimnisse liegen daneben, je root 0600:

| Datei | Inhalt | gebunden an |
|---|---|---|
| `openbao.cred` | Entsperr-Teile des Hosts | TPM **und** Host-Schlüssel (`host+tpm2`); ohne TPM nur Host-Schlüssel |
| `openbao-token.cred` | Token des Host-Helfers | Host-Schlüssel (`/var/lib/systemd/credential.secret`) |

Kopiert jemand die Dateien weg (Sicherung, Abzug der Platte, anderer
Rechner), sind sie ohne diesen TPM bzw. Host-Schlüssel nutzlos. Das Token
hängt bewusst nicht am TPM: fällt der TPM aus, bleibt der Helfer bedienbar,
sobald OpenBao mit dem Wiederherstellungsschlüssel offen ist.

Alte Installationen ziehen beim Update von selbst um (`install-hostd.sh` →
`rimperio-hostd bao-seal bind`). Gibt es `systemd-creds` nicht oder klappt das
Verschlüsseln nicht, bleibt der Schlüssel lesbar in `openbao.json` – nie
ausgesperrt; der Zustand meldet dann `store_error`. Einstellung in
`hostd.conf`: `BAO_SEAL=auto` (Standard: TPM, wenn da, sonst Host-Schlüssel),
`tpm2`, `host` oder `off`.

**Entsperren beim Start.** `rimperio-openbao-unseal.service` wartet nach dem
Start auf OpenBao und entsperrt es mit den Teilen aus dem TPM
(`rimperio-hostd bao-unseal --boot`); im Cluster nur mit Freigabe von
`rimperio-cluster`. Der Helfer darf dafür `/dev/tpmrm0` nutzen (sonst nur die
üblichen Geräte). Jedes Entsperren wird festgehalten (`bao-seal status`,
`last_unseal`). Es entsperrt immer nur ein Vorgang (Sperre `unseal.lock` im
Arbeitsordner des Helfers); wer danach kommt, findet OpenBao offen vor und
ändert den Vermerk nicht.

**An PCRs binden (wahlweise).** `sudo rimperio-hostd bao-seal bind --pcrs 7`
bindet die Teile zusätzlich an den Zustand von Secure Boot (PCR 7); `--pcrs
none` löst das wieder. Ändert sich der Messwert (Firmware-Update, Secure-Boot-
Schlüssel), entsperrt der Host nicht mehr allein – dann der
Wiederherstellungsschlüssel, danach bindet der Host neu. Ohne PCR-Angabe ist
der Schlüssel an den TPM gebunden, nicht an Firmware und Bootloader.

**Wiederherstellungsschlüssel.** Er entsperrt nur OpenBao – kein SSH, kein root
auf dem Host. Zur Wahl:

| Modell | Teile | nötig |
|---|---|---|
| 2 von 3 (Standard) | 3 | 2 |
| 3 von 5 | 5 | 3 |
| 1 Teil | 1 | 1 |

„2 von 2“ gibt es bewusst nicht – ein verlorener Teil sperrte für immer aus.
Technisch teilt OpenBao seinen Schlüssel neu (`sys/rotate/root`) in n + t Teile
mit Schwelle t: t davon behält der Host (TPM), die n übrigen sind der
Wiederherstellungsschlüssel. Der Wechsel läuft mit Prüfschritt: die neuen
Teile des Hosts liegen verschlüsselt bereit, *bevor* OpenBao sie gelten lässt –
ein Abbruch dazwischen sperrt nicht aus. Ein neuer Wiederherstellungsschlüssel
macht den alten ungültig.

Erzeugen:

- **Oberfläche:** *Einstellungen → Zugangsdaten → OpenBao →
  Wiederherstellungsschlüssel erzeugen* (eigener Zweitfaktor nötig). Die Teile
  erscheinen genau einmal – zum Kopieren, als Datei, zum Drucken und als
  QR-Code. Im Protokoll stehen nur ihre Kennungen.
- **Konsole:** `sudo rimperio-hostd bao-recovery setup --scheme 2of3`.

Entsperren, wenn der Host es nicht allein schafft (TPM getauscht, Mainboard
neu, PCR geändert):

- **Oberfläche** (wenn das Backend läuft): dieselbe Karte zeigt die Felder für
  die Teile.
- **Konsole:** `sudo rimperio-hostd bao-unseal` fragt die Teile ab (ohne Echo;
  Leerzeichen und Bindestriche sind egal).

Danach bindet der Host die eingegebenen Teile neu an seinen TPM – der nächste
Start entsperrt wieder allein. Ein Teil eines anderen Servers oder mit
Tippfehler wird erkannt, bevor OpenBao den Versuch zählt.

**Teile ablegen (ab 0.60).** Nach dem Erzeugen bietet die Oberfläche je Teil
einen Ort an; jeder Teil wird dort abgelegt, **zurückgelesen und Byte für
Byte verglichen**, erst dann gilt er als abgelegt. Der Host-Helfer merkt sich
nur den Ort (`bao-recovery status` → `stored`), nie den Teil.

| Ort | Wie | Verschlüsselt |
|---|---|---|
| Backup-Ort (SharePoint, OneDrive, Google Drive, Dropbox, S3, SMB, SFTP, WebDAV, HiDrive, FTP) | mit dem gespeicherten Zugang des Orts, Ordner `rimperio-recovery/` | wahlweise |
| privates GitHub-Repository | Token mit *Contents: write*, nur für diesen Aufruf; öffentliche Repositories werden abgelehnt | immer |
| rclone-Ziel | Abschnitt aus `rclone.conf`, nur für diesen Aufruf (Optionen, die Programme starten, und lokale Ziele werden abgelehnt) | wahlweise |
| selbst | Ausdruck, Datei, QR-Code, Person – nur der Vermerk, wo | – |

Verschlüsselt wird im Format von `openssl` – entschlüsseln geht auf jedem
Rechner ohne RIMPERIO:

```bash
openssl enc -d -aes-256-cbc -pbkdf2 -iter 600000 -md sha256 -a -in <server>-openbao-teil-<kennung>.txt.enc
```

Die Passphrase gehört nicht an denselben Ort wie der Teil. Keinen Ort zweimal
nehmen: wer zwei Teile (bei 2 von 3) an einem Ort findet, kann OpenBao öffnen.

An der Konsole führt `sudo rimperio-hostd bao-recovery assistant` durch
dasselbe ohne Cloud: Modell wählen, jeden Teil einzeln zeigen (mit QR-Code,
wenn `qrencode` installiert ist), zur Kontrolle neu eingeben lassen und den Ort
vermerken.

**Entsperr-Seite (ab 0.60).** Nutzt die Datenbank kurzlebige Konten aus
OpenBao, kann das Backend versiegelt nicht starten. Dann nimmt ein kleiner
Zwischenserver auf seinem Port nur den Wiederherstellungsschlüssel an
(`/api/sealed`); die Anmeldeseite zeigt dafür die Felder. Eine Anmeldung gibt
es dort nicht – ohne Datenbank keine Konten; die Teile sind der Ausweis. Der
Host-Helfer prüft ihre Kennung, bevor OpenBao einen Versuch zählt, und mehr als
10 Versuche je Minute und Absender gehen nicht. Nach dem Entsperren startet
RIMPERIO von selbst.

**Meldung.** Kann der Host OpenBao nicht allein entsperren, meldet RIMPERIO das
über alle eingerichteten Wege (Mail, Telegram, Webhook, App; Ereignis
*OpenBao versiegelt*) – auch ohne Datenbank, aus `alerts.json`.

**Im Cluster** hat jeder Knoten seine eigene Ablage (eigener TPM). Den
Wiederherstellungsschlüssel erzeugt der Knoten, auf dem OpenBao führt; er gilt
für beide. Der Standby holt die neuen Teile des Hosts alle 15 Minuten nach.

```bash
sudo rimperio-hostd bao-seal status                 # wo der Schlüssel liegt, letztes Entsperren
sudo rimperio-hostd bao-seal bind [--pcrs 7|none]   # neu verschlüsseln / an PCRs binden
sudo rimperio-hostd bao-recovery setup --scheme 2of3
sudo rimperio-hostd bao-recovery status
sudo rimperio-hostd bao-recovery assistant         # geführt an der Konsole
sudo rimperio-hostd bao-recovery mark --id <kennung> --place "Tresor Büro"
sudo rimperio-hostd bao-unseal                      # mit dem Wiederherstellungsschlüssel
```

Auf dem ISO gibt es dafür zwei kurze Wege: `sudo rimperio-appliance recovery`
(Assistent) und `sudo rimperio-appliance unseal`. Am Ende der Einrichtung an der
Konsole bietet der Assistent den Wiederherstellungsschlüssel gleich an, und
`/etc/issue` meldet, wenn der Tresor versiegelt ist oder noch keiner da ist.

## Der ganze Tresor in der Sicherung (ab 0.61)

Bis 0.60 nahm die Sicherung nur die Zugangsdaten aus OpenBao mit. Ab 0.61
steckt mit dem Bereich **Einstellungen** auch der ganze Tresor darin
(`openbao/vault.json` im verschlüsselten Payload): ein Raft-Snapshot vom
Host-Helfer (`bao.snapshot`) mit allem, was OpenBao hält – Zugangsdaten,
Zertifizierungsstellen, SSH-CA, Datenbank-Rollen, Richtlinien.

**Wer ihn öffnen kann.** Der Snapshot ist mit dem Root-Schlüssel des Tresors
verschlüsselt. Dazu legt der Helfer sein eigenes Token in eine Box
(AES-256-GCM), deren Schlüssel aus dem Root-Schlüssel abgeleitet ist
(HKDF-SHA256). Beides öffnen nur die Teile des **Wiederherstellungsschlüssels,
der beim Sichern galt** – das Passwort der Sicherung allein reicht nicht. Ohne
Wiederherstellungsschlüssel (und im Cluster) gibt es den Snapshot nicht; das
Manifest nennt dann den Grund (`openbao_vault.reason`), die Zugangsdaten sind
wie seit 0.56 trotzdem dabei.

**Zurückspielen.** Im Dialog *Zurückspielen* „Auch den ganzen Tresor
zurückspielen“ wählen und die Teile eingeben, oder an der Konsole:

```bash
sudo rimperio-hostd bao-snapshot --out /root/tresor.json   # sichern (Einzelserver)
sudo rimperio-hostd bao-restore --bundle /root/tresor.json # zurück: fragt die Teile ab
```

Der Helfer prüft Kennung und Zusammenspiel der Teile, **bevor** er etwas
ändert. Dann spielt er den Snapshot ein, startet OpenBao neu (erst dann gilt
der zurückgespielte Schlüssel), entsperrt mit den Teilen, legt den Tresor neu
an den TPM, stellt die Datenbank-Engine auf diesen Server ein und holt ein
neues Zertifikat aus der zurückgespielten CA. Zum Schluss erzeugt er einen
**neuen** Wiederherstellungsschlüssel (gleiches Schema) und zeigt ihn genau
einmal – der aus der Sicherung gilt danach nicht mehr. Die bisherigen
Ablagen des Hosts liegen als `openbao.json.alt-<Zeit>` daneben.

Das Backend meldet sich danach neu an, verwirft sein Zertifikat (andere CA)
und holt neue Datenbank-Konten; die alten laufen in PostgreSQL aus. Ein
JWT-Geheimnis aus dem Tresor gilt ab dem nächsten Start – dann ist eine neue
Anmeldung nötig.

Nur am **Einzelserver**: im Cluster erst auflösen, zurückspielen, neu
verbinden.

## Ausfall und Rückfall

- **OpenBao ist kurz weg** (Neustart, Update): das Backend meldet sich neu an,
  der Helfer entsperrt. Einstellungen, die gerade nicht lesbar sind, zeigt die
  Oberfläche als *[OpenBao nicht erreichbar]*; wer in der Zeit speichert,
  löscht das Geheimnis **nicht** – es bleibt in OpenBao stehen.
- **Kein OpenBao** (Docker Desktop ohne Helfer, zweite Instanz auf einem
  Server, Cluster vor 0.57): das Backend verschlüsselt wie bisher selbst
  (`sb1:`, Schlüssel unter `<Installation>/secrets/secret_key`). Kommt OpenBao später, zieht es
  um.
- **Volume `bao_data` verloren**: der Helfer legt einen neuen Tresor an und
  schiebt den alten Schlüssel nach `openbao.json.alt-<Zeit>`. Ab 0.61 kommt der
  ganze Tresor mit dem Wiederherstellungsschlüssel aus der Sicherung zurück
  (siehe oben). Ab 0.56 holt das
  Zurückspielen einer Sicherung (Einstellungen, *NAS, Backup & Zugangsdaten*)
  die Zugangsdaten wieder in den neuen Tresor – siehe
  [Sicherung](../backup/README.md#geheimnisse-aus-openbao-ab-056). Ältere
  Sicherungen tragen nur die Verweise; das Ergebnis nennt dann, was neu
  einzugeben ist.
- **OpenBao länger weg**: Das Zertifikat des Backends gilt bis zu 24 h weiter;
  danach gehen beim Host-Helfer nur noch die Aktionen, mit denen er OpenBao
  wieder öffnet. Ein neues Terminal-Zertifikat gibt es erst, wenn OpenBao
  wieder läuft. Notweg ohne OpenBao: `sudo rimperio-hostd mtls-reset` (Token
  gilt wieder).
- **TPM getauscht, Teile nicht lesbar**: Meldung über alle Wege, Entsperren
  mit dem Wiederherstellungsschlüssel (siehe oben), danach neu gebunden.
- **`openbao.json` verloren**: OpenBao lässt sich vom Host nicht mehr
  entsperren. Der Helfer bricht ab, statt neu zu initialisieren. Ab 0.59 hilft
  der Wiederherstellungsschlüssel – ohne ihn ist der Tresor verloren. Beim
  Entfernen des Helfers legt er eine Kopie unter
  `/root/rimperio-openbao-<Zeit>/` ab (die `.cred`-Dateien lassen sich nur auf
  diesem Server lesen).

## Grenzen (Stand 0.61)

- Der Schlüssel zum Entsperren ist an den TPM gebunden, ohne TPM nur an den
  Host-Schlüssel – root auf dem laufenden Server kommt weiter an beide.
  An Firmware und Bootloader (PCRs) bindet er nur auf Wunsch (`--pcrs 7`);
  vorab berechnete Werte für Update-Neustarts (`systemd-pcrlock`) kann das
  `systemd-creds` von Ubuntu 24.04 (systemd 255) noch nicht.
- Die Entsperr-Seite gibt es nur, solange der Backend-Container startet; läuft
  Docker nicht, bleibt die Konsole (`bao-unseal`).
- Wo ein Teil liegt, merkt sich der Host als Text. Ob er dort *noch* liegt (gelöscht,
  Zugang abgelaufen), prüft RIMPERIO später nicht von selbst.
- In der `.env` stehen noch die Startpasswörter der Zusatzdienste
  (Portainer, n8n, Open WebUI), das Startpasswort des Admins und der erste
  Sicherungsschlüssel – sie gelten nur bis zur ersten Anmeldung bzw. Änderung.
- Der Schlüssel der eigenen Verschlüsselung (`<Installation>/secrets/secret_key`)
  bleibt als Rückfall, solange es Installationen ohne OpenBao gibt.
- Das Token des Host-Helfers bleibt in `/etc/rimperio-hostd/token`
  (root:rimperio-ops) für den Rückfall (`mtls-reset`); das Backend hat keine
  Kopie mehr, und der Helfer nimmt es nicht mehr an.
- Wer **im Backend** Code ausführt, kann sich weiter ein Zertifikat holen – so
  wie vorher das Token lesen. mTLS ersetzt die Anmeldedatei, nicht die feste
  Aktionsliste des Helfers.
- Andere Server im Netz (ab 0.55): Härtung und SSH-CA über die Agents, je
  Rechner von Hand mit Bestätigung (*Rechner → Sicherheit → SSH-Härtung*), nicht
  automatisch für alle. Zertifikate für persönliche Konten auf diesen Rechnern
  stellt OpenBao noch nicht aus.
- Im **Cluster** liegen die Zugangsdaten ab 0.57 in OpenBao, ab 0.58 auch die
  Datenbank-Konten (siehe [Im Cluster](#im-cluster-ab-057)). Zwei Knoten haben
  keine Raft-Mehrheit – das Restrisiko bei einer Spaltung steht oben. Das
  Replikationspasswort bleibt als Datei (root-only), weil PostgreSQL es für die
  Replikation braucht.
- Das Relay-Passwort von Postfix (Zusatzdienst) steht weiter in dessen
  `settings.env`, weil der Postfix-Container es als Datei braucht.
- Den ganzen Tresor (ab 0.61) gibt es in der Sicherung nur am Einzelserver
  und nur, wenn ein Wiederherstellungsschlüssel eingerichtet ist. Wer den
  Wiederherstellungsschlüssel später neu erzeugt, braucht für ältere
  Sicherungen weiter den alten – RIMPERIO zeigt im Dialog, wie viele Teile
  und von wann.
- Das alte Datenbank-Konto des Backends bleibt nach dem Zurückspielen bis zu
  seinem Ablauf in PostgreSQL stehen (der zurückgespielte Tresor kennt es
  nicht und kann es nicht widerrufen).
