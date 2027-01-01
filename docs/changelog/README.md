# Changelog

Änderungen werden **pro Bereich** dokumentiert. Versionsformat: **[Semantic Versioning 2.0.0](https://semver.org/lang/de/)**
— `MAJOR.MINOR.PATCH`, ab `0.0.1`. Ältere Einträge tragen noch den Zeitstempel `JJJJ.MM.TT.HH.MM.SS`.

← [Zur Übersicht](../README.md) · [Alle Dokumente](../README.md)

---

## Wo steht was

| | |
|---|---|
| **[Release-Verlauf](releases.md)** | Die Versionsgeschichte des Gesamtprojekts — was in welchem Release dazukam. Stand früher in der Haupt-README. |
| [Agents](agents.md) | Linux- und Windows-Installer, Forwarder |
| [Backend](backend.md) | FastAPI-API |
| [Frontend](frontend.md) | Vue-Oberfläche |
| [Datenbank](database.md) | Schema und Migrationen |
| [Syslog](syslog.md) | Syslog-Empfänger |

## Versionsschema

Seit `0.0.1` folgt RIMPERIO dem allgemeinen Standard **Semantic Versioning 2.0.0**:

| Teil | Wird erhöht, wenn … | Beispiel |
|------|---------------------|----------|
| `PATCH` | nur Fehler behoben werden, nichts Neues dazukommt | `0.4.2` → `0.4.3` |
| `MINOR` | neue Funktionen dazukommen und alles Bisherige weiter funktioniert | `0.4.3` → `0.5.0` |
| `MAJOR` | der Besitzer sie freigibt, siehe [Hauptversion](#hauptversion). Ab `1.0.0` gehört dazu alles Inkompatible (API, Datenbank ohne Selbst-Umbau, Agent-Protokoll) | `1.4.2` → `2.0.0` |
| `-vorab` | ein Stand zum Testen vor dem Release, wird als **Prerelease** veröffentlicht | `1.0.0-rc.1` |

- `0.y.z` heißt „in Entwicklung“. Auch Inkompatibles hebt hier nur `MINOR` an. Nach `0.99` kommt `0.100`, nie von selbst `1.0`.
- Das Release-Tag ist immer `v` + Version: `VERSION` = `0.0.1` → Tag `v0.0.1`.
- Build-Angaben (`+…`) werden nicht verwendet.
- Die alten Zeitstempel-Versionen (`2026.11.25.22.00.00`, Tags `v2026.11.25`) bleiben lesbar und gelten
  **immer als älter** als jede SemVer-Version. Eine vierstellige Jahreszahl vorne ist darum nie ein SemVer-Major.

## Hauptversion

**Die erste stabile Fassung heißt: Alles, was drin ist, funktioniert.** Was noch wackelt, wird vorher repariert oder entfernt.

| Produkt | Jetzt | Stabil ab | Wann |
|---|---|---|---|
| RIMPERIO-Server (mit Agents) | `0.y.z` | **`1.0.0`** | wenn alle offenen Fehler und Aufgaben erledigt sind |
| MGMT RIMPERIO (App) | `0.y.z` | **`1.0.0`** | zusammen mit dem Server |
| MDM RIMPERIO (App auf verwalteten Geräten) | `1.y.z`, angezeigt als **Beta** | **`2.0.0`** | wenn dort alles geht, unabhängig von den anderen |

**Warum MDM 2.0.0 und nicht 1.0.0?** Die Reihe begann zu früh bei 1.1. Zurück geht es nicht: Android und der Server nehmen nur höhere
Versionen an, und der Server schaltet Funktionen ab bestimmten 1.x-Nummern frei. Die 2.0.0 ist bei MDM also „die 1“; ab dann
verschwindet das Wort „Beta“ in App und Oberfläche von selbst.

Feste Regeln, für Menschen und KI-Sitzungen:

1. **Nur der Besitzer gibt eine Hauptversion frei**, ausdrücklich und für ein bestimmtes Produkt. Nie aus dem Fortschritt, aus
   einer großen Funktion oder aus einer inkompatiblen Änderung ableiten. Im Zweifel fragen.
2. Ohne Freigabe gibt es nur `PATCH` (Fehler behoben) und `MINOR` (Neues).
3. **Nie eine Version senken** und nie eine veröffentlichte noch einmal vergeben.
4. Die Sperre steht in `.github/hauptversion` (Server) und `.github/hauptversionen` (App-Repository). Ist die Nummer höher als dort
   erlaubt, wird die CI rot. Die Zahl dort ändert nur, wer die Freigabe hat, im selben Pull Request wie die neue Hauptversion.

## Version anheben

Maßstab ist die Datei **`VERSION`**. Von Hand an mehreren Stellen nachziehen muss man nichts mehr — das macht
[`scripts/version.sh`](../../scripts/version.sh):

```bash
scripts/version.sh bump patch      # Fehlerbehebung
scripts/version.sh bump minor      # neue Funktion
scripts/version.sh bump major      # nur mit Freigabe des Besitzers, sonst Abbruch
scripts/version.sh set 0.101.0-rc.1  # genau diese Version
scripts/version.sh check           # stimmt alles? (läuft auch in der CI)
```

Es schreibt die Nummer nach `VERSION`, `server/backend/app/config.py` (`app_version`),
`server/frontend/package.json` + `package-lock.json` und `install.sh` (`RIMPERIO_VERSION`). Der Agent (exe,
MSI, Linux) liest `VERSION` beim Bauen selbst. Dazu gehört ein Abschnitt `## v<VERSION> (Datum) – Titel` in
[`releases.md`](releases.md) — ohne ihn schlägt `check` fehl.

Nach dem Merge auf `main` legt `.github/workflows/auto-release.yml` Tag und Release an und baut den Agent.

10.18.22.00.00 |
| Frontend | 2026.10.18.22.00.00 |
| Syslog | 2026.10.11.20.00.00 |
| Datenbank / Deployment | 2026.10.11.20.00.00 |

---

## Konventionen

- Neueste Version steht oben.
- Kategorien: **Added**, **Changed**, **Fixed**, **Removed**, **Security**
  (bzw. Neu, Geändert, Behoben, Entfernt, Sicherheit).
- Ein Änderungsblock pro Version — die **Projektversion**, in der die Änderung erscheint
  (`## 0.0.2`). Der `Version:`-Eintrag im Datei-Kopf trägt ab `0.0.1` ebenfalls die
  Projektversion, in der die Datei zuletzt geändert wurde.
- Nur den Bereich versionieren und eintragen, der tatsächlich geändert wurde.
- Ein Eintrag sagt, **was** sich geändert hat und **warum** — nicht, welche Zeile
  angefasst wurde. Bei Fehlerbehebungen gehört die Ursache dazu.
