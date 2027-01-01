# Cluster – zwei Knoten, eine Adresse

RIMPERIO lässt sich auf **zwei Knoten** (z. B. zwei VMs) betreiben. Mehr braucht es nicht:
eine zweite VM mit RIMPERIO, kein dritter Rechner (kein Witness), kein externer Loadbalancer,
keine gemeinsame Platte. **Knoten 1 ist immer der bevorzugte Primary, Knoten 2 der Hot Standby.**

← [Zur Haupt-README](../../README.md) · Konzept und Umsetzungsstand:
[ISO- und Cluster-Konzept](../concept/iso-cluster.md) · Appliance-ISO: [docs/install/iso.md](../install/iso.md)

- [Was dabei herauskommt](#was-dabei-herauskommt)
- [Netzmodus: gleiches Netz (VIP) oder getrennte Netze (DNS)](#netzmodus-gleiches-netz-vip-oder-getrennte-netze-dns)
- [Voraussetzungen](#voraussetzungen)
- [Einrichten: Beitrittsblock](#einrichten-beitrittsblock)
- [Active-Passive oder Active-Active](#active-passive-oder-active-active)
- [Netzwerkkarten: eine für alles oder eine je Aufgabe](#netzwerkkarten-eine-für-alles-oder-eine-je-aufgabe)
- [Abgleich: automatisch oder von Hand](#abgleich-automatisch-oder-von-hand)
- [Failover: wann übernimmt Knoten 2?](#failover-wann-übernimmt-knoten-2)
- [Failback: Rückkehr zu Knoten 1](#failback-rückkehr-zu-knoten-1)
- [Split-Brain: was mit Daten beider Seiten passiert](#split-brain-was-mit-daten-beider-seiten-passiert)
- [Zeit (NTP)](#zeit-ntp)
- [Agents: Cluster-Adresse und Knoten-Adressen](#agents-cluster-adresse-und-knoten-adressen)
- [Meldungen bei einem Rollenwechsel](#meldungen-bei-einem-rollenwechsel)
- [Knoten entfernen, Cluster auflösen](#knoten-entfernen-cluster-auflösen)
- [Updates (rollierend)](#updates-rollierend)
- [Sicherheit](#sicherheit)
- [Befehle](#befehle)
- [Grenzen, die man kennen sollte](#grenzen-die-man-kennen-sollte)
- [Fehlersuche](#fehlersuche)

---

## Was dabei herauskommt

```
                       Clients, Agents, Geräte
                                 │
         Netzmodus vip: Cluster-IP 192.168.10.10 (keepalived, VRRP)
         Netzmodus dns: rimperio.example.de → Adresse des aktiven Knotens
                                 │
              ┌──────────────────┴──────────────────┐
   Knoten 1  192.168.10.11               Knoten 2  192.168.10.12
   ┌──────────────────────────┐          ┌──────────────────────────┐
   │ HAProxy  (auf der VIP)   │──────────▶ Caddy :80/:443           │
   │ Caddy :80/:443  ◀────────┤          │ Backend   Frontend       │
   │ Backend   Frontend       │          │ PostgreSQL (Standby)     │
   │ PostgreSQL (Primary) ────┼── SSH ───▶ folgt live (Replikation) │
   └──────────────────────────┘          └──────────────────────────┘
          rimperio-cluster (Hostdienst) ◀── SSH ──▶ rimperio-cluster
```

- **Eine Adresse für alle.** Clients, Agents und Geräte sprechen die Cluster-Adresse an – je
  nach Netzmodus eine Cluster-IP oder einen DNS-Namen. Sie zeigt immer auf genau einen Knoten.
- **Beide Knoten bleiben über ihre eigene Adresse erreichbar** (`https://192.168.10.11`,
  `https://192.168.10.12`, empfohlen auch als `rimperio-n1/-n2.<domain>`) – zum Nachsehen, für
  Wartung, falls die Cluster-Adresse gestört ist.
- **Die Datenbank wird live gespiegelt** (PostgreSQL-Streaming-Replikation, Knoten 1 → Knoten 2).
  Es gibt immer genau einen Primary (den *Leader*).
- **Alles zwischen den Knoten läuft über SSH** – Replikation, Steuerung, Abgleich, Weitergabe
  von API-Aufrufen. Ein Kanal, ein Port (22 oder frei gewählt), auch übers Internet.
- **Jeder Rollenwechsel wird genau einmal gemeldet** – über alle eingerichteten Kanäle.

## Netzmodus: gleiches Netz (VIP) oder getrennte Netze (DNS)

Gewählt wird **beim Beitritt von Knoten 2**.

| | `vip` – gleiches Netz/VLAN | `dns` – getrennte Netze/Standorte |
|---|---|---|
| Cluster-Adresse | virtuelle IP über keepalived (VRRP unicast, Priorität Knoten 1) | DNS-A-Eintrag, den der aktive Knoten per API umsetzt (TTL Standard 60 s) |
| Umschaltzeit nach Erkennen | wenige Sekunden | TTL, also ca. 1–2 Minuten |
| Davor | HAProxy auf beiden Knoten, lauscht auf der VIP | kein HAProxy – jeder Knoten bedient seine eigene Adresse |
| Prüfziele „bin ich selbst noch im Netz?“ | Gateway | externe Ziele (Standard `1.1.1.1 9.9.9.9`) |
| Zwischen den Knoten | SSH + VRRP (IP-Protokoll 112) | nur SSH |

**DNS-Anbieter** (offener Punkt im Konzept – drei Wege eingebaut):

| Anbieter | Was gebraucht wird |
|---|---|
| `rfc2136` | eigener autoritativer DNS (BIND, PowerDNS, Knot …), TSIG-Schlüssel; per `nsupdate`, geprüft mit `dig` direkt am Server |
| `cloudflare` | Zonen-ID und API-Token mit Recht *Zone.DNS bearbeiten* |
| `script` | eigenes Skript `set NAME IP TTL` / `get NAME` – für jeden anderen Anbieter (Pi-hole, Provider-API …) |

Geheimnisse (TSIG, Token) liegen in `/etc/rimperio-cluster/dns.secret` (nur root) und werden
nie auf der Kommandozeile übergeben.

Im Modus `dns` ist der **DNS-Eintrag der Schiedsrichter**: Knoten 2 übernimmt nur, wenn er den
Eintrag erfolgreich auf sich setzen konnte; ein Primary, der seinen Partner nicht mehr sieht
und feststellt, dass der Eintrag auf den Partner zeigt, schottet sich sofort ab.

## Voraussetzungen

| Was | Bedarf |
|---|---|
| Rechner | zwei Linux-VMs mit je **4 GB RAM** (Debian/Ubuntu oder RHEL-Familie) – oder zwei Appliances aus dem [ISO](../install/iso.md) – mit RIMPERIO in **derselben Version** (abweichende Versionen lehnt der Beitritt ab). Größen: [Systemvoraussetzungen](../install/requirements.md#cluster-datenbankserver-geräte) |
| Software | Docker mit Compose **≥ 2.24.4**; keepalived, HAProxy, OpenSSH, sudo, curl, python3, systemd-timesyncd installiert das Werkzeug selbst |
| Zeit | **NTP ist Pflicht** – das Werkzeug schaltet die Zeitsynchronisierung ein |
| Adressen `vip` | je Knoten eine feste IPv4-Adresse, dazu **eine freie Adresse** im selben Netz als Cluster-IP |
| Adressen `dns` | je Knoten eine erreichbare (meist öffentliche) IPv4-Adresse, ein DNS-Name mit API-Zugang |
| Zwischen den Knoten | **SSH** (Port 22 oder frei gewählt); bei `vip` zusätzlich VRRP |
| Von den Clients | 80/443 auf Cluster-Adresse und Knoten-Adressen |
| Lastverteilung (`vip`) | Port **8099** auf den Knoten-IPs – nur `/api/health` und `/api/cluster/leader` |
| Zugangsdaten | Datenbank-Passwort (`DB_PASSWORD`) aus **mindestens 20 Buchstaben/Ziffern** |

Knoten 2 darf eine frische Installation sein – seine Daten werden beim Beitritt durch die des
Clusters ersetzt (das Werkzeug fragt vorher ausdrücklich).

## Einrichten: Beitrittsblock

**Knoten 1** – der Rechner, dessen Daten gelten:

```bash
sudo rimperio-cluster init         # oder: sudo bash /opt/rimperio/server/cluster/rimperio-cluster.sh init
```

Gefragt werden Name, Betriebsart, Netzwerkkarten, Abgleich-Modus, SSH-Port und die **Adresse,
unter der Knoten 2 diesen Knoten erreicht** (IP oder DNS-Name; bei getrennten Standorten die
öffentliche). Am Ende steht ein **Beitrittsblock** zum Kopieren:

```
-----BEGIN RIMPERIO JOIN-----
UklNUEVSSU8tSk9JTi0xOnsidiI6MSwiY2x1c3Rlcl9pZCI6...
-----END RIMPERIO JOIN-----
```

Er enthält Cluster-ID, Adresse und SSH-Port von Knoten 1, dessen **Host-Schlüssel** (wird fest
hinterlegt), die Version, einen **Beitrittscode mit 48 Zeichen** und einen **Einmal-SSH-Schlüssel**.
Gültig **eine Stunde, nur einmal**. Neuer Block: `rimperio-cluster join-code`.

**Knoten 2:**

```bash
sudo rimperio-cluster join
```

Block einfügen, dann **Netzmodus wählen**: `vip` (Cluster-IP, Präfix, VRRP-Kennung – geprüft,
dass sie im gemeinsamen Netz liegt) oder `dns` (Name, TTL, Anbieter, Adressen beider Knoten,
Prüfziele; die Zugangsdaten werden sofort mit einem Test-Update geprüft). Knoten 2 meldet sich
mit dem Einmal-Schlüssel an, die Versionen werden verglichen, danach holt er die Datenbank
(vollständige Kopie), die gemeinsamen Einstellungen und Zertifikate und startet als Standby.

In der Oberfläche steht der Zustand unter **RIMPERIO-Server → Cluster**. Auf der Appliance
fragt der Einrichtungsassistent, ob ein Cluster angelegt oder ihm beigetreten werden soll, und
startet danach `init` bzw. `join` auf der Konsole.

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
- Dateien werden per SSH abgeglichen (kein `lsyncd`): erkannte Änderungen gehen sofort raus,
  dazu ein Rundgang alle 5 Minuten.
- Übertragen werden nur Dateien aus diesen festen Bereichen, als Paket mit Prüfsumme, höchstens
  64 MiB; Pfade außerhalb oder mit seltsamen Zeichen werden abgelehnt.

## Failover: wann übernimmt Knoten 2?

Grundsatz: **Die Datenbank wechselt nur, wenn der Primary wirklich weg ist. Lieber einen Moment
warten als zwei Primaries.** Maßgeblich ist `FAILOVER_TIMEOUT` (Standard **60 s**, 20–600 s,
in `/etc/rimperio-cluster/cluster.conf`); alle anderen Fristen leiten sich daraus ab und
bleiben dadurch in der richtigen Reihenfolge.

| Lage | Was passiert (Standard 60 s) |
|---|---|
| Partner antwortet weder per SSH noch auf Ping; dieser Knoten hält die Cluster-IP (bzw. im Modus `dns`: konnte den Eintrag setzen) und erreicht Gateway/Prüfziele | Übernahme nach **60 s** |
| Partner antwortet auf Ping, aber nicht per SSH | Übernahme erst nach **75 s** |
| Partner erreichbar, aber seine Datenbank läuft nicht | nach **90 s**: Partner abschotten, dann übernehmen |
| Dieser Knoten erreicht weder Gateway/Prüfziele noch Partner (er ist selbst abgeschnitten) | er schottet **sich selbst** ab (nach 4 s) |
| Primary sieht den Partner **45 s** nicht, der Partner hält aber die Cluster-IP | Primary schottet sich ab – bevor der Partner nach 60 s übernimmt |
| Modus `dns`: Primary sieht den Partner nicht, der Eintrag zeigt auf den Partner | Primary schottet sich sofort ab |
| Ein Knoten startet neu | seine Datenbank startet **abgeschottet** und wartet, bis klar ist, wer Primary ist |
| Beide kommen gleichzeitig hoch | Primary wird, wer die neueren Daten hat; bei Gleichstand der Inhaber der Cluster-IP, sonst Knoten 1 |

Übernommen wird per `promote` der Datenbank. Die Regeln sind eine reine Funktion im Werkzeug und
mit [`server/cluster/tests/test_decide.sh`](../../server/cluster/tests/test_decide.sh) getestet –
einschließlich der Prüfung, dass in **keiner** Kombination beide Knoten zugleich Primary werden,
und dass die Fristen für 20, 45, 60, 120 und 600 s in der richtigen Reihenfolge bleiben.

## Failback: Rückkehr zu Knoten 1

Kommt Knoten 1 zurück, bleibt er zunächst **passiv**: er baut sich vom neuen Primary neu auf
(erst `pg_rewind`, sonst vollständige Kopie) und folgt als Standby. Läuft er **60 s** lang
sauber mit (Rückstand unter 16 MiB), holt er sich die Rolle geplant zurück (Switchover, wenige
Sekunden Unterbrechung) – und Knoten 2 ist wieder Standby.

| Befehl / Oberfläche | Wirkung |
|---|---|
| `rimperio-cluster failback on` | automatisch zurück (Standard) |
| `rimperio-cluster failback off` | Knoten 2 bleibt aktiv, bis von Hand umgeschaltet wird |
| `rimperio-cluster failback now` | sofort zurück, sobald Knoten 1 aufgeholt hat |

Ein **Umschalten von Hand** (`switchover` auf Knoten 2) pausiert die automatische Rückkehr –
sonst würde Knoten 1 die Wartung sofort wieder rückgängig machen. `failback on` hebt die Pause
auf. In der Oberfläche: **Cluster → Ausfall und Rückkehr zu Knoten 1**.

## Split-Brain: was mit Daten beider Seiten passiert

Waren beide Knoten kurz getrennt und hat der alte Primary in dieser Zeit noch etwas
geschrieben, geht das beim Neuaufbau nicht verloren. Bevor er sich überschreibt, exportiert er
alle Zeilen seit der letzten bestätigten Replikation (mit 30 s Puffer) und spielt sie beim
neuen Primary ein:

| Art | Tabellen | Regel |
|---|---|---|
| Konfiguration und Zustände | Mandanten, Benutzer, Geräte, Einstellungen, Agent-Token, Webhooks, Skripte, Patch-Richtlinien, SNMP-Vorlagen, Log-Regeln, gespeicherte Geheimnisse, Lizenzgeräte | **neuester Eintrag gewinnt** (`updated_at` bzw. `last_seen`); fehlende Zeilen kommen dazu |
| Logs und Ereignisse | Logs, Systemereignisse, Telemetrie, Prüfergebnisse, SNMP-/Leitungsmessungen, Benachrichtigungen, RMM-Alarme | **beide Seiten zusammengeführt**, Doppelte erkannt |

Die Exporte bleiben unter `/var/lib/rimperio-cluster/merge/` (die letzten fünf); das Ergebnis
steht als Ereignis im Cluster-Protokoll. Gleiche Zeile auf beiden Seiten mit gleichem Zeitstempel
wird als Konflikt gemeldet; es bleibt der Stand des Gewinners.

## Zeit (NTP)

NTP ist Pflicht – ohne genaue Zeit lässt sich nach einer Trennung nicht sicher sagen, welcher
Stand neuer ist. Das Werkzeug schaltet `systemd-timesyncd` ein, misst bei jedem Abgleich die
Abweichung zum Partner und **warnt ab 2 s** (Oberfläche, `rimperio-cluster status`,
Ereignisprotokoll). Ist die eigene Uhr nicht synchron, zeigt die Oberfläche das ebenfalls.

## Agents: Cluster-Adresse und Knoten-Adressen

Agents sprechen die Cluster-Adresse an. Zusätzlich bekommen sie beim Check-in die Adressen
beider Knoten (Knoten 1 zuerst; im Modus `dns` die öffentlichen) und speichern sie in ihrer
Konfiguration (`cluster_nodes`). Antwortet die Cluster-Adresse nicht (Verbindungsfehler, kein
HTTP-Fehler), probieren sie die Knoten der Reihe nach – mit dem ursprünglichen Namen als
`Host` und TLS-Servername, damit Zertifikat und Routing stimmen – und bleiben 5 Minuten bei der
Adresse, die geantwortet hat.

## Meldungen bei einem Rollenwechsel

Jeder Wechsel geht **einmal** über alle eingerichteten Kanäle (Ereignis unter
*Benachrichtigungen*, dazu ein Eintrag im Systemtagebuch):

| Art | Beispiel |
|---|---|
| Übernahme | Der Backup-Knoten rmm-b hat übernommen und ist jetzt aktiv (vorher rmm-a). Grund: Partner ausgefallen. |
| Rückkehr | Knoten 1 (rmm-a) hat wieder übernommen … |
| Umschalten | geplanter Wechsel von Hand bzw. beim Update |

- Gemerkt wird das in der (replizierten) Datenbank – auch über Neustarts hinweg genau einmal.
- Flattert es, kommt **höchstens eine Meldung je Art und 30 Minuten**; weitere Wechsel stehen
  nur im Systemtagebuch.

## Knoten entfernen, Cluster auflösen

| Fall | Befehl | Was passiert |
|---|---|---|
| Knoten lebt | `rimperio-cluster leave` (auf ihm) | ist er Primary, gibt er die Rolle vorher geordnet ab; der Partner vergisst ihn und läuft allein weiter |
| Knoten ist tot | `rimperio-cluster remove-peer --force` (auf dem lebenden) | Partner wird ausgetragen (Replikations-Slot, Schlüssel); die Cluster-IP bleibt bis zum Auflösen geschützt |
| Letzter Knoten | `rimperio-cluster dissolve` | nur ohne Partner; mit Warnung und Bestätigung – danach ein normaler Einzelserver |
| Alle Knoten tot | – | neue VM aus dem [ISO](../install/iso.md), **„Wiederherstellen“**, Sicherung mit Backup-Schlüssel zurückspielen, neuen Cluster anlegen |

## Updates (rollierend)

```bash
sudo rimperio-cluster update [REF]      # oder in der Oberfläche: Updates -> Aktualisieren
```

Reihenfolge ohne Ausfall: **Knoten 2 aktualisieren → Switchover auf Knoten 2 → Knoten 1
aktualisieren → Rückkehr zu Knoten 1.** Das Update aus der Oberfläche löst im Cluster genau
diesen Ablauf aus (nur für eindeutige Stände: Release-Tag oder Commit). Ein Zurückrollen aus der
Oberfläche ist im Cluster gesperrt.

Ein Knoten zieht nur nach, wenn der Partner **neuer** ist. Ein Wechsel der
**PostgreSQL-Hauptversion** (`POSTGRES_VERSION`) bleibt ein eigener Ablauf: Knoten 2 `leave`,
Knoten 1 aktualisieren, Knoten 2 neu beitreten lassen.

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
  - beide nur von den Adressen des Partners (`from=`, im Netzmodus `vip`; über getrennte
    Netze/NAT gilt nur der Schlüssel samt fest hinterlegtem Host-Schlüssel).
- **Beitritt mit Einmal-Schlüssel:** Der Beitrittsblock enthält einen eigenen SSH-Schlüssel,
  der in `authorized_keys` mit `restrict`, Zwangsbefehl (`rimperio-cluster _join`) und
  `expiry-time` (1 Stunde) steht – sshd selbst verweigert ihn danach. Er wird nach dem ersten
  Beitritt gelöscht. Ein sudo-Konto auf Knoten 1 braucht es nicht mehr.
- **Host-Schlüssel fest hinterlegt** (`StrictHostKeyChecking yes`, nur `ssh-ed25519`): Ein
  Rechner, der sich unter der Adresse des Partners meldet, aber einen anderen Schlüssel hat,
  wird abgelehnt – auch bei Hostnamen/DNS.
- **sudo nur für exakte Befehle:** Das Cluster-Konto darf per sudo ausschließlich
  `/usr/local/sbin/rimperio-cluster _remote <befehl>` für eine feste Liste von Befehlen
  ausführen. Das Werkzeug verweigert den Start, wenn sein Pfad nicht root gehört oder für
  andere beschreibbar ist.
- **Zugänge nie kürzer als 20 Zeichen, nur Buchstaben und Ziffern:** Beitrittscode (48),
  Replikationspasswort (48), Datenbank-Passwort (≥ 20; mit kurzlebigen Konten ab 0.58 keins
  mehr). Passwörter stehen nie auf der Kommandozeile (Prozessliste), sondern kommen über Dateien
  (nur root) bzw. stdin.
- **Echte Client-IPs hinter dem Loadbalancer:** HAProxy reicht die Absenderadresse per
  PROXY-Protokoll weiter; Caddy nimmt das nur von den Knoten selbst an. Ein fremder Absender
  kann so keine Adresse vortäuschen (wichtig für Anmeldesperren und das Tagebuch).
- **Der Prüfport 8099** beantwortet nur `/api/health` und `/api/cluster/leader` (ja/nein).
- **OpenBao (ab 0.57)** läuft auf beiden Knoten als ein Verbund durch denselben Tunnel (dazu
  die Ports `8200`/`8201` in `PermitOpen` und am Tunnelschlüssel). Es führt, wo die Datenbank
  Primary ist; der andere spiegelt als Nicht-Wähler. Ein abgeschotteter oder zurückkehrender
  alter Leader bleibt versiegelt. Einzelheiten: [OpenBao im Cluster](../security/openbao.md#im-cluster-ab-057).
  Bestehende Cluster stellen das Cluster-Werkzeug nach dem Update selbst um (Tunnel, sudo-Regel,
  Beitritt des Standby).
- Der Datenbank-Umzug auf einen externen Server ist im Cluster gesperrt – er würde den Cluster
  stillschweigend auflösen.

## Befehle

Das Werkzeug liegt nach der Einrichtung als `/usr/local/sbin/rimperio-cluster` bereit:

| Befehl | Wirkung |
|---|---|
| `rimperio-cluster setup` | Assistent: neuen Cluster anlegen oder beitreten |
| `rimperio-cluster init` / `join` | dasselbe direkt (Knoten 1 / Knoten 2) |
| `rimperio-cluster join-code` | neuen Beitrittsblock ausgeben (Knoten 1, solange kein Partner da ist) |
| `rimperio-cluster status` | Zustand beider Knoten, Netzmodus, DNS, Failover, Failback, Zeit |
| `rimperio-cluster events` | letzte Cluster-Ereignisse |
| `rimperio-cluster sync` | Einstellungen jetzt abgleichen (beide Richtungen) |
| `rimperio-cluster sync-mode auto\|manual` | Abgleich automatisch / von Hand (beide Knoten) |
| `rimperio-cluster switchover` | Primary **geplant** auf diesen Knoten holen (Wartung) |
| `rimperio-cluster failback on\|off\|now` | Rückkehr zu Knoten 1 |
| `rimperio-cluster update [REF]` | rollierendes Update |
| `rimperio-cluster vip-move` | Cluster-IP für 60 s an den Partner abgeben (`vip`) |
| `rimperio-cluster rejoin` | diesen Knoten vom Partner neu aufbauen |
| `rimperio-cluster promote --force` | **Notfall:** diesen Knoten zum Primary machen (nur wenn der Partner sicher aus ist) |
| `rimperio-cluster leave` | diesen Knoten geordnet aus dem Cluster nehmen |
| `rimperio-cluster remove-peer --force` | toten Partner austragen |
| `rimperio-cluster dissolve` | Cluster auf dem letzten Knoten auflösen |

Dienste: `rimperio-cluster.service` (entscheidet, gleicht ab), `rimperio-cluster-boot.service`
(schottet die Datenbank beim Hochfahren ab), im Modus `vip` dazu `keepalived` und `haproxy`.
Protokolle: `journalctl -u rimperio-cluster -u keepalived -u haproxy`.

In der Oberfläche lassen sich Abgleich und Rückkehr zu Knoten 1 schalten. Umschalten, Neuaufbau,
Entfernen und Auflösen gibt es bewusst nur auf der Kommandozeile.

## Grenzen, die man kennen sollte

- **Asynchrone Replikation:** Fällt der Primary hart aus, können die letzten Augenblicke vor
  dem Ausfall fehlen (typisch unter einer Sekunde). Was der alte Primary nach einer Trennung
  noch geschrieben hat, holt der [Split-Brain-Abgleich](#split-brain-was-mit-daten-beider-seiten-passiert) zurück.
- **Zwei Knoten, kein Schiedsrichter:** Gegen eine Spaltung schützen Gateway-/Zielprüfung,
  Selbst-Abschottung, Abschottung beim Start und im Modus `dns` der DNS-Eintrag. Ein Restrisiko
  bleibt, wenn sich die Knoten gegenseitig nicht sehen, beide aber ihre Prüfziele erreichen.
- Die Cluster-Adresse ist **IPv4**.
- Aufbewahrte Sicherungen (`backup_data`) bleiben je Knoten lokal.
- **OpenBao mit zwei Knoten** hat keine Raft-Mehrheit: Führen bei einer Spaltung beide, gewinnt
  beim Zusammenführen der Knoten, der Primary bleibt – Änderungen an Zugangsdaten auf der
  anderen Seite gehen verloren ([Details](../security/openbao.md#im-cluster-ab-057)).
- **Datenbank-Konten (ab 0.58)** kommen auch im Cluster kurzlebig aus OpenBao, sobald OpenBao auf
  beiden Knoten im Verbund steht und beide mindestens 0.58 laufen; bei Abgleich *von Hand* erst auf
  Befehl ([Details](../security/openbao.md#kurzlebige-datenbank-konten-im-cluster-ab-058)). Das
  Replikationskonto übernimmt dann den Zugriff des Cluster-Werkzeugs auf die Datenbank des Partners.
- **Entsperren (ab 0.59):** Jeder Knoten legt seine Teile verschlüsselt mit dem eigenen TPM ab.
  Den Wiederherstellungsschlüssel erzeugt der Knoten, auf dem OpenBao führt; er gilt für beide.
  Der Standby holt die neuen Teile des Hosts alle 15 Minuten nach (`bao_key_refresh`)
  ([Details](../security/openbao.md#entsperren-und-wiederherstellung-ab-059)).

### Abweichungen vom Konzept

| Konzept | Umsetzung | Warum |
|---|---|---|
| Replikation zwischen Standorten über WireGuard bzw. TLS | **SSH-Tunnel** (ein Port, fest hinterlegte Host-Schlüssel, eingeschränkte Konten) – in beiden Netzmodi | ein Kanal für alles, kein zusätzlicher Dienst, kein UDP-Port; Umstieg auf WireGuard bleibt möglich |
| keepalived und HAProxy als Container (`network_mode: host`, `NET_ADMIN`) | **Pakete des Hosts**, von systemd gestartet | die VIP muss auch dann wandern, wenn Docker hängt oder neu startet |
| HAProxy auch im DNS-Modus | im Modus `dns` **ohne HAProxy** | ohne gemeinsame IP gibt es nichts zu verteilen; jeder Knoten bedient seine Adresse |
| Dateien über DB oder `lsyncd` | Abgleich per SSH (sofort bei Änderung + alle 5 min) | kein weiterer Dienst, beide Richtungen mit Konfliktablage |
| Beitrittsblock im Web oder in der Konsole | **nur Konsole** | der Block enthält einen Schlüssel – er gehört nicht in ein Browserformular |

## Fehlersuche

| Beobachtung | Ursache / Abhilfe |
|---|---|
| Oberfläche zeigt „Hostdienst hat sich nicht gemeldet“ | `systemctl status rimperio-cluster`, `journalctl -u rimperio-cluster` |
| Partner „antwortet nur auf Ping“ | SSH-Port/Firewall zwischen den Knoten, `AllowUsers` in `sshd_config` (muss `rimperio-cluster` enthalten) |
| Standby „empfängt gerade nicht“ | Tunnel-Container `*-app-cluster-peer` (`docker logs`), nach 90 s baut er sich selbst neu auf |
| Datenbank „abgeschottet (wartet auf Freigabe)“ | normal nach einem Neustart, bis der Partner gesehen wurde; sonst `rimperio-cluster status` |
| Cluster-IP liegt nirgends | `journalctl -u keepalived`; die Prüfziele (Gateway) erreichbar? |
| Modus `dns`: „DNS-Name zeigt auf keine der beiden Adressen“ | Zugangsdaten/Recht beim DNS-Anbieter, `rimperio-cluster status`, `journalctl -u rimperio-cluster` |
| Warnung zur Zeitabweichung | `timedatectl` auf beiden Knoten; UDP 123 zum NTP-Server frei? |
| Beitritt: „Permission denied“ | Block älter als eine Stunde oder schon benutzt – auf Knoten 1 `rimperio-cluster join-code` |
| Beitritt: „Version passt nicht“ | beide Knoten auf denselben Stand bringen, dann neu beitreten |
| HAProxy markiert Knoten als down | `curl http://<knoten-ip>:8099/api/health` |
