# Logs: Rauschfilter, Sperrregeln, Aufbewahrung

Was wird gespeichert, was fällt weg, und wie lange bleibt der Rest liegen?
Alles hier steht in der Oberfläche unter *Logs → Log-Handling & Rauschen*.

← [Betrieb](README.md) · [Alle Dokumente](../README.md)

---

## Der Weg einer Zeile

1. **Rauschfilter** — bekannte Routine fällt weg oder zählt nur als Info.
2. **Eigene Sperrregeln** — was im eigenen Netz niemand braucht.
3. **Dubletten** — dieselbe Info-, Hinweis- oder Debug-Zeile innerhalb von fünf
   Minuten wird hochgezählt („×1.200“) statt neu gespeichert.
4. **Speichern**, dann Aufbewahrung nach Stufen.

Warnungen und Fehler laufen durch, ohne zusammengefasst zu werden.

## Rauschfilter

Ein Rechner schreibt am Tag tausende Zeilen, die nur sagen, dass er läuft: Cron
hat eine Aufgabe gestartet, eine Sitzung ging auf und wieder zu, ein Dienst wurde
nach Plan angestoßen. Diese Routine kennt der Rauschfilter und lässt sie weg. Er
ist **ab Werk eingeschaltet**.

| Stufe | Was bleibt |
|---|---|
| **Standard** (Voreinstellung) | alles außer der bekannten Routine — auch jede Zeile, die der Filter nicht kennt |
| **Streng** | Warnungen und Fehler; von Info und Hinweis nur Anmeldungen, Dienste, Updates, Sicherungen, Neustarts |
| **Aus** | alles |

**Wo er greift.** Der RIMPERIO-Agent (ab 0.64.0) lässt die Zeilen schon auf dem
Rechner weg — sie werden gar nicht erst übertragen. Für ältere Agents, den
Log-Agent und Syslog-Geräte prüft der Server beim Empfang. Ein Agent übernimmt
eine Änderung mit dem nächsten Check-in, der Server innerhalb von 30 Sekunden.
Nur Logs der FRITZ!Box laufen am Filter vorbei.

**Was wegfällt**, steht mit einem Beispiel je Regel in der Oberfläche, nach
Bereichen geordnet. Dort zeigt eine Zahl, wie viele Zeilen die Regel in den
letzten sieben Tagen weggelassen hat, und ein Haken schaltet sie einzeln ab.

**Was nie wegfällt**

- Fehlgeschlagene Anmeldungen, Abstürze, neue Dienste, Konten und Aufgaben,
  gelöschte Protokolle.
- Warnungen und Fehler — bis auf wenige bekannte Fehlalarme. Die bleiben meist
  stehen und zählen nur noch als Info (in der Oberfläche gekennzeichnet). Ganz
  weg fallen von ihnen der DCOM-Hinweis 10016, WMI-Abfragen und die
  Objektüberwachung von Windows.
- Info-Zeilen, in denen ein Wort wie „failed“, „error“ oder „Fehler“ steht:
  Greift eine Regel nur nach dem Programmnamen, macht sie davor halt.

**Debug-Zeilen** fallen in der Stufe Standard weg. Wer sie braucht, stellt die
Agent-Logs auf „Ab Stufe: Debug“ (*Aufbewahrung & Dubletten*); dann bleiben sie.
Für Syslog-Geräte genügt es, die Regel „Debug-Zeilen“ (Bereich *Allgemein*)
abzuschalten.

### Eine Zeile fehlt?

1. Im Reiter *Rauschfilter* den Bereich öffnen — die Beispiele zeigen, welche
   Regel infrage kommt — und den Haken entfernen.
2. Zur Probe die Stufe auf *Aus* stellen: Kommt die Zeile dann, war es der
   Filter; kommt sie nicht, liegt es am Gerät oder an einer Sperrregel.

Weggelassene Zeilen sind nicht gespeichert und lassen sich nicht zurückholen. Auf
dem Rechner selbst stehen sie weiterhin im Journal bzw. Ereignisprotokoll.

## Eigene Sperrregeln

Der Reiter *Rauschen* zeigt, was nach dem Filter noch am meisten Platz frisst.
„Sperren“ legt aus einer Zeile eine Regel an — für dieses Gerät oder für alle,
wahlweise „nur kurz behalten“ (als Debug gespeichert, kürzeste Frist). Regeln
gelten für Agents und Syslog.

## Aufbewahrung nach Stufen

| Debug | Info | Hinweis | Warnung | Fehler | Kritisch |
|---|---|---|---|---|---|
| 1 Tag | 7 Tage | 14 Tage | 60 Tage | 180 Tage | 365 Tage |

Die allgemeine Aufbewahrung (*Einstellungen → Aufbewahrung*) bleibt die
Obergrenze. Geht der Plattenplatz aus, kürzt der Plattenwächter weiter — siehe
[Platte läuft voll](README.md#platte-läuft-voll).

## Technik

Die Regeln stehen in
[`server/backend/app/lognoise.json`](../../server/backend/app/lognoise.json), geprüft
wird in `lognoise.py` (Backend und Syslog-Empfänger) und in
[`agent/internal/core/lognoise.go`](../../agent/internal/core/lognoise.go).
`scripts/lognoise.sh sync` verteilt eine Änderung; Beispielzeilen in
`server/backend/tests/lognoise_samples.json` prüfen beide Seiten gegeneinander.
