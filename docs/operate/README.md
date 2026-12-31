# Betrieb

Der Alltag mit einem laufenden RIMPERIO.

← [Übersicht](../../README.md) · [Alle Dokumente](../README.md)

---

## Die Oberfläche

Alles hängt am **linken Menü**, in drei Ebenen. Die fünf Bereiche sind nach
Fragen geschnitten, nicht nach Technik — jeder beantwortet genau eine:

```
Überwachung        Was ist im Netz passiert?
  Dashboard · Logs · Geräte · Systemzustand

Auswertung         Was mache ich damit?
  KI-Auswertung · Webhooks · App verbinden

Verwaltung         Wer darf was, und wie lange bleiben Daten liegen?
  Benutzer
  Zugang & Sicherheit
      Passwort · Anmeldesicherheit · Single Sign-on (M365)
      Verzeichnis (LDAP) · Zugangsschlüssel
  Daten & Aufbewahrung
      Aufbewahrung · Speicherplatz · Archivierung · Datenbank

System             Womit läuft das hier, und was tut es gerade?
  Container
      Übersicht & Image-Updates · Zusatzdienste
  Updates (RIMPERIO) · Systemtagebuch · Sicherung · Konsole
  Netzwerk & Mail · Erscheinungsbild · Allgemein · Neustart

Hilfe              Was ist das eigentlich, und wo kommt es her?
  Über RIMPERIO & FAQ
```

Die Trennlinie zwischen *Verwaltung* und *System* ist bewusst diese:
**Verwaltung handelt von Menschen und Daten, System von der Maschine.** Vorher
lagen Passwort, LDAP, Datenbank, Netzwerk und Erscheinungsbild alle im selben
Reiterstapel unter „Einstellungen“ — richtig zu raten, wo etwas steckt, war
Glückssache.

Die Einstellungen haben ihre Unterpunkte links im Baum — nicht mehr als
Reiterleiste rechts im Inhalt. Wer die alten Adressen gespeichert hat:
`/settings/ldap` und Konsorten funktionieren unverändert weiter.

**Einklappen:** Der Pfeil unten links ist immer sichtbar und zeigt in die
Richtung, in die es geht — nach links zum Einklappen, nach rechts zum
Ausklappen. Eingeklappt bleibt eine reine Icon-Leiste; ein Punkt markiert den
Bereich, in dem die offene Seite liegt. Der Zustand wird gemerkt.

---

## Sprache

Unten links im Menü, neben dem Weltkugel-Zeichen: **Deutsch** oder **English**.

Die Wahl gilt sofort, ohne Neuladen, und wird im Browser gemerkt — sie ist also
pro Person und Gerät, nicht pro Server. Ohne gemerkte Wahl entscheidet die
Spracheinstellung des Browsers; versteht der Server sie nicht, gilt Deutsch.

Fehlt eine Übersetzung, erscheint der deutsche Text — nie eine leere Stelle.
Neue Sprachen kommen als Datei in [`frontend/src/i18n/`](../../server/frontend/README.md)
dazu.

---

## Logs ansehen

**Filter:** Host, Zeitraum, Schweregrad (dieser und alles Dringendere),
Kategorie (Auth, Kernel, Netzwerk, Firewall, Container, Cron, Mail, System,
Audit), Syslog-Facility und Geräteart.

Die Filter stehen in der Adresse. Damit ist jede Ansicht verlinkbar, als
Lesezeichen ablegbar — und der Export (CSV/JSON) liefert genau das, was auf dem
Bildschirm steht.

**Rohdaten lesbar:** Über der Tabelle steht ein Schalter **„Lesbar“** — ab Werk
an. Jede Zeile läuft dann durch den Anzeige-Parser. Aus

```
<134>Sep  9 12:00:01 fw01 kernel: [12345.6] IN=eth0 OUT= MAC=aa:bb:… SRC=192.168.1.10 DST=8.8.8.8 PROTO=TCP SPT=44321 DPT=443
```

wird

> **von 192.168.1.10 nach 8.8.8.8:443 (TCP)**
> `Quelle 192.168.1.10` `Ziel 8.8.8.8` `Ziel-Port 443` `Protokoll TCP` `Eingang eth0`

Die Rohzeile bleibt daneben stehen — wenn die Erkennung danebenliegt, muss man
nachsehen können, was wirklich ankam. Der Parser fasst die Datenbank nie an, er
stellt nur anders dar.

Erkannt werden RFC 5424 und 3164, UniFi Netconsole und MAC/Modell, Cisco IOS,
`key=value` (Fortinet, Netfilter), JSON und journald.

Das gilt in der **Liste** wie in der **Detailansicht**; dort stehen zusätzlich
alle erkannten Felder als Tabelle. Bei mehr als 300 Zeilen pro Seite schaltet
sich die lesbare Darstellung ab — darüber kostet das Zerlegen mehr, als es beim
Überfliegen bringt.

---

## Live zusehen

Unter *Live* steht alles, was RIMPERIO gerade tut: Handy-Sicherungen, Backups, NAS-Aufträge, Updates auf Rechnern, Datenbank-Updates,
Proxmox, Befehle an Rechner, Netzwerksuche, Provider-Check, Archivierung, Container und das eigene Update. Ein Klick auf einen Vorgang zeigt
Fortschritt, Tempo und das Protokoll, das von selbst mitläuft. Wer nach oben blättert, hält es an; „Neueste“ springt zurück ans Ende.

- Dasselbe steht als „Läuft gerade“ oben auf den passenden Seiten, etwa beim Handy, beim NAS oder unter *Backup*. In der Kopfzeile zeigt ein
  grüner Punkt, wie viele Vorgänge laufen.
- In der App MGMT RIMPERIO: *Mehr → Live* und auf denselben Seiten.
- Fertiges bleibt etwa eine Stunde stehen. Dauerhafte Protokolle stehen wie bisher beim Backup-Verlauf, beim Patch-Lauf und im Systemtagebuch.
- Nur Administratoren sehen das, denn im Protokoll stehen Datei- und App-Namen und was Befehle ausgeben. Kunden-Konten sehen nur ihre eigenen
  Vorgänge. Der Text eines Befehls selbst erscheint nicht.
- **Was es nicht zeigt:** Holt der Server für sich ein neues Container-Image, siehst du die Schritte, die Ausgabe von Docker aber erst am Ende.
  Startet das Backend neu, fehlen Vorgänge, die nur im Speicher standen; das Handy meldet sich mit dem nächsten Schritt wieder.

## Systemcheck

*System → Systemzustand → **Systemcheck starten***

24 Prüfungen in fünf Bereichen auf einen Knopfdruck: Datenbank, Dienste,
Sicherheit, Betrieb, Netz. Zu jedem Fund steht **was** nicht geht, **woran** das
gemessen wurde und **was zu tun ist**. Angezeigt werden zuerst nur die
Auffälligkeiten.

---

## Dienste & Endpunkte (Health-Check)

*RIMPERIO-Server → **Dienste & Endpunkte***

Auf einen Blick, ob alle Teile des Servers online sind: Backend-API, Datenbank,
Log-Eingang, Hintergrundaufgaben, Server-Ressourcen, Caddy, Weboberfläche,
Syslog-Empfänger, guacd (RDP/Live-Sitzung) und die Agents – jeweils mit Ampel
und Antwortzeit. Die Seite fragt alle 30 Sekunden neu (abschaltbar), **Jetzt
prüfen** misst sofort.

Ein Dienst aufgeklappt zeigt:

- **Befund** – woran gemessen wurde (Adresse, Fehlertext).
- **Endpunkte** – die zugehörigen API-Adressen. **Ausführen** schickt die
  Anfrage mit der eigenen Anmeldung ab und zeigt Statuscode, Dauer und Antwort;
  **curl** kopiert den Befehl für die Shell.
- **Selbst prüfen** – Schritt für Schritt: Anfragen zum Ausführen und Befehle
  für den Server oder einen Rechner (`docker compose ps`, `logger`,
  `openssl s_client`, `pg_isready` …) mit der erwarteten Antwort.

Darunter die Adressen für **externe Monitore** (Uptime Kuma, Zabbix, PRTG):
`/api/health` (immer 200, Zustand im Rumpf) und `/api/health/ready` (200 oder
503). Beide ohne Anmeldung.

Der Unterschied zum Systemcheck: der Dienste-Status ist eine schnelle Ampel
(jede Probe ein kurzer Griff, alle gleichzeitig), der Systemcheck eine
gründliche Durchsicht samt Sicherheit und Einstellungen. Auch in der App unter
*Mehr → Dienste-Status*.

API dazu: `GET /api/health/services` (angemeldet, `?force=true` am
Zwischenspeicher vorbei).

---

## Konsole im Browser

*RIMPERIO-Server → Konsole* — nur für Administratoren.

Seit 0.48 meldet sich die Konsole per **SSH als normaler Benutzer** an (auf dem
ISO: `rimperio`) – mit einem Zertifikat, das nur wenige Minuten gilt und
nirgends gespeichert wird. root gibt es nur über `sudo` mit dem Passwort des
Kontos, auf Wunsch zusätzlich mit einem Code aus einer Authenticator-App.
Darunter, unter *Anmeldung und Absicherung*: SSH des Servers härten (keine
Passwörter, kein root-Login) und den zweiten Faktor für sudo einrichten.
Einzelheiten: [Terminal im Browser](../security/terminal.md).

(0.46 und 0.47 hatten keine Konsole: die alte öffnete eine Shell als root aus
dem Backend heraus – wer im Backend Code ausführen konnte, hatte den Server.)

Abschalten lässt sie sich weiterhin ganz (`RIMPERIO_WEBSHELL=false` in der
`.env`, danach `docker compose up -d backend`); jede Sitzung steht mit Benutzer,
IP, Uhrzeit und Dauer im [Systemtagebuch](#systemtagebuch).

## Befehle auf dem Server

Zuerst ins Installationsverzeichnis wechseln:

```bash
cd /opt/rimperio
```

Status:

```bash
sudo docker compose ps
```

Protokolle:

```bash
sudo docker compose logs -f
```

Nur das Backend:

```bash
sudo docker compose logs -f backend
```

Neustart:

```bash
sudo docker compose restart
```

Stoppen:

```bash
sudo docker compose down
```

Starten:

```bash
sudo docker compose up -d
```

---

## Aufbewahrung und Archivierung

**Global:** Einstellungen → Aufbewahrung. Logs älter als X Tage werden gelöscht.

**Pro Gerät:** in der Geräte-Ansicht — nach Alter oder nach Anzahl. Nützlich für
das eine geschwätzige Gerät, das sonst alles zumüllt.

**Archivierung:** Einstellungen → Archivierung. Alte Logs gepackt auf SFTP,
FTPS, FTP, SMB oder in einen eingebundenen Ordner — täglich zur festgelegten
Stunde oder auf Knopfdruck, auf Wunsch mit anschließendem Löschen. Mit
Verbindungstest und Verlauf. Ohne Löschen überträgt jeder Lauf nur, was seit dem
letzten dazukam; nach einem Wechsel des Ziels einmal alles. Archiviert wird nur,
was die Aufbewahrung bis dahin nicht gelöscht hat: Info-Zeilen bleiben ab Werk
7 Tage. Die Seite nennt betroffene Stufen.

### Platte läuft voll

*RIMPERIO-Server → Speicherplatz* zeigt die Belegung, die
Schwellen, die Größe von Logtabelle und Datenbank — und erlaubt, den
Aufräumlauf sofort anzustoßen. **Was belegt den Platz?** sieht auf der ganzen
Platte nach (Docker und die größten Ordner). Ganz unten lassen sich alle Logs
auf einmal löschen.

Der **Plattenwächter** sieht jede Minute nach und arbeitet sich vom
Unwichtigsten nach oben:

| Belegung | Was passiert |
|---------:|--------------|
| ab 80 % | abgelaufene Anmelde-Token und altes Systemtagebuch weg; Docker-Reste (Build-Cache, Images ohne Namen) weg, höchstens stündlich; dann Logzeilen jenseits der eingestellten Aufbewahrung, in Häppchen von 50.000, danach je ein `VACUUM` |
| ab 88 % | die Aufbewahrung wird schrittweise halbiert, bis wieder Luft ist; `VACUUM FULL` nur, wenn der Platz dafür reicht |
| ab 93 % | dasselbe mit Nachdruck — **aber die letzten 24 Stunden bleiben stehen** |

Drei Dinge tut er ausdrücklich **nicht**:

- **Er kürzt keine Logs, wenn das nichts bringt.** Belegt die Logtabelle weniger
  als 5 % des belegten Platzes, bleibt die eingestellte Aufbewahrung. Dann steckt
  der Platz woanders, siehe *Was belegt den Platz?*
- **Er löscht nie von selbst alles.** Ein Log-Server ohne die letzten Stunden
  ist bei einem Zwischenfall wertlos. Wer den Rundumschlag trotzdem automatisch
  will, setzt `DISK_ALLOW_TRUNCATE=true` — bewusst und nachlesbar.
- **Er startet kein `VACUUM FULL`, wenn der Platz dafür fehlt.** Das schreibt
  die Tabelle komplett neu und braucht noch einmal so viel freien Platz, wie sie
  groß ist. Genau daran ist die frühere Automatik gescheitert: Sie versuchte es
  bei 90 % Belegung, scheiterte, und ab 95 % blieb nur noch „alles weg“.

Jeder Aufräumlauf steht mit Uhrzeit, Anlass und Zeilenzahl im
[Systemtagebuch](#systemtagebuch). Wer mehr Luft will: kürzere Aufbewahrung,
[Archivierung](#aufbewahrung-und-archivierung) oder eine größere Platte.

Build-Cache und alte RIMPERIO-Images räumt seit 0.97 auch jedes Update hinter sich auf; bei weniger
als 8 GB freiem Platz schon vor dem Bauen. Von Hand auf dem Server:

```bash
sudo docker builder prune -af    # Build-Cache, wird bei Bedarf neu angelegt
sudo docker system df            # was Docker belegt
```

Feineinstellung über die `.env` (`DISK_USAGE_WARN`, `DISK_USAGE_TARGET`,
`DISK_MIN_KEEP_HOURS`, …) — siehe `.env.example`.

---

## Systeme im Netz

*Überwachung → Systeme im Netz* — nur für Administratoren.

Beantwortet die Frage: **Was hängt in meinem Netz, und liefert es schon Logs?**
RIMPERIO sucht das Netz selbst ab, gleicht jedes gefundene System mit den Geräten
ab, die schon liefern, und sagt für den Rest, wie man es einbindet.

**Woher die Systeme kommen**

- **Eigene Subnetze** des Servers — gelesen vom Host, nicht vom Container.
  Ein sehr großes Netz (größer als /22) wird nur rund um den Server abgesucht.
- **Router per SNMP.** RIMPERIO ist kein Gateway, aber der Router weiß, was hinter
  ihm hängt: seine ARP-Tabelle nennt IP und MAC, seine Adress- und
  Routingtabelle die Subnetze. Das Standard-Gateway wird von selbst gefragt
  (Community `public`), weitere Router trägt man ein. So wird
  **subnetzübergreifend** gesucht.
- **Eingetragene Bereiche** — `10.20.0.0/24`, `10.20.0.5` oder
  `10.20.0.10-10.20.0.80`, etwa für Netze hinter einem VPN.

**Wie gesucht wird:** Ping und ein paar Verbindungsversuche auf typische Ports
(SSH, SMB, RDP, HTTP, Druckerports …), danach die ARP-Tabelle des Hosts — dort
erscheinen auch Geräte, die jede Anfrage verwerfen. Für jedes gefundene System
kommen Hostname, SSH-Kennung und SNMP-Beschreibung dazu. Den Namen fragt die
Suche auf mehreren Wegen gleichzeitig: Rückwärts-DNS (auch direkt beim DNS des
Hosts und beim Router — die FRITZ!Box kennt jeden per DHCP vergebenen Namen),
mDNS (Macs, Linux mit Avahi, Drucker, NAS, IoT), NetBIOS (Windows, Samba) und
SNMP. Findet keiner einen Namen, liefert das System aber schon über einen Agent,
steht dessen Name da. Daraus wird die
Art geraten: Linux, Windows, Netzwerkgerät, Drucker, NAS, IoT, Smartphone.

**Was empfohlen wird**

| Art | Weg |
|---|---|
| Linux, Windows | HTTPS-Agent — verschlüsselt, mit eigenem Schlüssel |
| Switch, Firewall, Drucker, NAS, Appliance | Syslog — dort läuft kein Agent |
| FRITZ!Box | über einen Agent im selben Netz als Sonde ([FRITZ!Box](../rmm/fritzbox.md)), sonst n8n-Sammler (`server/n8n/rimperio.json`) — sie spricht kein Syslog |
| Smartphone, Tablet | nicht einbindbar |

Die Regel dahinter: **HTTPS-Agent überall dort, wo einer läuft; Syslog nur, wo
nichts anderes geht.** Was davon gespeichert wird und was als Routine wegfällt,
steht unter [Logs](logs.md).

**Linux automatisch einbinden.** Bei einem Linux-System genügt in der
Detailansicht *Automatisch einbinden (SSH)*. RIMPERIO zeigt zuerst den
SSH-Hostschlüssel des Zielsystems — stimmt er, bestätigt man und gibt einen
Benutzer mit `sudo` (nicht root) samt Passwort ein, dazu das **Dienstkonto** für den
Agent (Standard `rimperio`). Der Server verbindet sich, prüft das System, überträgt den
Installer über dieselbe SSH-Verbindung (das Ziel braucht dafür kein Internet) und richtet
den HTTPS-Agent ein. Fertig ist es erst, wenn wirklich Logs ankommen.

Der Agent läuft danach **nicht als root**, sondern unter dem Dienstkonto — fehlt es, legt
der Installer es an (Systemkonto ohne Anmeldung und ohne Passwort). Das Journal liest er
über die Gruppe `systemd-journal`, schreiben darf er nur in sein Verzeichnis. Alles liegt
unter `/opt/RMM/rimperio`; `sudo` braucht nur die Einrichtung. Die Schrittliste zeigt am
Ende, unter welchem Konto der Dienst läuft. Einzelheiten:
[Log-Agent](../../agent/logship/README.md#nicht-als-root-eigenes-dienstkonto).

Die Zugangsdaten werden **nur für diesen einen Vorgang** verwendet: nie
gespeichert, nie ins Tagebuch geschrieben, danach verworfen — auch im
Fehlerfall. Im Tagebuch steht nur, wer wann welches System eingebunden hat und
ob es geklappt hat.

Windows aus der Ferne einzubinden ist bewusst nicht dabei: die Fernverwaltung
ist auf Windows-Clients ab Werk aus und die Wege dahin sind heikel. Für Windows
bleibt der Einzeiler zum Kopieren.

**Automatisch:** Ab Werk sucht RIMPERIO einmal kurz nach dem ersten Start und
danach alle 24 Stunden. Die Suche baut nur Verbindungen auf — eine Firewall mit
Angriffserkennung kann trotzdem anschlagen. Abschalten oder den Takt ändern
unter *Einstellungen* auf der Seite. Jeder Lauf steht im Systemtagebuch
(Bereich „Netzwerksuche“).

Die Schnittstellen, Routen und die ARP-Tabelle des Servers liefert der
[Host-Helfer](../security/hostd.md). Fehlt er, werden nur eingetragene Bereiche
und Router abgesucht, und MAC-Adressen fehlen.

---

## Systemtagebuch

*System → Systemtagebuch* — nur für Administratoren.

Der Anspruch dahinter ist hart formuliert und genau so gemeint: **es darf auf
diesem Server nichts passieren, das hinterher niemand mehr nachvollziehen
kann.** Ein „ich weiß nicht, warum das passiert ist“ soll es nicht geben.

Festgehalten wird jeder Eingriff — Update und Rückfall, Sicherung, Aufräumlauf,
Container-Aktion, geöffnete und geschlossene Konsolen-Sitzung, Anmeldung und
abgewiesene Anmeldung, geänderte Einstellung, erzeugter und zurückgezogener
Schlüssel. Jede Zeile nennt Zeit, Bereich, Vorgang, Verursacher, Absender-IP,
Ziel, Ausgang und Dauer.

Filtern lässt sich nach Bereich, Schweregrad, Zeitraum, Verursacher und
Freitext; „nur Fehlschläge“ gibt es als eigenen Schalter. Neue Einträge laufen
**live** mit — während ein Update läuft oder der Wächter aufräumt, kann man
zusehen statt hinterher nachzulesen.

Das Tagebuch liegt in einer **eigenen Tabelle** (`system_events`). Das ist
Absicht: ein Aufräumlauf, der die Logs kürzt, darf ausgerechnet den Eintrag
„Aufräumlauf hat 4,2 Millionen Zeilen gelöscht“ nicht mitnehmen. Aufgehoben
wird ein Jahr; Fehler und Kritisches bleiben darüber hinaus stehen.

---

## Container und ihre Updates

*RIMPERIO-Server → Container* — nur für Administratoren.

Die Seite beantwortet für jeden Container die einzige Frage, die zählt: **wie
aktualisiere ich das Ding?**

| Gruppe | Was es ist | Weg |
|---|---|---|
| **RIMPERIO selbst** (`rimperio-app-*`) | aus dem Quellcode dieses Projekts gebaut | RIMPERIO-Server → Updates |
| **Fremde Dienste** (`rimperio-ext-*`) | ganz normale Images: PostgreSQL, Caddy, n8n … | hier, auf Knopfdruck |
| **Andere Container** | laufen daneben, gehören nicht dazu | nur zur Information |

„Auf Updates prüfen“ fragt die Registry direkt nach dem Abdruck des benutzten
Tags und vergleicht ihn mit dem lokal vorhandenen Image. Es wird **nichts
heruntergeladen und nichts ausgetauscht** — nur nachgesehen. Dafür braucht es
keinen Zusatzdienst.

Eingespielt wird auf Klick (Bestätigung mit dem Containernamen, Eintrag im
Systemtagebuch) – oder vom **Autopiloten** (*RIMPERIO-Server → Updates*), der neue
Stände der fremden Images von selbst holt, sobald sie da sind. Datenbank-Images
nimmt er nur, wenn das ausdrücklich eingeschaltet ist.

> **Watchtower und Tugtainer sind raus**: Beide brauchten den Docker-Socket für
> etwas, das der Autopilot selbst kann – mit Protokoll und Meldung. Läuft einer
> davon noch, weist die Zusatzdienste-Seite darauf hin und bietet das Entfernen an.

---

## Warum kein Redis (und keine Aufgaben-Warteschlange)

RIMPERIO ist ein Server mit einem Backend-Prozess. Hintergrundaufgaben (Autopilot,
Patch-Läufe, Plattenwächter, Updatequellen …) laufen als asyncio-Schleifen in diesem
Prozess; was einen Neustart überdauern muss, steht in PostgreSQL (Patch-Läufe,
Zustände), langlaufende Host-Aufgaben laufen über `systemd-run` auf dem Host.

Redis (oder Celery, RQ, …) brächte hier keinen Gewinn, aber einen weiteren Dienst, der
gesichert, überwacht und gepatcht werden muss. Sinnvoll würde es erst mit mehreren
Backend-Instanzen hinter einem Lastverteiler – dann wäre auch dort zuerst PostgreSQL
(`SELECT … FOR UPDATE SKIP LOCKED`) die schlankere Warteschlange.

---

## Benutzer und Anmeldung

- **Rollen:** Administrator und Benutzer.
- **MFA/TOTP:** jede gängige Authenticator-App, mit 10 Einmal-Codes.
  10 Fehlversuche → 15 Minuten Sperre. Admins können notfalls zurücksetzen.
- **Passkeys:** Windows Hello, Face ID, Fingerabdruck, Sicherheitsschlüssel.
  Braucht HTTPS mit gültigem Zertifikat.
- **LDAP / Active Directory:** optional. Schlägt die lokale Anmeldung fehl, wird
  zusätzlich das Verzeichnis gefragt. Gruppen lassen sich auf Rollen abbilden.
- **Single Sign-on mit Microsoft 365:** siehe unten.

### Single Sign-on (Microsoft 365 und andere)

*Benutzer & Zugang → Single Sign-on.*

**Warum OpenID Connect und nicht SAML.** Beides erledigt dieselbe Aufgabe. Der
Unterschied liegt in der Rechnung: SAML-Anmeldung für eine eigene, nicht im
Katalog gelistete Anwendung verlangt bei Microsoft einen kostenpflichtigen
Entra-ID-Plan. Eine App-Registrierung mit OpenID Connect — also OAuth 2.0 mit
Identitätsschicht — ist in **jedem** Microsoft-365-Tarif enthalten, auch im
kostenlosen. Sicherheitstechnisch gelten beide als gleichwertig, und OIDC ist
der Weg, den Microsoft selbst empfiehlt.

Einzurichten ist es in fünf Minuten; die Seite zeigt die Rückadresse zum
Kopieren und führt Schritt für Schritt durchs Entra-Portal. Gebraucht werden
Verzeichnis-ID (Mandant), Anwendungs-ID und ein Client-Geheimnis. Als
Verzeichnis-ID gilt nur die des eigenen Mandanten (GUID oder
`firma.onmicrosoft.com`) — `common`, `organizations` und `consumers` nimmt
RIMPERIO nicht an: dahinter steht jedes Microsoft-Konto der Welt.

Wer Administrator wird, entscheidet nicht der Zufall: entweder über die
Objekt-ID einer Entra-Gruppe oder über eine App-Rolle (`RIMPERIO.Admin`). Steht
beides leer, bekommt jeder die Standardrolle — ab Werk **Benutzer**. Zusätzlich
lassen sich zugelassene Domänen eintragen.

Die Anmeldung mit Benutzername und Passwort bleibt bewusst daneben bestehen:
Wäre sie weg, würde ein Fehler beim Identitätsanbieter alle aussperren — auch
den Administrator, der ihn wieder geradeziehen müsste.

Andere Anbieter (Keycloak, Authentik, Google Workspace, Okta) gehen über
dieselbe Einstellung; statt der Verzeichnis-ID trägt man dort die Adresse des
Discovery-Dokuments ein.

**Zweitfaktor.** Wer über Single Sign-on kommt, hat die MFA beim Anbieter
schon bestanden (Entra-MFA, Conditional Access). Der RIMPERIO-eigene
Zweitfaktor wird dann nicht noch einmal abgefragt — weder im Web noch in der
App. Für die Anmeldung mit Benutzername und Passwort gilt er weiter.

**In der App** (ab App 0.4.0, Server ab 0.8.0) erscheint derselbe Knopf auf dem
Anmeldeschirm. Die Anmeldung läuft im Browser des Handys bei Microsoft — dort,
wo auch Authenticator und eine bestehende Microsoft-Sitzung greifen — und
kehrt danach in die App zurück. In Entra ID ist dafür **nichts zusätzlich**
einzutragen: Microsoft schickt wie im Web auf `/api/auth/sso/callback`, erst
RIMPERIO reicht die Anmeldung an die App weiter. Der Einmal-Schlüssel dafür
ist an einen Prüfwert gebunden, den nur die App kennt (wie PKCE); fängt ein
anderes Programm ihn ab, kann es nichts damit anfangen.

### Zugangsschlüssel für Agents

*Geräte → Zugangsschlüssel* — nur für Administratoren.

Drei Arten, und die Art entscheidet, was der Schlüssel darf:

| Art | Darf | Gedacht für |
|---|---|---|
| **Einladung** | nur einen Geräteschlüssel anfordern | das Anschließen eines Rechners — der übliche Fall |
| **Gerät** | nur für sein Gerät liefern, nur sich selbst abmelden | wird beim Anmelden automatisch erzeugt |
| **Generalschlüssel** | alles: anmelden, für jedes Gerät liefern, jedes abmelden | Sammler wie n8n, die für fremde Geräte einliefern |

Beim Installieren tauscht der Agent den mitgegebenen Schlüssel selbst gegen
einen **eigenen**, der nur für diesen Rechner gilt. Geht ein Gerät verloren,
entwertet man genau diesen einen — die anderen laufen weiter. Beim
Deinstallieren wird er auf dem Server zurückgezogen.

**Gibt es schon ein Gerät mit demselben Namen**, übernimmt eine Einladung es
nur, wenn die Anmeldung von einer Adresse kommt, von der das Gerät bisher
schon gesprochen hat. Das ist der Normalfall bei einer Neuinstallation oder
wenn der Fernwartungs-Agent zum Log-Agent dazukommt. Der Hostname allein ist
kein Beweis: Sonst könnte jeder mit einer Einladung „dc01“ nennen und bekäme
die Karte des echten Rechners samt dessen Befehlen. Kommt die Anmeldung von
woanders, lehnt RIMPERIO sie mit dem Hinweis „Ein Gerät mit diesem Namen gibt
es bereits“ ab. Dann eine Einladung **für genau dieses Gerät** anlegen (Feld
„Für ein vorhandenes Gerät“) oder den Generalschlüssel nehmen. Eine Einladung
des Betreibers meldet nur Geräte des Betreibers an, nie die eines Mandanten.

**Ein Schlüssel wird genau einmal angezeigt**, direkt nach dem Erzeugen.
Danach steht in der Datenbank nur noch seine Prüfsumme; auslesen kann ihn
niemand mehr — auch kein Administrator, auch nicht über einen Datenbankabzug.
Wer ihn verlegt, würfelt ihn neu.

Schlüssel aus früheren Fassungen liegen noch im Klartext und sind als solche
markiert. Der Knopf „In den geschützten Speicher überführen“ trägt die
Prüfsumme nach und löscht den Klartext; **die Schlüssel bleiben dabei gültig**,
auf den Geräten ändert sich nichts.

---

## Erscheinungsbild

Einstellungen → Erscheinungsbild: Firmenname, Slogan, Logo, Favicon,
Primärfarbe, Standard-Theme und eigenes CSS.

Die Zustandsfarben leiten sich aus der Markenfarbe ab — eine geänderte
Primärfarbe zieht überall mit. Ohne eigenes Logo steht das RIMPERIO-Zeichen.

---

## Weiter

- [Updates](../updates/README.md)
- [Sicherung](../backup/README.md)
- [Integrationen](../integrations/README.md)
