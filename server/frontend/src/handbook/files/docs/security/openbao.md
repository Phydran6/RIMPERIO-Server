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

## Bedienung

*RIMPERIO-Server → Tresor* zeigt eine Karte **OpenBao (Tresor des Servers)**:
erreichbar, entsperrt, wie viele Zugänge und Einstellungen dort liegen, und ob
der Schlüssel auf dem Server liegt. **Jetzt nach OpenBao umziehen** zieht
sofort um, was noch lokal liegt (sonst macht das Backend es von selbst, sobald
OpenBao bereit ist).

Auf dem Server, als root:

```bash
/usr/local/lib/rimperio/rimperio-hostd bao-status   # Stand, nie Geheimnisse
/usr/local/lib/rimperio/rimperio-hostd bao-setup    # einrichten / entsperren
```

`install.sh` und jedes Update führen `bao-setup` von selbst aus.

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

## Grenzen (Stand 0.52)

- Der Schlüssel zum Entsperren liegt noch als Datei beim Helfer (root, 0600).
  Schritt 5 bindet ihn ans TPM und gibt dazu einen Wiederherstellungsschlüssel
  (aufgeteilt, etwa 2 von 3).
- Datenbank-Passwort und `JWT_SECRET` stehen noch in der `.env` – sie folgen
  mit 4b (kurzlebige Datenbank-Konten).
- Das Token des Host-Helfers wird mit 4c durch mTLS über die PKI von OpenBao
  ersetzt; dann wandert auch die SSH-CA des Terminals in OpenBao.
- Im **Cluster** nutzt das Backend bis 4d die eigene Verschlüsselung (zwei
  Knoten haben für Raft kein Quorum).
- Das Relay-Passwort von Postfix (Zusatzdienst) steht weiter in dessen
  `settings.env`, weil der Postfix-Container es als Datei braucht.
