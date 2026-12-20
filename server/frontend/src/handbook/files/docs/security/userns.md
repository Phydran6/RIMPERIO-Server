# Container-Isolation: userns-remap

Seit **0.47** laufen die Container von RIMPERIO auf neuen Installationen mit
**User-Namespace-Remapping** (`userns-remap` von Docker). Damit ist **root in
einem Container auf dem Server kein root**, sondern ein gewöhnliches,
unbekanntes Konto – zum Beispiel UID 165536. Bricht jemand aus einem Container
aus (eine Lücke im Kernel oder in Docker), steht er auf dem Server ohne Rechte
da.

Das ergänzt den ersten Schritt ([Rechte des Servers](hostd.md)): dort verlor
das Backend seine Sonderrechte, hier verliert jeder Container sein root.

← [Dokumentation](../README.md)

## Was sich ändert

| Wer | ohne Remapping | mit Remapping (Versatz z. B. 165536) |
|-----|----------------|--------------------------------------|
| root in PostgreSQL, Caddy, Syslog … | UID 0 auf dem Server | UID 165536 |
| Backend (Konto 10020 im Container) | UID 10020 | UID 175556 |
| PostgreSQL (Konto 70) | UID 70 | UID 165606 |
| Socket Proxy (`docker-proxy`) | root, ohne Fähigkeiten | **unverändert** – er braucht den Docker-Socket |
| Einmal-Dienst `hostd-bootstrap` | privileged | **unverändert** (Übergang, ohne Netz) |

Nur diese zwei Dienste laufen im Namensraum des Servers (`userns_mode: host`).
Die CI (`scripts/security-check.py`) lässt das sonst bei keinem Dienst durch.

Den Versatz legt Docker beim ersten Start fest (Konto `dockremap`,
`/etc/subuid`). Anzeigen:

```bash
sudo bash /opt/rimperio/server/deploy/rimperio-userns.sh status
```

Im **Systemcheck** steht unter *Sicherheit* der Punkt **Container-Isolation**.

## Warum userns-remap und nicht rootless Docker

Beides war im Konzept vorgesehen. Rootless Docker (der Docker-Dienst selbst als
gewöhnlicher Benutzer) verliert bei veröffentlichten Ports die
**Absender-Adresse** – alle Syslog-Meldungen kämen scheinbar vom Server selbst.
Für einen Log-Server ist das ein Ausschlussgrund. Mit userns-remap bleibt das
Netz wie es ist (auch Port 514, 80 und 443 ohne Umweg), keepalived und der
Cluster bleiben Host-Dienste, und den Docker-Dienst erreichen weiterhin nur
root, der Host-Helfer und der Socket Proxy.

## Neue Installationen

- **ISO:** ab Werk an (`/etc/docker/daemon.json` mit `"userns-remap": "default"`).
- **`install.sh`:** an, wenn Docker noch leer ist (keine Container, keine
  Volumes). Ausschalten mit `--no-userns`.
- Läuft auf dem Docker schon etwas (eine andere Instanz, fremde Container),
  stellt der Installer **nicht** um – sonst wäre das Vorhandene hinter dem neuen
  Datenordner verschwunden. Er nennt dann den Befehl für später.

## Bestehende Installationen umstellen

Ein Update stellt **nicht** von selbst um. Die Umstellung übernimmt alle Daten:

```bash
sudo bash /opt/rimperio/server/deploy/rimperio-userns.sh enable /opt/rimperio
```

Was dabei passiert (dauert je nach Datenmenge ein bis einige Minuten,
RIMPERIO ist so lange aus):

1. Images sichern (`docker save`), Volumes des Stacks merken.
2. RIMPERIO anhalten, in `daemon.json` `userns-remap` eintragen, Docker neu starten.
3. Images laden, jedes Volume **kopieren** und die Besitzer um den Versatz
   verschieben.
4. Dateien auf dem Server, die Container lesen (`secrets/`, Portainer-Passwort,
   Cluster-Schlüssel), bekommen die passenden Besitzer.
5. RIMPERIO starten und warten, bis das Backend gesund ist.

Vorher prüft das Skript den freien Platz (Images und Volumes einmal
zusätzlich). Laufen auf demselben Docker **fremde Container**, bricht es ab –
sie wären danach nicht mehr zu sehen (`-y` stellt trotzdem um).

**Rückweg:** Die alten Volumes bleiben liegen. Zurück (mit allen Daten von
inzwischen):

```bash
sudo bash /opt/rimperio/server/deploy/rimperio-userns.sh disable /opt/rimperio
```

**Platz freigeben**, wenn alles läuft – löscht die Volumes von vor der letzten
Umstellung (nie die laufenden):

```bash
sudo bash /opt/rimperio/server/deploy/rimperio-userns.sh cleanup /opt/rimperio -y
```

### Cluster

Einen Knoten nach dem anderen umstellen und dazwischen `rimperio-cluster status`
prüfen – das Skript verlangt dafür `-y`. Das Cluster-Werkzeug setzt die Besitzer
seiner Dateien (PostgreSQL-Schlüssel, Tunnel-Schlüssel, Anfragen des Backends)
selbst passend zum Versatz.

## Wenn etwas nicht passt

| Meldung | Ursache | Abhilfe |
|---------|---------|---------|
| `entrypoint: secrets/... nicht lesbar` im Backend-Log | Besitzer passen nicht zum Versatz | `sudo bash server/deploy/rimperio-userns.sh fix-perms /opt/rimperio`, dann `docker compose up -d` |
| Docker startet nicht: „restricts access to the remapped root“ | ein Ordner über dem Docker-Datenordner hat kein `o+x` | `chmod o+x` auf die Ordner darüber (das Skript tut das selbst beim Umstellen) |
| Host-Helfer antwortet 401 | `daemon.json` geändert, aber Docker nicht neu gestartet | `sudo systemctl restart docker` |
| Alles kaputt nach dem Umstellen | – | `rimperio-userns.sh disable … -y` – die alten Volumes liegen noch da |

## Für Entwickler

- Der Versatz kommt aus dem laufenden Docker (`docker info`: Datenordner
  `<data-root>/<uid>.<gid>`), ohne Docker aus `daemon.json` und `/etc/subuid`.
  Der Host-Helfer liest ihn ebenso und lässt das Backend als `Versatz+10020` zu
  (`agent/internal/hostd/userns.go`).
- Neue Dateien auf dem Server, die ein Container lesen soll, gehören in
  `fix_perms` (`server/deploy/rimperio-userns.sh`) – Installer und Update rufen
  das vor jedem Start auf.
- Die Smoke-Tests laufen komplett mit Remapping und schalten am Ende einmal aus
  und wieder an (Logs und Schlüssel müssen erhalten bleiben).
