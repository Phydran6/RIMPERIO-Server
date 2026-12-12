# Cluster – zwei Knoten, eine Cluster-IP

RIMPERIO lässt sich auf **zwei Knoten** (z. B. zwei VMs) betreiben. Mehr braucht es nicht:
eine zweite VM mit RIMPERIO, sonst nichts – kein dritter Rechner, kein externer Loadbalancer,
keine gemeinsame Platte.

← [Zur Haupt-README](../../README.md)

- [Was dabei herauskommt](#was-dabei-herauskommt)
- [Voraussetzungen – **zu Beginn: beide VMs im selben Netz**](#voraussetzungen)
- [Geplant: getrennte Netze und Rechenzentren](#geplant-getrennte-netze-und-rechenzentren)
- [Einrichten](#einrichten)
- [Active-Passive oder Active-Active](#active-passive-oder-active-active)
- [Netzwerkkarten: eine für alles oder eine je Aufgabe](#netzwerkkarten-eine-für-alles-oder-eine-je-aufgabe)
- [Abgleich: automatisch oder von Hand](#abgleich-automatisch-oder-von-hand)
- [Wann übernimmt der Backup-Knoten?](#wann-übernimmt-der-backup-knoten)
- [Die Meldung bei einer Übernahme](#die-meldung-bei-einer-übernahme)
- [Sicherheit](#sicherheit)
- [Befehle](#befehle)
- [Updates](#updates)
- [Grenzen, die man kennen sollte](#grenzen-die-man-kennen-sollte)
- [Fehlersuche](#fehlersuche)

---

## Was dabei herauskommt

```
                       Clients, Agents, Geräte
                                 │
                     Cluster-IP (VIP) 192.168.10.10
                                 │  keepalived (VRRP) hält sie auf genau EINEM Knoten
              ┌──────────────────┴──────────────────┐
   Knoten 1  192.168.10.11               Knoten 2  192.168.10.12
   ┌──────────────────────────┐          ┌──────────────────────────┐
   │ HAProxy  (auf der VIP)   │──────────▶ Caddy :80/:443           │
   │   entscheidet, wohin     │          │                          │
   │ Caddy :80/:443  ◀────────┤          │ Backend   Frontend       │
   │ Backend   Frontend       │          │ PostgreSQL (Standby)     │
   │ PostgreSQL (Primary) ────┼── SSH ───▶ folgt live (Replikation) │
   └──────────────────────────┘          └──────────────────────────┘
          rimperio-cluster (Hostdienst) ◀── SSH ──▶ rimperio-cluster
```

- **Eine Cluster-IP.** Clients, Agents und Geräte sprechen die Cluster-IP an. Sie liegt immer
  auf genau einem Knoten; fällt der aus, wandert sie in wenigen Sekunden zum anderen.
- **Der Loadbalancer entscheidet.** Auf der Cluster-IP lauscht HAProxy und verteilt auf die
  beiden Knoten – nur auf die, deren Prüfung grün ist.
- **Beide Knoten bleiben über ihre eigene IP erreichbar** (`https://192.168.10.11`,
  `https://192.168.10.12`) – zum Nachsehen, für Wartung, falls die Cluster-IP gestört ist.
  Die Oberfläche funktioniert über jede der drei Adressen gleich.
- **Syslog (Port 514)** an die Cluster-IP landet beim Knoten, der sie gerade hält, und wird von
  dort in die gemeinsame Datenbank geschrieben – Geräte brauchen nur die Cluster-IP.
- **Die Datenbank wird live gespiegelt** (PostgreSQL-Streaming-Replikation). Es gibt immer
  genau einen Primary (den *Leader*), der andere folgt als Standby.
- **Einstellungen werden abgeglichen** – automatisch bei jeder erkannten Änderung oder von Hand.
- **Alles zwischen den Knoten läuft über SSH.** Replikation, Weitergabe von API-Aufrufen,
  Datei-Abgleich – ein einziger Kanal, verschlüsselt, mit festen Schlüsseln.
- **Übernimmt der Backup-Knoten, kommt genau eine Meldung** – nicht bei jedem Neustart, nicht
  im Minutentakt.

## Voraussetzungen

> **Zu Beginn müssen beide VMs im selben Netz liegen** (gleiches Subnetz, gleiches L2-Segment
> bzw. VLAN). Die Cluster-IP wird per VRRP/ARP von Knoten zu Knoten gereicht – das geht nur
> innerhalb eines Netzes. Der Assistent prüft das und lehnt eine Cluster-IP außerhalb des
> gemeinsamen Netzes ab.
>
> Der Plan ist, Knoten auch in **unterschiedlichen Netzen bzw. Rechenzentren** zu clustern –
> siehe [Geplant](#geplant-getrennte-netze-und-rechenzentren).

| Was | Bedarf |
|---|---|
| Rechner | zwei Linux-VMs (Debian/Ubuntu oder RHEL-Familie), jede mit RIMPERIO in **derselben Version** |
| Software | Docker mit Compose **≥ 2.24.4**; keepalived, HAProxy, OpenSSH, sudo, curl installiert der Assistent selbst |
| Adressen | je Knoten eine feste IPv4-Adresse, dazu **eine freie Adresse** im selben Netz als Cluster-IP |
| Zwischen den Knoten | **SSH** (Port 22 oder frei gewählt) und **VRRP** (IP-Protokoll 112, unicast) |
| Von den Clients | 80/443 auf Cluster-IP und Knoten-IPs |
| Für die Lastverteilung | Port **8099** auf den Knoten-IPs – dort antworten nur die zwei Prüfpfade `/api/health` und `/api/cluster/leader`, alles andere ist 404 |
| Zugangsdaten | das Datenbank-Passwort (`DB_PASSWORD` in der `.env`) muss aus **mindestens 20 Buchstaben/Ziffern** bestehen (Neuinstallationen erzeugen 32) |

Knoten 2 darf eine frische Installation sein – seine Daten werden beim Beitritt durch die des
Clusters ersetzt (der Assistent fragt vorher ausdrücklich).

## Geplant: getrennte Netze und Rechenzentren

Ziel ist, einen Knoten z. B. in einem Rechenzentrum und den zweiten in einem anderen zu
betreiben, mit dem Abgleich **übers Internet**.

- **Zwischen den Standorten braucht es dann nur SSH – Port 22** (oder den gewählten SSH-Port).
  Alles, was die Knoten miteinander austauschen (Replikation, Abgleich, Steuerung, API), läuft
  bereits heute durch diese eine Verbindung. Kein offener Datenbank-Port, kein VPN nötig.
- **Adressen als IP oder Hostname:** Der Partner wird schon jetzt wahlweise per IP oder per
  DNS-Name eingetragen (`rmm-b.example.de`). Die Identität hängt nicht am Namen, sondern am
  fest hinterlegten SSH-Host-Schlüssel – ändert sich die IP hinter dem Namen, läuft der
  Abgleich weiter; meldet sich ein fremder Rechner, wird er abgelehnt.
- **Was sich ändert, ist die Cluster-IP:** Über getrennte Netze kann keine gemeinsame IP per
  VRRP wandern. Dafür sind zwei Wege vorgesehen: **DNS-Failover** (der öffentliche Name zeigt
  auf den aktiven Knoten, kurze TTL) oder eine **Floating-IP des Providers**, die das Werkzeug
  per API umhängt. Beides ist noch nicht eingebaut – deshalb gilt vorerst „selbe Netz“.

## Einrichten

Auf **beiden** Rechnern ist RIMPERIO installiert (gleiche Version). Dann:

**Knoten 1** – der Rechner, dessen Daten gelten sollen:

```bash
sudo bash /opt/rimperio/server/setup.sh        # Menüpunkt  c) Cluster einrichten
#   oder direkt:
sudo bash /opt/rimperio/server/cluster/rimperio-cluster.sh setup
```

1) *Neuen Cluster anlegen*. Der Assistent fragt Name, Betriebsart, Netzwerkkarten, Cluster-IP,
Abgleich-Modus und SSH-Port ab, zeigt eine Zusammenfassung und richtet erst nach „ja“ ein.
Am Ende stehen da:

- ein **Beitrittscode** (32 Zeichen, gilt 2 Stunden, nur einmal),
- der **Fingerabdruck des SSH-Host-Schlüssels** von Knoten 1.

**Knoten 2:** derselbe Aufruf, dann 2) *Einem Cluster beitreten*. Abgefragt werden Adresse von
Knoten 1 (IP oder DNS-Name), dessen SSH-Port, der Beitrittscode – und **einmalig** ein Konto mit
sudo auf Knoten 1. Darüber wird nur der Beitritt angemeldet; der Fingerabdruck wird angezeigt
und muss mit dem auf Knoten 1 übereinstimmen. Danach läuft alles nur noch über das eigene
Cluster-Konto.

Knoten 2 holt sich die Datenbank (vollständige Kopie), die gemeinsamen Einstellungen und
Zertifikate und startet als Standby. In der Oberfläche steht der Zustand unter
**RIMPERIO-Server → Cluster**.

## Active-Passive oder Active-Active

| | Active-Passive *(empfohlen)* | Active-Active |
|---|---|---|
| Wer bedient Anfragen auf der Cluster-IP? | ein Knoten; der andere ist Reserve | beide; jeder Client bleibt bei „seinem“ Knoten (Quell-IP) |
| Wofür | maximale Stabilität | Last verteilen (TLS, Oberfläche, Log-Annahme) |
| Datenbank | in beiden Fällen ein Primary, ein Standby | |

Auch bei Active-Active gilt: **Alles, was schreibt oder Zustand im Speicher hält** (Anmeldung,
Fernwartungs-Tunnel, Terminal, Warteschlangen der Agents), wird von Caddy zum **Leader**
weitergereicht. Nur die Log-Annahme (`/api/agents/ingest`) und die Lebenszeichen bleiben auf
dem Knoten, der die Anfrage bekommt. So sieht jeder Benutzer dasselbe, egal über welchen
Knoten er kommt – auch über die eigene IP eines Knotens.

## Netzwerkkarten: eine für alles oder eine je Aufgabe

Der Assistent fragt, wie die Aufgaben auf die Netzwerkkarten verteilt werden:

1. **Eine NIC für alles** – Zugriff, Cluster-IP und Abgleich laufen über dieselbe Karte.
2. **Eine NIC je Aufgabe** (Appliance-Betrieb) – Zugriff/Internet und Cluster-IP auf der einen,
   der **Cluster-Sync** (SSH zwischen den Knoten) auf einer eigenen, z. B. einem Direktkabel,
   einem eigenen VLAN oder einem reduzierten Interface ohne Internet.

Bei 2. läuft VRRP trotzdem über die Zugriffs-NIC – dort liegt die Cluster-IP, und nur so kann
sie nie auf beiden Knoten gleichzeitig im Netz stehen. Fällt nur das Sync-Kabel aus, übernimmt
deshalb niemand vorschnell (siehe unten).

## Abgleich: automatisch oder von Hand

Die **Datenbank** wird immer sofort repliziert – Geräte, Logs, Benutzer, Einstellungen aus der
Oberfläche sind auf beiden Knoten sofort gleich. Der **Abgleich** betrifft, was in Dateien liegt:

| Bereich | Inhalt |
|---|---|
| `env` | gemeinsame Werte der `.env` (Passwörter, Schlüssel, Domain …) |
| `secrets` | `<install>/secrets` (Schlüssel für lokale Geheimnisse) |
| `data` | `<install>/data` (Zusatzdienste) |
| `appdata` | Branding (`branding_config.json`, `assets/`) |
| `caddycerts` | eigenes Zertifikat (`custom.crt`/`.key`) |
| `caddydata` | Zertifikate und interne CA von Caddy (Let's Encrypt, `tls internal`) |

- **Automatisch** (Standard): Jede erkannte Änderung geht sofort zum Partner, spätestens alle
  5 Minuten wird nachgesehen.
- **Von Hand:** Änderungen bleiben liegen, bis jemand **„Jetzt abgleichen“** drückt
  (Oberfläche) oder `rimperio-cluster sync` aufruft. Die Oberfläche zeigt, wie viele Dateien
  warten.
- Umgestellt wird in der Oberfläche (**RIMPERIO-Server → Cluster**) oder mit
  `rimperio-cluster sync-mode auto|manual` – immer für beide Knoten.
- **Beide Richtungen:** Was auf einem Knoten geändert wurde, geht zum anderen. Wurde dieselbe
  Datei auf beiden Seiten geändert, gewinnt die neuere; die ältere wird nicht gelöscht, sondern
  30 Tage unter `/var/lib/rimperio-cluster/sync/conflicts/` aufbewahrt.
- **Nie abgeglichen** werden Werte, die zum einzelnen Knoten gehören: `PUBLISH_IP`,
  `CLUSTER_*`, `RIMPERIO_CLUSTER*`, `COMPOSE_FILE`, `POSTGRES_VERSION`, `DB_HOST_PORT`,
  `DB_BIND`, `HTTP_PORT`, `HTTPS_PORT`, `POSTFIX_HOSTNAME`, `RIMPERIO_INSTALL_DIR`,
  `RIMPERIO_ADMIN_INITIAL_PASSWORD`.
- Übertragen werden nur Dateien aus diesen festen Bereichen, als Paket mit Prüfsumme, höchstens
  64 MiB; Pfade außerhalb oder mit seltsamen Zeichen werden abgelehnt.

## Wann übernimmt der Backup-Knoten?

Grundsatz: **Die Datenbank wechselt nur, wenn der Primary wirklich weg ist** – nicht schon,
wenn nur die Cluster-IP wandert. Und: **Lieber einen Moment warten als zwei Primaries.**

| Lage | Was passiert |
|---|---|
| Partner antwortet weder per SSH noch auf Ping, dieser Knoten hält die Cluster-IP und erreicht das Gateway | Übernahme nach **10 s** |
| Partner antwortet auf Ping, aber nicht per SSH | Übernahme erst nach **45 s** |
| Partner erreichbar, aber seine Datenbank läuft nicht | nach **90 s**: Partner abschotten, dann übernehmen |
| Dieser Knoten erreicht weder Gateway noch Partner (er ist selbst abgeschnitten) | er schottet **sich selbst** ab (nach 4 s, also bevor der Partner übernimmt) |
| Primary sieht den Partner 30 s nicht, der Partner hält aber die Cluster-IP | Primary schottet sich ab (bevor der Partner nach 45 s übernimmt) |
| Ein Knoten startet neu (Stromausfall, Reboot) | seine Datenbank startet **abgeschottet** und wartet, bis klar ist, wer Primary ist |
| Der alte Primary kommt zurück | er baut sich vom neuen Primary neu auf (erst `pg_rewind`, sonst vollständig) und wird Standby |
| Beide kommen gleichzeitig hoch | Primary wird, wer die neueren Daten hat; bei Gleichstand der Inhaber der Cluster-IP, sonst Knoten 1 |
| Nach einer Netztrennung sind beide Primary | es bleibt, wer die Cluster-IP hält (sonst neuere Daten, sonst Knoten 1); der andere baut sich neu auf |

Diese Regeln sind eine reine Funktion im Werkzeug und mit
[`server/cluster/tests/test_decide.sh`](../../server/cluster/tests/test_decide.sh) getestet –
einschließlich der Prüfung, dass in **keiner** Kombination beide Knoten zugleich Primary werden.

Während einer Übernahme warten Anfragen an die API bis zu 20 Sekunden auf den neuen Leader,
statt sofort mit einem Fehler abzubrechen.

## Die Meldung bei einer Übernahme

Wird der Backup-Knoten aktiv, geht **eine** Meldung raus (Ereignis „Cluster: Backup übernimmt“
unter *Benachrichtigungen*, dazu ein Eintrag im Systemtagebuch):

> Der Backup-Knoten rmm-b hat übernommen und ist jetzt aktiv (vorher rmm-a). Grund: Partner ausgefallen.

- Jede Übernahme wird **genau einmal** gemeldet – gemerkt wird das in der (replizierten)
  Datenbank, also auch über Neustarts und Rück-Übernahmen hinweg.
- Ein Knoten, der nach einem Neustart einfach als Primary weitermacht, ist keine Übernahme.
- Flattert es (mehrere Wechsel kurz hintereinander), kommt **höchstens eine Meldung je
  30 Minuten**; weitere Wechsel stehen nur im Systemtagebuch.

## Sicherheit

- **SSH als einziger Kanal.** Die Datenbank lauscht nur auf `127.0.0.1` des eigenen Hosts; der
  Partner erreicht sie ausschließlich durch einen SSH-Tunnel. Kein offener DB-Port im Netz.
- **Eigenes Konto `rimperio-cluster`:** kein Passwort, kein Terminal, nur Schlüssel (`ed25519`).
  sshd erlaubt diesem Konto nur Schlüssel-Anmeldung und nur Tunnel zu genau zwei Zielen
  (`PermitOpen`: Datenbank- und API-Port auf `127.0.0.1`).
- **Zwei Schlüssel je Knoten, jeder darf nur seins:**
  - *Steuerschlüssel* – führt zwangsweise `rimperio-cluster _ssh` aus, das nur eine feste Liste
    von Befehlen kennt (Zustand, Abgleich, Abschotten …), keine Weiterleitung.
  - *Tunnelschlüssel* – darf nur die zwei Tunnel öffnen, keinen Befehl (`command="/bin/false"`).
    Er liegt für den Tunnel-Container lesbar – deshalb ist er bewusst machtlos.
  - beide nur von den Adressen des Partners (`from=`).
- **Host-Schlüssel fest hinterlegt** (`StrictHostKeyChecking yes`, nur `ssh-ed25519`): Ein
  Rechner, der sich unter der Adresse des Partners meldet, aber einen anderen Schlüssel hat,
  wird abgelehnt – auch bei Hostnamen/DNS.
- **sudo nur für exakte Befehle:** Das Cluster-Konto darf per sudo ausschließlich
  `/usr/local/sbin/rimperio-cluster _remote <befehl>` für eine feste Liste von Befehlen
  ausführen. Das Werkzeug verweigert den Start, wenn sein Pfad nicht root gehört oder für
  andere beschreibbar ist.
- **Zugänge nie kürzer als 20 Zeichen, nur Buchstaben und Ziffern:** Beitrittscode (32),
  Replikationspasswort (48), Datenbank-Passwort (≥ 20). Passwörter stehen nie auf der
  Kommandozeile (Prozessliste), sondern kommen über Dateien (nur root) bzw. stdin.
- **Echte Client-IPs hinter dem Loadbalancer:** HAProxy reicht die Absenderadresse per
  PROXY-Protokoll weiter; Caddy nimmt das nur von den Knoten selbst an. Ein fremder Absender
  kann so keine Adresse vortäuschen (wichtig für Anmeldesperren und das Tagebuch).
- **Der Prüfport 8099** beantwortet nur `/api/health` und `/api/cluster/leader` (ja/nein).
- Der Datenbank-Umzug auf einen externen Server ist im Cluster gesperrt – er würde den Cluster
  stillschweigend auflösen.

## Befehle

Das Werkzeug liegt nach der Einrichtung als `/usr/local/sbin/rimperio-cluster` bereit:

| Befehl | Wirkung |
|---|---|
| `rimperio-cluster status` | Zustand beider Knoten |
| `rimperio-cluster events` | letzte Cluster-Ereignisse |
| `rimperio-cluster sync` | Einstellungen jetzt abgleichen (beide Richtungen) |
| `rimperio-cluster sync-mode auto\|manual` | Abgleich automatisch / von Hand (beide Knoten) |
| `rimperio-cluster switchover` | Primary **geplant** auf den anderen Knoten legen (Wartung) |
| `rimperio-cluster vip-move` | Cluster-IP für 60 s an den Partner abgeben |
| `rimperio-cluster rejoin` | diesen Knoten vom Partner neu aufbauen |
| `rimperio-cluster promote --force` | **Notfall:** diesen Knoten zum Primary machen (nur wenn der Partner sicher aus ist) |
| `rimperio-cluster join-code` | neuen Beitrittscode ausgeben (Knoten 1, solange kein Partner da ist) |
| `rimperio-cluster leave` | Cluster auf diesem Knoten auflösen |

Dienste: `rimperio-cluster.service` (entscheidet, gleicht ab), `rimperio-cluster-boot.service`
(schottet die Datenbank beim Hochfahren ab), `keepalived`, `haproxy`.
Protokolle: `journalctl -u rimperio-cluster -u keepalived -u haproxy`.

Umschalten und Neuaufbau gibt es bewusst nur auf der Kommandozeile – ein versehentlicher Klick
in der Oberfläche soll den Cluster nicht kippen können.

## Updates

Aktualisiert wird wie gewohnt auf **einem** Knoten (am besten dem Leader). Hat der Leader einen
neueren Stand, zieht der Standby **von selbst nach** – mit demselben Wartungsskript
(Sicherung, Rückfall). Abschalten: `AUTO_FOLLOW_UPDATE=no` in
`/etc/rimperio-cluster/cluster.conf`.

Ein Wechsel der **PostgreSQL-Hauptversion** (`POSTGRES_VERSION`) wird nicht abgeglichen und ist
im Cluster ein eigener Ablauf: Cluster auf Knoten 2 auflösen (`leave`), Knoten 1 aktualisieren,
Knoten 2 neu beitreten lassen.

## Grenzen, die man kennen sollte

- **Asynchrone Replikation:** Fällt der Primary hart aus, können die letzten Augenblicke vor dem
  Ausfall fehlen (typisch unter einer Sekunde). Dafür bremst ein langsamer Standby den Primary
  nie aus.
- **Zwei Knoten, kein Schiedsrichter:** Gegen eine Spaltung schützen Gateway-Prüfung,
  Selbst-Abschottung, Abschottung beim Start und die Regeln oben. Ein Restrisiko bleibt nur,
  wenn sich die beiden Knoten gegenseitig nicht sehen, beide aber das Gateway erreichen (etwa
  ein defekter Switch-Port zwischen ihnen). Danach baut sich einer automatisch neu auf;
  Schreibvorgänge auf ihm aus dieser Zeit gehen dabei verloren.
- Die Cluster-IP ist **IPv4**.
- Aufbewahrte Sicherungen (`backup_data`) bleiben je Knoten lokal.

## Fehlersuche

| Beobachtung | Ursache / Abhilfe |
|---|---|
| Oberfläche zeigt „Hostdienst hat sich nicht gemeldet“ | `systemctl status rimperio-cluster`, `journalctl -u rimperio-cluster` |
| Partner „antwortet nur auf Ping“ | SSH-Port/Firewall zwischen den Knoten, `AllowUsers` in `sshd_config` (muss `rimperio-cluster` enthalten) |
| Standby „empfängt gerade nicht“ | Tunnel-Container `*-app-cluster-peer` (`docker logs`), nach 90 s baut er sich selbst neu auf |
| Datenbank „abgeschottet (wartet auf Freigabe)“ | normal nach einem Neustart, bis der Partner gesehen wurde; sonst `rimperio-cluster status` |
| Cluster-IP liegt nirgends | `journalctl -u keepalived`; die Prüfziele (Gateway) erreichbar? |
| HAProxy markiert Knoten als down | `curl http://<knoten-ip>:8099/api/health` |
