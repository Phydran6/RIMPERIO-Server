# Kindersicherung

Eltern legen je Kind einmal fest, wann und wie lange es seine Geräte benutzen darf. Das gilt dann überall: auf Handy und
Tablet, am PC und – über die FRITZ!Box – auch an Konsole und Fernseher. Zu finden unter
**Mobilgeräte → Kindersicherung**, wenn RIMPERIO auf [Family](../mdm/README.md#enterprise-oder-family) steht. Familiengeräte ohne
Regeln – etwa das Handy der Eltern – gehören nicht hierher, sondern nur unter *Geräte*.

← [Dokumentation](../README.md)

---

## Was geht wo?

| | Android | iPhone, iPad | PC (Windows, Linux) | über die FRITZ!Box |
|---|---|---|---|---|
| Feste Zeiten, Pause sofort | ja | ja ¹ | ja | ja, sperrt das Internet |
| Höchstzeit am Tag, Zeit je App | ja | nein ² | ja | nein |
| Apps und Programme sperren | ja | ja ¹ | ja | nein |
| Lernzeit (nur Lern-Apps) | ja | ja ¹ | wie freie Zeit | Internet bleibt an |
| Webfilter | ja, im Chrome-Browser; mit [Filter-DNS](../mdm/README.md#einstellungen-steuern-android) überall | ja ¹ | nein | nein |
| Neue Apps erst nach Nachfrage | ja | über Apples Kaufanfrage ³ | nein | nein |
| Wirkt ohne Netz | ja | letzter Stand | ja | – |

¹ Nur auf **betreuten** Geräten (Apple Configurator oder Apple Business, siehe [Mobilgeräte](../mdm/README.md)). Die
Umschaltung kommt per Push – ohne Netz bleibt der letzte Stand.
² Apple gibt Nutzungszeiten nicht an Verwaltungen wie RIMPERIO weiter. Wer ein Minutenkonto fürs iPhone braucht, nimmt
zusätzlich Apples *Bildschirmzeit* über die Familienfreigabe.
³ *Einstellungen → Familie → Kind → Kaufanfrage*.

Telefon, Nachrichten und Uhr gehen auf Handys immer.

## Einrichten

1. *Mobilgeräte → Einrichtung*: **Family** wählen. Danach steht *Kindersicherung* im Menü.
2. **Kind hinzufügen** und eintragen, wer die Eltern sind. Eltern brauchen nur einen gewöhnlichen Benutzer, keine Admin-Rechte.
   Sie sehen nur ihre Kinder.
3. **Geräte verbinden** (nur Admins):
   - **Handy oder Tablet:** in der App beim Kind *Handy oder Tablet hinzufügen*, im Web unter
     [Mobilgeräte → Registrieren](../mdm/README.md#gerät-einladen) mit dem Kind unter „Für wen?“. Zeiten und App-Sperren brauchen die
     volle Verwaltung: *Android, neu oder zurückgesetzt* oder ein betreutes iPhone. Ein Android-Handy, das schon benutzt wird, stellt
     ihr [am Handy selbst um, ohne es zurückzusetzen](../mdm/README.md#volle-verwaltung-ohne-zurücksetzen). Schon registrierte
     Geräte lassen sich beim Kind verbinden. Android braucht „RIMPERIO Verwaltung“ ab 1.1.0.
   - **PC**: Agent ab 0.67.0. Das Kind bekommt ein **eigenes Konto ohne Administratorrechte**; dieses Konto wählt ihr aus.
     Wer sich mit einem anderen Konto anmeldet, ist nicht betroffen.
   - **FRITZ!Box**: [anbinden](../rmm/fritzbox.md), dann das Gerät aus der Liste wählen.
4. Unter **Regeln** Zeiten, Apps und Internet einstellen.

## Im Alltag

- **Pause** sperrt sofort (am PC nach einem kurzen Hinweis) und bleibt, bis jemand sie beendet. „Pause für alle“ auf der Übersicht ruft zum Essen.
- **Mehr Zeit** verlängert die Höchstzeit von heute. Ohne Höchstzeit verschiebt sie das Ende; außerhalb der Gerätezeit gibt
  sie genau so lange frei.
- **Lernzeit** lässt nur die Lern-Apps zu. **Alles freigeben** hebt Zeiten und Höchstzeit für eine Weile auf.
- **Ferien** bis zu einem Datum: Jeder Tag zählt wie Samstag.
- **Wünsche:** Das Kind bittet auf seiner Seite oder in der App um mehr Zeit, auf Android auch um neue Apps. Die Eltern bekommen
  eine Benachrichtigung und entscheiden mit einem Tipp. Ein Wunsch nach Zeit verfällt von selbst.

### Seite des Kindes

Jedes Kind hat eine eigene Seite ohne Anmeldung. Sie zeigt, was gerade gilt, und den Knopf „Mehr Zeit“. Der Link steht beim
Kind unter *Heute*. Wer ihn kennt, sieht den Stand und kann bitten – mehr nicht. Auf betreuten iPhones liegt die Seite von
selbst auf dem Home-Bildschirm und geht auch während einer Sperre.

## Am PC

Zehn, fünf und eine Minute vorher kommt ein Hinweis. Danach sperrt der Agent den Bildschirm; Programme laufen weiter, nichts
geht verloren. Meldet sich das Kind wieder an, sperrt er nach ein paar Sekunden erneut.

- Gezählt wird nur, wenn das Kind angemeldet und der Bildschirm nicht gesperrt ist.
- **Windows** trennt die Sitzung (wie „Benutzer wechseln“).
- **Linux** braucht systemd-logind. Lässt sich ein Bildschirm nicht sperren, etwa auf der Konsole, endet die Sitzung nach etwa
  einer Minute. Hinweise brauchen `notify-send`.
- **Linux, Agent älter als 0.67.0:** Das Hilfsskript erneuert sich mit dem Update. Steht beim Gerät „Hilfsskript ist älter“,
  den Agent einmal neu installieren.
- Zeiten je Programm zählen, solange es läuft, auch im Hintergrund.

## Grenzen

- Ein Kind mit Administratorrechten am PC kann den Agent abschalten. RIMPERIO meldet dann, dass der Rechner nicht antwortet.
- Die FRITZ!Box erkennt Geräte an der MAC-Adresse. Bei Handys die *private WLAN-Adresse* fürs eigene WLAN ausschalten.
  Mobilfunk sperrt sie nicht.
- Ein Filter-DNS sperrt Seiten für Erwachsene auch außerhalb des Browsers. Sein Betreiber sieht dafür, welche Adressen
  aufgerufen werden. Ein eigener AdGuard Home oder Pi-hole mit DNS-over-TLS vermeidet das.
- Technik ersetzt kein Gespräch: Die Seite des Kindes zeigt ihm offen, welche Regel gerade gilt.

## Daten

RIMPERIO speichert Minuten je Tag und je App, keine besuchten Seiten, Nachrichten oder Standorte. Nach 90 Tagen löscht es
Nutzungszeiten und Verlauf. Sichtbar sind sie nur für die eingetragenen Eltern und Admins. Wer ein Kind löscht, löscht
alles dazu; die Geräte sind danach wieder frei.
