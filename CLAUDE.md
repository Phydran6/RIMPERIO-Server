# Hinweise für Claude-Sessions

## Vor jedem Push prüfen

Jeder fehlgeschlagene CI-Lauf schickt dem Besitzer eine Mail. Darum **vor jedem
`git push`** lokal prüfen und erst pushen, wenn alles grün ist:

```bash
bash scripts/check.sh            # Version, Backend, Agent, Cluster, ISO, Frontend
bash scripts/check.sh version    # nur die Versionsprüfung (schnell)
```

Das sind dieselben Prüfungen wie in `.github/workflows/ci.yml`, ohne MSI
(braucht Windows) und ohne Smoke (kompletter Stack, läuft nur in der CI).

Lieber Zwischenstände lokal committen und **einmal** pushen, wenn die Arbeit
fertig und geprüft ist, statt viele halbfertige Stände nacheinander.

## Mergen: CI grün → sofort mergen

Wunsch des Besitzers: **Ist die CI eines eigenen Pull Requests grün (CI und
Smoke), sofort selbst mergen** – ohne nachzufragen. Das Release entsteht danach
automatisch (`auto-release.yml` bei geänderter `VERSION` auf `main`, Agents
über `agent-release.yml`). Ist die CI rot: Ursache beheben, erneut prüfen,
dann mergen. Gemergt wird über die API:

```bash
gh api -X PUT repos/Phydran6/RIMPERIO-Server/pulls/<NR>/merge -f merge_method=merge
```

Bei mehreren Ausbaustufen eine nach der anderen: PR, CI grün, mergen, dann die
nächste Stufe vom aktuellen `main` aus.

## Unterschrift: nur der Besitzer

Der Prod-Server des Besitzers nimmt nur Releases an, die er selbst unterschrieben oder mit
seinem Passkey freigegeben hat (`docs/security/release-signing.md`). Darum darf bei grüner CI sofort gemergt werden.
Claude unterschreibt nie, erzeugt oder verlangt nie den geheimen Schlüssel und fügt keine
`release-manifest.txt.sig` an Releases an. Änderungen an der Prüfung
(`rimperio-update.sh`, `rimperio-trust.sh`, `rimperio-sign.sh`, `releasetrust.py`, `trust.go`,
`passkey.go`, `releaseapprove.py`, `provenance.py`,
`.github/rulesets/`) im PR-Text ausdrücklich nennen und die Prüfung nie abschwächen.

## Version (Semantic Versioning)

Maßstab ist die Datei `VERSION`. Nie einzelne Stellen von Hand ändern, sondern:

```bash
bash scripts/version.sh bump patch|minor
bash scripts/version.sh set 0.8.0
```

**Hauptversionen gibt nur der Besitzer frei**, ausdrücklich und je Produkt. Claude hebt `MAJOR` nie von sich aus an, auch nicht bei
Inkompatiblem oder nach `0.99` (dann kommt `0.100`), senkt nie eine Version und ändert `.github/hauptversion` nur mit dieser Freigabe.

| Produkt | Jetzt | Erste stabile Fassung („alles geht“) |
|---|---|---|
| Server | `0.y.z` | `1.0.0`, wenn alle offenen Fehler und Aufgaben erledigt sind |
| MGMT RIMPERIO | `0.y.z` | `1.0.0`, zusammen mit dem Server |
| MDM RIMPERIO | `1.y.z` (Beta) | `2.0.0`, sobald dort alles geht – nie zurück auf 0.x oder 1.0.0 |

Ausführlich: `docs/changelog/README.md#hauptversion`.

Dazu gehört ein Eintrag `## v<VERSION> (Datum) – Titel` in
`docs/changelog/releases.md`, sonst schlägt `scripts/version.sh check` fehl.
Wird `main` in den Branch übernommen und hat sich dort die Version geändert,
danach erneut `scripts/version.sh check` laufen lassen.

## Wann die CI läuft

- `CI` und `Smoke` laufen bei jedem Pull Request und bei jedem Push auf `main`.
- Ein neuer Commit im selben PR bricht den laufenden Lauf ab.
- `ISO Release` (Bau + QEMU-Installationstest, dauert lange) läuft bei Tags
  und bei Pull Requests, die `server/iso/**` oder den Workflow ändern.
- Ein Branch ohne PR wird nicht automatisch geprüft (von Hand über
  „Run workflow“ möglich).

## Dateiköpfe

Skripte und Workflows tragen einen Kopf (`Datei`, `Projekt`, `Autor`,
`Version`, `Beschreibung`). Bei Änderungen `Version` auf den aktuellen
Zeitstempel `JJJJ.MM.TT.HH.MM.SS` setzen und die Beschreibung mitpflegen.
