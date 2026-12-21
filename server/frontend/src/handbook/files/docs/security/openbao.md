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
   /etc/rimperio-hostd/openbao.json  (root, 0600)
```

1. **OpenBao** läuft als eigener Container: als Benutzer `openbao`, Dateisystem
   schreibgeschützt, ohne Capabilities, im eigenen Netz `vault`, in dem nur
   Backend und OpenBao hängen. Der Port ist nur auf `127.0.0.1` veröffentlicht
   – für den Host-Helfer. Speicher: Raft im Volume `bao_data`.
2. Der **Host-Helfer** (`rimperio-hostd`) richtet OpenBao beim ersten Mal ein
   (`bao-setup`): initialisieren, entsperren, KV-Speicher `rimperio/`,
   AppRole `backend`, Richtlinien. Danach wird das **Root-Token widerrufen**.
   Der Schlüssel zum Entsperren und ein eigenes Token des Helfers liegen in
   `/etc/rimperio-hostd/openbao.json` – nur für root lesbar.
3. Das **Backend** hat keinen Schlüssel auf Platte. Es fragt den Helfer
   (`bao.login`); der entsperrt OpenBao bei Bedarf (etwa nach einem Neustart)
   und gibt eine **eingepackte, einmal nutzbare** Secret-ID zurück
   (Response-Wrapping, 2 Minuten). Damit meldet sich das Backend per AppRole
   an; das Token hält es nur im Speicher und verlängert es alle 20 Minuten.

### Wer darf was

| Konto | darf | darf nicht |
|-------|------|------------|
| Backend (`rimperio-backend`) | `rimperio/data/*` lesen und schreiben | OpenBao verwalten (`sys/*`), andere Rollen, Richtlinien |
| Host-Helfer (`rimperio-hostd`) | entsperren, einrichten (Mounts, AppRole, Richtlinien) | **Geheimnisse lesen** (`rimperio/data/*` ist ausdrücklich gesperrt) |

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
`DB_HOST`), im Cluster und mit `RIMPERIO_DB_DYNAMIC=off` in der `.env`.

**Zurück zum festen Passwort** (Notfall, vor dem Einrichten eines Clusters,
Umzug auf eine externe Datenbank):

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

## Ausfall und Rückfall

- **OpenBao ist kurz weg** (Neustart, Update): das Backend meldet sich neu an,
  der Helfer entsperrt. Einstellungen, die gerade nicht lesbar sind, zeigt die
  Oberfläche als *[OpenBao nicht erreichbar]*; wer in der Zeit speichert,
  löscht das Geheimnis **nicht** – es bleibt in OpenBao stehen.
- **Kein OpenBao** (Docker Desktop ohne Helfer, zweite Instanz auf einem
  Server, Cluster bis 4d): das Backend verschlüsselt wie bisher selbst
  (`sb1:`, Schlüssel unter `<Installation>/secrets/secret_key`). Kommt OpenBao später, zieht es
  um.
- **Volume `bao_data` verloren**: der Helfer legt einen neuen Tresor an und
  schiebt den alten Schlüssel nach `openbao.json.alt-<Zeit>`. Die Geheimnisse
  sind dann weg und müssen neu eingegeben werden – darum gehört `bao_data` in
  die Sicherung.
- **`openbao.json` verloren**: OpenBao lässt sich nicht mehr entsperren. Der
  Helfer bricht ab, statt neu zu initialisieren. Ab Schritt 5 gibt es dafür den
  Wiederherstellungsschlüssel; bis dahin bitte `openbao.json` sichern (beim
  Entfernen des Helfers legt er eine Kopie unter `/root/rimperio-openbao-<Zeit>.json` ab).

## Grenzen (Stand 0.53)

- Der Schlüssel zum Entsperren liegt noch als Datei beim Helfer (root, 0600).
  Schritt 5 bindet ihn ans TPM und gibt dazu einen Wiederherstellungsschlüssel
  (aufgeteilt, etwa 2 von 3).
- In der `.env` stehen noch die Startpasswörter der Zusatzdienste
  (Portainer, n8n, Open WebUI), das Startpasswort des Admins und der erste
  Sicherungsschlüssel – sie gelten nur bis zur ersten Anmeldung bzw. Änderung.
- Der Schlüssel der eigenen Verschlüsselung (`<Installation>/secrets/secret_key`)
  bleibt als Rückfall, solange es Installationen ohne OpenBao gibt.
- Das Token des Host-Helfers wird mit 4c durch mTLS über die PKI von OpenBao
  ersetzt; dann wandert auch die SSH-CA des Terminals in OpenBao.
- Im **Cluster** nutzen Backend und Datenbank bis 4d die eigene
  Verschlüsselung und das feste Passwort (zwei Knoten haben für Raft kein
  Quorum).
- Das Relay-Passwort von Postfix (Zusatzdienst) steht weiter in dessen
  `settings.env`, weil der Postfix-Container es als Datei braucht.
