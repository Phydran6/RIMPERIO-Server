# Patchmanagement

Windows, Linux und Docker patchen: täglich suchen, im Wartungsfenster installieren (was sofort drauf
muss, auch außerhalb), vorher per Proxmox sichern, danach prüfen. Freigeben muss man nur, was wirklich eine
Freigabe braucht – Kritisches immer, Wichtiges nur bei einem Warnsignal, **Grundpatches nie**. In der Oberfläche unter **Patchmanagement → Patch-Center**, in der App unter
*Freigaben*.

← [Fernwartung](README.md) · [SNMP](snmp.md) · [Dokumentation](../README.md)

## Was ohne jede Einstellung passiert

Die Standardrichtlinie gilt für alle Rechner mit RIMPERIO-Agent:

| Schritt | Standard |
|---|---|
| Systemliste | der Agent erkennt Dienste, Container und Proxmox-Gäste; **erst nach einmaliger Bestätigung gibt es Updates** |
| Suche | täglich 12:00 (Windows Update, apt/dnf/yum, Pi-hole, Docker-Images) |
| Einstufung | Stufe und Dringlichkeit nach Regeln, siehe unten |
| KI-Prüfung | an, entscheidet bei „Wichtig“ mit (kann die Dringlichkeit anheben); Grundpatches warten nicht auf sie |
| Meldung | Freigabe nötig → App, Glocke, Mail/Telegram/Webhook (falls eingerichtet); „sofort“ als kritische Meldung |
| Installation | im Wartungsfenster, täglich 02:00–05:00 (Europe/Berlin); „sofort“ auch außerhalb |
| Sicherung | Proxmox-Snapshot vor dem Lauf, sofern die VM zugeordnet ist |
| Neustart | wenn nötig |
| Prüfung | 5 Minuten nach dem Update (bzw. nach dem Neustart): Dienste, Container, Checks |
| Aufräumen | Snapshot nach 3 Tagen löschen, wenn die Prüfung bestanden ist **und alle bestätigten Systeme laufen** |

Alles davon lässt sich unter **Patch-Richtlinien** ändern. Eigene Richtlinien gelten je
Standort oder je Rechner und gehen der Standardrichtlinie vor.

## Stufe und Dringlichkeit

Jedes Update bekommt zwei Eigenschaften – sie gelten für Betriebssystem-Updates und Docker-Container gleich.

**Stufe – wie viel Mensch braucht es?**

| Stufe | Verhalten | Typisch |
|---|---|---|
| **Grundpatch** | läuft **immer von selbst**, ohne Rückfrage und ohne auf die KI zu warten | Sicherheitsupdates, die monatlichen Sicherheits- und kritischen Windows-Updates, Defender-Definitionen, Tool zum Entfernen bösartiger Software, Edge/WebView2, Zeitzonen und Zertifikate, gewöhnliche Pakete, Container-Neubauten |
| **Wichtig** | läuft von selbst – Freigabe **nur**, wenn es Fehler auslösen könnte | Kernel, systemd/libc/OpenSSL, Docker-Engine, Treiber, Vorschau-Updates, Pi-hole |
| **Kritisch** | **nie** ohne Freigabe – außer eine Sicherheitskorrektur ohne Versionssprung (dann wie *Wichtig*, abschaltbar) | Datenbanken, Webserver/Reverse-Proxys, Anmeldung und Zugang (SSH, PAM, LDAP, SSO, VPN), Proxmox, Windows-Funktionsupdates, Sprung der Hauptversion |

„Könnte Fehler auslösen“ heißt bei **Wichtig** (einzeln einstellbar): die KI sieht ein hohes Risiko oder rät zum
Zurückhalten, oder dasselbe Update ist auf einem anderen Rechner fehlgeschlagen. Bekannte Probleme und ein
Versionssprung lassen sich als weitere Signale zuschalten.
Ein **Grundpatch** fragt nur, wenn derselbe Patch auf einem anderen Rechner fehlgeschlagen ist (↑, abschaltbar).
Grundpatches laufen auch, solange die **Systemliste** eines Rechners noch nicht bestätigt ist
(*Grundpatches auch vor der Bestätigung*, Standard an).

**Dringlichkeit – wie schnell muss es drauf?**

| Dringlichkeit | Wann | Typisch |
|---|---|---|
| **sofort** | direkt nach Erscheinen, auch außerhalb des Wartungsfensters (mit Sicherung und Prüfung wie sonst) | aktiv ausgenutzte Lücke (CISA KEV), **jedes Sicherheitsupdate unter Linux und Docker** (außer es braucht einen Neustart, z. B. Kernel), oder per Regel / KI |
| **zeitnah** | im nächsten Wartungsfenster | Sicherheitsupdates, Wichtiges und Kritisches |
| **irgendwann** | nach einer Rückstellung (Standard 3 Tage) im Wartungsfenster | alles andere |

Beides zusammen ergibt, was passiert: *Grundpatch + irgendwann* läuft nach drei Tagen nachts von selbst;
*Wichtig + zeitnah* läuft in der nächsten Nacht, außer es gibt ein Warnsignal; *Kritisch + sofort* (z. B. eine
ausgenutzte Lücke in OpenSSH) kommt als kritische Meldung aufs Handy und wird **direkt nach der Freigabe**
installiert, ohne aufs Fenster zu warten.

Ein Sofort-Lauf startet je Update und Version höchstens einmal in 24 Stunden; taucht das Update danach wieder auf,
wartet es aufs Fenster. Ist das automatische Installieren in der Richtlinie aus („nur von Hand“), gibt es auch
keine Sofort-Läufe.

**Schlägt ein Lauf fehl**, laufen dieselben Updates auf den anderen Rechnern nicht mehr automatisch, sondern warten
auf eine Freigabe – damit ein kaputtes Update nicht nachts durch alle Rechner geht.

## Regeln

Die erste passende Regel entscheidet über Stufe und Dringlichkeit; passt keine, gilt der Standard je Plattform
(„Grundpatch“). Dringlichkeit leer = automatisch (Sicherheitsupdates, Wichtiges und Kritisches zeitnah, sonst
irgendwann). Eine aktiv ausgenutzte Lücke ist immer „sofort“; die KI darf die Dringlichkeit anheben, nie senken.

| Regel | Stufe | Dringlichkeit |
|---|---|---|
| Windows: Definitionsupdates (Defender) | Grundpatch | zeitnah |
| Windows: Tool zum Entfernen bösartiger Software | Grundpatch | zeitnah |
| Windows: Funktionsupdates, Upgrades | Kritisch | |
| Linux: Datenbankserver (PostgreSQL, MariaDB, MySQL, MongoDB, Redis, Valkey) | Kritisch | |
| Docker: Datenbank-Container | Kritisch | |
| Linux: Webserver / Reverse-Proxy (nginx, Apache, Caddy, HAProxy, Traefik …) | Kritisch | |
| Docker: Webserver / Reverse-Proxy (nginx, Traefik, Caddy, Nginx Proxy Manager, cloudflared …) | Kritisch | |
| Linux: Anmeldung / Zugang (openssh-server, PAM, SSSD, LDAP, Kerberos, Samba, OpenVPN, WireGuard …) | Kritisch | |
| Docker: Anmeldung / Zugang (Keycloak, Authentik, Authelia, Vaultwarden, oauth2-proxy, VPN …) | Kritisch | |
| Linux: Proxmox-Pakete | Kritisch | |
| alle: Sprung der Hauptversion (1.x → 2.x) | Kritisch | |
| Windows: Treiber, Vorschau-Updates | Wichtig | irgendwann |
| Linux: Docker-Engine, containerd, runc | Wichtig | |
| Linux: Kernel | Wichtig | |
| Linux: systemd, libc, OpenSSL, Bootloader, sudo | Wichtig | |
| Linux: Pi-hole (eingebaut, steht nicht in der Regelliste) | Wichtig | |
| Windows: monatliche Sicherheits- und kritische Updates, Update-Rollups | Grundpatch | zeitnah |
| Windows: Microsoft Edge / WebView2 | Grundpatch | zeitnah |
| alle: Zeitzonen, Zertifikate, Länderdaten | Grundpatch | |
| alle: Sicherheitsupdates | Grundpatch | zeitnah |

Regeln prüfen ein Feld (`category`, `title`, `package`, `image`, `container`, `kind`,
`severity`, `kb`, `security`, `major`, `reboot`) mit `equals`, `contains`, `in`, `glob`,
`regex`, `is_true` oder `is_false`. Stufen: `normal`, `important`, `critical`, `ignore`;
Dringlichkeit: `immediate`, `soon`, `low` oder leer.

Ändert man eine Richtlinie, werden alle offenen Updates neu eingestuft, über die noch kein
Mensch entschieden hat.

**Umstieg:** Richtlinien mit den unveränderten Regeln von früher bekommen beim Start die neuen. Eigene Regeln
bleiben; dort wird `automatisch` zu *Normal* und `Freigabe` zu *Kritisch*, die frühere Rückstellung gilt für
„zeitnah“ und „irgendwann“. Webserver- und Anmelde-Regeln fehlen dann – „Mitgelieferte Regeln wiederherstellen“
holt sie.

## Pi-hole

Pi-hole kommt nicht über `apt`, sondern aktualisiert sich mit `pihole -up`. Ab Agent 0.77.0 steht es darum als eigenes
Update in der Liste, zum Beispiel „Pi-hole v6.7 (FTL v6.9.1, Web v6.6.2)“. Core, FTL und Weboberfläche gehören zusammen
und laufen immer gemeinsam.

- **Stufe:** *Wichtig*, bei einem Sprung der Hauptversion *Kritisch*. Eine eigene Regel mit `package` = `pi-hole` geht
  vor, etwa *Kritisch*, wenn jedes Update auf eine Freigabe warten soll.
- **Kurzer DNS-Ausfall:** FTL startet beim Update neu. Ist das Pi-hole der einzige DNS-Server im Netz, sollte das
  Wartungsfenster nachts liegen.
- **Geprüft wird das Ergebnis:** `pihole -up` meldet auch dann Erfolg, wenn es gescheitert ist. Der Agent liest darum
  danach die Versionen und sieht nach, ob `pihole-FTL` noch läuft. Sonst gilt das Update als fehlgeschlagen.
- **Kein automatischer Rückweg auf einem Raspberry Pi:** Ein Snapshot vorher geht nur bei VMs und Containern unter Proxmox.

Nicht dabei sind Pi-hole im Docker-Container (dort ist es ein Container-Update) und Pi-hole auf einem anderen Zweig als
`master`.

**Es erscheint kein Update?** Der Agent liest `/etc/pihole/versions`. Steht dort `CORE_VERSION=null`, erkennt Pi-hole
seine eigene Version nicht; `sudo pihole -r` auf dem Pi behebt das meist.

## Datenbanken: Vorbereitung vor der Freigabe

Für kritische Datenbank-Container (Standard) laufen im Wartungsfenster schon **vor** der Freigabe Analyse,
Sicherung und Probelauf ([DB-Updates](../updates/db-updates.md)) – die echte Datenbank merkt davon nichts. Die
Freigabe kommt dann mit Ergebnis. Gibt man das Update frei, wird im nächsten Fenster (bei „sofort“ direkt)
ausgeführt; ein Sprung der Hauptversion bleibt bei der Bestätigung `MIGRATE` unter *DB-Updates*, ein unsauberer
Probelauf ebenso. Wer direkt unter *DB-Updates* freigibt, startet die Ausführung sofort. Stuft man Datenbanken auf *Wichtig* herunter, läuft ein Update derselben Hauptversion nach
sauberem Probelauf von selbst.

## KI-Prüfung

Für jedes neue Update fragt RIMPERIO die unter *KI-Auswertung* eingestellte KI: Risiko
(gering/mittel/hoch), Empfehlung (installieren/Freigabe/zurückhalten), Begründung, bekannte
Probleme, Quellen. Mit dabei: alle passenden Meldungen aus den Update-Quellen und — wenn
eingeschaltet — eine Websuche.

| Modus | Wirkung |
|---|---|
| `gate` (Standard) | Bei „Wichtig“: Risiko oder bekannte Probleme → Freigabe. Bei „Normal“: hohes Risiko → hochgestuft. Hebt die Dringlichkeit an, wenn die KI „sofort“ sagt |
| `advise` | Einschätzung wird nur angezeigt |
| `off` | keine KI |

Die Einschätzung gilt je Update, nicht je Rechner: dasselbe KB auf 50 Rechnern wird einmal
bewertet (7 Tage zwischengespeichert). Ist keine KI eingerichtet, gilt die Regel allein —
außer „ohne KI-Einschätzung nichts automatisch“ ist gesetzt.

**Websuche:** mit Claude (Anbieter Anthropic) über die eingebaute Websuche des Modells,
mit OpenRouter über dessen Web-Plugin (kostet je Suche Guthaben, daher nur bei bezahlten Modellen; Quellen kommen mit);
sonst über eine eigene SearXNG-Instanz oder die Brave Search API (*Update-Quellen*).

## Update-Quellen

Mitgeliefert und abschaltbar: Microsoft Security Update Guide, Borns Tech and Windows World,
BleepingComputer, Ubuntu Security Notices, Debian Security Advisories, Proxmox-Ankündigungen,
Docker-Engine-Releases, CISA Known Exploited Vulnerabilities. Für Container-Images mit Quelle
auf GitHub (Label `org.opencontainers.image.source` oder `ghcr.io/…`) legt RIMPERIO die
Release-Notizen selbst als Quelle an.

Eigene Quellen: beliebige RSS-, Atom- oder RDF-Feeds, GitHub-Releases
(`https://github.com/<owner>/<repo>/releases.atom`) oder JSON im CISA-KEV-Format.

Jede Meldung wird nach KB-Nummern, CVEs und Paketnamen durchsucht und so den Updates
zugeordnet; die Treffer stehen an der Freigabe.

## Proxmox: Sicherung vorher, Aufräumen danach

1. *Proxmox & Snapshots → Proxmox-Host*: Adresse (IP oder Name, ohne Port gilt 8006),
   Benutzer `root@pam` und Passwort → **Verbinden**. RIMPERIO meldet sich einmal an, legt sich
   in Proxmox selbst den API-Token `root@pam!rimperio` an und speichert nur diesen — das
   Passwort nicht. Erneutes Verbinden ersetzt den Token.
   Der Token (bzw. bei „Benutzer + Passwort“ das Passwort) liegt im **Tresor** – in Vaultwarden,
   sonst lokal verschlüsselt – und wird bei jeder Verbindung live gelesen; in der Host-Tabelle
   steht nur die Referenz. Über **Zugang** am Host lässt er sich ändern oder ein vorhandener
   Vaultwarden-Eintrag zuordnen (Benutzer mit `!` = API-Token, Passwortfeld = Token-Geheimnis;
   sonst `benutzer@realm` + Passwort). RIMPERIO prüft die Anmeldung vorher an Proxmox.
   Ältere Installationen: beim Start (bzw. nach dem Entsperren des Tresors) wandern bereits
   gespeicherte Proxmox-Logins automatisch in den Tresor.
   Mit Zwei-Faktor geht das nicht; dann *API-Token von Hand*: anlegen unter
   *Rechenzentrum → Berechtigungen → API-Token*; Rechte am Pfad `/vms`:
   `VM.Snapshot`, `VM.Snapshot.Rollback`, `VM.Audit`, `VM.PowerMgmt`. Für vzdump zusätzlich
   `VM.Backup` und `Datastore.AllocateSpace` am Speicher.
2. RIMPERIO liest die VMs und ordnet sie den Rechnern zu — über die MAC-Adressen aus der
   Agent-Inventur, sonst über den Namen. Von Hand geht immer.

Je Richtlinie: Snapshot, vzdump-Sicherung oder „Snapshot, sonst vzdump“ (für Speicher ohne
Snapshots); Arbeitsspeicher mitsichern; „ohne Sicherung nicht installieren“; Löschfrist;
„bei Fehlschlag automatisch zurückrollen“.

Snapshots heißen `rimperio_JJJJMMTT_hhmmss`. Gelöscht werden nur die, die RIMPERIO selbst
angelegt hat, und nur nach bestandener Prüfung. „Behalten“ hält eine Sicherung fest.

## Systemliste: erst bestätigen, dann Updates – und prüfen, bevor die Sicherung geht

Bevor ein Rechner Updates bekommt, muss klar sein, **was auf ihm alles läuft**:

1. **Erkennen:** Der Agent meldet die laufenden Dienste und Container. Ist der Rechner ein
   Proxmox-Knoten (Agent auf dem Knoten, Host unter *Proxmox* angebunden), kommen die laufenden
   VMs und LXC-Container dieses Knotens dazu. Das passiert mit der ersten Patch-Suche von selbst,
   jederzeit auch per *Patch-Center → Systeme → Neu erkennen*.
2. **Einmal bestätigen:** Unter *Patch-Center → Systeme* steht die Liste je Rechner (dazu eine
   Meldung an Glocke und App). Angehakt ist, was als **wichtig** gilt (siehe unten); bei Bedarf
   umstellen, dann **Bestätigen**. Bis
   dahin startet auf dem Rechner kein Lauf – weder im Wartungsfenster noch „sofort“ noch von Hand
   (Weboberfläche und App bekommen einen Hinweis).
3. **Nach dem Update:** Zur Prüfung nach dem Update gehört, dass jedes bestätigte System läuft.
4. **Vor dem Löschen der Sicherung:** Wenn die Löschfrist um ist (oder jemand „Sicherung jetzt
   löschen“ drückt), nimmt der Agent ein frisches Gesundheitsbild auf. **Gelöscht wird nur, wenn
   alle bestätigten Systeme laufen.** Fehlt eines, bleibt die Sicherung („behalten“), es kommt
   eine kritische Meldung mit „Zurückrollen“. Antwortet der Rechner nicht, wird nichts gelöscht
   und in 6 Stunden neu geprüft. „Ohne Prüfung löschen“ gibt es nur nach einer fehlgeschlagenen
   Prüfung, ausdrücklich.

**Was gilt als wichtig? (ab 0.73.0)** Nicht jeder Dienst, der gerade läuft, muss das später auch tun –
`user@1000.service` gibt es nur, solange jemand angemeldet ist. Je Dienst gilt der erste Treffer:

| Einstufung | Beispiele | Wichtig? |
|---|---|---|
| von Hand | was beim Bestätigen anders angehakt wurde als vorgeschlagen; bleibt auch nach *Neu erkennen* | wie eingestellt |
| zeitweise | `user@…`, `sshd@…`, `packagekit`, `apt-daily`, `logrotate`, `certbot` | nein |
| zentral | SSH, Netz, Webserver, Datenbanken, Docker, Proxmox, Samba, DNS, Mail, VPN, Cron | ja |
| Grundausstattung | `getty@…`, `dbus`, `polkit`, übrige `systemd-…`, Zeitdienst, `snapd` | nein |
| unbekannt | alles andere | die KI entscheidet; ohne KI: ja |

Container und Proxmox-Gäste sind immer vorausgewählt. Die KI bekommt nur Dienstnamen und das Betriebssystem
(Bereich *Patch-Einschätzung*; aus, wenn die KI in der Patch-Richtlinie aus ist). Schon bestätigte Listen
bekommen die Einstufung nachträglich, bis sie erneut bestätigt werden. Startet ein Socket den Dienst erst bei
Bedarf (`ssh.socket` unter Ubuntu), gilt er als laufend (Agent ab 0.73.0). Schlägt ein nicht wichtiger Dienst
nach dem Update **fehl**, wird das weiter gemeldet – außer bei zeitweisen und von Hand abgewählten.

**Festgehaltene Sicherungen (ab 0.73.0).** Hält die Prüfung eine Sicherung fest, prüft RIMPERIO alle 12 Stunden
neu (nach einer Bestätigung sofort) und löscht sie, sobald alles Wichtige läuft. Was du mit „Behalten“
festhältst, bleibt.

**Löschfrist und Aufräumen (ab 0.32.0).** Jede Sicherung eines fertigen Laufs bekommt eine
Löschfrist (*Aufbewahrung* der Richtlinie, Vorgabe 3 Tage) – auch bei fehlgeschlagenen und
zurückgerollten Läufen. Als gelöscht gilt eine Sicherung erst, wenn der Lösch-Task in Proxmox
durch ist und sie dort wirklich fehlt. Ist die VM gesperrt (z. B. durch eine laufende
Sicherung), versucht RIMPERIO es stündlich erneut; nach drei Fehlversuchen kommt eine Meldung.
Je VM wird eine Sicherung nach der anderen gelöscht, nach einer Migration auf dem neuen Knoten.
Ältere Läufe, die schon als gelöscht vermerkt waren, prüft RIMPERIO nach – liegt der Snapshot
noch in Proxmox, wird er erneut gelöscht.

**Abgleich mit Proxmox (ab 0.72.0).** Stündlich liest RIMPERIO die Snapshots aller Gäste und
gibt sie ihrem Lauf zurück, falls er sie nicht mehr kennt (Host neu verbunden, vorschnell als
gelöscht vermerkt). *Geräte → Proxmox VE → Snapshots → Weitere RIMPERIO-Snapshots in Proxmox*
zeigt, was in der Liste fehlt: Snapshots ohne Lauf (z. B. weil der Rechner gelöscht wurde) und
solche von Rechnern eines anderen Mandanten. Erkannt werden sie an Name **und** Beschreibung
(„RIMPERIO vor Patch-Lauf #…“). Ohne Lauf löscht RIMPERIO sie nur auf Knopfdruck und ohne
Prüfung der Systeme – sie könnten von einer zweiten RIMPERIO-Instanz stammen.

**Mehrere auf einmal löschen:** *Geräte → Proxmox VE → Snapshots* – Kästchen anhaken,
*Ausgewählte löschen* (mit Prüfung der Systeme) oder *ohne Prüfung löschen*. In der App unter
*Patches → Läufe → Sicherungen*. Snapshots direkt an einem Gast (*Proxmox → Gast → Snapshots*
in der App) lassen sich ebenfalls mehrfach auswählen und löschen.

Neu hinzugekommene oder verschwundene Systeme zeigt die Liste an; erneut bestätigen übernimmt
sie. *Bestätigung zurücknehmen* sperrt Updates wieder. Windows-Dienste mit manuellem Start
zählen – wie beim Vorher-Nachher-Vergleich – nur, wenn sie automatisch starten sollen.
Gibt es (z. B. bei Läufen von vor dieser Version) keine bestätigte Liste, prüft RIMPERIO
gegen das Gesundheitsbild vor dem Update.

Je Richtlinie abschaltbar (*Patch-Richtlinien → Systemliste*): „Updates erst nach bestätigter
Systemliste“ und „Sicherung erst löschen, wenn alle Systeme laufen“ (beide Standard: an).

API: `GET /api/patching/systems`, `GET /api/patching/agents/{uid}/systems`,
`POST …/systems/detect`, `POST …/systems/confirm` (`{"exclude": [{"kind", "name"}], "include": […]}`),
`POST …/systems/revoke`; `POST /api/patching/runs/{id}/snapshot/delete?force=true` löscht ohne Prüfung.

## Prüfung nach dem Update

Vor der Installation nimmt der Agent ein Gesundheitsbild auf, danach noch einmal:

- **Windows:** Dienste mit Starttyp *Automatisch*, die vorher liefen und nachher nicht
- **Linux:** laufende Dienste, die fehlen, und neu fehlgeschlagene systemd-Units
- **Docker:** Container, die nicht mehr laufen oder ungesund sind
- **Checks:** fehlschlagende RMM-Checks dieses Rechners
- Rechner kommt nach dem Neustart nicht zurück (Standard 45 Minuten)

Dienste, die rund um Updates kommen und gehen (Windows-Update-Dienste, apt-daily, …), werden
ignoriert; eigene lassen sich ergänzen. Während eines Laufs gibt es keinen Offline-Alarm.

Schlägt die Prüfung fehl: der Lauf steht auf „fehlgeschlagen“, die Sicherung bleibt, eine
Meldung mit „Zurückrollen“ geht an App und Glocke. Nach einem Zurückrollen werden die
betroffenen Updates als abgelehnt markiert.

## Docker-Container

Auf jedem Linux-Rechner mit Agent und Docker:

- **Suchen:** Für jeden Container fragt der Agent die Registry nach dem Abdruck des Tags —
  ohne etwas herunterzuladen — und liest bei einem Update die Versionsangabe des neuen Images
  (`org.opencontainers.image.version`). Zugangsdaten für private Registries kommen aus der
  Docker-Konfiguration des Hosts (`docker login`).
- **Erneuern:** Compose-Container über `docker compose up -d --no-deps <dienst>`, alle anderen
  über die Docker-API mit derselben Konfiguration (ohne die Vorgaben des alten Images
  festzuschreiben, anonyme Volumes bleiben erhalten, alle Netze werden wieder verbunden).
- **Prüfen:** Healthcheck abwarten (bzw. 15 s stabil laufen). Steht er noch auf `starting`, wartet der
  Agent bis zu 15 Minuten – ein großer Umbau der Datenbank dauert. Danach kommt eine Meldung, zurückgerollt
  wird nicht.
- **Aufräumen:** altes Image und Sicherung werden erst nach bestandener Prüfung und nach der
  Aufbewahrungszeit der Snapshots gelöscht (Vorgabe 3 Tage).

### Rückweg: altes Image nur mit den Daten von vorher (ab 0.75.0)

Eine neue Version baut beim Start oft ihre Datenbank um. Die alte Version kommt damit nicht mehr klar, auch wenn
ihr Healthcheck „gesund“ meldet. Deshalb gilt: **War der neue Container einmal gestartet, kommt das alte Image nur
zusammen mit den Daten von vorher zurück.** Schalter: *Patch-Richtlinien → Docker → bei Fehler alte Version samt
Daten zurück* (Standard: an).

1. Neues Image holen, Container anhalten, alle beschreibbaren Ordner und Volumes sichern, neuen Container starten.
   Die Anwendung steht so lange still, wie das Sichern dauert.
2. Schlägt das Update fehl: neuen Container anhalten, Daten zurückspielen, alte Version starten.
   **Was die neue Version seit dem Update geschrieben hat, geht dabei verloren.**
3. Lassen sich die Daten nicht zurückspielen, bleibt der Container aus und es kommt eine kritische Meldung.

| Lage | Was passiert |
|---|---|
| mehr Daten als die Obergrenze (Vorgabe 2048 MB je Container), zu wenig Platz, Netzlaufwerk, Systemordner, weiteres Laufwerk im Ordner, ein anderer laufender Container schreibt in dieselben Daten | nichts wird geändert, das Update wartet auf Freigabe. Nach der Freigabe läuft es **ohne** automatischen Rückweg |
| Fehlschlag ohne Sicherung | neue Version bleibt stehen, Lauf fehlgeschlagen, kritische Meldung |
| neuer Container ließ sich nicht starten | alter Container läuft wieder, Daten unberührt |
| Container ohne beschreibbare Ordner | altes Image zurück |
| Agent vor 0.75.0 | kein automatischer Rückweg; Agent aktualisieren |

Eine Mediathek, die der Container nur liest, mit `:ro` einbinden – dann zählt sie nicht mit.

**Grenze:** Gesichert wird nur, was am Container selbst hängt. Liegt die Datenbank in einem **eigenen Container**
(z. B. Nextcloud mit PostgreSQL), gehen deren Daten nicht mit zurück. Dafür den Proxmox-Snapshot nutzen.

Die Sicherungen liegen auf dem Rechner unter `/opt/RMM/rimperio/var/container-backups/<Container>/<Zeit>/`, nur für
den Agent lesbar; `manifest.json` nennt je Archiv den Ordner und das alte Image (`rimperio-rollback:…`). Zum Sichern
startet der Agent kurz einen Hilfscontainer (`alpine:3`, ohne Netz).

**Rechte unter Linux.** Der Agent läuft als eigenes Dienstkonto, nicht als root
([Einzelheiten](../../agent/README.md#linux-dienstkonto-statt-root)). Pakete spielt er über
ein festes Hilfsskript per `sudo` ein (`--sudo limited`, Standard); ohne sudo-Regel
(`--sudo none`) sucht er nur. Für Docker bekommt der Dienst die Gruppe `docker`. Kann er
ein Compose-Projekt nicht lesen (Dateien oder `.env` gehören root allein), erneuert er den
Container über die Docker-API. Zugangsdaten für private Registries liest er aus
`/opt/RMM/rimperio/var/.docker/config.json` — einmal hinüberkopieren:
`sudo install -D -o rimperio -g rimperio -m 0600 /root/.docker/config.json /opt/RMM/rimperio/var/.docker/config.json`.

Labels am Container:

| Label | Wirkung |
|---|---|
| `com.centurylinklabs.watchtower.enable=false` | wird nie angefasst |
| `de.rimperio.update=off` | wird nie angefasst |
| `com.centurylinklabs.watchtower.monitor-only=true` | Update wird angezeigt, nicht installiert |
| `de.rimperio.update=monitor` | dito |

Dazu je Richtlinie Ein- und Ausschlusslisten (Muster wie `*-db`). Auf dem RIMPERIO-Server
selbst: Agent installieren — die RIMPERIO-eigenen Container werden dabei automatisch
übersprungen, sie aktualisiert *RIMPERIO-Server → Updates*.

## Freigeben in der App

App-Schnittstelle ab API-Level 3 (`/api/app/bootstrap` meldet `api_level` und die
Fähigkeiten):

| Pfad | Zweck |
|---|---|
| `GET /api/app/notifications?since_id=` | neue Meldungen |
| `POST /api/app/notifications/read` | gelesen markieren |
| `GET /api/app/patching/summary` | Zahlen für den Startbildschirm |
| `GET /api/app/patching/approvals` | was wartet, mit KI-Einschätzung, Quellen, `tier`/`urgency` – sofort und kritisch zuerst |
| `POST /api/app/patching/decide` | `approve`, `reject`, `defer` |
| `POST /api/app/patching/install` | sofort installieren |
| `GET /api/app/patching/runs` | Läufe |
| `POST /api/app/patching/runs/{id}/rollback` | zurückrollen |
| `GET /api/app/snmp` | SNMP-Geräte mit Problemen |

Entscheiden dürfen nur Administratoren. Jede Entscheidung steht mit „(App)“ im
Systemtagebuch.

## API (Oberfläche)

`/api/patching/…` — Übersicht, Updates, Entscheidungen, Läufe, Richtlinien, Proxmox, Quellen;
`/api/notifications` — Eingang. Vollständig unter `/api/docs`.
