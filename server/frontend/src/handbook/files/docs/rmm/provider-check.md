# Provider-Check – liefert die Leitung, was sie soll?

RIMPERIO misst für jedes Modem **alle 30 Minuten** Download und Upload der Internetleitung
und vergleicht das mit dem, was das Modem bzw. der Vertrag sagt. Liegt die Leitung **länger
als 4 Stunden deutlich darunter**, meldet RIMPERIO eine **Provider-Störung** – mit allen
Zahlen, die der Anbieter für eine Störungsmeldung braucht. Einzelne Ausreißer, ein kurzer
Einbruch am Abend oder eine höhere Latenz lösen nichts aus.

← [Fernwartung](README.md) · [FRITZ!Box](fritzbox.md) · [SNMP](snmp.md) · [Dokumentation](../README.md)

In der Oberfläche: *Geräte → NAS, FRITZ!Box & Spezialsysteme → Provider-Check*, außerdem
der Reiter **Provider-Check** auf der Seite jeder FRITZ!Box und eine Karte beim SNMP-Gerät
(Digitalisierungsbox).

## Von selbst eingerichtet (Standard-Check)

| Modem | Woher die Leitungsrate kommt | Wer misst |
|---|---|---|
| **FRITZ!Box** (über den Agent als Sonde) | TR-064 `GetCommonLinkProperties` – bei DSL die Synchronisation, bei Kabel und Glasfaser die bereitgestellte Rate. Dazu die Byte-Zähler der Box (`GetAddonInfos`) während des Tests | die Sonde der Box |
| **Digitalisierungsbox Smart 4** (und andere bintec-elmeg-Router) als SNMP-Gerät mit Vorlage **„DSL-Leitung“** | VDSL2-LINE-MIB (`xdsl2ChStatusActDataRate`) bzw. ADSL-LINE-MIB | der Agent, der das SNMP-Gerät abfragt |
| **Andere Router** | – (*Leitung ohne Modem*: nur Vertragswerte) | ein gewählter Agent im Netz |

Jede FRITZ!Box und jedes SNMP-Gerät mit der Vorlage „DSL-Leitung“ bekommt den Check
innerhalb einer Minute von selbst. Abschalten und entfernen geht in den Einstellungen des
Checks. Ein entfernter Check kommt nicht von selbst wieder; *Wieder anlegen* steht auf der Seite
des Modems (Reiter bzw. Karte *Provider-Check*) und behält die Einstellungen, nicht die Messungen.

**Digitalisierungsbox einbinden:** In der Box SNMP (lesend) einschalten, dann unter
*Geräte → Netzwerkgeräte (SNMP)* hinzufügen – RIMPERIO schlägt „DSL-Leitung“ anhand der
Gerätebeschreibung vor (sonst von Hand anhaken). *Abfrage durch* auf einen Agent im Netz der
Box stellen; derselbe Agent misst dann auch die Leitung. Nennt die Box per SNMP keine
Leitungsrate, bitte die **Vertragswerte** im Check eintragen.

Voraussetzung ist ein **RIMPERIO-Agent ab Version 0.23.0** im Netz des Modems (Windows oder
Linux; das Agent-Update bringt bestehende Agents automatisch auf den Stand).

## Wie gemessen wird

- Der Agent misst Ping, dann **8 s Download** und **8 s Upload** mit je 4 Verbindungen gegen
  `https://speed.cloudflare.com` (einstellbar, siehe unten). Gezählt wird nach einer kurzen
  Anlaufzeit, beim Upload nur, was der Testserver bestätigt hat.
- **Erwartung:** Vertragswerte, wenn eingetragen – sonst die Leitungsrate laut Modem. Bei einer
  FRITZ!Box, die über LAN 1 hinter einem anderen Modem hängt (Zugang „Ethernet“), oder bei LTE
  sagt die Box nichts über die Leitung des Anbieters: dann bitte Vertragswerte eintragen, bis
  dahin zeichnet RIMPERIO nur auf.
- **Hausverkabelung:** Hängt der messende Rechner laut FRITZ!Box nur am WLAN oder an einem
  100-Mbit-Port, deckelt RIMPERIO die Erwartung darauf (90 % des Ports, 50 % der WLAN-Rate) –
  sonst würde der Check die eigene Verkabelung als Provider-Störung melden. Besser: einen Agent
  per Kabel wählen.
- **Belegte Leitung:** Bei einer FRITZ!Box liest RIMPERIO vor und nach jeder Richtung die
  Byte-Zähler der Box. Lädt nebenher jemand etwas herunter, sieht die Box den ganzen Verkehr,
  der Agent nur seinen Teil – **der höhere Wert zählt**. So führt Last im Büro nicht zu einer
  falschen Störung.

## Wann gemeldet wird

| Begriff | Bedeutung |
|---|---|
| **zu langsam** | Download *oder* Upload unter **50 %** der Erwartung (Schwelle einstellbar) |
| **beobachtet** (gelb) | seit der ersten zu langsamen Messung – es wird noch nichts gemeldet |
| **Provider-Störung** (rot, Meldung) | seit mindestens **4 Stunden** (einstellbar) beobachtet, mindestens 3 gültige Messungen, davon mindestens **75 %** zu langsam |
| **Entwarnung** | **zwei gute Messungen hintereinander** – ein einzelner guter Wert setzt nichts zurück |

- Fehlgeschlagene Messungen (Internet getrennt, Agent weg, Testserver nicht erreichbar) zählen
  weder dafür noch dagegen. Einen Totalausfall meldet die Überwachung des Modems selbst
  (*FRITZ!Box meldet ein Problem*, *SNMP-Gerät meldet ein Problem*).
- **Latenz** (Ping, Schwankung) wird aufgezeichnet und angezeigt, löst aber nie eine Meldung aus.
- Eine Leitung, die ständig zwischen gut und schlecht springt (unter 75 % schlecht), bleibt
  *beobachtet* und wird nicht gemeldet.

Die Meldung **Provider-Störung (Leitung zu langsam)** ist ab Werk an (*Überwachung →
Meldungen*, App). Ihr Text lässt sich so an den Anbieter weitergeben:

```
Die Internetleitung „Büro Köln“ liefert seit 4 h 30 min deutlich weniger als erwartet (Schwelle 50 %).
Download: Median 31,2 Mbit/s von 117 Mbit/s laut Modem (27 %)
Upload: Median 35,0 Mbit/s von 46,7 Mbit/s laut Modem (75 %)
Leitung laut Modem: 117 Mbit/s / 46,7 Mbit/s (DSL)
Ping: Median 14,2 ms
Messungen seit 10.12. 08:00 Uhr: 10, davon 10 zu langsam.
Externe IP: 203.0.113.7
```

## Einstellungen je Leitung

| Feld | Vorgabe | |
|---|---|---|
| Vertrag Download / Upload | leer = laut Modem | gebuchte Bandbreite in Mbit/s |
| Schwelle | 50 % | darunter ist eine Messung „zu langsam“ |
| Melden nach | 4 h | so lange muss es so gehen |
| Messen alle | 30 min | 10 min bis 24 h |
| Messdauer je Richtung | 8 s | 3–30 s |
| Mandant | der des Modems | nur für den Betreiber; das Modem wandert mit |
| Misst | automatisch | Sonde der FRITZ!Box bzw. SNMP-Poller, oder ein anderer Agent |
| Speedtest-Dienst | `https://speed.cloudflare.com` | eigener Dienst mit derselben Schnittstelle (`GET /__down?bytes=N`, `POST /__up`), nur HTTPS. Vorgabe für alle: Umgebungsvariable `RIMPERIO_SPEEDTEST_URL` |

**Datenmenge:** Jede Messung lädt je Richtung so viel, wie die Leitung in 8 s hergibt – bei
250 Mbit/s etwa 250 MB, also rund 12 GB am Tag. Bei Volumentarifen (LTE) das Intervall
verlängern oder den Check abschalten. Während der wenigen Sekunden ist die Leitung ausgelastet.

## Agent

Der Test kommt über dieselbe Warte-Verbindung wie die [Weiterleitung](../../agent/README.md#weiterleitung-für-geräte-am-standort)
(Art `speedtest`), es bleibt bei *nur ausgehend*. Der Agent spricht nur HTTPS, misst höchstens
30 s je Richtung mit höchstens 8 Verbindungen und immer nur einen Test zur Zeit. Abschalten:
`"speedtest": "off"` in `agent.json` oder `RIMPERIO_SPEEDTEST=off` – der Agent kündigt die
Fähigkeit dann nicht mehr an.

## API

| Aufruf | Zweck |
|---|---|
| `GET /api/linechecks` | Liste (`?fritz_id=` bzw. `?snmp_device_id=` für das Modem, `?removed=true` für entfernte) |
| `GET /api/linechecks/summary` | Zahl je Status |
| `GET /api/linechecks/agents` | Agents, die messen können (Admin) |
| `GET /api/linechecks/{id}` | Detail mit Messungen (`hours`, Standard 168) |
| `POST /api/linechecks` | Leitung ohne Modem: `{name, agent_id, booked_down_mbps, booked_up_mbps}` (Admin) |
| `PUT /api/linechecks/{id}` | Einstellungen (Admin) |
| `POST /api/linechecks/{id}/run` | jetzt messen, dauert etwa 30 s (Admin) |
| `DELETE /api/linechecks/{id}` | Check samt Messungen entfernen (Admin) |
| `POST /api/linechecks/{id}/restore` | entfernten Check eines Modems wieder anlegen (Admin) |

Mandanten: Ein Check gehört dem Mandanten seines Modems; Mandanten-Konten sehen nur ihre eigenen.
Der Betreiber ordnet ihn in den Einstellungen des Checks oder unter *Benutzer → Mandanten →
Zuordnen* zu – Check und Modem wandern dabei immer gemeinsam. Der messende Agent bleibt, wo er ist;
soll der Kunde selbst *Jetzt messen* können, auch den Agent zuordnen.
