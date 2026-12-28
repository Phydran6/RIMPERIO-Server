# Compose-Varianten

Der Standard-Stack steht in [`../docker-compose.yml`](../../docker-compose.yml).
Hier liegen die Varianten, die man dazuschaltet.

← [Übersicht](../../README.md) · [Alle Dokumente](../../docs/README.md)

| Datei | Wofür |
|-------|-------|
| [`external-db.yml`](external-db.yml) | Daten auf einem eigenen Datenbankserver, RIMPERIO läuft nur als Anwendung |
| [`hardened.yml`](hardened.yml) | Seit 0.46 ohne Wirkung (der Standard ist gehärtet) – bleibt für alte `COMPOSE_FILE`-Einträge |
| [`privileged.yml`](privileged.yml) | **Nur Notfall, nur 0.46.x:** das Backend wieder mit allen Rechten wie vor 0.46 |
| [`cluster.yml`](cluster.yml) | Zwei-Knoten-Cluster (legt `rimperio-cluster` an) |
| [`optional.yml`](optional.yml) | Portainer, n8n, Open WebUI, Postfix — je hinter einem Profil |
| [`rimperio-userns.sh`](rimperio-userns.sh) | Docker auf `userns-remap` umstellen und zurück, mit Datenübernahme ([Container-Isolation](../../docs/security/userns.md)) |

## Verwendung

Externe Datenbank:

```bash
docker compose -f docker-compose.yml -f server/deploy/external-db.yml up -d
```

Mit Zusatzdiensten (hier Portainer):

```bash
docker compose -f docker-compose.yml -f server/deploy/optional.yml --profile portainer up -d
```

Nur einzelne Module (hier RMM und LogM) — in die `.env`, siehe [Module](../../docs/install/modules.md):

```
RIMPERIO_MODULES=rmm,logs
```

Dauerhaft, ohne jedes Mal beide Dateien zu nennen — in die `.env`:

```
COMPOSE_FILE=docker-compose.yml:server/deploy/optional.yml
COMPOSE_PROFILES=portainer,n8n
```

Genau das schreibt der Installer, wenn man dort Zusatzdienste auswählt, und die
Oberfläche unter *RIMPERIO-Server → Zusatzdienste*.

## Externe Datenbank

In der `.env` entweder `DATABASE_URL` oder die Einzelwerte
(`DB_HOST`, `DB_PORT`, …) setzen. Steht die Datenbank außerhalb des eigenen
Netzes, gehört `DB_SSLMODE=require` dazu — sonst laufen Zugangsdaten und Logs im
Klartext.

Das Schema einmalig anlegen:

```bash
psql "postgresql://user:pw@db.example.com:5432/rimperio" -f db/init.sql
```

Der mitgelieferte PostgreSQL-Container bleibt dabei stehen, das Volume
unangetastet — der Rückweg ist offen.

## Rechte (seit 0.46)

Der Standard-Stack ist gehärtet: das Backend läuft als eigenes Konto ohne
Fähigkeiten, schreibgeschützt, ohne Docker-Socket. Docker erreicht es nur über
den Socket Proxy (`docker-proxy`: lesen, start/stop/restart), den Host nur über
den Host-Helfer `rimperio-hostd` mit festen Aktionen. Einzelheiten:
[Rechte des Servers](../../docs/security/hostd.md).

`hardened.yml` tut darum nichts mehr und bleibt nur, damit ältere
`COMPOSE_FILE`-Einträge gültig bleiben.

**Notfall:** `privileged.yml` gibt dem Backend für die 0.46.x die alten Rechte
zurück (privileged, pid: host, root, alte Konsole):

```
COMPOSE_FILE=docker-compose.yml:server/deploy/privileged.yml
```

Der Systemcheck warnt, solange es aktiv ist; das Overlay entfällt mit der
nächsten Version.

## userns-remap (seit 0.47)

Neue Installationen (ISO und `install.sh`) stellen Docker auf `userns-remap`:
root im Container ist auf dem Host ein unprivilegiertes Konto. Bestehende
Server stellt man mit

```
sudo bash server/deploy/rimperio-userns.sh status
sudo bash server/deploy/rimperio-userns.sh enable /opt/rimperio
```

um (Images und Volumes werden übernommen). Einzelheiten:
[Container-Isolation](../../docs/security/userns.md).

## Zusatzdienste

Siehe [Installation → Zusatzdienste](../../docs/install/README.md#zusatzdienste)
und [Integrationen](../../docs/integrations/README.md).
