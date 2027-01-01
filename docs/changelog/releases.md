# Release-Verlauf

Die Versionsgeschichte des Gesamtprojekts — was in welchem Release dazukam.
Bis einschließlich `v2026.08.14.14.00.00` stand diese Liste in der
Haupt-README; sie ist hierher gezogen, damit dort nur noch steht, was RIMPERIO
*ist* und *kann* (bis Oktober 2026 hieß der Log-Teil LogBot).

Einzelheiten je Bereich stehen in den [Bereichs-Changelogs](README.md).

← [Changelog-Übersicht](README.md) · [Zur Haupt-README](../README.md)

---

## v0.101.1 (2027-01-01) – ISO: klare Meldungen statt schwarzem Bild

- **Passt eine Platte nicht, sagt der Installer jetzt, was fehlt.** Bisher stand dort nur „Sorry, an unknown error occurred“. Platte in der VM
  ergänzen oder vergrößern, Enter drücken, weiter geht es. Gebraucht werden zwei Platten: 30 GB (System) und 40 GB (Daten).
- **Kein leeres schwarzes Feld mehr nach der Auswahl im Startmenü:** Es zeigt jetzt, dass das Installationssystem lädt, und hält nicht mehr
  mit einer Fehlermeldung an.
- Auf einer leeren VM wartet das Startmenü auf deine Auswahl, statt nach 30 Sekunden von der leeren Platte zu starten. Eine fertige Appliance
  startet weiterhin von selbst. [Installation mit dem ISO](../install/iso.md)

## v0.101.0 (2027-01-01) – MDM RIMPERIO als Beta gekennzeichnet

- **MDM RIMPERIO heißt jetzt ehrlich „Beta“:** unter *Mobilgeräte → Einrichtung*, am Gerät und in der App selbst. Ab Version 2.0.0 gilt sie
  als fertig, dann verschwindet das Wort von selbst.
- **Klare Regel für Versionen:** Server und MGMT RIMPERIO werden mit 1.0.0 stabil, MDM RIMPERIO mit 2.0.0. Eine neue Hauptversion gibt nur
  der Besitzer frei; ohne Freigabe lehnt die Prüfung sie ab. [Versionsschema](README.md#hauptversion)

## v0.100.0 (2027-01-01) – Updates mit dem Passkey freigeben

- **Kein Update mehr ohne dich – und ohne PC:** Unter *RIMPERIO-Server → Updates* siehst du, was ein neues Release ändert, und gibst es am Handy
  oder PC mit einem **Passkey** frei. Danach installiert es sich sofort. Wer dein GitHub-Konto übernimmt, kommt damit nicht auf deinen Server.
- **Einmal einrichten:** Passkey in RIMPERIO anlegen und den angezeigten Befehl einmal auf dem Server ausführen.
  [So geht es](../security/release-signing.md#freigeben-mit-dem-passkey)
- Vor der Freigabe prüft RIMPERIO, ob die Agent-Programme wirklich von der CI aus genau diesem Stand gebaut wurden.
- Gilt auch für die Android-App RIMPERIO-MDM. Das Unterschreiben am PC geht weiterhin; im Cluster ist es noch der einzige Weg.
- Ohne hinterlegten Passkey oder Schlüssel ändert sich nichts.

## v0.99.3 (2027-01-01) – ISO: zu kleine Systemplatte fällt sofort auf

- Der Installer der Appliance verlangt jetzt **30 GB** für die Systemplatte. Bisher nahm er 25 GB an, und erst nach der Installation kam die
  Meldung, dass die Platte zu klein ist. Jetzt bricht er vorher ab, ohne etwas zu löschen. Vorhandene Appliances betrifft das nicht.
  [Systemvoraussetzungen](../install/requirements.md)

## v0.99.2 (2027-01-01) – Doku: Systemvoraussetzungen und VM anlegen

- **Neue Seite im Handbuch:** wie groß die VM sein muss (CPU, RAM, Platten, je nach Zahl der Geräte) und wie man sie in **Proxmox VE, VMware
  und Hyper-V** anlegt, für die Appliance und für ein eigenes Linux. Dazu Ports, Cluster, Datenbankserver und wie man Platten später
  vergrößert. [Zur Seite](../install/requirements.md)
- Berichtigt: Die Systemplatte der Appliance braucht **30 GB**, nicht 25. Mit 25 GB läuft die Installation durch, aber die Prüfung beim
  ersten Start schlägt fehl.

## v0.99.1 (2027-01-01) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Bump the python group across 1 directory with 2 updates (#207)
- Sicherheit: Bump github.com/creack/pty from 1.1.24 to 1.1.25 in /agent in the agent group (#206)

## v0.99.0 (2027-01-01) – Proxmox-Sicherungen: alles live, mit dem echten Fehler

- **Das ganze Protokoll von Proxmox, live.** Bei der Sicherung einer VM oder eines Containers läuft jetzt jede Zeile mit, die auch Proxmox
  selbst zeigt. Bei VMs dazu Fortschrittsbalken, Datenmenge und Tempo. Bisher stand dort nur „vzdump gestartet“ und am Ende das Ergebnis.
- **Der eigentliche Fehler statt „job errors“.** RIMPERIO liest den Grund aus dem Protokoll und sagt, was hilft, etwa bei vollem Speicher oder
  gesperrtem Gast. Das gilt auch für die Sicherung vor Updates und für die Benachrichtigung.
- **Platz wird vorher angesehen.** Im Protokoll steht, wie viel auf dem Speicher frei ist und wie groß die Platten des Gasts sind. Ist im
  Auftrag kein Speicher gewählt und „local“ womöglich zu klein, nimmt RIMPERIO den mit dem meisten freien Platz.
- Der Weg an den Ablageort zeigt Fortschritt und Tempo, bei jeder Art von Ort.
- Antwortet Proxmox während der Sicherung kurz nicht, wartet RIMPERIO bis zu 5 Minuten, statt den Lauf abzubrechen.
- Behoben: Bei mehreren Orten stand der Fehler doppelt im Protokoll, und während des Laufs blieb es bei den weiteren Orten leer.
  [Mehr dazu](../backup/jobs.md#proxmox-vms-in-die-cloud-sichern)

## v0.98.1 (2026-12-31) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Sicherheit: Bump fastapi from 0.168.5 to 0.169.1 in /server/backend in the python group across 1 directory (#204)

## v0.98.0 (2026-12-31) – Live zusehen, was gerade passiert

- **Neu: „Live“** im Menü und in der App MGMT RIMPERIO. Dort steht, was gerade läuft, mit Fortschritt, Tempo und einem Protokoll, das mitläuft.
  Fertiges bleibt noch etwa eine Stunde stehen. Oben in der Kopfzeile zeigt ein grüner Punkt, wie viel gerade läuft.
- **Handy-Sicherung zum Zusehen:** welche App, welches Bild, wie viel schon da ist, was nicht ging und warum. Auch beim Zurückholen, beim Umzug
  auf ein anderes Handy und auf dem Weg an den Ablageort. Mit MDM RIMPERIO 1.18.0 sagt das Handy zusätzlich, was es gerade prüft oder packt.
- **Außerdem live:** Backups, NAS-Updates und -Aufträge, Updates auf Rechnern, Datenbank-Updates, Proxmox, Befehle an Rechner,
  Netzwerksuche, Provider-Check, Log-Archivierung, Schwachstellen-Abgleich, Container und das Update von RIMPERIO selbst.
  Die Ausgabe eines Befehls erscheint, während er läuft, nicht erst am Ende (mit dem Agent aus dieser Version).
- Auf der Seite eines Geräts oder Auftrags steht oben „Läuft gerade“, sobald sich dort etwas tut.
- Sehen können das nur Administratoren, Kunden-Konten nur ihre eigenen Vorgänge. [Mehr dazu](../operate/README.md#live-zusehen)

## v0.97.0 (2026-12-30) – Aufräumen, das wirklich Platz schafft

- **Docker räumt mit auf.** Jedes Update baut RIMPERIO auf dem Server neu, und der Build-Cache davon blieb für immer liegen. Der
  Plattenwächter löscht ihn jetzt ab 80 %, „Aufräumen“ sofort, und jedes Update räumt hinter sich auf –
  auch die alten Images von RIMPERIO. Volumes und fremde Images mit Namen bleiben unberührt.
- **Logs werden nicht mehr umsonst gelöscht.** Ab 88 % kürzte der Wächter die Logs, auch wenn sie kaum Platz belegten. Machen sie
  weniger als 5 % des belegten Platzes aus, bleibt jetzt die eingestellte Aufbewahrung.
- **Neu: „Was belegt den Platz?“** unter *RIMPERIO-Server → Speicherplatz* zeigt Docker und die größten Ordner des Servers. Der Systemzustand
  verweist bei voller Platte dorthin, statt zu kürzerer Aufbewahrung zu raten.
- **Handy-Sicherungen füllen den Server nicht mehr.** Mit Ablageort warten höchstens rund 2 GB auf dem Server auf den Weg in die Cloud,
  danach wartet das Handy. Bisher ging das, bis nur noch 1 GB frei war. [Mehr dazu](../mdm/README.md#ablageort-cloud-oder-nas-statt-server)
- „Alle Logs löschen“ steht jetzt auch dort, nicht mehr nur unter *Einstellungen → Aufbewahrung*.
  [Mehr dazu](../operate/README.md#platte-läuft-voll)

## v0.96.0 (2026-12-30) – Handy-Sicherungen in die Cloud statt auf den Server

- **Neu: Ablageort.** Die Sicherungen der Handys müssen nicht mehr auf dem Server liegen. Unter *Mobilgeräte → Einrichtung → Sicherungen*
  einen Backup-Ort wählen (OneDrive, Google Drive, HiDrive, S3, NAS …), dann geht jede Datei verschlüsselt dorthin und wird auf dem Server
  gelöscht. Was schon da ist, zieht mit um. „Auf dem Server ist zu wenig Speicher frei“ kommt so auch bei kleiner Festplatte kaum noch vor.
- Zurückholen geht wie bisher, am Handy wie in RIMPERIO. Ohne gewählten Ort bleibt alles, wie es ist.
  [Mehr dazu](../mdm/README.md#ablageort-cloud-oder-nas-statt-server)

## v0.95.0 (2026-12-29) – MDM RIMPERIO läuft nur noch bei Bedarf

Die Verwaltungs-App auf Android-Handys lief bisher ununterbrochen und hielt eine
Verbindung zum Server. Jetzt meldet sie sich etwa alle 15 Minuten, erledigt, was
ansteht, und ruht wieder. Das gilt nach dem Update für alle Handys von selbst.

- **Der Preis:** Befehle wie „Sperren“, „Orten“ oder „Verloren“ kommen erst mit der
  nächsten Meldung an. Wer sie in Sekunden braucht, schaltet unter *Mobilgeräte →
  Einrichtung → Vorgaben* die dauernde Verbindung wieder ein – auch, wer sie vorher
  bewusst anhatte.
- **Kindergeräte:** Die App läuft weiter, sonst könnte sie keine Zeit zählen. Die
  Verbindung hält sie auf vollständig verwalteten Geräten nur noch bei eingeschaltetem
  Bildschirm (MDM RIMPERIO ab 1.17.0).
- Im Verloren-Modus bleibt die Verbindung offen (MDM RIMPERIO ab 1.17.0).

## v0.94.4 (2026-12-29) – Einladungs-Mail im RIMPERIO-Stil

Die Mail zum Anmelden eines Geräts ist jetzt ruhiger und klarer aufgebaut –
im selben Muster wie die RIMPERIO-Gäste-Einladung: Gruß, eine kurze Einleitung,
ein klar beschrifteter Schritt-für-Schritt-Block („So richtest du es ein") und
ein freundlicher Abschluss („Kommt diese Mail unerwartet, kannst du sie einfach
löschen"). Inhalt und Schritte bleiben gleich, nur schöner gegliedert. Weiter
per Du in der Familie, per Sie in der Firma.

## v0.94.3 (2026-12-29) – Apps heißen jetzt „MDM RIMPERIO“ und „MGMT RIMPERIO“

Passend zur Umbenennung in der App zeigen Weboberfläche, Einladungs-Mail und
Handbuch die Apps jetzt als **„MDM RIMPERIO“** (verwaltete Geräte) und
**„MGMT RIMPERIO“** (Handy des Administrators) – MDM bzw. MGMT steht vorne.
Nur sichtbare Texte; Paketnamen, Release-Tags (`mdm-v…`), das Scheme
`rimperio-mdm://`, die Dateinamen und die Unterschriften-Prüfung bleiben
unverändert.

## v0.94.2 (2026-12-29) – „Jetzt anmelden“ öffnet die MDM-App wieder zuverlässig

Der Knopf „Jetzt anmelden“ auf der Rollout-Seite öffnete die Verwaltungs-App
nicht mehr, weil Chrome und Samsung Internet reine `rimperio-mdm://`-Links aus
einem Knopf inzwischen oft verwerfen. Jetzt ein `intent://`-Link mit Paketnamen,
der die App zuverlässig öffnet und sonst sauber auf die Einrichtungsseite
zurückfällt.

## v0.94.1 (2026-12-29) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Sicherheit: Bump fastapi from 0.168.4 to 0.168.5 in /server/backend in the python group across 1 directory (#196)

## v0.94.0 (2026-12-29) – Nur noch, was du unterschrieben hast

- **Neu: Unterschriebene Releases.** Hinterlege deinen Schlüssel auf dem Server, dann nimmt er nur noch Releases an, die du auf deinem eigenen
  Rechner unterschrieben hast. Wer dein GitHub-Konto übernimmt, kommt damit nicht mehr auf Server und Agents. Ohne Schlüssel bleibt alles wie
  bisher. [Anleitung](../security/release-signing.md)
- Mit Schlüssel kommen auch Agent-Updates, Installationsbefehle, GPO- und DSM-Paket und RIMPERIO-MDM nur aus unterschriebenen Releases.
- **Schwachstellen:** Die Quelle wird vor jedem Abgleich gegengeprüft. Liefert sie falsche Daten, bleiben die alten Ergebnisse stehen und du
  bekommst eine Meldung. Wer die Prüfung abschwächt, steht im Systemtagebuch, und alle Admins erfahren davon.
- **Agent-Installation:** Ohne Prüfsumme bricht sie jetzt ab statt nur zu warnen. Eigener Spiegel ohne Prüfsummen:
  `RIMPERIO_ALLOW_UNVERIFIED=1` (Linux) oder `-AllowUnverified` (Windows).

## v0.93.0 (2026-12-28) – RIMPERIO-MDM lässt sich wieder installieren

- **Fix:** Google Play Protect hat die Installation von „RIMPERIO-MDM“ 1.14 aus dem Browser gesperrt, sehr wahrscheinlich, weil die App SMS
  lesen durfte. Ab 1.15.0 hat sie diese Rechte nicht mehr.
- **SMS werden vorerst nicht gesichert.** Schon gesicherte bleiben auf dem Server und lassen sich dort löschen, aber gerade nicht zurückholen.
  Alles andere wird weiter gesichert. [Einzelheiten](../mdm/README.md#sms)
- **Wichtig:** Braucht „RIMPERIO-MDM“ 1.15.0. Geräte mit einer älteren Fassung holen sie von selbst.

## v0.92.0 (2026-12-28) – SMS ohne zweite App

- **Keine zweite App mehr.** SMS sichert jetzt „RIMPERIO-MDM“ selbst. Auf einem Handy gibt es damit höchstens zwei Apps von RIMPERIO:
  RIMPERIO-MGMT und RIMPERIO-MDM. Die Zusatz-App „RIMPERIO SMS“ aus 0.87 kann weg; „RIMPERIO-MDM“ zeigt dafür einen Knopf.
- **Einschalten** wie bei Kontakten: am Handy zustimmen, Android fragt einmal. Schon gesicherte SMS bleiben.
- **SMS trotz vollem Server:** 5 GB bleiben auf dem Server immer frei. Bisher scheiterten daran auch SMS und Kontakte, obwohl sie kaum Platz
  brauchen. Kleines wird jetzt gesichert, bis nur noch 0,5 GB frei sind. Die Meldung nennt den freien Platz.
- **Zu beachten:** Google Play Protect kann Apps sperren, die SMS lesen dürfen und nicht aus einem App-Store kommen. Das kann das Installieren
  oder Aktualisieren von „RIMPERIO-MDM“ treffen. Ist sie schon da, läuft sie in der bisherigen Fassung weiter.
- **Wichtig:** Braucht „RIMPERIO-MDM“ 1.14.0 (kommt von selbst). [Einzelheiten](../mdm/README.md#sms)

## v0.91.0 (2026-12-28) – ISO findet alle Sicherungen

- **Wiederherstellen vom ISO:** Der Assistent findet auf USB, SMB und NFS jetzt auch die Sicherungen der Backup-Aufträge
  (`.rimpbak`), bis vier Ordner tief und auch in Teilen. Er übernimmt die neuesten fünf.
- **Danach nur noch der Schlüssel:** Unter *Backup → RIMPERIO selbst sichern* stehen sie als *Gefunden, noch verschlossen*. Den
  Backup-Schlüssel des alten Servers eingeben, *Öffnen*, zurückspielen. Kein Umweg über einen anderen Rechner mehr.
- **Nichts gefunden?** Das Protokoll sagt, wo und wonach gesucht wurde und was stattdessen da lag.
- **Fix:** Steckten mehrere USB-Sticks, sah der Assistent nur auf den ersten, oft den mit dem ISO.

## v0.90.0 (2026-12-28) – Geplante Sicherungen direkt hochladen, kein Klartext mehr

- **`.rimpbak` im Browser hochladen:** Ein neuer Server nimmt die Sicherungen der Backup-Aufträge direkt an. Datei wählen,
  Backup-Schlüssel des alten Servers eingeben, zurückspielen. Entschlüsseln von Hand ist nicht mehr nötig.
- **Falsche Datei erwischt?** RIMPERIO sagt, was darin steckt, etwa eine Sicherung der FRITZ!Box.
- **Sicherheit:** *Zurückspielen …* im Verlauf legte die Sicherung bisher im Klartext auf den Server, mit Zugangsdaten und Agent-Token.
  Jetzt liegt dort alles verschlüsselt.
- **Bitte einmal nachsehen:** Unter *Backup → RIMPERIO selbst sichern* tragen offene Sicherungen aus der Zeit davor *Nicht
  verschlüsselt*. Ein Klick auf **Jetzt verschlüsseln** genügt. Von selbst ändert oder löscht RIMPERIO dort nichts.
- **Fix:** *Zurückspielen* ging bei Sicherungen mit dem Backup-Schlüssel nur, wenn man ihn eintippte. Leer lassen reicht wieder.
- **Fix:** Zweimal dieselbe Sicherung hochgeladen? Löschen und Herunterladen trafen dann die falsche.

## v0.89.0 (2026-12-28) – Zwei Apps, zwei Namen

- **RIMPERIO-MGMT** heißt jetzt die App fürs eigene Handy, mit der man alles sieht und steuert (blaues Logo mit Monitor).
- **RIMPERIO-MDM** heißt jetzt die App auf verwalteten Android-Geräten, bisher „RIMPERIO Verwaltung“ (grünes Logo mit Handy).
- **Nichts zu tun:** Beide Apps aktualisieren sich wie gewohnt, Anmeldungen und Geräte bleiben. Bis zum Update steht am Handy noch der alte Name.
- **Eigene Releases:** Ändert sich nur RIMPERIO-MDM, gibt es für RIMPERIO-MGMT kein Update mehr. Der Server holt RIMPERIO-MDM weiter selbst.
  [Einzelheiten](../mdm/README.md)

## v0.88.0 (2026-12-28) – RMM, MDM und LogM einzeln wählbar

- **Du wählst, was läuft:** RMM (Rechner und Netz), MDM (Handys, Tablets, Kindersicherung) und LogM (Logs) – eines, zwei oder alle.
  Gefragt wird im Setup-Assistenten, im Installer (`--modules rmm,logm`) und in der Appliance aus dem ISO, im Browser wie auf der
  Konsole.
- **Später änderbar** unter *Einstellungen → Module* oder mit `install.sh update --modules …`.
- **Aus heißt aus:** Menü, Seiten, App und Hintergrundaufgaben des Moduls ruhen, sein Container läuft nicht. Gelöscht wird nichts.
- **Vorhandene Server behalten alle drei Module.** MDM ausschalten? Handys und PCs behalten dann ihre letzten Regeln – vorher aufheben.
- Die App ab 0.52.0 blendet ausgeschaltete Bereiche aus; ältere zeigen sie grau mit einem Hinweis auf ein Server-Update.
  [Einzelheiten](../install/modules.md)

## v0.87.2 (2026-12-28) – Volle Verwaltung, ohne Konten abzumelden

- **Konten bleiben am Handy.** Für die volle Verwaltung eines Android-Handys muss niemand mehr Google, WhatsApp und Co. abmelden: Ab
  Verwaltungs-App 1.12.0 pausiert RIMPERIO die betroffenen Apps kurz und weckt sie wieder. Hilfe und Handbuch sind angepasst.
- **Weiterhin nötig:** Arbeitsprofil, „Sicherer Ordner“ und weitere Benutzer müssen vorher weg. Das verlangt Android.

## v0.87.1 (2026-12-28) – Handbuch richtig dargestellt

- **Fix:** Im Handbuch fehlte bei gut 30 Links der Text, etwa bei Dateinamen. Hervorhebungen über zwei Zeilen zeigten Sternchen, und
  Listenpunkte brachen mitten im Satz um.

## v0.87.0 (2026-12-28) – SMS sichern

- **SMS gehören jetzt zur Sicherung der Familien-Handys.** Einschalten wie bisher unter *Mobilgeräte → Sicherungen*, in der App wie im Web.
  Wer schon „Alles sichern“ gewählt hat, tippt noch einmal darauf.
- **Eigene kleine App dafür:** SMS liest „RIMPERIO SMS“, nicht die Verwaltungs-App. Sie kommt erst aufs Handy, wenn die Person dort
  zustimmt, hat keinen Zugang zum Internet und verschickt nichts. Sperrt Google Play Protect sie, läuft alles andere weiter.
- **Zurückholen** bestätigt die Person am Handy. Dazu kommt, was fehlt; gelöscht oder doppelt eingetragen wird nichts. Das geht auch beim
  Umzug auf ein neues Handy.
- **Zweite Kopie:** SMS liegen dort zusätzlich als `sms.xml` im Format von SMS Backup & Restore.
- **Klarer:** Kann ein Gerät etwas nicht, etwa ein Tablet ohne SMS, ist das kein Fehler mehr, sondern steht als Grund dabei.
- **Nicht dabei:** Bilder in Nachrichten (MMS) und Chats über RCS.
- **Zuverlässiger:** Wurde „RIMPERIO Verwaltung“ am Handy mit *Beenden erzwingen* gestoppt, meldet und sichert sich das Handy wieder, sobald
  jemand die App öffnet. Bisher brauchte es einen Neustart.
- **Wichtig:** Braucht „RIMPERIO Verwaltung“ 1.11.0 (kommt von selbst) und für die App deren Version 0.49.0.
  [Einzelheiten](../mdm/README.md#sms)

## v0.86.1 (2026-12-28) – Der angezeigte Backup-Schlüssel gilt sofort

- **Fix:** Der bei der Installation angezeigte Backup-Schlüssel gilt jetzt ab dem ersten Start. Bisher übernahm RIMPERIO ihn erst nach
  einem Neustart. Entstand vorher eine Sicherung, galt still ein anderer Schlüssel, und der notierte öffnete sie nicht.
- **Vorhandene Server behalten ihren Schlüssel**, damit alte Sicherungen lesbar bleiben. Ohne OpenBao installiert? Dann bitte einmal
  [den gültigen Schlüssel anzeigen](../backup/restore.md#zuerst-was-brauche-ich) und offline ablegen.

## v0.86.0 (2026-12-28) – Handy komplett sichern, Umzug auf ein neues Handy

- **Alles sichern, was Android hergibt:** Zu Apps und Bildern kommen Kontakte, Kalender, Anrufliste, Hintergrundbild, Einstellungen und
  alle übrigen Dateien (Downloads, Dokumente, Musik, Medien aus Messengern). Einschalten mit einem Knopf, in der App wie im Web:
  *Mobilgeräte → Sicherungen → Alles sichern*.
- **Nichts ohne Erlaubnis:** Die Person am Handy entscheidet bei jedem Punkt, kann ihn jederzeit ausschalten und löschen lassen, was auf dem
  Server liegt. Kontakte, Kalender und Anrufliste liegen dort verschlüsselt; RIMPERIO zeigt nur die Anzahl.
- **Zurückholen, ohne etwas zu überschreiben:** Dazu kommt, was am Handy fehlt. Ältere Stände bleiben bis zu einem Jahr.
- **Neues Handy:** *Auf ein anderes Handy übertragen* bringt alles Gesicherte auf das neue, auch wenn das alte kaputt ist.
- **Zweite Kopie** an NAS, HiDrive, S3 …: Der Backup-Auftrag für ein Handy enthält jetzt alles davon und lässt sich auch in der App anlegen.
- **Fix:** Aus so einer Kopie ließ sich im Web nur auf vollständig verwaltete Handys zurückholen. Jetzt geht es mit allen der Familie.
- **Nicht dabei:** Chats, Spielstände und Anmeldungen in den Apps, WLAN-Kennwörter. Android gibt sie nicht heraus. SMS fehlen noch.
- **Wichtig:** Braucht „RIMPERIO Verwaltung“ 1.10.0 (kommt von selbst) und für die App deren Version 0.48.0.
  [Einzelheiten](../mdm/README.md#sicherungen-family)

## v0.85.0 (2026-12-28) – Handy-Einstellungen aus der Ferne

- **Alle Einstellungen eines Android-Handys sehen und ändern**, in der App und im Web: Anzeige, Töne, Internet-Filter, Standort,
  Akku, Bedienungshilfen, über 60 Verbote – und jeder weitere Wert, den Android oder der Hersteller führt. Es dauert Sekunden.
- **Festhalten:** Was fest ist, kommt von selbst zurück, wenn es jemand am Handy verstellt. Vorgaben lassen sich auf andere Handys
  übertragen.
- **Einmal freischalten statt Root:** Die einfachen Einstellungen gehen sofort. Alle übrigen gibt Android erst frei, wenn die Person
  es am Handy selbst einschaltet. Das dauert zwei Minuten, ab Android 12 ohne Computer. *RIMPERIO Verwaltung* führt hindurch.
- **Volle Verwaltung ohne Zurücksetzen**, auf demselben Weg: für Kinder-Handys mit Zeiten, Verboten und App-Sperren. Nur die Konten
  müssen dafür kurz abgemeldet sein.
- **Google-Sicherung bleibt an:** Auf vollständig verwalteten Familiengeräten schaltet RIMPERIO sie nicht mehr ab.
- **Wichtig:** Braucht „RIMPERIO Verwaltung“ 1.9.0 (kommt von selbst) und für die App deren Version 0.47.0.
  [Einzelheiten](../mdm/README.md#einstellungen-steuern-android)

## v0.84.1 (2026-12-28) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Sicherheit: Bump the python group across 1 directory with 2 updates (#180)
- Sicherheit: Bump softprops/action-gh-release from 3.1.0 to 3.1.1 in the actions group (#179)

## v0.84.0 (2026-12-28) – Einladung per E-Mail, Family nie mit Arbeitsprofil

- **Family legt nie mehr ein Arbeitsprofil an**, auch nicht mit älteren Einladungen oder einer älteren App. Die Verwaltung läuft im
  privaten Bereich des Handys. Ein Arbeitsprofil gibt es nur noch, wenn ausdrücklich Enterprise gewählt ist.
- **Altes Arbeitsprofil loswerden:** am Handy *Jetzt umziehen* antippen oder in RIMPERIO beim Gerät *Jetzt umstellen*. Danach
  verschwindet es von selbst, Privates bleibt unberührt.
- **Gerät per E-Mail einladen, auch aus der App:** Name und Adresse eintragen, fertig. Die Mail beschreibt die Schritte für genau
  dieses Gerät. Ohne Mailversand lässt sich der Link teilen, etwa per WhatsApp oder SMS.
- **Offene Einladungen** zeigen, wie weit das Handy ist, und lassen sich erneut schicken oder zurückziehen.
- **Neues Handy einrichten:** Der QR-Code steht jetzt auch auf der Seite hinter dem Link. Android-Geräte lassen sich umbenennen.
- **Wichtig:** Braucht „RIMPERIO Verwaltung“ 1.8.0 (kommt von selbst) und für die App deren Version 0.46.0. „RIMPERIO Verwaltung“ 1.8.0
  verweigert mit älteren Servern jedes Arbeitsprofil – bitte zuerst den Server aktualisieren.
  [Einzelheiten](../mdm/README.md#gerät-einladen)

## v0.83.0 (2026-12-28) – Wiederherstellen: Schritt für Schritt

- **Eine Anleitung für jede Sicherungsart**, auch wenn RIMPERIO weg ist: RIMPERIO selbst, Ordner von Rechnern, Synology, Hyper Backup,
  FRITZ!Box, Proxmox, Mobilgeräte, Datenbankserver. Im Handbuch und unter *Backup → Verlauf* verlinkt.
  [Zur Anleitung](../backup/restore.md)
- **Schlüssel offline ablegen, auch ohne Vaultwarden:** Ein Befehl auf dem Server zeigt Backup-Schlüssel und Kennwörter der
  FRITZ!Box-Sicherungen. **Bitte einmal ausführen:** Auf Servern ohne OpenBao kann der bei der Installation notierte Schlüssel der
  falsche sein. [So geht's](../backup/restore.md#zuerst-was-brauche-ich)
- **Anleitung korrigiert:** Neuere Sicherungen und andere Hauptversionen lassen sich nicht erzwingen. Beim Umzug zählt der
  Backup-Schlüssel des alten Servers, dazu sein `secret_key`. Ab 1.000 Teilen setzte der bisherige Befehl die Datei falsch zusammen.
- **Bekannte Lücken:** Ein neuer Server nimmt `.rimpbak` noch nicht direkt an, das ISO findet nur `rimperio-backup-*.zip`. Der Umweg
  steht in der Anleitung.

## v0.82.0 (2026-12-27) – Android ohne Arbeitsprofil

- **Das eigene Android-Handy verwalten, ohne Arbeitsprofil** (*Mobilgeräte → Registrieren → Android, in Benutzung*): Die App läuft
  im privaten Bereich. RIMPERIO sieht die Apps dort, installiert, aktualisiert und entfernt sie, sichert sie und schickt
  Nachrichten. Installieren und Entfernen bestätigt die Person am Handy, das verlangt Android.
- **Family legt keine Arbeitsprofile mehr an.** Enterprise bietet beides an.
- **Bilder sichern und Gelöschtes zurückholen** geht auch hier, sobald am Handy der Dateizugriff eingeschaltet ist.
- **Nicht möglich ohne vollständige Verwaltung:** Richtlinien, Apps sperren, Kindersicherung, Kiosk, Zurücksetzen.
- **Fix: „Diese Einladung gibt es nicht“ trotz gültiger Einladung.** Im Arbeitsprofil steckte noch eine ältere, gelöschte Einladung,
  und die App kam nicht davon los. Jetzt nimmt sie die neue an und bietet *Anderen Link einfügen* und *Arbeitsprofil entfernen* an.
- **Wichtig:** Braucht „RIMPERIO Verwaltung“ 1.6.0, zum Einladen in der RIMPERIO-App deren Version 0.45.0.
  [Einzelheiten](../mdm/README.md#android-registrieren)

## v0.81.0 (2026-12-27) – Handy komplett sichern, gelöschte Bilder zurückholen

- **Ein Handy lässt sich als Ganzes sichern, an mehrere Orte zugleich** – wie eine FRITZ!Box: *Backup → Aufträge*, Art *Mobilgerät*.
  Immer verschlüsselt. Aus dem Verlauf kommt es zurück, auch für ein neues Handy.
- **Bild oder Video aus Versehen gelöscht?** RIMPERIO holt es zurück: beim Gerät unter *Sicherungen* oder am Handy selbst in
  „RIMPERIO Verwaltung“ unter *Gelöschte Bilder zurückholen*. Vorhandenes wird nie überschrieben.
- **Die Bildersicherung ist ab Werk aus.** Einschalten unter *Mobilgeräte → Einrichtung → App-Sicherungen*. Gelöschtes bleibt
  90 Tage, höchstens 100 GB je Gerät (einstellbar). Administratoren können die Bilder ansehen; das steht auch auf dem Gerät.
- **Grenzen:** Apps und Bilder nur bei Family auf vollständig verwalteten Android-Geräten. Bei iPhones und Enterprise enthält der
  Auftrag nur die Gerätedaten. Anmeldungen und Nachrichten in den Apps gibt Android nicht heraus.
- Bilder brauchen „RIMPERIO Verwaltung“ 1.5.0 (kommt mit RIMPERIO-App 0.44.0). [Anleitung](../mdm/README.md#sicherungen-family)

## v0.80.0 (2026-12-27) – Gäste einladen

- **Gäste per Mail einladen** (*Benutzer → Gäste*): Rechte für alle Mandanten, auch künftige, oder je Mandant – als *Benutzer* oder
  *Admin*, auch gemischt. Der Gast legt über den Link (7 Tage, einmal gültig) sein Passwort fest und richtet einen Zweitfaktor ein.
- **Keine Anmeldung über Microsoft 365 für Gäste**, auch wenn ihre Adresse zu einem eigenen 365 gehört. RIMPERIO spricht weiter
  nur das Microsoft 365 des Betreibers an.
- **Gäste sind nie Betreiber:** Server-Einstellungen, Benutzerverwaltung und der Bestand des Betreibers bleiben ihnen verschlossen, auch
  als Admin über alle Mandanten. Mit mehreren Mandanten schalten sie oben um.
- Rechte ändern, sperren und löschen wirkt sofort. Ein neuer Link hilft auch bei vergessenem Passwort.
- Umschalten in der App braucht App 0.43.0. [Einzelheiten](../tenants/README.md#gäste)

## v0.79.0 (2026-12-27) – RAID: schnell, mit Seriennummer; Proxmox ohne SMART-Abfrage

- **Fällt in einem Linux-Software-RAID (mdadm) eine Platte aus, weiß es der Server nach etwa 20 Sekunden** statt nach bis zu
  5 Minuten. Ging der Bericht verloren, kommt er mit dem nächsten Check-in.
- **Der Alarm nennt die ausgefallene Platte mit Modell und Seriennummer** und sagt, ob noch Reserve da ist. Fällt eine weitere
  Platte aus, meldet er sich erneut.
- **Verbünde lassen sich ausnehmen** (*Rechner → RAID → Nicht überwachen*), etwa eine Datenrettung, die absichtlich
  eingeschränkt läuft.
- **Fix: Ein fehlendes RAID blieb nach einem Neustart unbemerkt,** wenn der Kernel gar kein md-Modul geladen hatte.
- **Fix: Der Agent fragte SMART auch bei USB-Platten ab.** Manche USB-Adapter hängen sich daran auf. Platten am USB lässt er jetzt
  aus und nennt sie als Hinweis.
- **Wichtig:** Braucht Agent 0.79.0. [Einzelheiten](../rmm/raid.md)
- **Fix: Scheiterte eine Meldung per Mail, Telegram oder Webhook einmal, war sie verloren.** Jetzt versucht RIMPERIO es noch
  viermal (nach 30 s, 2 min, 10 min, 30 min). Klemmt ein Weg länger, steht das mit Grund in der App.
- **Fix: Die Auswahl, was die App meldet, wurde nicht gespeichert** (*Meldungen*, Spalte 📱).
- **Fix: Nach dem Entsperren von OpenBao mit dem Wiederherstellungsschlüssel** stand manchmal, der Host habe selbst entsperrt.
  Anmeldung und Entsperren konnten sich überholen. Jetzt läuft immer nur ein Vorgang.
- **Fix: Kurz nach einem Neustart von OpenBao konnte die Sicherung des Tresors scheitern.** Der Host-Helfer versucht es jetzt erneut.
- **Fix: Die Hypervisor-Überwachung brachte USB-Platten an Proxmox-Hosts zum Aussetzen.** Proxmox ruft beim Lesen der
  Plattenliste für jede Platte `smartctl` auf. Manche USB-Adapter hängen sich daran auf, der Kernel setzt sie dann zurück. RIMPERIO
  fragt die Liste jetzt ohne SMART ab.
- **Wichtig:** SMART-Fehler und SSD-Restlebensdauer von Proxmox-Hosts meldet die Hypervisor-Überwachung damit nicht mehr. Wieder
  einschalten: *Hypervisoren → Schwellen → „Proxmox: SMART der Platten mit abfragen“*. Offene SMART-Alarme bleiben stehen, bis
  jemand sie schließt.

## v0.78.0 (2026-12-27) – Provider-Checks löschen und zuordnen

- **Fix: Von selbst angelegte Provider-Checks ließen sich nicht löschen.** *Einstellungen → Check entfernen* geht jetzt bei jedem
  Check, und er kommt nicht von selbst wieder. Auf der Seite des Modems lässt er sich wieder anlegen.
- **Provider-Checks und FRITZ!Boxen lassen sich einem Mandanten zuordnen,** in den Einstellungen des Checks oder unter
  *Mandanten → Zuordnen*. Check und Modem wandern immer gemeinsam.

## v0.77.0 (2026-12-27) – Pi-hole als Update

- **Pi-hole im Patchmanagement:** Neue Versionen stehen als eigenes Update in der Liste und laufen über `pihole -up`, mit
  Wartungsfenster, Freigabe und Verlauf wie alles andere. Stufe *Wichtig*, ein Sprung der Hauptversion braucht eine Freigabe.
  Danach prüft der Agent die Versionen und ob der DNS-Dienst läuft. Braucht Agent 0.77.0.
  [Einzelheiten](../rmm/patching.md#pi-hole)
- **Fix: Der Standard je Plattform in einer Patch-Richtlinie griff nicht.** Stand er auf *Wichtig* oder *Kritisch*, liefen
  Updates ohne passende Regel trotzdem als *Grundpatch*, also ohne Freigabe.

## v0.76.0 (2026-12-27) – Raspberry Pis richtig verwalten

- **Fix: „Per SSH einbinden“ führte bei Pis mit Log-Agent ins Leere.** Weil schon Logs ankamen, galt das Gerät als fertig
  eingebunden. Jetzt steht dort „Nur Logs“, und der RIMPERIO-Agent lässt sich per SSH nachrüsten. Gerät und Logs bleiben
  erhalten. Das gilt für alle Linux- und Windows-Rechner in der Netzwerksuche. Danach laufen Updates, Checks und Konsole.
- **Fix: Der Einzeiler für Linux in der Netzwerksuche installierte nur den früheren Log-Agent.** Er richtet jetzt den
  RIMPERIO-Agent ein.
- **Raspberry Pi & Spezialsysteme ausgebaut:** je Board eine Karte mit Auslastung, Temperatur, Drosselung und dem Stand der
  Updates, dazu *Updates suchen*. Pis ohne Fernwartung stehen gesammelt oben. [Einzelheiten](../rmm/nas.md#pi-schickt-nur-logs)

## v0.75.3 (2026-12-27) – Update-Sicherungen nur für root

- **Fix: Update-Sicherungen auf dem Host waren für jedes lokale Konto lesbar.** Der Ordner `/opt/rimperio-backups` mit dem
  Datenbank-Abzug gehört jetzt nur noch root. Vorhandene Sicherungen schließt das Update gleich mit ab.

## v0.75.2 (2026-12-27) – Obergrenze für Anfragen

- **Fix: Der Server nahm beliebig große Anfragen an, auch ohne Anmeldung.** Eine einzige reichte, um den Speicher zu füllen. Jetzt
  gilt: 1 MB für die Anmeldung, 64 MB für alles andere. Hochgeladene Sicherungen und Apps behalten ihre eigenen, größeren Grenzen.

## v0.75.1 (2026-12-26) – Selbst-Update: nie alter Stand auf neuer Datenbank

- **Fix: Nach einem gescheiterten Update startete der alte Stand auf der schon umgebauten Datenbank.** Der Abzug kam erst danach
  dran, und ob er sich einspielen ließ, prüfte niemand. Jetzt: alles anhalten, Abzug einspielen (ganz oder gar nicht), dann erst
  den alten Stand starten.
- **Ohne Datenbank-Abzug kein automatischer Rückfall,** sobald der neue Stand gestartet war. Er bleibt stehen, und es wird gemeldet.
- **Fix: Scheiterte schon das Holen oder Bauen, gingen Logs seit der Sicherung verloren.** Die Datenbank bleibt jetzt unberührt.
- **Wichtig:** Ein Update läuft mit dem Wartungsskript der bisherigen Version. Die Regel greift ab dem ersten Update, das von
  0.75.1 aus startet. [Einzelheiten](../updates/README.md#wann-der-alte-stand-zurückkommt)

## v0.75.0 (2026-12-26) – Container nie ohne ihre Daten zurückrollen

- **Fix: Nach einem gescheiterten Update lief die alte Version auf einer schon umgebauten Datenbank.** Zurück kam bisher nur das
  Image. Jetzt hält der Agent den Container vor dem Update an, sichert seine Daten und spielt bei einem Fehlschlag beides
  gemeinsam zurück. Was seit dem Update geschrieben wurde, geht dabei verloren.
- **Fix: Langsam gilt nicht mehr als kaputt.** Steht der Healthcheck noch auf `starting`, wartet der Agent bis zu 15 Minuten. Danach
  kommt eine Meldung, zurückgerollt wird nicht.
- **Ohne Sicherung kein automatischer Rückweg:** Bei mehr als 2 GB Daten (einstellbar), auf Netzlaufwerken oder bei gemeinsam
  genutzten Ordnern wartet das Update auf eine Freigabe. Geht es schief, bleibt die neue Version stehen.
- Altes Image und Sicherung bleiben bis nach der Prüfung und der Aufbewahrungszeit der Snapshots liegen.
- **DB-Updates** (gleiche Hauptversion) und **Stacks** halten sich an dieselbe Regel.
- **Wichtig:** Braucht Agent 0.75.0. Ältere Agents rollen Container nicht mehr zurück. Datenbanken in einem eigenen Container gehen
  nicht mit zurück. [Einzelheiten](../rmm/patching.md#rückweg-altes-image-nur-mit-den-daten-von-vorher-ab-0750)

## v0.74.0 (2026-12-26) – QEMU-Gastagent für Proxmox-VMs von selbst

- **Linux-VMs unter Proxmox bekommen den QEMU-Gastagenten automatisch**, sobald sie den RIMPERIO-Agent haben – neue wie schon
  aufgenommene. Proxmox zeigt damit ihre IP-Adressen, fährt sie sauber herunter und hält bei Snapshots und Sicherungen kurz die
  Dateisysteme an.
- **Nur, wo es Sinn ergibt:** nicht in Containern (LXC), nicht auf echter Hardware oder unter anderen Hypervisoren. Ein
  vorhandener Gastagent bleibt, wie er ist; wer ihn entfernt, bekommt ihn nicht wieder.
- **Die VM-Option „QEMU Guest Agent“ schaltet RIMPERIO in Proxmox mit ein**, sobald der Gastagent installiert ist – bei VMs, die
  über die MAC-Adresse oder von Hand zugeordnet sind. Sie wirkt, wenn die VM einmal ganz aus- und wieder eingeschaltet wurde; das
  macht RIMPERIO nicht selbst, sondern weist am Rechner darauf hin.
- Beides lässt sich unter *Rechner → Agent-Update* abschalten. Braucht den Agent 0.74.0 (kommt mit dem Agent-Update) und apt, dnf oder yum.

## v0.73.0 (2026-12-26) – Systemliste: nur noch wichtige Dienste

- **Fix: Snapshots blieben liegen, weil ein nebensächlicher Dienst nicht lief** (z. B. `user@1000.service`, den es nur bei
  angemeldetem Benutzer gibt). Sitzungen, Zeitplan- und Standarddienste gelten jetzt als nicht wichtig – auch in schon
  bestätigten Listen.
- **Neu: RIMPERIO schlägt vor, was wichtig ist** – nach festen Regeln, bei unbekannten Diensten per KI mit Begründung. Jeder
  Eintrag lässt sich unter *Patch-Center → Systeme* umstellen; deine Einstellung geht vor.
- **Festgehaltene Snapshots werden alle 12 Stunden neu geprüft** und gelöscht, sobald alles Wichtige läuft. Von Hand
  „Behaltene“ bleiben.
- **Agent:** Ein Dienst, den sein Socket erst bei Bedarf startet (`ssh.socket` unter Ubuntu), gilt nicht mehr als ausgefallen.

## v0.72.0 (2026-12-26) – Snapshots: Abgleich mit Proxmox

- **Fix: Snapshots lagen in Proxmox, fehlten aber in der Liste – und wurden nie gelöscht.** Die Liste kannte nur die eigenen
  Patch-Läufe. Wurde ein Rechner gelöscht, ein Proxmox-Host neu verbunden oder eine Sicherung vorschnell als gelöscht vermerkt,
  blieb der Snapshot liegen. Jetzt gleicht RIMPERIO stündlich mit Proxmox ab und gibt gefundene Snapshots ihrem Lauf zurück;
  danach gelten Löschfrist und Prüfung wieder.
- **Neu: *Proxmox VE → Snapshots → Weitere RIMPERIO-Snapshots in Proxmox*** zeigt, was in der Liste fehlt und warum. Snapshots
  ohne Lauf lassen sich dort löschen, einzeln oder alle; von selbst löscht RIMPERIO sie nicht.
- Gehört der Rechner einem anderen Mandanten als dem gewählten, steht das jetzt dabei.
- **Fix:** Auch die Sicherung eines abgebrochenen Laufs bekommt eine Löschfrist.

## v0.71.0 (2026-12-26) – Mobilgeräte: Apps direkt am Gerät verwalten

- **Knopf „Verwalten“ an jeder App** (Android, Gerät → *Apps*): sperren, freigeben, zum Laden anbieten, installiert halten, löschen
  oder vor dem Löschen schützen – mit einem Klick, ohne Paketnamen und ohne eigene Richtlinie. Gilt nur für dieses Gerät und geht
  den Richtlinien vor.
- **Eine Sperre bleibt**, auch wenn jemand die App löscht und neu lädt.
- Übernommene Apps bleiben samt ihren Daten auf dem Gerät, wenn die Verwaltung endet.

## v0.70.0 (2026-12-25) – Mobilgeräte: Enterprise und Family, App-Sicherungen

- **Mobilgeräte sind jetzt Enterprise oder Family** – je RIMPERIO-Instanz bzw. Mandant. Aus „Firma“ wird Enterprise, aus „Zuhause“
  wird Family; die bisherige Wahl bleibt.
- **Family hat zwei Bereiche:** *Familiengeräte* (das ganze Handy verwalten, ohne Zeiten und Sperren) und *Kindersicherung*
  (bisher „Familie“, jetzt unter *Mobilgeräte*). Beim Registrieren wählt man gleich, für wen ein Gerät ist.
- **App-Sicherungen** (Family, Android): Das Gerät sichert täglich seine Apps samt Rechten und abgelegten Dateien. Zurückholen
  kann sie ein Admin – oder die Person selbst in „RIMPERIO Verwaltung“ unter *Apps wiederherstellen*.
- **Grenzen:** Anmeldungen und Einstellungen im Innern einer App gibt Android nicht heraus; dafür schaltet RIMPERIO die
  Google-Sicherung frei. Auf iPhones lässt Apple keine App-Sicherung zu. [Anleitung](../mdm/README.md#sicherungen-family)
- **Speicher:** Die Sicherungen liegen unverschlüsselt auf dem Server, höchstens 20 GB je Gerät (einstellbar). Abschalten unter
  *Mobilgeräte → Einrichtung*.
- Braucht „RIMPERIO Verwaltung“ 1.4.0 (kommt mit RIMPERIO-App 0.41.0).

## v0.69.0 (2026-12-25) – Mobilgeräte: alle Gerätedaten und Logs

- **Neuer Reiter „Alle Daten“** bei Android-Geräten: System, Prozessor, Akku, Speicher, Netzwerk, SIM, Sensoren, Kameras, Konten,
  Fähigkeiten und sämtliche lesbaren Einstellungen – durchsuchbar. Nur auf Geräten der Firma bzw. des Haushalts, abschaltbar.
- **Neuer Reiter „Logs“** (vollständig verwaltete Geräte, nur für Admins): Entsperren und Fehlversuche, App-Starts, Installationen,
  USB, WLAN, Zertifikate und das Protokoll der Verwaltungs-App. Auf Wunsch jede Netzwerkverbindung.
  **Von Haus aus aus** – einschalten unter *Mobilgeräte → Einrichtung → Vorgaben*.
- **Apps** zeigen, woher sie kommen, seit wann sie da sind und welche Rechte sie haben.
- Braucht „RIMPERIO Verwaltung“ 1.3.0 (kommt mit RIMPERIO-App 0.40.0).

## v0.68.0 (2026-12-25) – Mobilgeräte: sehen, wo die Anmeldung hängt

- **Das Web zeigt den Stand schon vor der Anmeldung.** Bisher blieb alles leer, bis ein Gerät fertig angemeldet war – scheiterte es
  vorher, sah man nichts. Jetzt steht an jeder Einladung, wie weit das Gerät ist: Link geöffnet, App geöffnet, Arbeitsprofil,
  angemeldet – oder woran es scheitert, samt Gerät und Grund. Die Anzeige aktualisiert sich von selbst.
- **Unter *Geräte*** steht oben, was angefangen, aber noch nicht fertig ist.
- **Neue Verwaltungs-App 1.2.0** (kommt mit RIMPERIO-App 0.39.0): neu gestaltet, sagt bei Problemen, was zu tun ist, und lässt
  nach einem Fehler kein unsichtbares Arbeitsprofil mehr zurück. Angefangene Anmeldungen laufen nach dem Update der App weiter.

## v0.67.2 (2026-12-25) – Genug Nummern für alle Logs

- **Der Log-Empfang bleibt auch nach Milliarden Zeilen nicht stehen.** Jede Logzeile bekommt eine Nummer; bisher waren nach
  2,1 Milliarden Schluss – bei 100 Zeilen je Sekunde nach acht Monaten. Neue Installationen haben jetzt praktisch unbegrenzt viele.
- **Bestehende Installationen** ändern sich nicht von selbst: Die *Systemprüfung* zeigt den Verbrauch, warnt ab 50 % und nennt
  den Befehl zum Umstellen. Der Empfang läuft dabei ohne Verlust weiter.

## v0.67.1 (2026-12-25) – Schneller bei vielen Geräten

- **Listen laden nur noch, was sie zeigen.** Bisher las der Server für fast jede Übersicht die komplette Inventur aller Geräte
  mit. Gemessen mit 300 Rechnern: offene Updates in der App 1,4 s → 0,2 s, Ergebnisse der Checks 0,8 s → 0,06 s,
  Rechnerliste und Zahlen der Übersicht 90 ms → 15 ms.
- Auch der Wächter für Offline-Alarme und das Patchmanagement im Hintergrund arbeiten damit sparsamer.

## v0.67.0 (2026-12-25) – Familie: Kindersicherung

- **Neuer Bereich „Familie“.** Je Kind einmal einstellen, wann und wie lange es Geräte benutzen darf – das gilt auf Android,
  iPhone und iPad, auf Windows- und Linux-PCs und über die FRITZ!Box auch an Konsole und Fernseher.
- **Regeln:** Zeiten je Wochentag, Höchstzeit am Tag über alle Geräte zusammen, Zeit je App, gesperrte Apps und Programme,
  Webfilter, neue Apps erst nach Nachfrage, Altersfreigabe, Ferien.
- **Mit einem Tipp:** Pause (auch für alle Kinder), mehr Zeit, Lernzeit, alles freigeben.
- **Wünsche:** Das Kind bittet auf seiner eigenen Seite oder in der App um mehr Zeit, Eltern bekommen eine Benachrichtigung.
- **Eltern** brauchen keine Admin-Rechte und sehen nur ihre Kinder.
- **Gut zu wissen:** Auf dem iPhone gehen feste Zeiten und Pause, aber keine Höchstzeit in Minuten – Apple gibt Nutzungszeiten
  nicht heraus. PCs brauchen den Agent 0.67.0, Android die Verwaltungs-App 1.1.0. [Anleitung](../family/README.md)

## v0.66.0 (2026-12-25) – Mobilgeräte: Android

- **Android-Handys und -Tablets verwalten** – mit einer eigenen Verwaltungs-App, ohne Google-Konto und ohne Vertrag mit Google.
  Geräte lassen sich vollständig verwalten (QR-Code oder USB-Kabel) oder nur mit einem getrennten Arbeitsprofil.
- **Richtlinien für Android:** Einschränkungen, Code, WLAN und Zertifikate, DNS, VPN, Kiosk mit Apps oder einer Webseite,
  App-Regeln und Rechte, Chrome. Acht neue Vorlagen, darunter das Wandtablet fürs Dashboard.
- **Eigene Apps (.apk)** installieren sich still; Apps aus Google Play brauchen einen Tipp der Person.
- **Updates** in einem Zeitfenster, mit Sperrzeiten im Jahr. Neue Regeln: Sicherheitsstand und Anzeichen für Root.
- **Fernbefehle** wie beim iPhone, dazu Nachricht aufs Gerät und Protokoll der App.
- **Gut zu wissen:** Bis Google die App freigibt, können Geräte die Einrichtung per QR-Code ablehnen – dann geht es über das
  USB-Kabel ([Anleitung](../mdm/README.md#android-registrieren)).

## v0.65.0 (2026-12-25) – Mobilgeräte: iPhones und iPads verwalten

- **Neuer Bereich „Mobilgeräte“.** Geräte per Link oder QR-Code registrieren, über Apple Business von selbst einrichten lassen
  oder private iPhones getrennt von privaten Daten anbinden.
- **Für Firma und Zuhause.** Beim Einrichten wählt man, wofür es gedacht ist – mit passenden Vorlagen und Vorgaben. In Firmen
  gibt auf Wunsch eine zweite Person frei, bevor ein Gerät zurückgesetzt wird.
- **Richtlinien** aus Apples vollständigem Katalog, auf Deutsch durchsuchbar: Code, WLAN, Mail, VPN, Kiosk, Webfilter und über
  170 Einschränkungen. Jedes Gerät bekommt auf Wunsch ein eigenes Zertifikat.
- **Apps** aus dem App Store und eigene Apps verteilen, vorkonfigurieren, Lizenzen aus Apple Business vergeben.
- **Regeln** mit abgestuften Folgen und **iOS-Updates** mit Frist.
- **Fernbefehle:** sperren, Verloren-Modus mit Standort und Ton, Code zurücksetzen, neu starten, alles löschen.
- **Nötig:** eine von außen erreichbare HTTPS-Adresse und das kostenlose Push-Zertifikat von Apple – [Anleitung](../mdm/README.md).
- Verwaltete Geräte zählen in *Lizenz & Abrechnung* als „Mobilgerät“. Android folgt.

## v0.64.3 (2026-12-25) – Weniger Last durch offene Tabs

- **Offene Browser-Tabs im Hintergrund** fragen den Server nicht mehr laufend ab (Übersicht, Geräte, Patches, Alarme,
  Hypervisoren, SNMP, Cluster, Glocke …). Beim Zurückkommen lädt die Seite sofort nach.
- Drei Seiten (Proxmox-Updates, Datenbank-Updates, SNMP-Gerät) fragten nach schnellem Verlassen endlos weiter ab.
- Der Verlauf des Autopiloten zeigt Ortszeit statt UTC.
- **Datenbank:** mehr gemeinsamer Speicher (`shm_size: 256m`) für große parallele Abfragen. Nur eine Obergrenze.

## v0.64.2 (2026-12-25) – Server-Sicherung ohne Lücken

- **Sicherung des Servers:** Löschte die Aufbewahrung alte Logs, während die Sicherung lief, konnten andere Log-Zeilen in der
  Sicherung fehlen. Jede Tabelle wird jetzt in einem Stand gelesen. **Empfehlung:** nach dem Update eine neue Sicherung anlegen.
- Die Sicherung braucht weniger als halb so viel Arbeitsspeicher, und die Oberfläche bleibt währenddessen bedienbar (längste
  Pause mit 250 000 Logs: 1,6 s → 0,03 s). Bricht das Schreiben ab, bleibt keine halbe Datei in der Liste.
- **Backup-Aufträge ohne Verschlüsselung** hielten beim Kopieren großer Dateien den ganzen Server an.
- **Neustart und Update:** Das Backend beendet sich in etwa 4 s sauber. Bisher wartete es bis zu 25 s auf verbundene Agents,
  und Docker brach es nach 10 s hart ab.
- Weniger Rechenzeit für die Komprimierung der Antworten.

## v0.64.1 (2026-12-25) – Archivierung: nur noch Neues

- **Archivierung ohne Löschen** übertrug jede Nacht wieder den ganzen alten Bestand. Jetzt geht nur mit, was seit dem letzten
  Lauf dazukam, auch nachgelieferte alte Logs. Nach einem Wechsel des Ziels einmal alles.
- **Hinweis auf Lücken:** Die Seite nennt die Stufen, die die Aufbewahrung löscht, bevor sie ins Archiv kämen – ab Werk zum
  Beispiel Info-Zeilen nach 7 Tagen.
- Während der Archivierung bleibt die Oberfläche bedienbar.
- **README:** Der Einzeiler zur Installation enthielt ein überzähliges `\n` und brach ab.

## v0.64.0 (2026-12-25) – Rauschfilter: Logs ohne Routine

- **Rauschfilter ab Werk.** Bekannte Routine – Cron-Aufrufe, Sitzungen auf und zu, Zwischenschritte von systemd, Docker und
  Windows, Debug-Zeilen – wird nicht mehr gespeichert. Der Agent lässt sie schon auf dem Rechner weg und überträgt sie gar
  nicht erst; für ältere Agents und Syslog prüft der Server beim Empfang. Auf einem Debian-Testsystem fielen 71 % der Zeilen
  weg. Warnungen und Fehler, fehlgeschlagene Anmeldungen und alles Unbekannte bleiben
  ([Logs](../operate/logs.md#rauschfilter)).
- **Umstellen** unter *Logs → Log-Handling → Rauschfilter*: Stufe Standard, Streng oder Aus, jede Regel einzeln abschaltbar,
  mit Beispiel und der Zahl der weggelassenen Zeilen. Wer die Agent-Logs „ab Debug“ eingestellt hat, bekommt Debug-Zeilen
  weiterhin.
- **Weniger Last beim Empfang.** 1.000 Zeilen eines Agents zu speichern dauert auf dem Testsystem 73 statt 278 ms.
- **Syslog übersteht kurze Ausfälle.** Ist die Datenbank kurz weg, warten bis zu 50.000 Zeilen im Speicher; vor einem Neustart
  schreibt der Empfänger alles weg. Beides kostete bisher Zeilen. Mehrzeilige Meldungen behalten Stufe und Programm.
- **Logs filtern ist schneller.** Die Liste erscheint sofort, die Zahl der Treffer kommt nach. Bei drei Millionen Zeilen
  zeigt der Filter *Anmeldung* die Liste auf dem Testsystem nach 15 statt 2.725 ms.
- **Zeitraum-Filter und Export:** Mit Start- oder Endzeit kam „Internal Server Error“. Behoben.
- **Uhrzeiten:** Logs und mehrere andere Seiten zeigten UTC als Ortszeit, in Deutschland also ein bis zwei Stunden zu früh.
- **Sperrregeln:** „Vorhandene Zeilen löschen“ entfernte auch ähnliche Meldungen, die die Regel gar nicht trifft. Jetzt
  entscheidet dieselbe Prüfung wie beim Empfang.
- **Agent-Logs:** Scheiterte eine Lieferung, galten ihre Info-Zeilen beim zweiten Versuch als doppelt und fehlten.
- **Sicherheit – Neuinstallation:** `admin/admin` galt bis zum zweiten Start des Backends, das angezeigte Startpasswort so
  lange nicht. Jetzt gilt `admin/admin` nie. Bestehende Installationen korrigiert jeder Neustart, auch dieses Update.
- **HTTPS nach einem Neustart von Caddy:** Auch ohne Cluster lädt RIMPERIO die gespeicherte Konfiguration wieder nach. Und das
  Backend wartet beim Start nicht mehr bis zu zwei Minuten auf Caddy.
- **Erklärungen zu Windows-Ereignissen** richten sich nach Nummer und Anbieter. Ein Ereignis 41 von Windows Update hieß bisher
  „Stromausfall“, ein Bluescreen (1001) „Fehlerbericht erstellt“.
- **Älterer Windows-Log-Agent:** Fehlgeschlagene Anmeldungen kommen als Warnung statt als Info. Dafür den Log-Agent einmal neu
  installieren.

## v0.63.4 (2026-12-25) – Abhängigkeiten aktualisiert

Automatisch von Dependabot, CI und Smoke grün:

- Bump the python group across 1 directory with 2 updates (#150)

## v0.63.3 (2026-12-23) – Tresor zurückspielen: Schlüsselwechsel zuverlässig

- **Zurückspielen des Tresors** endete selten mit „neue Teile fehlen“: Der Host-Helfer erzeugte den neuen
  Wiederherstellungsschlüssel, bevor OpenBao ganz bereit war. Jetzt wartet er darauf und versucht es bei einer Ablehnung noch
  bis zu zweimal. Die Fehlermeldung nennt den Grund.

## v0.63.2 (2026-12-23) – Schwachstellen: nur der laufende Kernel zählt

- **Alte Kernel zählen nicht mehr mit.** Ubuntu, Debian und Rocky behalten nach einem Update den vorherigen Kernel. RIMPERIO
  meldete dessen Lücken weiter, obwohl der neue längst lief – mit schlechter Kennzahl und „braucht dich“.
- **Kernel-Updates werden zugeordnet.** Bisher stand dort „Update noch nicht gefunden“, auch wenn es im Patch-Center lag. Ist
  der neue Kernel installiert und fehlt nur der Neustart, steht das jetzt dabei. Bei Rocky und Alma betraf der Fehler alle Pakete.
- **Wer ist dran?** Die Lücken eines Rechners lassen sich nach *Fehlgeschlagen*, *Braucht dich*, *Läuft automatisch* und
  *Abgelehnt* filtern.

## v0.63.1 (2026-12-22) – Claude-Abo: Anmeldung hängt nicht mehr

- **„Bei Claude anmelden“ blieb bei „Prüfe …“ stehen.** Neuere Versionen von Claude Code nahmen den Code entgegen, ohne ihn
  abzusenden. RIMPERIO schickt das Enter jetzt getrennt; die Anmeldung ist nach wenigen Sekunden fertig.
  Das gilt für App und Weboberfläche, die App braucht kein Update.

## v0.63.0 (2026-12-22) – FRITZ!Box: Alle Funktionen verständlich

- **Alle Funktionen** ist nach Themen sortiert. Jede Funktion hat einen deutschen Titel und, wo nötig, eine Erklärung; statt
  `X_AVM-DE_SetWLANGlobalEnable` steht da „Gesamtes WLAN ein- oder ausschalten“.
- **Formulare** zeigen den jetzigen Stand der Box, benannte Felder mit Beispielen und Auswahl in Worten (Ein/Aus, WPA2 + WPA3).
- **Warnung** vor dem Ausführen bei allem, was Verbindung oder Einstellungen kosten kann.
- **Antworten** in lesbaren Werten. Dieselben Texte nutzt die App ab 0.33.0.

## v0.62.4 (2026-12-22) – Gemini: nur nutzbare Modelle

- **Modelle laden** zeigt bei Gemini nur noch, was der eigene Schlüssel wirklich benutzen kann. Abgeschaltete, gesperrte und in
  der kostenlosen Stufe nicht enthaltene Modelle fallen weg, ebenso Bild- (Nano Banana) und Decision-Modelle.
- Ist ein Modell nur gerade überlastet (HTTP 503), bleibt es in der Liste; die Fehlermeldung sagt jetzt, was zu tun ist.

## v0.62.3 (2026-12-22) – Zusatzdienste: Version und Update von docker-proxy und guacd

- **docker-proxy lässt sich aktualisieren.** Bisher meldete RIMPERIO ein neueres Image, bot aber keinen Knopf dafür an, und
  auch der Autopilot scheiterte daran.
- **Statt „Version unbekannt“:** guacd zeigt seine Version, docker-proxy das Baudatum und die HAProxy-Version. Die App zeigt
  das Baudatum ab Version 0.31.1.
- **Windows-Agent:** Das Tray-Programm zeigt „Anmeldung am Server läuft“ sofort nach der Installation, nicht erst nach der
  ersten Inventur (auf langsamen Rechnern über 30 Sekunden).

## v0.62.2 (2026-12-22) – Datenbankserver: Aufträge verfallen

- **Kein verspätetes Löschen:** Holt der Rechner einen Auftrag des Datenbankservers nicht binnen drei Minuten ab, verfällt er.
  Bisher blieb er stehen und lief, sobald der Rechner wieder da war.
- **Systemtagebuch** nennt auch das Ergebnis: fertig oder fehlgeschlagen, mit Grund.
- Die Seite *Geräte → Datenbankserver* gibt es auch auf Englisch.

## v0.62.1 (2026-12-22) – Datenbankserver: Nachträge

- **pgvector gilt jetzt überall als PostgreSQL.** Bisher erkannte RIMPERIO Container mit `pgvector/pgvector` nicht als
  Datenbank; ein Update lief dort ohne Freigabe, Sicherung und Probelauf. Das betrifft auch die Container des neuen
  Datenbankservers. Die Docker-Stacks erkennen außerdem `timescaledb-ha`, `bitnami/postgresql`, `percona-server` und `mongodb`.
- **Datenbankserver nur für den Betreiber:** Konten eines Mandanten kommen nicht mehr an die Schnittstelle.
- **Warnung**, wenn die letzte Sicherung einer Datenbank älter als 36 Stunden ist.

## v0.62.0 (2026-12-22) – Datenbankserver

PostgreSQL-Datenbanken für andere Anwendungen auf einer eigenen VM ([Datenbankserver](../dbserver/README.md)).

- **`rimperio-db`:** ein Skript richtet die VM ein und verwaltet sie – jede Datenbank in einem eigenen Container mit pgvector,
  eigenem Namen und Port, nur per TLS und nur aus erlaubten Netzen.
- **Geräte → Datenbankserver:** anlegen, Zugang anzeigen, neues Passwort, erlaubte Netze, starten und anhalten, sichern,
  zurückspielen, löschen. Läuft über den Agent, der dort nur diese Befehle darf.
- **Sicherung jede Nacht**, jede wird einmal ganz durchgelesen. Zurückspielen tauscht erst, wenn alles eingespielt ist.

## v0.61.1 (2026-12-22) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Sicherheit: Bump postcss-selector-parser from 6.1.5 to 6.1.6 in /server/frontend (#140)

## v0.61.0 (2026-12-22) – Tresor aus der Sicherung, ISO mit TPM

Fünfter Schritt des Sicherheitsumbaus, dritter Teil ([Der ganze Tresor in der Sicherung](../security/openbao.md#der-ganze-tresor-in-der-sicherung-ab-061)).

- **Der ganze Tresor in der Sicherung:** Mit den Einstellungen sichert RIMPERIO jetzt OpenBao vollständig – Zugangsdaten,
  Zertifizierungsstellen, SSH-CA, Datenbank-Rollen. Öffnen lässt es sich nur mit dem Wiederherstellungsschlüssel, der
  beim Sichern galt.
- **Zurückspielen mit den Teilen:** im Dialog oder mit `sudo rimperio-hostd bao-restore`. Passen die Teile nicht,
  ändert sich nichts; danach gibt es einen neuen Wiederherstellungsschlüssel. Nur am Einzelserver.
- **ISO:** `tpm2-tools` und `qrencode` sind dabei; der QEMU-Test läuft mit einem TPM (swtpm). Die Konsole bietet am
  Ende der Einrichtung den Wiederherstellungsschlüssel an, `sudo rimperio-appliance recovery` und
  `sudo rimperio-appliance unseal` helfen später, `/etc/issue` meldet einen versiegelten Tresor.
- `sudo rimperio-hostd …` geht jetzt wie beschrieben (Verweis in `/usr/local/sbin`).

## v0.60.0 (2026-12-22) – Assistent für den Wiederherstellungsschlüssel

Fünfter Schritt des Sicherheitsumbaus, zweiter Teil ([Teile ablegen](../security/openbao.md#entsperren-und-wiederherstellung-ab-059)).

- **Jeden Teil an einen eigenen Ort – geprüft:** auf einen vorhandenen Backup-Ort (SharePoint, OneDrive, Google Drive,
  Dropbox, S3, SMB, SFTP, WebDAV, HiDrive, FTP), in ein privates GitHub-Repository (immer verschlüsselt) oder auf ein
  rclone-Ziel; RIMPERIO liest jeden Teil zurück und vergleicht. Ausdruck, Datei und QR-Code gehen weiter.
- **Verschlüsselt im openssl-Format:** öffnen geht überall, auch ohne RIMPERIO.
- **Entsperr-Seite:** Kann RIMPERIO versiegelt nicht starten, zeigt die Anmeldeseite die Felder für die Teile; danach
  startet es von selbst. An der Konsole: `sudo rimperio-hostd bao-recovery assistant` und `bao-unseal`.
- RIMPERIO speichert weder die Teile noch Token oder rclone-Zugang, die nur dafür eingegeben werden.
- **Behoben:** Server, die von einer Version vor 0.59 aktualisiert wurden, konnten OpenBao danach nicht mehr
  nutzen (die neue Einrichtungsstufe scheiterte an einer fehlenden Berechtigung). 0.60 zieht sie richtig nach.

## v0.59.0 (2026-12-22) – TPM-Entsperren und Wiederherstellungsschlüssel

Fünfter Schritt des Sicherheitsumbaus, erster Teil ([Entsperren und Wiederherstellung](../security/openbao.md#entsperren-und-wiederherstellung-ab-059)).

- **Kein Klartext-Schlüssel mehr auf dem Host:** Der Schlüssel zum Entsperren von OpenBao und das Token des
  Host-Helfers liegen mit `systemd-creds` verschlüsselt – an den TPM gebunden, ohne TPM an den Host-Schlüssel.
  Eine kopierte Datei nützt auf einem anderen Rechner nichts. Bestehende Server ziehen beim Update von selbst um.
- **Wiederherstellungsschlüssel** (2 von 3, 3 von 5 oder 1 Teil): erzeugen in der Oberfläche (mit Zweitfaktor) oder
  an der Konsole, einmal anzeigen, kopieren, drucken, QR-Code. Er entsperrt nur OpenBao – kein SSH, kein root.
- **TPM getauscht oder Firmware geändert:** Meldung über alle Wege, Entsperren mit den Teilen in der Oberfläche oder per
  `sudo rimperio-hostd bao-unseal`; danach bindet der Host neu und entsperrt wieder allein.
- **Entsperren beim Start** als eigener Dienst; wahlweise zusätzlich an Secure Boot gebunden (`bao-seal bind --pcrs 7`).
- **Cluster:** jeder Knoten mit eigenem TPM, ein gemeinsamer Wiederherstellungsschlüssel.

## v0.58.0 (2026-12-22) – Kurzlebige Datenbank-Konten im Cluster

Vierter Schritt des Sicherheitsumbaus, siebter Teil ([OpenBao](../security/openbao.md#kurzlebige-datenbank-konten-im-cluster-ab-058),
[Cluster](../cluster/README.md#sicherheit)).

- **Kein Datenbank-Passwort mehr im Cluster:** Stehen beide OpenBao im Verbund, stellt der Cluster selbst auf
  kurzlebige Konten um – wie der Einzelserver seit 0.53. Das Passwort verschwindet aus der `.env` beider Knoten.
- **Failover bleibt, wie er ist:** Die Konten wandern mit der Replikation; OpenBao legt neue immer auf dem Primary an.
- **Cluster-Werkzeug ohne Besitzer-Passwort:** Für die Datenbank des Partners (Replikations-Slots, `pg_rewind`,
  Abgleich nach einer Spaltung) nimmt es das Replikationskonto mit genau den nötigen Rechten.
- **Sicher im rollierenden Update:** Umgestellt wird erst, wenn auch der Partner 0.58 hat; das Update-Skript stellt im
  Cluster nicht nebenbei um. Bei Abgleich *von Hand* nur auf Befehl.
- Einrichten und Beitreten gehen jetzt auch, wenn der Server schon kurzlebige Konten nutzt.

## v0.57.0 (2026-12-22) – OpenBao im Cluster

Vierter Schritt des Sicherheitsumbaus, sechster Teil ([OpenBao im Cluster](../security/openbao.md#im-cluster-ab-057),
[Cluster](../cluster/README.md#sicherheit)).

- **Zugangsdaten auch im Cluster in OpenBao:** Beide Knoten bilden einen OpenBao-Verbund durch den SSH-Tunnel des
  Clusters. Wo die Datenbank Primary ist, führt OpenBao; der andere Knoten spiegelt jede Änderung als Nicht-Wähler.
  Bisher verschlüsselte das Backend im Cluster selbst – die Geheimnisse ziehen jetzt nach OpenBao um.
- **Failover, Wechsel, Rückkehr:** Fällt der Primary aus, übernimmt OpenBao auf dem neuen Primary allein. Ein geplanter
  Wechsel übergibt die Führung ohne Lücke. Ein alter Leader, der zurückkommt, bleibt versiegelt, bis er mit frischen
  Daten neu beigetreten ist – er kann den neuen nicht verdrängen.
- **Bestehende Cluster** stellen nach dem Update selbst um (Tunnel, Freigaben, Beitritt des Standby). Einzelserver
  bleiben unverändert.
- Grenzen: Zwei Knoten haben keine Raft-Mehrheit (Restrisiko bei einer Spaltung, siehe Doku); die Datenbank nutzt im
  Cluster noch das feste Passwort.
- Neuer Test mit zwei echten OpenBao und dem echten Host-Helfer in der CI.

## v0.56.1 (2026-12-22) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Bump the python group across 1 directory with 2 updates (#132)
- Sicherheit: Bump vue from 3.5.47 to 3.5.48 in /server/frontend in the frontend group (#131)

## v0.56.0 (2026-12-22) – Zugangsdaten aus OpenBao in der Sicherung

Vierter Schritt des Sicherheitsumbaus, fünfter Teil ([Sicherung](../backup/README.md#geheimnisse-aus-openbao-ab-056),
[OpenBao](../security/openbao.md)).

- **Sicherungen tragen wieder die Zugangsdaten:** Seit 0.52 stehen Passwörter in OpenBao und in der Datenbank nur
  `@openbao` – eine Sicherung trug damit nur Verweise. Jetzt nehmen *Einstellungen* und *NAS, Backup & Zugangsdaten*
  die Inhalte aus OpenBao mit, im verschlüsselten Teil der Sicherung.
- **Zurückspielen legt sie wieder ab:** nach OpenBao, wenn es läuft, sonst lokal verschlüsselt (etwa im Cluster).
  Was danach noch ins Leere zeigt (Sicherungen aus 0.52 bis 0.55), nennt das Ergebnis – diese Zugangsdaten neu
  eingeben.
- **Noch nicht:** eine Sicherung des ganzen Tresors (Raft-Snapshot); sie kommt mit dem Wiederherstellungsschlüssel in
  Schritt 5.
- **Smoke:** sichern, Einträge in OpenBao löschen, zurückspielen – Zugang und Mail-Passwort sind wieder da, in der
  Datenbank weiter nur der Verweis, im Sicherungsarchiv kein Klartext.

## v0.55.0 (2026-12-22) – SSH-Härtung anderer Linux-Rechner über den Agent

Vierter Schritt des Sicherheitsumbaus, vierter Teil ([Schwachstellen](../rmm/vulns.md),
[Terminal](../security/terminal.md), [Agent](../../agent/README.md)).

- **SSH härten aus RIMPERIO:** *Rechner → Sicherheit → SSH-Härtung* – Passwort-Anmeldung aus, root gesperrt oder nur
  mit Schlüssel, auf Wunsch der SSH-CA aus OpenBao vertrauen. Das Hilfsskript des Agents prüft vorher (`sshd -t`, wirkt
  die Datei, hat noch ein Konto einen Schlüssel?) und danach (bietet sshd nur noch Schlüssel an?); geht etwas schief,
  ist sofort der alte Stand zurück.
- **Erst prüfen, dann bestätigen:** Nach dem Härten läuft auf dem Rechner ein Rückfall von 10 Minuten. In einer
  zweiten Sitzung anmelden, dann bestätigen – sonst nimmt der Rechner die Änderung selbst zurück, auch ohne RIMPERIO.
- **Kein Zugriff auf den RIMPERIO-Server selbst:** dort härtet weiter der Host-Helfer; das Hilfsskript lehnt ab.
- **Hilfsskript erneuert sich selbst:** es steckt jetzt im Programm des Agents (`rimperio-agent helper-script`), das
  Agent-Update schreibt es aus dem geprüften neuen Programm neu. Hilfsskripte von vor 0.55 einmal mit dem Installer
  erneuern.
- **CI:** `ssh-harden` gegen einen echten sshd im Container (Schlüssel und Zertifikat gehen, Passwort nicht, Rückfall,
  Ablehnungen); Smoke prüft den Weg über Backend und Agent und die Ablehnung auf dem Server.
## v0.54.1 (2026-12-22) – Aufträge gehen beim Agent-Neustart nicht mehr verloren

- **Aufträge nach einem Agent-Neustart** (etwa nach einem Agent-Update) kommen wieder sicher an. Bisher konnte die noch
  offene Verbindung des alten Prozesses sie bis zu 25 s lang annehmen; eine Patch-Suche stand dann über eine halbe
  Stunde auf „läuft“, und neue Suchen warteten so lange.

## v0.54.0 (2026-12-22) – Kein Token mehr zum Host-Helfer: mTLS und SSH-CA aus OpenBao

Vierter Schritt des Sicherheitsumbaus, dritter Teil ([OpenBao](../security/openbao.md#zertifikate-mtls-zum-host-helfer-und-ssh-ca-ab-054),
[Host-Helfer](../security/hostd.md#mtls-statt-token-ab-054)).

- **mTLS statt Token:** Backend und Host-Helfer weisen sich mit kurzlebigen Zertifikaten aus der PKI in OpenBao aus
  (Backend 24 h, Helfer 30 Tage, beide laufend erneuert). Sobald das Backend das einmal getan hat, gilt das Token nicht
  mehr und seine Kopie unter `secrets/` ist gelöscht – keine Anmeldedatei mehr für das Backend.
- **SSH-CA des Terminals in OpenBao:** der private Schlüssel liegt nicht mehr auf dem Host; OpenBao unterschreibt nur
  den Principal `rimperio-terminal`, höchstens 10 Minuten, ohne Weiterleitungen.
- **Sicherer Rückfall:** ältere Backends sprechen weiter HTTP mit Token, bis mTLS gilt; ein Rückfall auf einen Stand vor
  0.54 nimmt das Token automatisch wieder an (`rimperio-hostd mtls-reset`). Ohne OpenBao bleibt alles wie bisher.
- **CI:** Smoke prüft PKI und SSH-CA, mTLS, das abgewiesene Token, Rechte des Backends in der PKI und eine echte
  Terminal-Sitzung mit Zertifikat aus OpenBao.

## v0.53.0 (2026-12-21) – Kein Datenbank-Passwort mehr: kurzlebige Konten aus OpenBao

Vierter Schritt des Sicherheitsumbaus, zweiter Teil ([OpenBao](../security/openbao.md#datenbank-kurzlebige-konten-statt-passwort-ab-053)).

- **`DB_PASSWORD` und `JWT_SECRET` raus aus der `.env`:** OpenBao legt kurzlebige Datenbank-Konten an (Backend 1 h,
  Syslog 24 h, laufend verlängert) und hält das JWT-Geheimnis. Die Besitzerrolle `rimperio` hat kein Passwort mehr.
- **Syslog mit eigenem, kleinem Konto:** schreibt Geräte und Logs, liest keine Benutzer, Zugänge oder Schlüssel und
  löscht nichts. Sein Konto liegt nur im Arbeitsspeicher.
- **Sicher umstellen:** install.sh und das Update (nach gesundem Start) stellen um; klappt die Anmeldung mit dem neuen
  Konto nicht, nimmt der Host-Helfer alles zurück. Zurück zum festen Passwort: `rimperio-hostd db-static`.
- **Rückfall eines Updates** auf eine ältere Sicherung setzt deren Datenbank-Passwort wieder.
- Nicht bei externer Datenbank und (bis 4d) nicht im Cluster.
- **CI:** Smoke prüft leere `.env`-Einträge, Konten aus OpenBao, die Rechte des Syslog-Kontos, Neustarts und die
  Umstellung von userns-remap.

## v0.52.1 (2026-12-21) – Wartung: Stabilität und Aufräumen

- **Hintergrundaufgaben gehen nicht mehr verloren:** Proxmox-Upgrades, Patch-Läufe, Snapshot-Löschungen,
  Leitungsmessungen und Einträge im Systemtagebuch werden festgehalten, bis sie fertig sind.
- **Update-Skript:** der Datenbank-Abzug vor dem Update wird nicht mehr in seltenen Fällen übersprungen.
- **Benutzer:** der letzte aktive Administrator lässt sich nicht mehr herabstufen oder deaktivieren; als Rolle
  gelten nur noch `user` und `admin`.
- **Single Sign-on:** ein eigener Anbieter ohne Discovery-Adresse wird beim Speichern abgelehnt statt erst bei
  der Anmeldung zu scheitern.
- **Syslog-Container:** Dateisystem nur lesbar, alle Fähigkeiten bis auf den Port entzogen.
- **Bau:** die Oberfläche wird genau mit den geprüften Paketständen gebaut (`npm ci`), fremde GitHub-Actions sind
  auf einen festen Stand genagelt. Automatische Releases gleichen das Handbuch mit ab – vorher war danach die CI
  aller folgenden PRs rot.
- Toter Code entfernt (Backend, Agent, Installer).

## v0.52.0 (2026-12-21) – OpenBao: Zugangsdaten nicht mehr in der Datenbank

Vierter Schritt des Sicherheitsumbaus, erster Teil ([OpenBao](../security/openbao.md)).

- **Alle Zugangsdaten in OpenBao:** gespeicherte Zugänge und die Geheimnisse der Einstellungen (Mail, SSO,
  KI-Schlüssel aller KIs, LDAP, Telegram, Webhook, Archivierung, Websuche, Vaultwarden-Anbindung). Die Datenbank – und
  damit jede Sicherung – enthält nur noch Verweise. Umzug beim ersten Start von selbst.
- **Gefunden und behoben:** bis 0.51 standen die Geheimnisse der Einstellungen im Klartext in der Datenbank.
- **OpenBao im Stack:** eigener Container, schreibgeschützt, ohne Rechte, eigenes Netz nur mit dem Backend.
- **Kein Schlüssel im Backend:** der Host-Helfer entsperrt OpenBao (auch nach jedem Neustart) und gibt dem
  Backend nur eine eingepackte, einmal nutzbare Anmeldung. Das Root-Token wird widerrufen; der Helfer selbst
  darf keine Geheimnisse lesen.
- **Ohne OpenBao** (Docker Desktop, zweite Instanz, Cluster bis zum Cluster-Ausbau) verschlüsselt das Backend
  wie bisher selbst.
- Noch nicht: Datenbank-Passwort und `JWT_SECRET` in der `.env`, Token des Host-Helfers (mTLS), Entsperren über
  das TPM – das folgt.
- **CI:** OpenBao wird gegen den echten Container eingerichtet; der Smoke-Test prüft, dass kein Geheimnis in
  Datenbank, Dump oder Datenordner steht und dass OpenBao nach einem Neustart von selbst entsperrt wird.

## v0.51.0 (2026-12-21) – Mehrere KIs zugleich, KI je Bereich, Ausweichen bei Claude-Limit

- **Mehrere KIs gleichzeitig:** neben der Haupt-KI bis zu zehn *weitere KIs* (jeder Weg: Claude-Abo, Anthropic,
  OpenAI, Gemini, OpenRouter, Ollama, Open WebUI, OpenAI-kompatibel, n8n) – je mit eigenem Modell und Schlüssel
  ([Mehrere KIs zugleich](../integrations/README.md#mehrere-kis-zugleich-und-ausweichen)).
- **KI je Bereich:** für Logs auswerten, Logzeile erklären, Updates einschätzen, DB-Update prüfen und den
  Analyse-Chat jeweils wählen, welche KI fragt und worauf ausgewichen wird.
- **Ausweichen:** ist das Claude-Limit erreicht (oder eine KI nicht erreichbar), antwortet automatisch die nächste,
  z. B. Ollama – mit Hinweis, wer geantwortet hat. Chat und App fragen dann weiter statt zu warten.
- **Auswahl je Anfrage:** im KI-Chat und bei *Fragen* „automatisch“ oder genau eine bestimmte KI.

## v0.50.0 (2026-12-20) – Konsole zurück: SSH als normaler Benutzer, sudo mit zweitem Faktor

Dritter Schritt des Sicherheitsumbaus ([Terminal im Browser](../security/terminal.md)).

- **Die Konsole ist wieder da – ohne root:** *RIMPERIO-Server → Konsole* meldet sich per SSH als normaler
  Benutzer an (ISO: `rimperio`; `install.sh`: das Konto hinter `sudo` oder `--terminal-user`). root gibt es nur
  über `sudo` mit dem Passwort des Kontos. Wer das Backend übernimmt, bekommt höchstens eine Shell ohne Rechte.
- **Kein Schlüssel auf Platte:** je Sitzung ein neues Schlüsselpaar im Speicher; der Host-Helfer unterschreibt
  es als SSH-Zertifikat – drei Minuten gültig, nur für das Terminal-Konto (nie root), ohne Weiterleitungen, nur
  aus den Docker-Netzen. Der Schlüssel des Servers wird geprüft.
- **Kein root-gleiches Konto:** Konten in der Gruppe `docker`/`lxd`/`disk`…, mit `sudo NOPASSWD` oder ohne
  Passwort lehnt der Host-Helfer ab.
- **Zweiter Faktor für sudo:** auf Wunsch fragt sudo nach Passwort *und* Code aus einer Authenticator-App
  (pam_oath, QR-Code in der Oberfläche). Andere Konten bleiben unberührt; abschalten geht nur mit gültigem
  Code.
- **SSH-Härtung auf Knopfdruck:** keine Passwort-Anmeldung, kein root-Login – mit Anmeldeprobe vorher und
  nachher und sofortigem Rückfall, wenn die zweite Probe scheitert. Offene SSH-Sitzungen bleiben.
- Warum nicht über guacd: dessen SSH kennt keine OpenSSH-Zertifikate; das Backend spricht SSH direkt.
- **CI:** der Smoke-Test meldet sich über den echten WebSocket an, prüft sudo mit Passwort und mit Code, dass
  andere Konten unberührt bleiben, und härtet und entschärft sshd.

## v0.49.1 (2026-12-21) – Abhängigkeiten aktualisiert

Automatisch von Dependabot, CI und Smoke grün:

- Bump the python group across 1 directory with 4 updates (#120)

## v0.49.0 (2026-12-20) – Claude-Abo per Assistent, Token-Ablauf, Nutzungslimit, KI-Chat im Browser

- **Claude-Abo ohne Kommandozeile:** „Mit Claude-Konto anmelden“ in den KI-Einstellungen (Browser und App):
  Anmeldeseite öffnen, bei Claude anmelden, Code einfügen – fertig. RIMPERIO startet dafür das unveränderte
  `claude setup-token` im Backend; angemeldet wird bei Anthropic.
- **Token-Ablauf:** Anzeige „gültig bis …, noch N Tage“; Erinnerung 30, 7 und 1 Tag vorher und beim Ablauf.
  Erneuern ist derselbe Assistent (eine Minute).
- **Nutzungslimit wie in der Claude-App:** Auslastung des Abos, Warnung kurz vor dem Limit; ist es erreicht,
  zeigen Chat, Log-Auswertung und App „Limit erreicht – wieder verfügbar um …“ und fragen bis dahin nicht.
- **KI-Chat im Browser:** der Analyse-Chat aus App und Telegram jetzt auch in der Weboberfläche (*KI-Chat*
  oben im Menü), mit Belegen.
## v0.48.0 (2026-12-20) – Backup: ein Auftrag je System, mehrere Orte

Statt „je Ort ein Auftrag“ (FRITZ!Box → NAS, FRITZ!Box → HiDrive …) hat jetzt **jedes System einen Auftrag mit
beliebig vielen Orten** ([Ein System auf mehrere Orte sichern](../backup/jobs.md#ein-system-auf-mehrere-orte-sichern)).

- **Unter *Wohin* mehrere Orte anhaken** – beim Anlegen und beim Bearbeiten. RIMPERIO holt die Daten einmal
  (Box, NAS, Rechner, Proxmox), verschlüsselt einmal und legt dieselbe Datei an jedem Ort ab.
- **Je Ort ein Lauf:** eigener Verlauf, eigene Prüfsumme, Aufbewahrung je Ort. Fällt ein Ort aus, sind die anderen
  trotzdem fertig; Orte mit Teil-Übertragung (HiDrive) laufen im Hintergrund bzw. im Nachtfenster weiter. Die
  Liste zeigt den Stand je Ort, *Letzter Lauf* den Gesamtstand („teilweise“).
- **Bestehende Aufträge:** gleiche Aufträge eines Systems fasst das Update von selbst zusammen; unterschiedliche
  zeigt die Liste mit *Zu einem Auftrag zusammenführen*. Verlauf und Dateien an den Orten bleiben.
- Knopf *Kopieren* entfällt – weitere Orte im Auftrag anhaken. Ältere Apps, die je Ort einen Auftrag anlegen,
  ergänzen den vorhandenen Auftrag.
- API: `target_ids` auch beim Ändern, `targets` je Auftrag, `target_id`/`batch_id` je Lauf,
  `POST /api/backups/jobs/{id}/merge`; Fähigkeit `backup-multi-target` für die App.

## v0.47.0 (2026-12-20) – Container-Isolation: userns-remap im ISO und Installer

Zweiter Schritt des Sicherheitsumbaus ([Container-Isolation](../security/userns.md)).

- **root im Container ist auf dem Host niemand mehr:** Docker läuft mit `userns-remap`. Die Konten in den
  Containern werden auf dem Host um eine Basis (meist 100000) verschoben – das Backend ist dort 110020,
  PostgreSQL 100070, root in einem Container 100000. Bricht jemand aus einem Container aus, hat er auf dem
  Host ein Konto ohne Rechte.
- **Neue Server:** ISO und `install.sh` richten es von selbst ein (`--no-userns` schaltet es ab). Laufen auf
  einem Server schon andere Container, zeigt der Installer nur den Befehl zum Umstellen.
- **Bestehende Server:** `sudo bash server/deploy/rimperio-userns.sh enable /opt/rimperio` stellt um und
  übernimmt Images und Volumes (mit verschobenen Besitzern); `disable` geht zurück, `cleanup` räumt die alten
  Daten weg, wenn alles läuft. `status` zeigt den Stand, der Systemcheck ebenso (*Sicherheit*).
- **Warum nicht rootless Docker:** dort kämen Syslog-Meldungen mit der Adresse des Docker-Netzes statt der
  des Geräts an, und die Ports unter 1024 bräuchten Umwege. `userns-remap` trennt die Konten genauso, der
  Docker-Dienst selbst bleibt root (wie bisher).
- **Ausnahmen:** der Socket Proxy und der Einmal-Dienst `hostd-bootstrap` laufen mit `userns_mode: host`
  (sie brauchen den Docker-Socket bzw. den Host); die CI-Prüfung `security` lässt das nur für diese zwei zu.
- Host-Helfer, Cluster-Skript, Update, Wiederherstellung der Appliance und Installer setzen die Besitzer der
  geteilten Ordner (Geheimnisse, Cluster-Schlüssel, Anfragen) passend zur Basis.
- **CI:** der Smoke-Test läuft komplett mit `userns-remap`, prüft die verschobenen Konten und stellt am Ende
  einmal ab und wieder an, jeweils mit Abgleich der Daten. Der ISO-Test prüft, dass ein frisch installierter
  Server `userns-remap` aktiv hat.

## v0.46.0 (2026-12-20) – Backend ohne Rechte auf dem Server (Host-Helfer, Socket Proxy)

Erster Schritt des Sicherheitsumbaus ([Rechte des Servers](../security/hostd.md)).

- **Backend ohne Sonderrechte:** kein `privileged`, kein `pid: host`, kein `seccomp=unconfined`, kein
  `SYS_BOOT` mehr. Das Backend läuft als eigenes Konto (UID 10020) ohne Fähigkeiten, mit
  `no-new-privileges` auf schreibgeschütztem Dateisystem. Wer im Backend Code ausführen könnte, hat damit
  nicht mehr den Server.
- **Host-Helfer `rimperio-hostd`:** Update, Rückfall, Neustart des Servers, Zusatzdienste, die
  Compose-Einstellungen, der Datenbank-Umzug, die Sicherheitsupdates des Hosts und die Netzwerksuche laufen
  über einen kleinen systemd-Dienst mit einer **festen Liste von Aktionen** (Konto `rimperio-ops`, root nur
  über sudo für den eigenen, erneut prüfenden root-Teil, Neustart über polkit, gehärtete Unit). Installer und
  Update richten ihn selbst ein; ältere Installationen bekommen ihn beim Update über den Einmal-Dienst
  `hostd-bootstrap`.
- **Docker nur über den Socket Proxy:** lesen und starten/stoppen/neu starten ja – Container erzeugen,
  `exec`, Dateien aus Containern holen, Images ziehen, bauen nein. Portainer spricht ebenfalls nur über den
  Proxy.
- **Compose-Einstellungen der Zusatzdienste abgesichert:** keine neuen Rechte (`privileged`, `cap_add`,
  `devices` …), keine Host-Ordner außer unter `data/`, nichts am Backend oder am Proxy.
- **Konsole im Browser** vorübergehend nicht verfügbar (sie war eine Root-Shell aus dem Container); das neue
  Terminal über SSH als normaler Benutzer folgt. **DNS des Backends** kommt vom Server (über Docker).
- **Notfall:** `server/deploy/privileged.yml` gibt dem Backend für die 0.46.x die alten Rechte zurück.
- **CI:** neuer Job `security` (Compose-Regeln, Aktionsliste, Proxy-Regeln, Trivy); der Smoke-Test prüft
  Host-Helfer, Rechte des Backends und Ausbruchsversuche.

## v0.45.0 (2026-12-20) – Smarte Aufbewahrung: alte Sicherungen gehen von selbst

- **Generationen statt „die letzten n“:** Backup-Aufträge behalten aus jüngster Zeit jede Sicherung, weiter
  zurück nur noch eine je Tag, Woche, Monat oder Jahr (Großvater-Vater-Sohn). Die Vorlage *Smart* (Vorgabe für
  neue Aufträge) hält eine Woche täglich, einen Monat wöchentlich und ein Jahr monatlich – rund 23 Sicherungen
  für ein ganzes Jahr statt 365. Dazu die Vorlagen *Sparsam*, *Langes Archiv* und *Einfach: die letzten 14*,
  oder alles einzeln einstellen.
- **Harte Grenzen:** *Höchstalter* (älter als n Tage geht weg) und *Speichergrenze* (zusammen höchstens n GB,
  die ältesten gehen zuerst) – je Auftrag. **Die neueste Sicherung wird nie gelöscht**, auch wenn ein Auftrag
  lange nicht mehr lief.
- **Vorschau:** Beim Ändern zeigt der Auftrag sofort, wie viele Sicherungen bleiben und welche (mit Grund)
  gelöscht würden; nach dem Speichern auf Wunsch gleich aufräumen.
- **Täglich aufräumen:** Die Aufbewahrung läuft nicht mehr nur nach einem erfolgreichen Lauf, sondern zusätzlich
  einmal am Tag für alle Aufträge und die Sicherungen von RIMPERIO selbst.
- **Sicherungen am Server einstellbar:** Unter *RIMPERIO-Server → Sicherung → Aufbewahrung* statt nur über
  `RIMPERIO_KEEP_BACKUPS` in der `.env`. Vorgabe: die letzten n (Wert aus der `.env`), dazu 7 Tage, 4 Wochen,
  6 Monate je eine – und wird der Platz knapp (unter 10 % frei), gehen die ältesten.
- Bestehende Aufträge behalten ihre bisherige Regel, bis man sie umstellt.

## v0.44.0 (2026-12-19) – Zusatzdienste: Einstellungen im Browser, Update-Anzeige stimmt

- **Einstellungen auch in der Weboberfläche:** Unter *RIMPERIO-Server → Container* hat jeder fremde Dienst
  (PostgreSQL, Caddy, n8n, Portainer, Open WebUI, Postfix, guacd) den Knopf *Einstellungen* – derselbe
  Editor wie in der App: eigene Anpassung als YAML, wirksame Einstellung, prüfen, speichern, anwenden.
- **„Ein neueres Image liegt bereit“ nach dem Update behoben:** Die Prüfung hat bisher ihr ganzes Ergebnis eine
  Stunde lang aufbewahrt, auch den lokalen Stand. Lief sie gerade, während ein Update das neue Image holte
  (etwa der Autopilot oder eine offene Seite), meldete sie danach bis zu einer Stunde ein Update, das längst
  eingespielt war – ebenso nach einem `docker compose pull` direkt auf dem Server. Jetzt wird nur die Antwort
  der Registry aufbewahrt, der lokale Stand bei jeder Prüfung frisch gelesen. Trägt das lokale Image den
  Abdruck des Plattform-Manifests statt des Index, gilt es ebenfalls als aktuell.
- **PostgreSQL und Caddy zeigen ihre Version** (aus `PG_VERSION` bzw. `CADDY_VERSION` im Image) statt
  „Version unbekannt“.
- Release-Notiz 0.39.0: die passende App-Version ist 0.25.0.
## v0.43.1 (2026-12-19) – FRITZ!Box-Oberfläche auf eigenem Port

- **Eigene Adresse für die Box-Seiten:** Die Oberfläche der FRITZ!Box öffnet RIMPERIO jetzt unter einem eigenen
  Port (Standard `8444`, `FRITZWEB_PORT`). Skripte der Box laufen damit im Browser getrennt von RIMPERIO und
  kommen nicht an dessen Anmeldung. Unter dem Port gibt es nur die Box-Seiten, unter der RIMPERIO-Adresse keine
  Box-Seiten mehr.
- **Port freigeben:** Installer, Appliance und Cluster (HAProxy auf der VIP) öffnen den Port selbst. Hinter einem
  externen Proxy den Port weiterleiten oder `FRITZWEB_URL` setzen; `FRITZWEB_PORT=0` schaltet die Box-Oberfläche ab.

## v0.43.0 (2026-12-19) – Analyse-Chat ohne Proxy-Timeout (HTTP 504)

- **Analyse-Chat bricht bei langsamer KI nicht mehr mit „HTTP 504“ ab:** Die App stellt die Frage jetzt als
  Hintergrund-Auftrag (`POST /api/app/chat/jobs`) und holt die Antwort mit kurzen Anfragen ab
  (`GET /api/app/chat/jobs/{job}`). Ein Reverse Proxy vor dem Server (Nginx Proxy Manager, Cloudflare & Co.)
  muss keine Verbindung mehr minutenlang offen halten. Fähigkeit `ai-chat-jobs` für die App.
- **Feste Obergrenze für die KI-Antwort (5 Minuten):** Die Zeitgrenze je Lesevorgang griff nicht, solange der
  Anbieter Lebenszeichen schickt – OpenRouter tut das, während ein kostenloses Modell in der Warteschlange
  steht. Jetzt gibt es nach 5 Minuten eine klare Meldung, bei kostenlosen OpenRouter-Modellen mit Hinweis.
## v0.42.0 (2026-12-19) – Gemini direkt als KI-Anbieter

- **Gemini (Google) direkt:** Unter *Automatisierung → KI-Auswertung* (und in der App unter *KI verbinden*) lässt
  sich Gemini jetzt ohne Umweg über OpenRouter anbinden – nur ein API-Schlüssel aus Google AI Studio, keine
  Adresse. Gilt für alle Bereiche: Logs auswerten, Logzeile erklären, Updates einschätzen, DB-Update prüfen und
  den Analyse-Chat.
- **Modellliste:** *Modelle laden* zeigt die Text-Modelle des Schlüssels (Gemini und Gemma); Vorgabe `gemini-helium`.
- **Datenschutz-Hinweis:** In der kostenlosen Stufe darf Google die Eingaben zur Verbesserung seiner Produkte
  nutzen – das steht direkt bei der Auswahl. Mit aktivierter Abrechnung nicht mehr.
- **Behoben:** Fehlerantworten, die als Liste statt als Objekt kommen (so antwortet Google), führten zu einem
  unverständlichen Absturz statt zur Meldung des Anbieters.

## v0.41.0 (2026-12-19) – Claude über das eigene Abo, ohne API-Guthaben

- **Neuer KI-Weg „Claude-Abo (Pro/Max)“:** Claude arbeitet jetzt auch ohne Guthaben in der Anthropic Console –
  so wie in der Claude-App, über das eigene Pro- oder Max-Abo. RIMPERIO startet dafür das offizielle Claude Code
  im Backend; angemeldet wird es mit einem Token, das man einmal auf dem eigenen Rechner mit
  `claude setup-token` erzeugt (gilt ein Jahr). Gilt für alles, wofür RIMPERIO die KI fragt: Logs auswerten,
  Logzeile erklären, Analyse-Chat (App, Telegram, n8n), Updates einschätzen (mit Websuche) und DB-Updates prüfen.
- **Sicher eingesperrt:** Claude Code bekommt keine Werkzeuge (kein Terminal, keine Dateien, kein MCP) – nur
  Text, bei der Update-Einschätzung zusätzlich die Websuche. Es läuft mit eigenem, leerem Home-Ordner und ohne die
  Geheimnisse des Backends.
- **Was dabei gilt:** Jede Anfrage zählt gegen die Nutzungslimits des Abos. Nur für das eigene Abo und die eigene
  Nutzung – wer RIMPERIO für andere (z. B. Kunden) betreibt, nimmt einen API-Schlüssel.
- **Klarere Meldung:** Lehnt die Anthropic-API wegen fehlenden Guthabens ab, weist RIMPERIO jetzt auf den Weg
  „Claude-Abo“ hin.
- Claude Code kommt aus Anthropics signiertem apt-Repository mit dem Backend-Image (kein Node nötig).
- **App (0.26.0):** *Mehr → KI verbinden → Claude-Abo (Pro/Max)* mit Schritt-für-Schritt-Anleitung, Feld
  „Abo-Token“ und Modellwahl (sonnet, opus, haiku).
## v0.40.0 (2026-12-18) – VMware vCenter und ESXi in der Hypervisor-Überwachung

- **VMware vCenter und ESXi überwachen:** Unter *Überwachung → Hypervisoren → VMware verbinden* einen vCenter
  (bringt alle Hosts, Cluster, VMs und Datastores darunter mit) oder einen einzelnen ESXi-Host anbinden – mit
  einem Konto mit der Rolle *Nur Lesen*, direkt vom Server oder über einen RIMPERIO-Agent am Standort. Kein
  Agent auf den ESXi-Hosts, keine Zusatzsoftware: RIMPERIO spricht die vSphere-API selbst.
- **Was erfasst wird:** Hosts mit Zustand (auch Wartungsmodus), CPU, RAM, Hardware-Sensoren (Lüfter, Netzteile,
  Temperatur, Speicher), Konfigurationshinweisen und Zertifikat; jede VM mit CPU, RAM, Netz- und
  Plattendurchsatz, VMware Tools, IP, Snapshots, Konsolidierung; Datastores mit Belegung und Überbuchung;
  Cluster mit HA/DRS; ausgelöste vCenter-Alarme, Lizenzen mit Ablauf, Zustand der vCenter-Appliance und die
  Fehler und Warnungen der letzten 24 Stunden – mit 14 Tagen Verlauf.
- **Alarme:** Host oder VMware nicht erreichbar, Sensor rot/gelb, VM aus/ohne Takt/nicht zugreifbar/muss
  konsolidiert werden, Datastore voll, Snapshot zu alt, vCenter-Alarm, Lizenz läuft ab, Appliance meldet
  Probleme. Neue Schwellen: Lizenz-Vorwarnung (30 Tage) und „vCenter-Alarme übernehmen“.
- **Zugang im Tresor:** Benutzer und Passwort liegen in Vaultwarden (sonst lokal verschlüsselt) und werden live
  gelesen; über *Zugang* lässt sich ein vorhandener Vaultwarden-Eintrag zuordnen.
- **Behoben:** Zeitangaben mit Zeitzonen-Versatz (z. B. aus Hyper-V) wurden falsch gelesen.
## v0.39.0 (2026-12-18) – Einstellungen der Zusatzdienste bearbeiten

- **Zusatzdienste anpassen, auch aus der App:** Für PostgreSQL, Caddy, n8n, Portainer, Open WebUI, Postfix und
  guacd lässt sich die Compose-Einstellung jetzt bearbeiten: Umgebung, Ports, Volumes, Speichergrenzen, ein
  anderer Image-Tag. Angezeigt werden die wirksame Einstellung (Passwörter verdeckt) und die eigene Anpassung.
- **Update-fest:** Die Anpassungen stehen in `docker-compose.override.yml` im Installationsordner, nicht in den
  Dateien des Quellcodes. Server-Updates lassen die Datei liegen; steht `COMPOSE_FILE` in der `.env`, wird sie
  dort angehängt.
- **Erst prüfen, dann anwenden:** `docker compose config` prüft jede Änderung, bevor sie geschrieben wird. Beim
  Anwenden wird genau dieser eine Container neu erzeugt (im Hintergrund, wie ein Update). Läuft er danach nicht
  oder meldet er sich als ungesund, kommt der alte Stand automatisch zurück. Vorige Stände liegen unter
  `data/compose-overrides/`, jede Änderung steht im Systemtagebuch.
- Containername, Profil und die `de.rimperio.*`-Labels bleiben geschützt, die RIMPERIO-eigenen Container
  (Backend, Oberfläche, Syslog) sind ausgenommen.
- **App (0.25.0):** *Zusatzdienste → Einstellungen* je Dienst: YAML bearbeiten, prüfen, speichern und anwenden.
## v0.38.0 (2026-12-18) – Schwachstellen automatisch beheben

- **Automatische Behebung (Standard: an):** Was sich ohne Menschen beheben lässt, behebt RIMPERIO selbst –
  Windows: SMBv1, RDP ohne NLA, UAC, Gastkonto, Defender/Echtzeitschutz, veraltete Signaturen, Firewall,
  abgeschalteter Windows-Update-Dienst; ausstehende Neustarts (Windows und Linux) im Wartungsfenster der
  Patch-Richtlinie; Lücken in Linux-Paketen über das Patchmanagement (Patch-Suche wird angestoßen, der Stand des
  Updates steht an jeder Lücke). Nach jeder Behebung prüft eine frische Inventur nach.
- **Nur noch melden, was dich braucht:** schwere Mängel ohne automatische Lösung (BitLocker, Secure Boot,
  automatische Anmeldung, SSH, Linux-Firewall, UID 0, Support-Ende), Behebungen, die nach 3 Versuchen nicht
  geklappt haben, und Rechner, die nach einem Neustart oder einer Behebung nicht zurückkommen (neuer Alarm
  `vuln:fix:offline`, kritisch). Aktiv ausgenutzte Lücken melden sich, wenn das Update fehlschlägt oder sie nach
  12 h noch offen sind, kritische nach 48 h. Ältere Alarme zu Befunden, die jetzt automatisch behoben werden, enden
  still.
- **Oberfläche:** Schwachstellen mit Kacheln *wird automatisch behoben*, *automatisch behoben*, *braucht dich*,
  Reiter *Automatische Behebung* (ganz oder je Prüfung abschalten, Fristen); am Rechner je Prüfung der Stand und
  *Jetzt beheben* – [Handbuch](../rmm/vulns.md#automatische-behebung-ab-0380-standard-an).
- **App:** Fähigkeit `rmm-vulns-autofix`. Kein Agent-Update nötig.

## v0.37.2 (2026-12-18) – Abhängigkeiten aktualisiert

Automatisch von Dependabot, CI und Smoke grün:

- Bump the python group across 1 directory with 4 updates (#106)

## v0.37.1 (2026-12-17) – Keine Geräteübernahme über den Namen

- **Anmeldung übernimmt kein fremdes Gerät mehr:** Wer eine Einladung hatte, konnte bei der Anmeldung (Log-Agent
  und Fernwartungs-Agent) den Namen eines vorhandenen Geräts nennen – etwa „dc01“ – und bekam dessen Karte: Beim
  Log-Agent wurde der Schlüssel des echten Rechners zurückgezogen und neue Logzeilen kamen vom Angreifer; beim
  Fernwartungs-Agent gingen Befehle und Skripte an dessen Rechner, wenn das Gerät bisher nur Logs schickte. Jetzt
  übernimmt eine Einladung ein vorhandenes Gerät nur, wenn die Anmeldung von einer Adresse kommt, von der das Gerät
  schon gesprochen hat (Neuinstallation, zweiter Agent auf demselben Rechner). Sonst: Hinweis und Abbruch. Für
  eine Neuinstallation von woanders gibt es unter *Geräte → Zugangsschlüssel* Einladungen **für genau ein
  Gerät**; der Generalschlüssel darf weiterhin alles.
- **Einladungen des Betreibers** melden nur Geräte des Betreibers an, nie die eines Mandanten.
- **Log-Agent:** Das Gerät entsteht schon bei der Anmeldung, und der Geräteschlüssel ist sofort daran gebunden
  (vorher band er sich bei der ersten Lieferung an das Gerät, das diese nannte). Die Installer brechen bei
  „Gerät gibt es schon“ mit einer klaren Meldung ab, statt mit einer unbrauchbaren Einladung weiterzulaufen.

## v0.37.0 (2026-12-17) – Proxmox-Login im Tresor (Vaultwarden)

- **Proxmox-Login im Tresor:** Token bzw. Passwort eines Proxmox-Hosts liegen jetzt wie die Zugänge von NAS,
  FRITZ!Box und Backup-Orten im Tresor – in Vaultwarden, sonst lokal verschlüsselt – und werden bei jeder
  Verbindung (API, Konsole, Sicherungen, Patch-Snapshots, Hypervisor-Überwachung) live gelesen. Ein in
  Vaultwarden geänderter Token gilt sofort. In der Datenbank steht nur noch die Referenz.
- **Altbestand zieht um:** Bereits gespeicherte Proxmox-Logins wandern beim Start automatisch in den Tresor;
  ist er gesperrt, gleich nach dem Entsperren. Klappt es nicht, bleibt der Host unverändert und kommt beim
  nächsten Mal dran.
- **Zugang am Host:** *Geräte → Proxmox VE → Hosts → Zugang* zeigt, wo der Login liegt, ändert ihn oder ordnet
  einen vorhandenen Vaultwarden-Eintrag zu (mit Vorschlag nach Adresse und Name). Vorher prüft RIMPERIO die
  Anmeldung an Proxmox – ein falscher Token ändert nichts. Benutzer mit „!“ ist ein API-Token, sonst meldet
  sich RIMPERIO mit Benutzer und Passwort an.
- **App:** Fähigkeit `system-access-pve` – die App ändert den Proxmox-Zugang wie bei FRITZ!Box und NAS.

## v0.36.1 (2026-12-16) – Sicherheitsdurchsicht

- **Single Sign-on nur für den eigenen Microsoft-Mandanten:** Stand als Verzeichnis-ID `common` oder
  `organizations`, nahm RIMPERIO ID-Tokens *jedes* Microsoft-Mandanten an – mit „Konten automatisch anlegen“
  kam so jedes fremde Firmenkonto als Benutzer hinein. Jetzt werden Sammeladressen abgelehnt (beim Speichern und
  bei der Anmeldung), und der Mandant im Token muss zum eingetragenen passen. Wer `common` eingetragen hatte:
  unter *Benutzer & Zugang → Single Sign-on* die eigene Verzeichnis-ID eintragen.
- **Mandanten:** Mandanten-Admins konnten die instanzweite Einstellung des Schwachstellen-Abgleichs ändern –
  auch die Quelle, an die der Server die Software-Listen *aller* Rechner schickt. Das und die Assistenten für
  HiDrive und die Cloud-Orte (Orte legt der Betreiber an) sind für Mandanten jetzt zu.
- **Webhook-Schlüssel nur für Administratoren:** Die Liste der Webhooks zeigt Benutzern ohne Adminrechte den
  Schlüssel nicht mehr – mit ihm kommt man ohne Anmeldung an die Logs, auch nach dem Sperren des Kontos.
- **Einstellungen:** `GET /api/settings` liefert Konten ohne Adminrechte nur noch die allgemeinen Werte; interne
  Zustände (Tresor-Konto, Abrechnungs- und Lizenzschlüssel, Mandanten, Updates) sind über den allgemeinen Weg
  weder lesbar noch schreibbar.
- **App-Anmeldung per QR-Code:** Ein Code lässt sich auch bei gleichzeitigen Aufrufen nur einmal einlösen.
- **Keine untergeschobenen Zeilen:** Werte für die Postfix-Einstellungen und die `.env` dürfen keine
  Zeilenumbrüche enthalten (ein Hostname mit Zeilenumbruch hätte z. B. ein offenes Mail-Relay einstellen können).
- **Weniger Angriffsfläche ohne Anmeldung:** Die Synology-Paketquelle hält höchstens vier Pakete im Speicher
  (vorher eins je beliebigem `Host`-Kopf); abgewiesene Log-Lieferungen und RMM-Anmeldungen schreiben höchstens
  einen Tagebucheintrag je Absender und Grund alle 10 Minuten.
- **App (0.19.1):** Sitzung und Zugangsdaten gehen nicht mehr in die Android-Sicherung oder per Geräteumzug mit.

## v0.36.0 (2026-12-15) – Hypervisor-Überwachung: Proxmox VE und Hyper-V

- **Überwachung → Hypervisoren:** alle Proxmox-VE- und Hyper-V-Hosts auf einen Blick – Knoten, Gäste,
  Auslastung, offene Probleme. Die Detailseite zeigt Knoten (CPU, RAM, Swap, Last, IO-Wartezeit, Zertifikat),
  jede VM und jeden Container (Zustand, CPU, RAM, Platten, Netz, Laufzeit, Takt-Signal, Replikation,
  Prüfpunkte/Snapshots, HA, „ohne Sicherung“), Speicher, ZFS-Pools, physische Platten (SMART, SSD-Verschleiß),
  Replikation, Sicherungen (vzdump), Hyper-V-Switches und die Fehler der Hyper-V-Protokolle.
- **Proxmox ohne Agent:** Der Server fragt jeden verbundenen Proxmox-Host alle 5 Minuten über die API ab.
- **Hyper-V über den Agent:** Der Windows-Agent erkennt die Hyper-V-Rolle und meldet alle 5 Minuten
  Host, Failover-Cluster, VMs, Volumes und CSV. Agent auf 0.36.0 aktualisieren.
- **Alarme** (Ereignis „Hypervisor: Problem“): Knoten offline, kein Quorum, Gast läuft nicht mehr oder
  reagiert nicht, Speicher voll/offline, Replikation, fehlgeschlagene Sicherung, SMART, ZFS, HA,
  Zertifikat, alte Snapshots – Schwellen unter *Hypervisoren → Schwellen*.
- **Verlauf:** CPU, RAM, Belegung und (Proxmox) Netz- und Plattendurchsatz je Knoten, Gast und Speicher, 14 Tage.
- **App:** Fähigkeit `hypervisors` mit `/api/hypervisors` – [Handbuch](../rmm/hypervisor.md).

## v0.35.0 (2026-12-15) – SharePoint, OneDrive, Google Drive und Dropbox als Backup-Ort

- **SharePoint und OneDrive for Business:** Assistent wie bei der Microsoft-365-Anmeldung – als Entra-Administrator
  anmelden, RIMPERIO legt sich eine eigene App „RIMPERIO Backup“ **mit Logo** an. Danach Website, Bibliothek und
  Ordner (bzw. Benutzer und Ordner im OneDrive) **wählen oder gleich im Assistenten anlegen** – auch eine neue
  Website (Microsoft-365-Gruppe mit Teamwebsite) oder Bibliothek. Am Ende darf die App nur an genau diesem Ort
  schreiben (`Sites.Selected`), die vorläufigen Rechte zum Auswählen werden wieder entzogen.
- **OneDrive (privat):** Die App für private Microsoft-Konten legt der Assistent ebenfalls in Entra an (oder nimmt
  eine vorhandene App-ID); danach meldet sich das private Konto per Code an. Ordner wählen oder anlegen.
- **Google Drive:** Google-Konto mit eigenem OAuth-Client (Gerätecode, nur Recht `drive.file`) oder Google Workspace
  mit Dienstkonto – geteilte Ablage wählen oder anlegen, Ordner wählen oder anlegen.
- **Dropbox:** eigener App-Key, Freigabe per Code (PKCE), auch der Team-Bereich. Ordner wählen oder anlegen.
- Große Sicherungen gehen in Stücken über die Upload-Schnittstelle des Anbieters; verschlüsselt ist alles schon
  vorher durch RIMPERIO. Neue Handbuchseite [Cloud-Orte](../backup/cloud.md).

## v0.34.0 (2026-12-15) – Proxmox-VMs in die Cloud sichern (z. B. STRATO HiDrive)

- **Proxmox-VM/-Container an einen Ort:** Backup-Aufträge der Art *Proxmox-VM/-Container* haben jetzt ein
  *Wohin* – STRATO HiDrive, S3, NAS, SFTP …, auch mehrere Orte. Proxmox legt die Sicherung mit `vzdump` ab,
  der Knoten schickt sie per HTTPS mit Einmal-Schlüssel an RIMPERIO, RIMPERIO prüft die Größe, verschlüsselt
  und legt sie am Ort ab (HiDrive in Teilen, im Nachtfenster). Proxmox bekommt nie Zugang zum Ort.
- Danach wird die Kopie in Proxmox gelöscht (abschaltbar: *Kopie zusätzlich in Proxmox behalten*); scheitert
  der Lauf, bleibt sie dort. Verschlüsselung, Aufbewahrung, Verlauf, Herunterladen und *Kopieren* wie bei den
  anderen Aufträgen. Ohne Ort bleibt alles wie bisher.
- Voraussetzungen: Shell-Rechte auf dem Knoten (root@pam), ein Datei-Speicher (nicht PBS), der Knoten erreicht
  RIMPERIO. Fehler beim Upload nennen den Grund (Adresse, Zertifikat …). Handbuch:
  [Proxmox-VMs in die Cloud sichern](../backup/jobs.md#proxmox-vms-in-die-cloud-sichern).
- Für die App: Fähigkeit `pve-offsite-backup`.

## v0.33.0 (2026-12-15) – Ein Gerät auf beliebig viele Orte sichern

- **Mehrere Orte je Gerät:** Beim Anlegen eines Backup-Auftrags unter *Wohin* beliebig viele Orte anhaken –
  RIMPERIO legt je Ort einen Auftrag an (z. B. FRITZ!Box → NAS, → HiDrive, → S3). Jeder Ort mit eigenem Verlauf,
  eigener Aufbewahrung und eigener Übertragung; fällt einer aus, laufen die anderen.
- **Kopieren:** In der Auftragsliste legt *Kopieren* einen weiteren Auftrag mit gleicher Quelle und gleichem
  Zeitplan für einen anderen Ort an. Auf der FRITZ!Box-Seite heißt der Knopf *Weiteres Ziel hinzufügen*.
- **Gerät nur einmal fragen:** Mehrere Aufträge derselben FRITZ!Box bzw. desselben NAS (Konfiguration) holen
  die Datei zur selben Uhrzeit nur einmal – bei der FRITZ!Box höchstens eine Bestätigung an der Box.
- **Vor Updates alle Orte:** Vor einem FRITZ!OS- bzw. DSM-Update laufen alle Aufträge des Geräts, nicht nur der
  erste; das Update geht weiter, sobald mindestens ein Ort die Sicherung hat.

## v0.32.1 (2026-12-15) – HiDrive: richtiger Menüweg in Meldungen und Handbuch

- Fehlermeldungen und *Noch zu tun* des HiDrive-Assistenten nennen den echten Weg in der HiDrive-Oberfläche:
  *my.hidrive.com als Administrator → Verwaltung → Nutzer → Stift beim Nutzer → Zugriffsrechte und Protokolle →
  Stift → WebDAV und FTPS/SFTP anhaken*. Beim Benutzernamen der Hinweis auf *Nutzerdaten → Benutzername*
  (nicht die E-Mail-Adresse).
- Handbuch [STRATO HiDrive](../backup/hidrive.md#1-hidrive-vorbereiten-im-browser): Vorbereitung Schritt für
  Schritt nach diesem Menü, Fehlersuche angepasst.
## v0.32.0 (2026-12-15) – Automatische Snapshots werden zuverlässig gelöscht, mehrere auf einmal löschen

- **Fix: Snapshots blieben in Proxmox liegen.** RIMPERIO vermerkte eine Sicherung als gelöscht, sobald Proxmox
  den Auftrag angenommen hatte – scheiterte der Lösch-Task (VM gesperrt, z. B. durch eine laufende Sicherung,
  oder die VM war auf einen anderen Knoten migriert), blieb der Snapshot liegen und wurde nie wieder versucht.
  Jetzt gilt er erst als gelöscht, wenn der Task durch ist und der Snapshot in Proxmox fehlt; sonst stündlich ein
  neuer Versuch, nach drei Fehlversuchen eine Meldung. Gelöscht wird auf dem Knoten, auf dem die VM jetzt liegt.
- **Fix: Läufe ohne Erfolg behielten ihre Sicherung für immer.** Nur erfolgreiche Läufe bekamen eine Löschfrist;
  fehlgeschlagene und zurückgerollte jetzt auch (mit derselben Prüfung aller Systeme vorher).
- **Nachräumen:** Früher als gelöscht vermerkte Snapshots werden in Proxmox nachgeprüft und – falls noch da –
  erneut gelöscht. Je VM eine Löschung nach der anderen, damit sich die Aufträge nicht gegenseitig sperren.
- **Mehrere Sicherungen auf einmal löschen:** *Proxmox VE → Snapshots* mit Auswahlkästchen, *Ausgewählte löschen*
  (mit Prüfung) oder *ohne Prüfung*. Für die App: `GET /api/app/patching/snapshots`,
  `POST /api/app/patching/snapshots/delete`; Snapshots eines Gasts: `POST /api/pve/manage/…/snapshots/delete`
  (nacheinander im Hintergrund). Fähigkeit `snapshot-bulk-delete`.

## v0.31.1 (2026-12-15) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Sicherheit: Bump fastapi from 0.167.0 to 0.168.0 in /server/backend in the python group across 1 directory (#94)
- Sicherheit: Bump postcss from 8.5.34 to 8.5.35 in /server/frontend in the frontend group (#93)

## v0.31.0 (2026-12-15) – HiDrive-Assistent: nur Benutzer und Passwort

- **STRATO HiDrive einrichten ohne Handarbeit:** Benutzer und Passwort eingeben, *Automatisch einrichten* drücken.
  RIMPERIO probiert WebDAV und SFTP, findet den eigenen Bereich, legt den Ordner an, testet Schreiben, Lesen und
  Löschen und speichert den Weg, der funktioniert. Jeder Schritt steht mit ✓/✗ im Fenster; geht keiner, sagt
  *Noch zu tun*, was nur in HiDrive selbst geht. Nachts übertragen ist die Vorgabe.
- **Fix:** Ordner werden von unten gesucht – HiDrive zeigt `/users` normalen Benutzern nicht, daran scheiterte der
  Test in 0.30.1 („Ordner /users nicht erreichbar“).
- **Weniger Verwechslung:** *HiDrive S3* (Objektspeicher mit Bucket) ist klar als eigenes Produkt gekennzeichnet,
  mit Knopf zum Wechseln auf das normale HiDrive; fortgeschrittene Einstellungen liegen unter *Erweitert*.

## v0.30.1 (2026-12-14) – HiDrive: klare Fehlermeldungen beim Verbindungstest

- **WebDAV:** HiDrive meldet fehlende Ordner teils mit „Zugriff verweigert“ (403) – RIMPERIO legt sie jetzt
  trotzdem an. Klappt das nicht, sagt der Test, woran es liegt: welche Ordner unter `/users` für die Anmeldung
  sichtbar sind (falscher Benutzername) oder dass WebDAV für den Benutzer gesperrt ist.
- **SFTP:** Statt „EOF during negotiation“ folgt ein zweiter Versuch mit Standardwerten; danach eine klare
  Meldung (Anmeldung klappt, SFTP für den Benutzer nicht freigegeben, Benutzername prüfen).
- Fehlersuche im Handbuch ([STRATO HiDrive](../backup/hidrive.md#fehlersuche)) ergänzt.

## v0.30.0 (2026-12-14) – STRATO HiDrive als Backup-Ort, Nachtfenster, Handbuch

- **STRATO HiDrive** ist ein eigener Backup-Ort: per **WebDAV** (jeder Tarif) oder **SFTP** (Protokoll-Paket),
  Anmeldung mit HiDrive-Benutzer (klein geschrieben) und Passwort, Ordner im eigenen Bereich `/users/<benutzer>`.
  Dazu der Anbieter **STRATO HiDrive S3** bei Cloud-Speicher (S3) und die neue Art **WebDAV** (Nextcloud & Co.).
- **Langsame Leitungen ausgleichen:** große Sicherungen gehen in **Teilen** (256 MB) über **mehrere Verbindungen
  gleichzeitig** (HiDrive: 4) an den Ort, nur über IPv4, jeder Teil mit Wiederholung.
- **Nur nachts übertragen:** je Ort ein Zeitfenster (z. B. 22:00–06:00). Wird eine Sicherung im Fenster nicht fertig,
  steht der Lauf auf *pausiert – nächstes Fenster* und macht in der nächsten Nacht beim ersten fehlenden Teil weiter –
  auch nach einem Neustart von RIMPERIO. Fortschritt (*12 / 40 Teile am Ort*) im Verlauf, *Abbrechen* möglich.
- **Hilfe → Handbuch:** die komplette Dokumentation in der Oberfläche – Einrichtung, Betrieb, Geräte, Backup,
  Integrationen, Neuerungen – mit Suche über alle Seiten, Inhaltsverzeichnis und ohne Internetzugang.
- Doku: [STRATO HiDrive](../backup/hidrive.md), *Übertragung in Teilen und Zeitfenster* im Backup-Bereich; kaputte
  Verweise und eine zerschnittene Tabelle in der Changelog-Übersicht repariert.

---

## v0.29.3 (2026-12-14) – Abhängigkeiten aktualisiert

Automatisch von Dependabot, CI und Smoke grün:

- Bump the python group across 1 directory with 4 updates (#89)

## v0.29.2 (2026-12-13) – Logo für die Entra-Apps

- Die automatisch angelegten App-Registrierungen **RIMPERIO Anmeldung** und **RIMPERIO Mailversand** bekommen beim
  Verbinden mit Microsoft 365 das RIMPERIO-Logo (Entra-Portal, Unternehmensanwendungen, „Meine Apps“) statt der
  Buchstaben-Kachel. Schlägt das Hochladen fehl, läuft die Einrichtung trotzdem durch; der Schritt nennt den Grund.
  Schon vorhandene Registrierungen erhalten das Logo bei der nächsten Einrichtung über *Mit Microsoft verbinden*.

---

## v0.29.1 (2026-12-13) – 4 GB Arbeitsspeicher als Vorgabe

- **RIMPERIO braucht 4 GB RAM** (Zusatzdienste kommen dazu). Mit 2 GB beendet der Kernel bei Lastspitzen das
  Backend – die Anmeldung hängt, danach kommt *HTTP 502*, bis es neu gestartet ist.
- **Systemcheck** warnt, wenn der Server weniger als 4 GB hat, mit Anleitung für Proxmox.
- **Installer** (`preflight.sh`) und **Zusatzdienste** rechnen mit 4 GB für RIMPERIO; unter 2 GB bricht die
  Systemprüfung ab.
- Doku: Hardware-Bedarf, Schnellstart, Cluster-Voraussetzungen, `install.sh`.

---

## v0.29.0 (2026-12-13) – Appliance-ISO, Cluster über Standorte, Failback, Backup-Regeln

Umsetzung des [ISO- und Cluster-Konzepts](../concept/iso-cluster.md) – dort steht auch, was abweicht und was offen ist.

- **Appliance-ISO** auf Basis von Ubuntu Server 24.04 LTS: Bootmenü *installieren · wiederherstellen · von Platte*
  (BIOS und UEFI, Standard nach 30 s: Platte), Autoinstall fragt nur das Netzwerk, Systemplatte LVM/ext4 und
  Datenplatte LVM/XFS, root gesperrt. Einrichtung danach **im Browser (Port 8443, Einmalcode aus `/etc/issue`) oder
  auf der Konsole** – beide mit demselben Backend; erste Frage ist die Betriebsart (**Einzelserver** oder Cluster-Knoten 1/2). Am Ende Startpasswort und **Backup-Schlüssel genau einmal**
  (auch als Download). 1441 MiB; gebaut, in QEMU getestet (BIOS und UEFI) und mit SHA256 an jedes Release gehängt
  (`iso-release.yml`). Anleitung: [docs/install/iso.md](../install/iso.md).
- **Cluster auch über getrennte Netze und Rechenzentren:** beim Beitritt Netzmodus wählen – `vip` (Cluster-IP wie
  bisher) oder `dns` (DNS-Failover per RFC 2136, Cloudflare oder eigenem Skript, TTL 60 s). Zwischen den Standorten
  nur SSH.
- **Beitritt per Copy-&-Paste-Block:** `rimperio-cluster init` auf Knoten 1 gibt einen Block aus (48-stelliger Code,
  Einmal-SSH-Schlüssel, Host-Schlüssel, Version; 1 Stunde, einmal). `rimperio-cluster join` auf Knoten 2 – kein
  sudo-Konto auf Knoten 1 mehr nötig. Abweichende Versionen werden abgelehnt.
- **Failover nach 60 s** (einstellbar) statt 10 s, nur wenn Knoten 2 selbst Gateway bzw. externe Ziele erreicht.
- **Failback:** Knoten 1 kommt passiv zurück, gleicht sich ab und übernimmt nach 60 s sauberem Mitlaufen wieder
  (`failback on|off|now`, auch in der Oberfläche).
- **Split-Brain-Abgleich:** was der alte Primary nach einer Trennung noch geschrieben hat, wird vor dem Neuaufbau
  übernommen – Konfiguration: neuester Eintrag gewinnt; Logs und Ereignisse: zusammengeführt.
- **NTP ist Pflicht**, Warnung ab 2 s Abweichung zwischen den Knoten.
- **Knoten entfernen:** `leave` (geordnet, mit Übergabe), `remove-peer --force` (toter Partner), `dissolve` (letzter
  Knoten).
- **Rollierende Updates:** Knoten 2 → Umschalten → Knoten 1 → Rückkehr; das Update aus der Oberfläche macht im Cluster
  genau das.
- **Agents kennen beide Knoten** und weichen aus, wenn die Cluster-Adresse nicht antwortet.
- **Meldungen** je Art (Übernahme, Rückkehr, Umschalten) einmal über alle Kanäle.
- **Sicherungen immer verschlüsselt** (ohne eigenes Passwort mit dem Backup-Schlüssel des Servers); zurückgespielt wird
  nur innerhalb derselben Hauptversion und nie auf einen älteren Stand – nicht mehr erzwingbar.

### Grundlage dieses Releases: Cluster: zwei Knoten, eine Cluster-IP, Lastverteilung

- **RIMPERIO lässt sich clustern – mit genau einer zweiten VM.** Eine Cluster-IP (keepalived/VRRP) liegt immer auf
  einem Knoten, davor entscheidet HAProxy, wohin eine Anfrage geht. Beide Knoten bleiben über ihre eigene IP erreichbar.
  Anleitung: [docs/cluster](../cluster/README.md).
- **Active-Passive oder Active-Active** wählbar. Die Datenbank wird live gespiegelt (PostgreSQL-Streaming-Replikation);
  API-Aufrufe landen immer beim Leader, Log-Annahme bleibt lokal – die Oberfläche ist über jede Adresse gleich.
- **Übernimmt der Backup-Knoten, kommt genau eine Meldung** (Ereignis „Cluster: Backup übernimmt“) – nicht bei jedem
  Neustart, bei Flattern höchstens eine je 30 Minuten.
- **Abgleich der Einstellungen automatisch oder von Hand** (`.env`-Werte, Schlüssel, Zertifikate, Branding), umschaltbar
  in der Oberfläche unter *RIMPERIO-Server → Cluster*.
- **Alles zwischen den Knoten nur über SSH:** eigenes Konto ohne Passwort, zwei ed25519-Schlüssel mit getrennten Rechten,
  fest hinterlegter Host-Schlüssel, Tunnel nur zu Datenbank- und API-Port. Partner per IP oder Hostname (DNS).
  Zugänge mindestens 20 Zeichen, nur Buchstaben und Ziffern.
- **Appliance-fähig:** eine NIC für alles oder eine eigene NIC für den Cluster-Sync.
- **Schutz vor zwei Primaries:** Abschottung der Datenbank nach jedem Neustart, Selbst-Abschottung eines abgeschnittenen
  Primary, Gateway-Prüfung, getestete Entscheidungsregeln (`server/cluster/tests/test_decide.sh`).
- **Zu Beginn müssen beide VMs im selben Netz liegen.** Getrennte Netze und Rechenzentren (Abgleich übers Internet, dann
  nur SSH/Port 22 zwischen den Standorten) sind geplant.
- Einrichtung im Setup-Assistenten (`server/setup.sh` → *c) Cluster einrichten*) oder direkt mit
  `server/cluster/rimperio-cluster.sh setup`.
## v0.28.0 (2026-12-13) – Schwachstellen

- **Neue Seite Schwachstellen** (*Überwachung → Schwachstellen*) und je Rechner der Reiter *Sicherheit*: Kennzahl
  0–100, Lücken nach Rechner und nach CVE (mit allen betroffenen Rechnern).
- **Lücken in installierten Paketen** (Debian, Ubuntu, Raspberry Pi OS, Proxmox, Rocky, Alma) per Abgleich mit OSV –
  nur Lücken, die ein Update behebt, mit installierter und behebender Version. Aktiv ausgenutzte Lücken (CISA KEV)
  zuerst.
- **Sicherheitsprüfungen im Agent:** Windows (SMBv1, RDP ohne NLA, UAC, Auto-Anmeldung, Gastkonto, Virenschutz,
  Signaturen, Firewall, Windows Update, Neustart, BitLocker, Secure Boot), Linux (SSH root/Passwort, Firewall,
  Neustart, UID 0).
- **Support-Ende** von Windows, Windows Server, Debian, Ubuntu, CentOS, Rocky/Alma; fehlende Sicherheitsupdates aus
  dem Patch-Scan.
- **Alarme** (quittierbar, Ereignis *Schwachstellen und Sicherheitsmängel*): aktiv ausgenutzte Lücke (kritisch),
  CVSS ≥ 9, Betriebssystem ohne Support, schwere Konfigurationsmängel. Siehe [Schwachstellen](../rmm/vulns.md).

## v0.27.0 (2026-12-13) – Hardware: Specs und Hardware-Fehler

- **Vollständige Specs je Rechner:** Hersteller, Modell, Seriennummer, BIOS, Mainboard, CPU, jeder RAM-Riegel
  (Steckplatz, Typ, Takt, Teilenummer), Platten mit SMART, Grafik, Netzwerkkarten, Betriebssystem mit Build,
  Aktivierung und Domäne, angemeldete Benutzer, Virenschutz, Firewall, TPM, Secure Boot, BitLocker/LUKS.
- **Hardware-Fehler als Alarm** (alle 15 Minuten, quittierbar): Platte sagt Ausfall voraus oder verschleißt (SMART),
  Speicherfehler (ECC/EDAC, WHEA, Speicherdiagnose), Prozessor- und PCIe-Fehler, Treiberprobleme (Geräte mit
  Fehlercode, fehlende Firmware), Plattenfehler aus Kernel-Log und Ereignisprotokoll, Bluescreens und unerwartete
  Neustarts. Neues Ereignis *Hardware-Fehler* für Mail, Telegram, n8n und App.
- **Neue Seite Hardware** (*Überwachung → Hardware*): Asset-Liste aller Rechner mit Suche, Sortierung und CSV-Export.
  Je Rechner der Reiter *Hardware*. Siehe [Hardware](../rmm/hardware.md).

## v0.26.0 (2026-12-12) – Proxmox komplett verwalten, auch in der App

- **Gäste steuern:** Starten, Herunterfahren, Neustart, Pausieren/Fortsetzen, hart Stoppen (Wort `STOP`) und Reset
  (nur VMs, Wort `RESET`).
- **Snapshots:** anlegen (VMs auch mit Arbeitsspeicher), zurückrollen (Wort `ROLLBACK`, auf Wunsch danach starten),
  löschen.
- **Sicherungen:** jetzt sichern (vzdump: Speicher, Modus Snapshot/Pause/Stopp, Kompression, Notiz, geschützt), die
  Sicherungen eines Gastes ansehen, **wiederherstellen** als neuer Gast (nächste freie VM-ID) oder über den vorhandenen
  (Wort `RESTORE`), löschen (Wort `DELETE`).
- **Hardware & Optionen:** Name, Kerne, Sockel, RAM, Ballooning bzw. Swap, Autostart, Start-Reihenfolge, Schutz,
  QEMU-Gastagent, Tags, Notiz. **Platte vergrößern**, **migrieren** (VM live, Container mit Neustart), **klonen**,
  **löschen** (VM-ID als Bestätigung, nur gestoppt; die Zuordnung zum Rechner fällt weg).
- **Knoten:** Zustand (CPU, Last, RAM, Swap, Root, Kernel, Proxmox-Version), Speicher, Dienste, letzte Tasks; alle
  Gäste starten bzw. stoppen (Wort `STOPALL`), neu starten, herunterfahren (Wort `SHUTDOWN`).
- **Tasks:** jede Aktion liefert den Proxmox-Task; Status und Protokoll lassen sich verfolgen, laufende abbrechen.
- **Übersicht** aller Hosts live in einem Aufruf: Knoten, Gäste (mit zugeordnetem Rechner), Vorlagen, Speicher,
  Cluster-Name und Quorum.
- Neue Schnittstelle `/api/pve/manage` ([API](../api/README.md#proxmox-verwalten)), Fähigkeit `pve-manage` für die App
  (ab RIMPERIO-App 0.16.0: Übersicht, Gast, Knoten, Tasks und **Proxmox-Hosts verbinden** direkt in der App).
  Lesen dürfen alle, Eingriffe nur Administratoren; jeder Eingriff steht im Systemtagebuch (`rmm`, `pve.*`).

## v0.25.0 (2026-12-12) – RAID-Überwachung und quittierbare Alarme

- **RAID-Überwachung:** Der Agent prüft alle 5 Minuten jeden RAID-Verbund und meldet ihn mit dem Check-in:
  Hardware-Controller (Dell PERC über perccli, Broadcom/LSI MegaRAID über storcli oder MegaCli, Dell OpenManage,
  HPE Smart Array über ssacli, Adaptec/Microchip über arcconf), Linux-Software-RAID (mdadm), ZFS, Btrfs sowie
  Windows-Speicherplätze und gespiegelte Datenträger. **Ausgefallen oder eingeschränkt → kritischer Alarm**,
  Wiederaufbau → Warnung mit Fortschritt, wieder in Ordnung → Entwarnung. Ein Verbund, der plötzlich fehlt, meldet
  sich als „nicht mehr gefunden“.
- **Kein blinder Fleck:** Steckt ein RAID-Controller im Rechner, aber das Werkzeug fehlt, warnt RIMPERIO
  („wird nicht überwacht“) und nennt das Werkzeug.
- **Alarme quittieren:** „Gesehen, wird erledigt“ mit Name, Zeitpunkt und Notiz. Einzeln, ausgewählt oder alle
  offenen auf einmal, in der Oberfläche (*Überwachung → Alarme*, je Rechner *Meldungen*) und in der App. Quittierte
  Alarme bleiben sichtbar, bis der Zustand behoben ist, erinnern aber nicht mehr. Unquittierte kritische Alarme
  erinnern alle 12 h (einstellbar). Wird ein Alarm schlimmer, ist die Quittung hinfällig. Ein kritischer Alarm, der sich
  von selbst erledigt, bleibt offen, bis ihn jemand quittiert.
- **Neue Seite RAID** (*Überwachung → RAID*) mit allen Verbünden aller Rechner, Platten und Wiederaufbau.
  Rechnerliste und Detailseite zeigen den RAID-Zustand.
- **Neue Meldeart** „RAID defekt oder eingeschränkt“ (Mail, Telegram, Webhook/n8n, App), ab Werk an.
- **Linux-Server mit Hardware-RAID:** den Agent-Installer einmal erneut ausführen. Das Hilfsskript bekommt die
  nur lesenden Aufgaben `storage-report` und `hw-report`, das Agent-Update tauscht nur das Programm.
  Siehe [RAID & Quittieren](../rmm/raid.md).

## v0.24.4 (2026-12-12) – Sicherheit: python-jose durch PyJWT ersetzt

- **Kritische Lücke geschlossen (CVE-2026-85394, GHSA-3qf3-8w2g-rqmx):** In python-jose bis 3.5.0 lässt sich der Schutz
  gegen Algorithmus-Verwechslung mit DER-kodierten öffentlichen Schlüsseln umgehen. Eine korrigierte Fassung gibt es
  nicht. RIMPERIO nutzt jetzt **PyJWT 2.15.1** für Sitzungen, Einmal-Zugänge und die Prüfung der ID-Tokens bei der
  Anmeldung über Microsoft 365 / Entra ID.
- **ID-Tokens:** Der Schlüssel des Anbieters wird fest an das zugelassene (asymmetrische) Verfahren gebunden. Ein mit
  HMAC über den öffentlichen Schlüssel „unterschriebenes“ Token wird abgelehnt. 60 Sekunden Spielraum für abweichende Uhren.
- Bestehende Sitzungen bleiben gültig (gleiches Verfahren HS256, gleiches Geheimnis).

## v0.24.3 (2026-12-11) – Windows-Agent: „Zugriff verweigert“ auf agent.json

- **Gesperrte `agent.json` wird repariert:** Brach die Einrichtung mit `open C:\ProgramData\RIMPERIO\agent.json:
  Zugriff verweigert` ab (Rest einer früheren Installation: fremder Besitzer, eigene Rechte oder Schreibschutz),
  übernehmen jetzt die Administratoren die Datei (`takeown /a`), sie erbt wieder die Rechte des Verzeichnisses
  (`icacls /reset`) und verliert den Schreibschutz. Danach wird erneut geprüft.
- **Erst prüfen, dann anmelden:** `setup` und `enroll` prüfen vor der Anmeldung am Server, ob die Konfiguration
  geschrieben werden kann. Bisher war das Gerät danach am Server angemeldet und die Einladung verbraucht, der Rechner
  kannte sein Token aber nicht – ein zweiter Versuch scheiterte mit „bereits angemeldet“.
- **Klarere Meldung:** Bleibt der Zugriff verweigert, nennt der Agent die verbleibende Ursache (nicht als
  Administrator gestartet oder Virenschutz/EDR blockiert das unsignierte Programm).

## v0.24.2 (2026-12-11) – Linux-Agent: Neuinstallation nach „Agent deinstallieren“ klar gemeldet

- **„Der Dienst startet nicht“ war oft gar kein Startfehler:** Lag auf dem Server für den Rechner noch eine
  Deinstallation (in der Oberfläche *Agent deinstallieren*, während der Agent nicht lief), übernahm `install-agent.sh`
  die bisherige Anmeldung. Der Agent bekam beim ersten Check-in den Auftrag, entfernte sich samt Dienstkonto und
  `/opt/RMM/rimperio` – und der Installer meldete nur „startet nicht“. Jetzt wartet er auf den ersten Check-in (höchstens
  20 s), erkennt die Selbst-Deinstallation und sagt, dass ein zweiter Lauf mit `--secret` reicht.
- **Startet der Dienst wirklich nicht,** zeigt der Installer gleich die Meldungen aus dem Journal; klappt nur der
  Check-in nicht, gibt es einen Hinweis statt eines Abbruchs.
- **Keine `getcwd`-Flut mehr:** Der Installer arbeitet in `/`. Stand die Shell in einem gelöschten Ordner (etwa nach
  `rimperio-agent uninstall` aus `/opt/RMM/rimperio` heraus), meldete bisher jeder Schritt „Kann das aktuelle Verzeichnis
  nicht wiederfinden“. `rimperio-agent uninstall` weist jetzt selbst auf `cd /` hin.
- Agent: Zeile „Erster Check-in ok“ im Journal; die Übersicht nennt `sudo journalctl …` (ohne sudo sieht ein normales
  Konto die Meldungen des Dienstes nicht).

## v0.24.1 (2026-12-11) – FRITZ!Box-Sicherung mit TOTP: kein Tastendruck, klare Meldung

- **Kein Warten auf den Tastendruck mehr:** Ist im Zugang der FRITZ!Box ein TOTP hinterlegt, bittet RIMPERIO nie mehr
  um eine Bestätigung an der Box (*11581/Taste). Bisher wartete der Lauf dann zwei Minuten auf „Bitte bestätigen“, und
  danach war die Box oft gesperrt (Fehler 867).
- **Zweiter Ablauf:** Liefert die Box nach dem Einmalkennwort keine Sicherung, fordert RIMPERIO im nächsten 30-Sekunden-
  Fenster erst die Sicherung an, bestätigt dann mit dem Einmalkennwort und holt die Sicherung erneut.
- **Fehlermeldung mit den Antworten der Box:** Scheitert beides, steht im Lauf, was die Box auf jeden Schritt geantwortet
  hat (`tfa_start`, `tfa_googleauth`, `tfa_active`, `firmwarecfg`). Sitzungs-ID und Code sind darin unkenntlich gemacht.
## v0.24.0 (2026-12-11) – Open WebUI & Co. selbst aktualisieren, im Web und in der App

- **Versionen statt Abdrücke:** Unter *RIMPERIO-Server → Container* steht je Zusatzdienst, welche Version läuft
  und welche erschienen ist – wie Open WebUI es selbst anzeigt (`0.6.32 → 0.6.34 erschienen`), mit Link zur
  Veröffentlichung und *Was ist neu?* (Release-Notizen von GitHub). Open WebUI und Portainer fragt RIMPERIO
  direkt nach ihrer Version, sonst gilt das Image-Label. Bei festen Linien (`:lts`, `:16`) wird bewusst nicht mit
  der neuesten Version verglichen.
- **„Auf Updates prüfen“ ging im Web nicht:** Die Seite fragte per GET, der Server erwartet POST (HTTP 405).
  Behoben; beim Öffnen zeigt die Seite jetzt gleich den zuletzt geprüften Stand.
- **Update läuft im Hintergrund:** Sicherung, Image holen und Container neu erzeugen laufen als Auftrag auf dem
  Server – das Image von Open WebUI ist mehrere GB groß. Die Seite zeigt den Fortschritt und darf zwischendurch
  geschlossen werden; Erfolg und Fehlschlag stehen im Systemtagebuch (mit der Version vorher).
- **Unter *Zusatzdienste*** führt *Version & Update* bei jedem eingeschalteten Dienst direkt dorthin.
- **App (ab App 0.14.0):** *Mehr → Zusatzdienste* – dieselbe Übersicht mit Version, *Was ist neu?*, *Jetzt
  aktualisieren* (vorher Sicherung, abschaltbar) und Protokoll. Neu: `/api/app/server/containers`, Fähigkeit
  `server-containers`. Nur Betreiber-Administratoren.

## v0.23.0 (2026-12-10) – Provider-Check: Leitung gegen Modem, Störung nach 4 Stunden

- **Provider-Check für jedes Modem, von selbst:** Jede FRITZ!Box und jede Digitalisierungsbox (Smart 4 und andere
  bintec-elmeg-Router als SNMP-Gerät mit der neuen Vorlage „DSL-Leitung“) bekommt einen Check. Alle 30 Minuten misst
  ein RIMPERIO-Agent im Netz des Modems Ping, Download und Upload und vergleicht sie mit der Leitung laut Modem
  (bzw. den eingetragenen Vertragswerten).
- **Geduldig statt nervös:** Eine Provider-Störung wird erst gemeldet, wenn die Leitung länger als 4 Stunden unter
  50 % der Erwartung liegt (mindestens 75 % der Messungen in dieser Zeit); zwei gute Messungen hintereinander geben
  Entwarnung. Einzelne Ausreißer, Fehlmessungen und Latenz lösen nichts aus. Schwelle, Dauer und Intervall sind je
  Leitung einstellbar. Die Meldung enthält alle Zahlen für die Störungsmeldung beim Anbieter.
- **Keine falschen Störungen durch das eigene Netz:** Bei der FRITZ!Box zählen auch die Byte-Zähler der Box während
  des Tests (belegte Leitung), und hängt der messende Rechner nur am WLAN oder an einem langsamen Port, wird die
  Erwartung darauf gedeckelt.
- **Oberfläche:** *Geräte → Provider-Check* (alle Leitungen, Verlauf, Leitung ohne Modem anlegen), Reiter
  *Provider-Check* auf der FRITZ!Box-Seite, Karte beim SNMP-Gerät. Neue Meldung *Provider-Störung (Leitung zu
  langsam)*, ab Werk an, auch in der App.
- **Agent 0.23.0:** Geschwindigkeitstest über die vorhandene Warte-Verbindung (`speedtest`, abschaltbar). Das
  automatische Agent-Update bringt bestehende Agents auf den Stand.

## v0.22.0 (2026-12-10) – FRITZ!Box-Sicherung mit TOTP repariert, Zugänge nur noch als Referenz auf Vaultwarden

- **FRITZ!Box-Sicherung per Einmalkennwort klappt wieder:** Die Box hatte den Code angenommen, RIMPERIO las ihre
  Rückmeldung („Vorgang abgeschlossen“) aber als Ablehnung, wich auf die Taste aus und lief so in die Sperre
  (Fehler 867). Jetzt: Zugang live aus Vaultwarden, Code aus dem TOTP berechnen, an der Box bestätigen, Sicherung
  holen, am Ziel speichern – ohne Tastendruck. Sperrt die Box schon, versucht RIMPERIO nichts weiter (sonst
  verlängert sich die Sperre auf bis zu 60 Minuten).
- **Alle Vaultwarden-Einträge in der Auswahl:** Einträge, die neuere Bitwarden-Apps mit eigenem Schlüssel
  speichern, fehlten still. Keine Grenze von 200 Einträgen mehr; was sich nicht entschlüsseln lässt, wird gezählt
  und genannt.
- **Immer live:** RIMPERIO liest den Zugang bei jedem Gebrauch per HTTPS aus Vaultwarden – kein Zwischenspeicher
  mehr; ein geändertes Passwort oder TOTP gilt sofort.
- **In RIMPERIO nur eine verschlüsselte Referenz:** Für Zugänge in Vaultwarden steht in der Datenbank nur noch die
  verschlüsselte ID des Eintrags – kein Benutzer, keine Adresse, kein Passwort. Altbestand wird beim Start
  umgeschrieben. Ein bisher lokal gespeicherter Zugang zieht beim nächsten Ändern nach Vaultwarden.
- **Vorschlag beim Einrichten:** Für FRITZ!Box und NAS schlägt RIMPERIO den passenden Vaultwarden-Eintrag vor
  (Adresse, Name, bei der FRITZ!Box mit TOTP) – in der App *Übernehmen* oder einen anderen wählen.

## v0.21.4 (2026-12-10) – Tägliche Backup-Aufträge laufen wieder täglich

- **„Täglich“ lief nur sonntags:** Die Weboberfläche speicherte beim Anlegen und Ändern eines Auftrags die
  Wochentage (Vorgabe: Sonntag) auch bei „täglich“ mit, und der Zeitplan wertete sie aus. Jetzt gelten Wochentage
  nur bei „wöchentlich“. Bestehende Aufträge werden ohne Zutun richtig geplant: ein gespeicherter nächster Termin, der
  bei „täglich“ mehr als einen Tag entfernt liegt, wird neu berechnet.
- „Überfällig“ für tägliche Aufträge wieder nach 30 Stunden statt nach 8 Tagen.
- Backup-Aufträge bearbeiten jetzt auch in der App (App 0.13.0, nutzt die vorhandene Schnittstelle).

## v0.21.3 (2026-12-10) – FRITZ!Box-Sicherung: TOTP auch aus dem eigenen Vaultwarden-Eintrag

- **TOTP aus dem vorhandenen Vaultwarden-Eintrag:** Hat der Zugang der Box kein TOTP (etwa weil RIMPERIO einen
  eigenen Eintrag angelegt hat), sucht RIMPERIO vor der Sicherung in Vaultwarden einen anderen Eintrag dieser Box mit
  TOTP – gleicher Benutzer und eine Adresse mit dem Host der Box, sonst der Name der Box im Eintrag (z. B. der Eintrag,
  mit dem bisher n8n gesichert hat). Passt genau einer, bestätigt RIMPERIO mit dessen Einmalkennwort; das Protokoll
  nennt den Eintrag. Passen mehrere, nennt der Hinweis sie zum Zuordnen.
- **Sagen, warum doch eine Taste nötig ist:** Muss jemand an der Box bestätigen, steht am laufenden Auftrag (App und
  Oberfläche), in der Meldung und in der Fehlermeldung jetzt der Grund – kein TOTP im Zugang bzw. in Vaultwarden
  gefunden, oder die Box hat das Einmalkennwort abgelehnt (mit deren Begründung).

## v0.21.2 (2026-12-10) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Sicherheit: Bump js-yaml from 4.3.2 to 4.3.3 in /server/frontend in the frontend group (#72)
- Sicherheit: Bump golang.org/x/sys from 0.50.0 to 0.51.0 in /agent in the agent group (#71)

## v0.21.1 (2026-12-09) – OpenRouter kostenlos nutzen

- **OpenRouter ohne Guthaben:** Vorgabe ist jetzt `openrouter/free` (nur kostenlose Modelle) statt `openrouter/auto`,
  das meist an bezahlte Modelle weitergibt und deshalb Guthaben braucht. In der Modellliste stehen die kostenlosen
  oben und sind markiert; `openrouter/auto` stand dort fälschlich als „kostenlos“.
- Websuche bei der Update-Einschätzung über OpenRouter nur noch mit bezahlten Modellen (das Web-Plugin kostet
  Guthaben); Musikmodelle (Lyria) fallen aus der Liste. HTTP 402 nennt jetzt den kostenlosen Ausweg.
- Wer schon mit `openrouter/auto` verbunden ist: unter *KI-Auswertung* bzw. in der App *KI verbinden → OpenRouter*
  das Modell `openrouter/free` wählen.

## v0.21.0 (2026-12-09) – Zugang jederzeit ändern, Vaultwarden-Eintrag zuordnen, FRITZ!Box-Sicherung mit TOTP

- **Zugang eines Systems jederzeit ändern:** FRITZ!Box und NAS haben einen Bereich *Zugang* (Web: Reiter bzw.
  Abschnitt, App: *Zugang*). Er zeigt, welcher Zugang benutzt wird (Vaultwarden oder lokal, Passwort und TOTP
  vorhanden?), und ändert Benutzer, Passwort und TOTP-Schlüssel. Bei einer FRITZ!Box prüft RIMPERIO die Anmeldung
  vorher an der Box – ein falsches Kennwort ändert nichts.
- **Vorhandenen Vaultwarden-Eintrag zuordnen:** Im Zugang Vaultwarden durchsuchen (Name, Benutzer, Adresse, Ordner)
  und einen eigenen Eintrag wählen. RIMPERIO liest ihn bei jedem Gebrauch frisch – Passwort und TOTP in Vaultwarden
  geändert gilt beim nächsten Lauf. Zugeordnete Einträge werden nie umbenannt und nie gelöscht; mehrere Systeme
  können sich einen Eintrag teilen.
- **FRITZ!Box-Sicherung ohne Tastendruck:** Verlangt FRITZ!OS für den Export eine Bestätigung (Fehler 866), muss
  seit 0.19.1 jemand an der Box eine Taste drücken. Ist im Zugang ein TOTP hinterlegt (*Bestätigung per App* des
  Box-Benutzers), bestätigt RIMPERIO jetzt selbst mit dem Einmalkennwort über die Weboberfläche der Box und holt
  die Sicherung dort – nachts ohne Menschen. Scheitert das, bleibt der Weg über die Taste. Ohne TOTP nennt die
  Meldung beides; in der App führt ein Knopf in der Sicherung direkt zum Zugang.

## v0.20.0 (2026-12-09) – Härtung Geheimnis-Speicher: Schlüssel raus aus Volume und Sicherung

Ziel: Wer eine RIMPERIO-Sicherung oder das Volume `app_data` erbeutet, kommt nicht mehr an das
Vaultwarden-Master-Passwort.

- **Schlüssel nicht mehr in der Sicherung:** Der Bereich *NAS, Backup & Zugangsdaten* nimmt `secret.key` nicht
  mehr mit. Schlüssel separat sichern! Fehlt er beim Zurückspielen, meldet RIMPERIO „Schlüssel fehlt, bitte
  hinterlegen“ samt betroffener Zugänge. Alte Sicherungen mit `secret.key` bleiben zurückspielbar – am Ziel löschen.
- **Passwort-Pflicht für sensible Bereiche:** Benutzer, Token, Zugangsdaten usw. werden nur noch verschlüsselt
  gesichert (Oberfläche, Backup-Aufträge, API). Sicherungen vor Eingriffen ohne eigenes Passwort (z. B. Update aus
  der App) nehmen den Backup-Schlüssel des Servers; beim Zurückspielen auf diesem Server wird er automatisch benutzt.
  PBKDF2 jetzt 600 000 Runden (alte Dateien bleiben lesbar).
- **Schlüssel außerhalb des Volumes:** `RIMPERIO_SECRET_KEY_FILE` → `<install>/secrets/secret_key` (chmod 600),
  angelegt von `install.sh` und vom Update. Beim Start wird alles vom alten `secret.key` auf den neuen Schlüssel
  umgeschrieben; danach *Integrationen → Vaultwarden → Alten Schlüssel entfernen*.
- **Kein stiller JWT-Rückfall mehr:** Ohne Schlüssel bricht RIMPERIO ab, statt still aus `JWT_SECRET` abzuleiten.
- **Klartext-Altbestand** wird beim Start verschlüsselt; `RIMPERIO_SECRETBOX_STRICT=true` lehnt ihn ab.
- **Eigenes Vaultwarden-Konto:** Hinweis in der Oberfläche; *Verbinden*/*Testen* warnt, wenn das Konto Einträge
  außerhalb des RIMPERIO-Ordners bzw. der Sammlung enthält.
- **Master-Passwort nur im Arbeitsspeicher (optional):** Nach jedem Neustart ist der Tresor gesperrt, bis ein
  Administrator ihn mit Master-Passwort und eigenem Zweitfaktor entsperrt. Bis dahin pausieren Backup-Aufträge,
  NAS- und FRITZ!Box-Abfragen; Meldung „Tresor gesperrt“. Empfohlen, wenn RIMPERIO aus dem Internet erreichbar ist.
## v0.19.1 (2026-12-08) – Konfigurationssicherung von FRITZ!Box und Synology repariert

- **FRITZ!Box: Bestätigung an der Box.** Neuere FRITZ!OS verlangen für die Konfigurationssicherung eine
  zusätzliche Bestätigung (Fehler 866 „second factor authentication required“). RIMPERIO holt sie jetzt ein wie
  von AVM beschrieben (`X_AVM-DE_Auth`): Hinweis am laufenden Auftrag in App und Oberfläche plus Meldung
  „FRITZ!Box: Bestätigung an der Box nötig“ – *eine Taste an der Box drücken* bzw. *am Telefon der Box den
  Code wählen*, innerhalb von 2 Minuten. Danach läuft die Sicherung von selbst weiter. Mehrere Aufträge für
  dieselbe Box laufen nacheinander (die Box kennt nur eine Bestätigung zugleich).
- **Synology: Konfigurationssicherung (.dss).** `SYNO.Backup.Config.Backup` wie die Systemsteuerung –
  Version 1, `start` liefert eine Aufgabe, `status` bis `finish`, `download` dieser Aufgabe. Bisher Version 2
  ohne Aufgabe, worauf DSM mit „Methode gibt es nicht“ (103) antwortete.
## v0.19.0 (2026-12-08) – OpenRouter als KI-Anbieter

- **OpenRouter:** neuer Weg unter *KI-Auswertung* – ein Schlüssel für Claude, GPT, Gemini, Llama, Mistral,
  DeepSeek und viele weitere Modelle. *Modelle laden* zeigt alle Modelle mit Preis; Vorgabe `openrouter/auto`.
  Gilt für Logauswertung, Logzeile erklären, Update-Einschätzung, DB-Update-Prüfung und den Analyse-Chat.
- **Websuche bei der Update-Einschätzung** jetzt auch mit OpenRouter (Web-Plugin, Quellen kommen mit).
- Klarer Hinweis bei HTTP 402 (Guthaben aufgebraucht).
- Einrichtung in [docs/integrations](../integrations/README.md#openrouter).

## v0.18.0 (2026-12-08) – Grundpatches ohne Freigabe, NAS nach Stufe mit Dienste-Check, Agent-Update, Meldung führt zum System

- **Grundpatches laufen von selbst:** Die unterste Stufe heißt jetzt *Grundpatch* und braucht nie eine Freigabe –
  Sicherheitsupdates, die monatlichen Sicherheits- und kritischen Windows-Updates, Defender-Definitionen, das
  Tool zum Entfernen bösartiger Software, Edge/WebView2, Zeitzonen und Zertifikate. Sie warten weder auf die
  KI noch auf die Systemliste (*Grundpatches auch vor der Bestätigung*). Nur wenn derselbe Patch auf einem anderen
  Rechner fehlgeschlagen ist, wird gefragt. *Wichtig* fragt nur noch bei echtem Risiko (KI: hohes Risiko oder
  „zurückhalten“, anderswo fehlgeschlagen). Unveränderte alte Standardregeln werden einmalig umgestellt, eigene
  Regeln bleiben.
- **NAS-Updates nach Stufe:** Pakete und kleine DSM-Updates sind Grundpatches, Minor-Updates *Wichtig* – beide
  laufen im Wartungsfenster von selbst. Nur Kritisches (Major-DSM, Datenbank-/Web-/Login-Container, Ausnahmen,
  oder was vorher fehlschlug) wartet auf **Freigeben** – je Update oder *Alle freigeben*, auch in der App. Statt
  einer Rückfrage für jedes Paket kommt eine Meldung je Stand (die Meldungen wiederholten sich bisher bei jeder
  Abfrage).
- **Dienste-Check nach jedem NAS-Update:** Vorher und nachher prüft RIMPERIO Paket, Container und Volumes; erst
  wenn alles wieder läuft (bis zu *Prüfzeit* Minuten), gilt das Update als erledigt – sonst Meldung mit dem Befund,
  und dieses Update braucht beim nächsten Mal eine Freigabe.
- **Agent-Update:** Agents bringen sich auf die Version des Servers – **von Hand** (je Rechner oder alle veralteten,
  im Web und in der App) oder **automatisch** (Vorgabe an, im Web und in der App umschaltbar): erst ein Rechner als
  Vorreiter, dann in Gruppen, optional nur im Zeitfenster und nur, wenn sich am Agent etwas geändert hat. Linux
  über das Hilfsskript (Prüfsumme ist Pflicht), Windows per MSI bzw. Programmdatei (Prüfsumme und Signatur).
  Fertig erst, wenn sich der Agent mit der neuen Version meldet; ein Fehlschlag hält die Automatik an.
  **Einmalig:** Linux-Agents vor 0.18.0 kennen das noch nicht – einmal den Installer laufen lassen (mit
  `--sudo full` geht es auch ohne).
- **Meldung führt zum System:** Jede Meldung nennt ihr Ziel (Rechner, NAS, FRITZ!Box, Patch-Lauf, DB-Update,
  Sicherung, Server). Die App öffnet beim Antippen einer Benachrichtigung die Meldung und gleich das System.
- **App:** neue Rechner-Seite (Zustand, Live-Shell/PowerShell, RDP, Updates, Agent aktualisieren),
  *Mehr → Agent-Update*, NAS-Freigaben.

## v0.17.2 (2026-12-08) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Sicherheit: Bump the python group across 2 directories with 18 updates (#61)

## v0.17.1 (2026-12-08) – Sicherheitsupdates der Abhängigkeiten

Automatisch von Dependabot, CI und Smoke grün:

- Bump the frontend group across 1 directory with 7 updates (#60)
- Update websockets requirement from <18,>=13 to >=17.4,<18 in /server/backend (#59)
- Bump the agent group in /agent with 3 updates (#55)
- Bump the actions group with 6 updates (#56)
- Sicherheit: Bump python-multipart from 0.0.20 to 0.0.31 in /server/backend (#51)
- Sicherheit: Bump js-yaml from 4.1.0 to 4.3.2 in /server/frontend (#52)
- Sicherheit: Bump paramiko from 3.4.0 to 5.0.0 in /server/backend (#53)

## v0.17.0 (2026-12-07) – Automatisch patchen, weniger Eigenbau, KI aus der App verbinden

- **Sicherheitslücken ohne Klick schließen:** Eine Lücke, für die es einen Fix gibt, ist von selbst zu – auf dem
  RIMPERIO-Server und auf den verwalteten Rechnern. Übersicht „wer patcht was wann“ in
  [docs/updates](../updates/README.md#automatisch-patchen--wer-kümmert-sich-um-was).
- **Verwaltete Rechner:** Sicherheitsupdates unter Linux und Docker laufen jetzt **sofort** (außerhalb des
  Wartungsfensters, mit Snapshot und Prüfung wie sonst) – auch für sonst „kritische“ Pakete wie nginx, OpenSSH oder
  Datenbanken, solange kein Versionssprung dabei ist. Updates mit Neustart (Kernel) und Windows bleiben im
  Wartungsfenster. Beides in den Patch-Richtlinien abschaltbar.
- **Autopilot des Servers:** holt neue Stände der fremden Images (Caddy, guacd, n8n, Portainer, Open WebUI, Postfix)
  alle 6 Stunden statt nur im Wartungsfenster, baut die **eigenen Container neu, sobald ihr Basis-Image (nginx, Python,
  Node) einen Fix bekommt** – mit Rückfall auf die alten Images – und richtet **unattended-upgrades + needrestart**
  (Debian/Ubuntu) bzw. **dnf-automatic** (RHEL-Familie) für Betriebssystem und Docker-Engine ein; ein nötiger Neustart
  liegt am Beginn des Wartungsfensters. Für bestehende Installationen einmalig eingeschaltet.
- **Dependabot statt Handarbeit:** Python-, npm- und Go-Pakete, Basis-Images und GitHub-Actions im Quellcode hält
  Dependabot aktuell. Sind CI und Smoke grün, wird der PR automatisch zusammengeführt und als Patch-Release
  veröffentlicht; die Server spielen es von selbst ein.
- **Weniger Eigenbau:** Tugtainer ist raus (der Autopilot kann das selbst, ohne zweiten Dienst am Docker-Socket);
  Images auf mitlaufenden Tags; ungenutzter Code und Importe entfernt. **Kein Redis:** brächte bei einem
  Backend-Prozess nur einen weiteren Dienst zum Pflegen – Begründung in
  [docs/operate](../operate/README.md#warum-kein-redis-und-keine-aufgaben-warteschlange).
- **KI aus der App verbinden:** neue App-Fähigkeit `ai-connect` – Open WebUI, Ollama, Claude (Anthropic Console),
  ChatGPT, OpenAI-kompatibel und n8n mit Assistent je Weg (App ab 0.10.0). Wechselt der Anbieter, bleibt der alte
  API-Schlüssel nicht mehr stehen.
- Claude-Vorgabemodell: `claude-opus-5-5`.

## v0.16.0 (2026-12-07) – FRITZ!Box: komplette Oberfläche, Protokolle, Einstellungen, Konfig-Sicherung

- **Oberfläche der Box öffnen:** Auf der Detailseite einer FRITZ!Box öffnet ein Klick die komplette Weboberfläche der
  Box in einem neuen Fenster – jede Einstellung, die die Box kennt, über die Sonde, ohne offenen Port, ohne MyFRITZ!,
  ohne VPN. RIMPERIO meldet sich dabei selbst mit dem hinterlegten Benutzer an. Die Sitzung gilt nur in diesem
  Browser, endet nach 30 Minuten ohne Klick (spätestens nach 8 Stunden) und steht im Systemtagebuch.
- **Protokolle:** Reiter *Protokolle* mit dem Ereignisprotokoll der Box (Filter nach Stufe, Bereich, Text; „Jetzt von
  der Box holen“) und der **Anrufliste** live von der Box (verpasst, eingehend, ausgehend, abgewiesen).
- **Einstellungen direkt in RIMPERIO:** WLAN je Funknetz (an/aus, Name, Schlüssel, Kanal, sichtbar) und
  **Portfreigaben** (anlegen, an/aus, entfernen).
- **Alle Funktionen (TR-064):** jede Funktion, die die Box über TR-064 anbietet – aus ihrer eigenen Beschreibung, mit
  Formular. Lesen ändert nichts; alles andere fragt nach und steht im Systemtagebuch.
- **Konfigurationssicherung:** „Jetzt sichern und herunterladen“ (.export wie *System → Sicherung* an der Box) und
  die neue Auftragsart **FRITZ!Box-Konfiguration** unter *Backup → Aufträge* (Zeitplan, Ort, Aufbewahrung,
  Verschlüsselung). Das Kennwort der Sicherung legt RIMPERIO an und verwahrt es im Tresor. Vor einem FRITZ!OS-Update
  aus RIMPERIO läuft der Auftrag automatisch.

## v0.15.2 (2026-12-06) – FRITZ!Box: Fehlermeldung sagt, was die Box wirklich gemeldet hat

- **FRITZ!Box verbinden:** Lehnt die Box eine TR-064-Abfrage ab, zeigt RIMPERIO jetzt den Fehlercode und den
  Originaltext der Box, den Benutzer und welche Box unter der Adresse geantwortet hat (Modell, Version, Adresse),
  z. B. `GetInfo: Aktion nicht erlaubt … [Box: Fehler 606 „Action Not Authorized“, Benutzer „…“] – geantwortet hat
  FRITZ!Box 6690 Cable (Version 275.08.22) unter fritz.box`. Bisher stand dort nur die Vermutung „fehlt dem Benutzer
  das Recht FRITZ!Box Einstellungen?“ – auch dann, wenn das gar nicht die Ursache war.
- **Fehler 401 richtig gedeutet:** Im SOAP-Fehler heißt 401 „Invalid Action“ (die Box kennt die Aktion an dieser
  Adresse nicht) und nicht „keine Berechtigung“. Er wird nicht mehr als Rechteproblem gemeldet und bricht beim
  Abfragen des Zustands nicht mehr alles ab, sondern betrifft nur den einen Teil. Als Rechteproblem gelten nur noch
  606 sowie 866–868 (zusätzliche Bestätigung an der Box).

## v0.15.1 (2026-12-06) – App: Microsoft-Anmeldung springt von selbst zurück

- **Microsoft 365 in der App:** Nach der Anmeldung im Browser leitet der Server jetzt direkt in die App zurück,
  wenn der letzte Schritt bei Microsoft ein Fingertipp war („Anmelden“, „Angemeldet bleiben?“). Bisher blieb der
  Browser auf der Seite „Angemeldet – Zurück zur RIMPERIO-App …“ stehen. Ohne Fingertipp (automatische Anmeldung)
  bleibt es bei der Seite mit dem Knopf *Zur App*. Dazu gehört RIMPERIO-App 0.8.0, deren Rückweg auch dann
  ankommt, wenn die App zwischendurch beendet wurde.

## v0.15.0 (2026-12-03) – Remotedesktop im Browser repariert, Installer je Mandant, Mandanten-Umschalter links

### Remotedesktop im Browser repariert

- **RDP im Browser funktioniert wieder:** Jede RDP-Verbindung zu Windows-Rechnern scheiterte, weil guacd
  (Apache Guacamole) schreibgeschützt läuft und FreeRDP darin seinen Zertifikatsspeicher `~/.config/freerdp` nicht
  anlegen konnte – die Verbindung brach bei der Sicherheitsaushandlung ab („Security negotiation failed“).
  guacd bekommt jetzt ein Home-Verzeichnis im Arbeitsspeicher (tmpfs); der Schreibschutz bleibt.
  **Nach dem Update** wird guacd automatisch neu angelegt (`install.sh update` bzw. `docker compose up -d`).
- Die Oberfläche erklärt RDP-Fehler jetzt verständlich (gescheiterte Aushandlung, abgelehnte oder nicht erlaubte
  Anmeldung) statt der rohen guacd-Meldung.

### Installer je Mandant

- **„Agent hinzufügen“ ist mandantenfähig:** Der Betreiber wählt oben, für welchen Mandanten die Installer gelten.
  Die Einladung gehört dann diesem Mandanten – Rechner, die sich damit anmelden, landen direkt bei ihm, ohne vorher
  die Ansicht umzuschalten. Kunden-Admins bekommen wie bisher immer ihren eigenen Mandanten.
- **Verschiedene Installer je Mandant:** Unter *Benutzer → Mandanten → Bearbeiten* legt der Betreiber fest, welche
  Installer ein Mandant angeboten bekommt (PowerShell, MSI, Linux, Synology-Paket), welcher Standort in die Befehle
  kommt und welche sudo-Stufe der Linux-Agent bekommt. Ohne Einstellung gibt es wie bisher alle.
- **Synology-Paket direkt aus „Agent hinzufügen“**, mit Einladung für den gewählten Mandanten. Beim Einspielen auf ein
  NAS gehört die Einladung jetzt dem Mandanten des NAS. Einzelheiten: [Mandanten](../tenants/README.md#installer-je-mandant).

### Mandant auch im linken Menü umschalten

- **Mandanten-Ansicht links wechseln:** Der Umschalter *Alle Mandanten / Nur Betreiber / einzelner Mandant* steht
  jetzt auch im linken Menü unter dem Logo – eingeklappt als Symbol, ein Klick öffnet die Auswahl. Kunden-Konten
  sehen dort ihren Mandanten. Der Umschalter oben rechts bleibt.

## v0.14.0 (2026-12-02) – Windows-Agent als vollwertiges Programm mit Tray-Symbol

- **RIMPERIO-Logo im Infobereich:** Das MSI installiert neben dem Dienst das Tray-Programm `rimperio-tray.exe`.
  Es startet für jeden Benutzer bei der Anmeldung und zeigt, ob der Agent mit dem Server verbunden ist, wann er sich
  zuletzt gemeldet hat und den letzten Fehler; aus dem Menü heraus lassen sich die Weboberfläche öffnen und der
  Dienst neu starten (mit UAC-Abfrage).
- **Startmenü und „Apps & Features“:** Eintrag *RIMPERIO Agent* im Startmenü; unter *Apps & Features* mit Logo,
  Hersteller, Installationsordner und Links zu Hilfe und Releases.
- **Logo überall scharf:** Das Windows-Symbol enthält jetzt alle Größen von 16 bis 256 px (vorher nur 256 px, im
  Infobereich und Startmenü verwaschen) und liegt einmal unter `agent/internal/brand/rimperio.ico` für exe, Tray,
  Startmenü und MSI.
- Auch `install-agent.ps1` (ohne MSI) richtet Tray, Startmenü und Autostart ein (`-NoTray` lässt es weg); die
  Deinstallation räumt alles wieder ab. Einzelheiten: [Agents](agents.md),
  [Installer](../../agent/installer/README.md#was-auf-dem-rechner-zu-sehen-ist).
- **Behoben:** Das MSI war ein 32-Bit-Paket und legte den (64-Bit-)Agent nach `C:\Program Files (x86)`. Jetzt
  64-Bit-Paket nach `C:\Program Files\RIMPERIO Agent`; ein Update zieht eine bestehende Installation dorthin um.
- Das Release enthält `rimperio-tray.exe` samt Prüfsumme; `install-agent.ps1` prüft sie wie beim Agent.
- **Für SignPath:** Die Artefakt-Konfiguration `agent-exe` signiert jetzt zwei Dateien – den Inhalt von
  `agent/installer/signpath/agent-exe.xml` in SignPath übernehmen.

## v0.13.0 (2026-12-02) – FRITZ!Box über den Agent als Sonde

- **FRITZ!Box über den Agent ansprechen:** Steht im Netz ein Windows- oder Linux-Rechner mit RIMPERIO-Agent, fragt
  RIMPERIO die FRITZ!Box dieses Netzes über ihn ab – kein offener Port, kein MyFRITZ!, kein VPN. Zustand, Internet
  (externe IP, Leitung, Datenmenge), WLAN, Geräte im Heimnetz, FRITZ!OS-Update; **Neustart**, **Update einspielen** und
  **Wake-on-LAN**. Das Ereignisprotokoll landet ohne n8n in den Logs. *Geräte → NAS, FRITZ!Box & Spezialsysteme →
  FRITZ!Box*. Agent ab 0.5.0, kein Agent-Update nötig. In der App ab RIMPERIO-App 0.7.0.
  Einzelheiten: [FRITZ!Box über den Agent](../rmm/fritzbox.md).

## v0.12.0 (2026-12-02) – Ausgeschaltet ist nicht ausgefallen

- **Windows-Arbeitsplätze dürfen aus sein:** Der Agent meldet sich beim Server ab, bevor der Rechner
  herunterfährt, in den Ruhezustand geht (auch „Herunterfahren“ mit Windows-Schnellstart) oder der Dienst stoppt.
  Ein Arbeitsplatz (Windows ohne „Server“, macOS) gilt dann als **ausgeschaltet** – grauer Punkt, kein Alarm,
  keine Entwarnung am nächsten Morgen, nicht auf der Dashboard-Liste „Rechner offline“.
- **Server melden weiter, aber sinnvoll:** Verstummt ein Server ohne Abmeldung (Absturz, Strom, Netz), kommt der
  Alarm wie bisher nach „Server offline nach (s)“. Hat er sich abgemeldet (Neustart), bekommt er eine
  Neustart-Frist (Standard 30 min) und meldet erst, wenn er danach nicht zurück ist.
- **Arbeitsplatz ohne Abmeldung verstummt** (Stecker gezogen, Absturz): ab Werk kein Alarm; unter
  Rechner-Alarme → Schwellen lässt sich eine Frist in Stunden einstellen.
- **Je Rechner umstellbar** (Detailansicht → „Offline melden“): Automatisch, Arbeitsplatz, Server, Nie melden.
- Agent ab dieser Version nötig für die Abmeldung; ältere Agents gelten bei Schweigen als „offline“
  (Arbeitsplätze ohne Alarm, Server wie bisher).
  Einzelheiten: [Backend](backend.md), [Agents](agents.md), [Frontend](frontend.md).

## v0.11.1 (2026-12-02) – Live-Sitzung: Einrichtung repariert

- **„Einrichten bzw. reparieren“ der Live-Sitzung (TightVNC)** blieb auf manchen Windows-Rechnern ohne Rückmeldung
  stehen: Das Skript stoppte den VNC-Dienst über `tvnserver -controlservice`, das bei Problemen ein Meldungsfenster
  öffnet – als SYSTEM sieht und schließt das niemand, der Auftrag hing. Jetzt über den Windows-Dienst selbst.
- **Fehler immer mit Grund:** Jeder Schritt (Download, Installation, Dienst, Port 5900) meldet sich; schlägt etwas fehl,
  zeigt die Oberfläche Exitcode und Ursache (bei der Installation auch die Zeilen aus dem MSI-Protokoll, z. B.
  „andere Installation läuft gerade“). Gewartet wird bis zum Zeitlimit des Auftrags statt nur 6 Minuten.
- **Agent:** Ein Auftrag, dessen Skript ein weiterlaufendes Programm hinterlässt, blockiert den Agent nicht mehr; beim
  Zeitlimit endet unter Windows der ganze Prozessbaum. **Agent aktualisieren**, damit das greift.

## v0.11.0 (2026-12-02) – Agent per Active Directory, Analyse-Chat, Container auf dem NAS, Dienste & Endpunkte, Sicherheitsdurchsicht

Sammelrelease: alle bis dahin offenen Änderungen in einem Schritt (Update-Erinnerung, Live-Shell, Systemliste und RDP ohne VPN kamen schon mit 0.8.1, 0.8.2, 0.9.0 und 0.10.0). Passende App: RIMPERIO-App 0.6.0.

### Agent per Active Directory (GPO)

- **RIMPERIO-Agent automatisch auf alle Windows-Server und -Clients einer Domäne:** *Geräte → Rechner → Agent
  hinzufügen → Windows per Active Directory (GPO)* baut ein Paket für den Domänencontroller – MSI, Startskript und
  Einrichtungsskript, mit eigener Einladung. Ein Skriptlauf auf dem DC legt die Gruppenrichtlinie an (Startskript,
  „auf das Netzwerk warten“), stellt die Dateien in NETLOGON bereit (nur Computerkonten dürfen lesen) und verknüpft
  sie mit den gewählten OUs, auf Wunsch nur für eine AD-Gruppe. Danach installiert sich der Agent beim nächsten Start
  jedes Rechners selbst, startet einen angehaltenen Dienst wieder und aktualisiert sich, sobald in der Freigabe ein
  neueres MSI liegt. Standort fest oder aus dem AD-Standort des Rechners. Anleitung:
  [Agent per Active Directory](../rmm/active-directory.md).

### Windows-Server per IP einbinden

- **Windows automatisch einbinden:** Unter Systeme im Netz gibt es für Windows jetzt „Automatisch einbinden (WinRM)“.
  RIMPERIO meldet sich mit einem Administratorkonto über WinRM an (HTTPS 5986 mit bestätigtem Zertifikat, HTTP 5985
  nur auf ausdrücklichen Wunsch) und richtet den RIMPERIO-Agent ein. Danach liefert der Server Ereignisprotokoll,
  Inventur, Patches und Checks – ohne Anmeldung am Server selbst. Einzelheiten: [Backend](backend.md), [Frontend](frontend.md).
- **Linux per SSH:** richtet nur noch den RIMPERIO-Agent ein (er liest seit 0.7.1 auch journald) statt erst den
  früheren Log-Agent, den der Agent gleich wieder ablöste.
- **Behoben:** Der Windows-Einzeiler in der Netzwerksuche installierte noch den früheren Log-Agent; der Einzeiler im
  Kopf von `install-agent.ps1` zeigte auf einen falschen Pfad (404).

### Dienste & Endpunkte, API-Referenz

- **Health-Check auf einen Blick:** Neue Seite *RIMPERIO-Server → Dienste & Endpunkte*. Ampel und Antwortzeit für
  Backend-API, Datenbank, Log-Eingang, Hintergrundaufgaben, Server-Ressourcen, Caddy, Weboberfläche, Syslog,
  guacd und Agents. Je Dienst die zugehörigen Endpunkte (im Browser ausführbar, curl zum Kopieren), Links in die
  Oberfläche und Prüfschritte zum Selbermachen. Auch in der App (ab App 0.6.0) unter *Mehr → Dienste-Status*.
- **API-Referenz:** *Hilfe → API-Referenz* listet alle Endpunkte aus dem OpenAPI-Schema – durchsuchbar, mit
  Parametern, Beispiel-Rumpf, curl und „Ausprobieren“. Dazu Swagger UI und neu ReDoc.
- **Sicherheit, behoben:** `/api/docs` und `/api/openapi.json` waren seit einer Zusammenführung wieder ohne
  Anmeldung erreichbar. Jetzt wieder nur für Administratoren (wie in 0.x dokumentiert); Tests halten das fest.

### Analyse-Chat: „Was ist los?“

- **Fragen statt suchen:** In der App, per Telegram oder über n8n einfach fragen, was los ist. RIMPERIO prüft dazu
  selbst die passenden Logs, Alarme, Prüfungen, offline Geräte, NAS und Meldungen und antwortet mit „Das hier könnte es
  sein: …“ samt Belegen. Die KI ist die unter *KI-Auswertung* eingestellte – auch Open WebUI/Ollama im eigenen Netz.
- **Telegram ohne n8n:** *Meldungen → Telegram → Analyse-Chat* einschalten, Chat freigeben, fertig.
- **n8n:** neuer Endpunkt `/api/webhook/{id}/chat` und fertige Workflows (Telegram-Bot, KI-Backend).
  Einzelheiten: [Integrationen](../integrations/README.md#analyse-chat), [Backend](backend.md).

### Container auf dem NAS

- **Container auf Synology und TrueNAS verwalten:** Auf der NAS-Seite stehen jetzt die Container aus dem Container
  Manager (bzw. die TrueNAS-Apps) – mit Zustand, Neustart, Anhalten, Starten und **Updates**, wenn es ein neues Image
  gibt. Von Hand oder im Wartungsfenster, mit Protokoll und Meldung. Compose-Projekte lassen sich starten, anhalten
  und ändern. Auch in der App. Einzelheiten: [NAS](../rmm/nas.md#container-auf-dem-nas), [Backend](backend.md).

### Sicherheitsdurchsicht

- **Behoben (Mandanten):** Admins eines Mandanten konnten das Branding der ganzen Instanz ändern, Logos hochladen
  und alles zurücksetzen – inklusive eigenem CSS, das jeder Besucher und der Betreiber ausgeliefert bekam. Das darf
  jetzt nur noch der Betreiber; Mandanten sehen das Branding weiter.
- **API-Dokumentation nicht mehr öffentlich:** `/api/docs`, `/api/redoc` und `/api/openapi.json` verlangen eine
  Anmeldung als Admin (Öffnen unter *Hilfe → API-Referenz* oder „Über“).
- **Tickets wirklich einmalig:** Ein Ticket für Konsole, Ereignisströme oder Downloads gilt genau einmal – ein aus
  einem Proxy-Protokoll gefischtes Ticket bringt nichts mehr.
- **Links aus fremden Quellen** (Sicherheitshinweise, KI-Quellen, Geräte-Adressen) werden nur noch als http(s)/mailto
  verlinkt.
- **Syslog über TCP begrenzt:** Höchstens 1000 Verbindungen (50 je Absender), stille Verbindungen schließen nach
  15 Minuten – vorher konnte jeder im Netz den Empfänger mit offen gehaltenen Verbindungen lahmlegen.
- **Agent-Installer prüfen Prüfsummen:** Das Release legt zu jedem Agent-Programm eine `.sha256` ab; die Installer
  für Linux und Windows brechen ab, wenn der Download nicht dazu passt – bevor er als root/Administrator startet.
- **`.env` von Anfang an nur für root lesbar** (Server-Installer). Einzelheiten: [Backend](backend.md),
  [Frontend](frontend.md), [Syslog](syslog.md), [Agents](agents.md).

### Remotedesktop repariert

- **Behoben:** Remotedesktop und Live-Sitzung im Browser brachen mit „Server timeout.“ ab, wenn der Rechner länger als
  15 s für den Tunnel brauchte. Abgebrochene Versuche ließen außerdem eine RDP-Anmeldung im Hintergrund offen.
- „Remotedesktop einschalten“ wartet auf den Dienst und sagt, warum es auf einem Windows Server nicht geht
  (Gruppenrichtlinie, gebundene Netzwerkkarte, anderer Port).
- Der RDP-Link der App öffnet die Windows App jetzt mit Adresse und Benutzer.
- Kein Agent-Update nötig. Einzelheiten: [Backend](backend.md), [Frontend](frontend.md).

## v0.10.0 (2026-12-01) – RDP mit der Windows App aus der Handy-App, ohne VPN

- **Remotedesktop mit der RDP-App des Handys durch den Agent-Tunnel:** In der RIMPERIO-App (Android, ab App 0.6.0)
  *Geräte → Windows-Rechner → Remotedesktop (RDP)* öffnet einen Tunnel und startet die Microsoft „Windows App“.
  Die verbindet sich mit `127.0.0.1:13389` auf dem Handy, von dort geht es verschlüsselt über RIMPERIO und den
  Agent zu `127.0.0.1:3389` am Rechner – kein VPN, kein offener RDP-Port. Benutzer und Kennwort gibt man nur in der
  Windows App ein; RIMPERIO sieht sie nicht. Am Agent ändert sich nichts (Fernzugriff ab Agent 0.4.0).
- **Behoben:** Die `rdp://`-Adresse für den direkten Weg (gleiches Netz/VPN) hatte nicht das Format der
  Microsoft-Apps (`full%20address=s:…` statt `full%20address:s:…`).
  Einzelheiten: [Backend](backend.md).

## v0.9.0 (2026-12-01) – Systemliste: erst bestätigen, dann Updates

- **Was läuft auf dem Rechner?** Der Agent erkennt Dienste, Container und – auf Proxmox-Knoten – die laufenden
  VMs/LXC. Die Liste wird **einmal bestätigt** (*Patch-Center → Systeme*); erst danach bekommt der Rechner Updates.
  **Wichtig nach dem Update auf 0.9.0:** Bis die Listen bestätigt sind, laufen keine Patch-Läufe – abschaltbar je Richtlinie.
- **Sicherung erst weg, wenn alles läuft:** Bevor RIMPERIO den Snapshot/die vzdump-Sicherung eines Patch-Laufs
  löscht, prüft es alle bestätigten Systeme. Fehlt eines, bleibt die Sicherung, und es kommt eine Meldung.
  Einzelheiten: [Patchmanagement](../rmm/patching.md#systemliste-erst-bestätigen-dann-updates--und-prüfen-bevor-die-sicherung-geht).

## v0.8.2 (2026-12-01) – Live-Shell in der App

- **Live-Shell in der App:** Shell (Linux) und PowerShell (Windows) auf Rechnern mit Agent sind in der App jetzt in
  Echtzeit mit dem System verbunden – über den verschlüsselten Tunnel des Agents, wie in der Weboberfläche. Echtes
  Terminal mit Farben, `top`, `vim` und Passwortabfragen statt einzelner Befehle. Braucht RIMPERIO-App 0.5.0; ältere
  Apps und Agents ohne Tunnel arbeiten weiter mit Einzelbefehlen. Einzelheiten: [Backend](backend.md).
- Der Smoke-Test prüft die Live-Shell jetzt bei jedem Lauf.

## v0.8.1 (2026-12-01) – Tägliche Erinnerung an Server-Updates

- **Server-Update per App-Push:** Gibt es eine neue RIMPERIO-Version, meldet sich der Server einmal am Tag
  (Standard 09:00) in der App – bis das Update eingespielt oder die Version übersprungen ist. Wartet die Version auf
  Freigabe, lässt sie sich direkt aus der Benachrichtigung heraus freigeben. Abschaltbar und Uhrzeit einstellbar
  unter *RIMPERIO-Server → Updates → Autopilot*. Einzelheiten: [Backend](backend.md).

## v0.8.0 (2026-11-30) – Microsoft-365-Anmeldung in der App

- **Single Sign-on jetzt auch in der App:** Ist unter *Einstellungen → Single Sign-on* die Anmeldung mit
  Microsoft 365 eingeschaltet, zeigt die RIMPERIO-App (ab 0.4.0) denselben Knopf wie die Weboberfläche. Die
  Anmeldung läuft im Browser des Handys bei Microsoft – samt der dort eingerichteten MFA – und kehrt danach in die
  App zurück. In Entra ID ist nichts zusätzlich einzutragen: die Rückadresse bleibt dieselbe wie im Web.
- **Kein doppelter Zweitfaktor:** Wer über Microsoft kommt, hat die MFA dort schon bestanden. Der RIMPERIO-eigene
  Zweitfaktor wird – wie bisher im Web – nicht noch einmal abgefragt. Einzelheiten: [Backend](backend.md).

## v0.7.1 (2026-11-29) – Logs über den Agent, App „RIMPERIO Agent“ auf dem NAS repariert

- **Ein Agent für alles:** Der RIMPERIO-Agent schickt jetzt auch die Logs seines Rechners (journald/Windows-Ereignisse)
  an RIMPERIO – kein eigener Log-Agent und kein Log-Schlüssel mehr nötig. Auf Proxmox-Knoten lässt sich der Agent
  direkt aus RIMPERIO installieren. Einzelheiten: [Agents](agents.md), [Backend](backend.md).
- **Behoben:** Die App im DSM-Hauptmenü zeigte nur „Seite nicht gefunden“. DSM 7 erlaubt Paketen einen Teil der
  Anmeldeprüfung nicht; die Seite holt die Anmeldung jetzt über den Browser. Neues Paket einspielen bzw. über die
  Paketquelle aktualisieren.
- Die Patch-Suche meldet auf Synology DSM verständlich, dass Updates über Geräte → NAS laufen.

## v0.7.0 (2026-11-29) – RIMPERIO als Paketquelle für Synology

- **Automatische Updates für das Paket „RIMPERIO Agent“:** RIMPERIO ist jetzt eine Paketquelle für das DSM-Paket-Zentrum.
  In DSM unter *Paket-Zentrum → Einstellungen → Paketquellen* die Adresse `https://<RIMPERIO>/api/dsm/packages`
  eintragen (steht auf der NAS-Seite zum Kopieren). Danach findet DSM neue Versionen selbst, und „Automatisch
  aktualisieren“ greift. Die Anmeldung des NAS bleibt bei Updates erhalten.

## v0.6.0 (2026-11-29) – RIMPERIO auf dem NAS sichtbar und einstellbar

- **App „RIMPERIO Agent“ im DSM-Hauptmenü** (nur Administratoren): zeigt, ob der Agent läuft und mit welchem Server
  er verbunden ist, samt letzter Protokollzeilen. Server-Adresse, Einladung (Zugangsschlüssel), Standort und
  Zertifikatsprüfung lassen sich dort ändern, der Agent neu starten. Starten, Anhalten und Deinstallieren wie gehabt
  im Paket-Zentrum.
- **Behoben:** Das Paket startete den Agent im falschen Modus.
- Neues Paket aus RIMPERIO herunterladen (oder „Direkt auf dem NAS installieren“) und über das vorhandene einspielen –
  die Anmeldung bleibt erhalten.
  Die App braucht das Agent-Programm 0.6.0. Das lädt der Server aus dem GitHub-Release, sobald es gebaut ist.

## v0.5.2 (2026-11-28) – NAS-Paket-Updates, zweiter Teil

- **Paket-Updates auf Synology:** Der Ausweichweg aus 0.5.1 (geladene Datei installieren) scheiterte an einer
  falsch kodierten Angabe – behoben. Das gilt auch für die direkte Installation des Pakets „RIMPERIO Agent“.

## v0.5.1 (2026-11-28) – NAS-Paket-Updates

- **Paket-Updates auf Synology laufen durch:** Scheitert das Aktualisieren nach dem Download (DSM-Fehler 4501),
  installiert RIMPERIO die geladene Datei so, wie es eine manuelle Installation tun würde. Ein alter, liegengebliebener
  Download wird erkannt und neu geladen, und erst wenn DSM die neue Version meldet, gilt das Update als erledigt.
- **Backup-Auftrag:** „Behalten (letzte n)“ = 0 wurde abgelehnt. 0 bedeutet jetzt „nur nach Tagen aufbewahren“
  (die neueste Sicherung bleibt immer); sind beide Werte 0, sagt das Formular das vor dem Speichern.

## v0.5.0 (2026-11-28) – NAS an einem anderen Standort, nur über HTTPS

- **Kein VPN, kein offener Port:** Ein NAS, das der RIMPERIO-Server nicht erreicht (anderes Netz, anderer Ort),
  wird über einen Agent an seinem Standort angebunden. Der Agent baut nur ausgehend HTTPS auf, auf derselben
  Verbindung, über die er seine Befehle bekommt, und stellt die Anfragen ans NAS im eigenen Netz. Zustand,
  Prüfliste, DSM- und Paket-Updates (auch im Wartungsfenster), Hyper Backup und Konfigurationssicherung laufen
  über diesen Weg. SNMP fragt der Agent am Standort ab.
- **Steht nur das NAS dort:** das Paket „RIMPERIO Agent“ (vom Server gebaut, Server und Einladung vorbelegt) auf dem
  NAS installieren – der Assistent bietet den Download an. Der Agent spricht dann mit DSM unter `127.0.0.1`.
- **Einrichten:** *NAS verbinden → Über einen Agent am Standort*. Ein Agent auf dem NAS selbst wird erkannt
  („läuft auf dem NAS“), Adresse und Port stehen dann schon da. Vorhandene NAS lassen sich unter *Einstellungen →
  Weg zum NAS* umstellen. Die NAS-Seite zeigt den Weg und ob er gerade offen ist.
- **Sicher:** Der Agent leitet nur an lokale Adressen weiter (privat, Loopback, Link-Local, CGNAT/VPN) und wird so
  kein offener Proxy. Abschaltbar mit `"relay": "off"`.
- Anleitung: [NAS an einem anderen Standort](../rmm/nas.md#nas-an-einem-anderen-standort).

## v0.4.0 (2026-11-28) – Fernzugriff, Autopilot, Docker-Stacks, S3, DSM-Paket

- **Fernzugriff wie bei NinjaOne:** *Live-Shell* für Linux und Windows (echtes Terminal im Browser),
  **Remotedesktop (RDP)** und **Live-Sitzung** (Bildschirm der angemeldeten Person) für Windows – alles durch
  einen verschlüsselten Tunnel, den der Agent selbst per HTTPS aufbaut. Auf dem Rechner ist dafür kein Port
  offen. RDP einschalten und die Live-Sitzung (VNC nur für localhost) vorbereiten geht mit einem Klick.
  Neuer Container `guacd` (Apache Guacamole) zeichnet RDP/VNC im Browser. **Agent aktualisieren**, damit der
  Fernzugriff geht.
- **Autopilot – RIMPERIO hält sich selbst aktuell:** Fehlerbehebungen und neue Funktionen im Wartungsfenster,
  Sicherheits-Releases sofort, fremde Images und auf Wunsch Sicherheitsupdates des Host-Betriebssystems.
  Hauptversionen und Releases mit „[Freigabe]“ warten auf eine Freigabe – per App mit einem Tipp.
- **Docker-Stacks:** Compose-Dateien und `.env` auf den Rechnern im Browser bearbeiten, Image-Tags umstellen,
  prüfen (`docker compose config`), ausrollen – mit Sicherung und automatischem Zurückholen bei Fehlern.
- **Backup:** neuer Ort **Cloud-Speicher (S3)** (AWS, Hetzner, Wasabi, Backblaze B2, IONOS, Cloudflare R2, MinIO).
  Fehler beim Anlegen eines Orts werden angezeigt statt still zu scheitern. RIMPERIO speichert selbst keine
  Sicherungen mehr: Aufträge brauchen einen Ort außerhalb des Servers.
- **NAS:** Paket-Updates scheiterten, wenn die regelmäßige Zustandsabfrage die Sitzung beendete – behoben.
  Neues **Paket „RIMPERIO Agent“ für Synology DSM 7**: im Paketzentrum sichtbar, herunterladen oder direkt
  installieren.
- **KI:** Open WebUI über seine HTTPS-Adresse, **Ollama direkt**, OpenAI-kompatible Dienste; Modelle als
  Auswahlliste; Vorlagen für die Anweisungen je Bereich (Logs, Logzeile, Updates, DB-Updates).
- **Raspberry Pi:** Aktionen je Pi (Konsole, Updates, Checks, Sichern, Zustand prüfen, Neustart), Hinweise
  zu Temperatur, Unterspannung und Speicherkarte, Pis mit nur Log-Agent werden erkannt.
- **Behoben:** Proxmox-VMs per QEMU-Gastagent einbinden lieferte HTTP 500. DB-Update-Probeläufe schlugen oft
  fehl (Init-Server der Datenbank, wachsende Tabellen, Passwort per Datei). Die erneute Anmeldung eines Agents
  mit bekanntem Namen lieferte HTTP 500 statt eines Hinweises. Untermenüs ließen sich nicht schließen.

## v0.3.0 (2026-11-27) – Mandanten lizenzieren und abrechnen

- **Mandanten bleiben frei nutzbar** – wer sie seinen Kunden berechnen will, kann sie jetzt lizenzieren und abrechnen.
- **Lizenz „je Mandant“** zählt die angelegten Mandanten (auch ohne Geräte), nicht mehr die Standorte. Bei einer
  Höchstzahl bekommen die zuerst angelegten die Plätze; Geräte des Betreibers zählen nicht mit.
- **Grundgebühr je Mandant** in der Abrechnung – für jeden Mandanten, auch ohne Geräte, je Mandant änderbar.
- *Benutzer → Mandanten* zeigt den Lizenzstand.
- **Release-Seite:** der Hinweis zu den Agent-Dateien steht nur noch einmal da, Links aus dem Release-Verlauf
  führen auf GitHub statt ins Leere.

## v0.2.1 (2026-11-27) – Lizenzen werden geprüft

- Der öffentliche Schlüssel des Herausgebers ist jetzt eingetragen: Lizenzen aus dem GitHub-Lizenz-Repository, von einem
  eigenen Lizenz-Endpunkt oder als hochgeladene Datei werden ab dieser Version erkannt. Ohne Lizenz bleibt alles wie
  bisher (Community, lizenzfrei).

## v0.2.0 (2026-11-27) – Mandantenfähig, auf Wunsch

- **Eine Instanz, mehrere Kunden:** RIMPERIO lässt sich mandantenfähig betreiben. Jeder Kunde (Mandant) hat eigene
  Konten und sieht nur seine Geräte, Logs, Alarme, Updates, Proxmox-Hosts, SNMP-Geräte und Meldungen. Systemfunktionen
  (Konsole, Updates, Sicherung, Container, Netzwerk …) bleiben beim Betreiber – auch für Kunden-Admins. Getrennt wird
  zentral in der Datenbankschicht, nicht in jeder Ansicht einzeln.
- **Einschalten beim Installieren** (`--multi-tenant`, der Installer fragt im manuellen Modus, der Assistent immer)
  **oder jederzeit später** unter *Benutzer → Mandanten*. Den bisherigen Bestand kann der erste Mandant übernehmen,
  oder Geräte, Schlüssel und Proxmox-Hosts werden einzeln zugeordnet.
- **Betreiber schalten um:** oben rechts in der Oberfläche und in der App (*Mehr → Mandant*) – dann sieht man genau,
  was der Kunde sieht.
- **Je Mandant:** eigene Zugangsschlüssel und Generalschlüssel (Geräte landen automatisch beim richtigen Kunden, auch
  bei gleichen Hostnamen und IPs), eigene Skripte, Checks und Patch-Richtlinien neben den gemeinsamen des Betreibers,
  Meldungen zusätzlich an eigene Adressen.
- **Oder eine Instanz je Kunde** auf demselben Server: `install.sh --instance kunde1` – eigenes Verzeichnis, eigene
  Datenbank, eigene Container und freie Ports.
- Anleitung: [Mandanten](../tenants/README.md).

## v0.1.0 (2026-11-27) – Lizenz je Gerät, Instanz oder Mandant; Abrechnung für Systemhäuser

- **Der Server bleibt lizenzfrei.** Ohne Lizenz läuft RIMPERIO als Community-Ausgabe – vollständig, ohne
  Gerätegrenze. Eine Lizenz braucht nur der gewerbliche Einsatz; sie schaltet Abrechnung, Abrechnungs-API und
  (künftig) Mandanten frei.
- **Lizenzmodelle:** je Gerät (mit Kontingent oder nach Nutzung), je Instanz, je Mandant.
- **Gesteuert über GitHub:** Jede Instanz holt ihre signierte Lizenz aus einem eigenen Lizenz-Repository
  (`licenses/<instanz-id>.json`). Ausstellen, verlängern, Kontingent ändern, aussetzen, widerrufen – alles per
  Commit; eine Action signiert. Alternativ ein eigener Lizenz-API-Endpunkt oder die Datei von Hand.
- **Geräte lizenzieren sich selbst:** Rechner, Log-Quellen, SNMP-Geräte, Proxmox-Hosts bekommen automatisch einen
  Platz. Über dem Kontingent wird weiter überwacht und gemeldet.
- **Abrechnung je Gerät:** Preise frei wählbar – Standard, je Geräteklasse, je Mandant, je Gerät; Grundgebühr,
  Mindestbetrag, Rabatt, Inklusiv-Geräte, Steuer. Zählweise je angefangenem Monat, anteilig oder Höchststand.
  Monatsabrechnung mit Festschreiben, CSV-Export und Gerätenachweis, **Abrechnungs-API** für ERP/Rechnungsprogramm.

## v0.0.1 (2026-11-27) – Semantic Versioning

Das erste Release nach dem allgemeinen Standard **[Semantic Versioning 2.0.0](https://semver.org/lang/de/)**. Ab jetzt
heißt jede Version `MAJOR.MINOR.PATCH`: Fehlerbehebungen zählen `PATCH` hoch, neue Funktionen `MINOR`, Inkompatibles
`MAJOR`. Das Release-Tag ist `v` + Version, also `v0.0.1`. Einzelheiten: [Versionsschema](README.md#versionsschema).

- Inhaltlich gleich mit `v2026.11.27.14.00.00`: nur die Nummer wechselt.
- **Server, die noch vor `v2026.11.27.14.00.00` stehen**, zeigen bei `0.0.1` „Server ist voraus“ statt eines
  Updates. Einmalig, ohne Kommandozeile: *RIMPERIO-Server → Updates* → Kanal **Festgelegt** → `v2026.11.27` →
  einspielen → danach den Kanal wieder auf **Stabil** stellen; dann wird `0.0.1` normal angeboten.
  Oder direkt auf dem Server: `sudo bash /opt/rimperio/server/backend/scripts/rimperio-update.sh apply --ref v0.0.1`

## v2026.11.27.14.00.00 (2026-11-27) – Vorbereitung auf Semantic Versioning

Der letzte Stand mit Zeitstempel-Version. Das **nächste Release heißt `v0.0.1`** — ab dann gilt der allgemeine
Standard **Semantic Versioning** (`MAJOR.MINOR.PATCH`, siehe [Versionsschema](README.md#versionsschema)).

- **Bitte dieses Update einspielen, bevor `v0.0.1` erscheint.** Ältere Server lesen `0.0.1` als „älter als
  2026.11.25“ und würden es als Rückschritt sperren. Ab diesem Stand gilt jede SemVer-Version als neuer als jeder
  Zeitstempel; der Update-Kanal „Stabil“ nimmt das **höchste** Release statt des zuletzt angelegten.
- **Sicherungen** werden über den Wechsel hinweg richtig eingeordnet (Sicherung `2026.11.x` auf Server `0.0.1` = älter).
- **Agent:** trägt die Version aus `VERSION` (auch `rimperio-agent version` und im Check-in) statt einer fest
  eingetragenen Nummer. Das MSI lässt sich über den Wechsel `26.11.x` → `0.0.1` hinweg drüberinstallieren, der
  Linux-Installer nimmt SemVer-Agents an.
- **Release-Automatik:** `VERSION` = `0.0.1` → Tag `v0.0.1`; Vorab-Stände wie `0.1.0-rc.1` werden Prerelease. Das
  alte Schema wird nach dem ersten SemVer-Release abgelehnt.
- **Neu:** `scripts/version.sh bump patch|minor|major` zieht die Nummer an allen Stellen nach; die CI prüft das.

## v2026.11.26.22.00.00 (2026-11-26) – NAS per HTTPS (Synology), Backup-Bereich, Vaultwarden, Raspberry Pi

- **NAS ohne Agent, nur über HTTPS** (Geräte → NAS & Spezialsysteme → NAS). Schwerpunkt **Synology DSM**: Die
  Netzwerksuche erkennt DSM an seiner Schnittstelle, der Assistent übernimmt die IP, Anmeldung mit einem
  Administratorkonto **samt TOTP** – danach vertraut DSM RIMPERIO als Gerät. Beim Einrichten wird alles geprüft
  (Zertifikat, Zwei-Faktor, Rechte, Speicher, Updates, Hyper Backup) und **SNMP v2c automatisch eingeschaltet**
  und als SNMP-Gerät angelegt. Laufend: Volumes, Pools, Platten (S.M.A.R.T., Temperatur), CPU/RAM, Pakete,
  Zertifikat – Probleme als Meldung.
- **DSM- und Paket-Updates automatisieren:** von Hand oder im Wartungsfenster je NAS (`aus` / `nur melden` /
  `installieren`), Hauptversionen nur auf Wunsch, Pakete ausschließbar, vorher Konfigurationssicherung; nach einem
  DSM-Update wartet RIMPERIO den Neustart ab und prüft die Version. TrueNAS mit API-Schlüssel (Zustand, Update).
- **Backup als eigener Bereich:** **Aufträge** (was & wann: RIMPERIO, Ordner auf Rechnern und Raspberry Pis,
  NAS-Konfiguration, Hyper Backup anstoßen und überwachen, Proxmox-VMs), **Orte** (wohin: SMB-Freigabe am NAS,
  SFTP, FTP(S), Ordner am Server), **Verlauf** mit Herunterladen, Probe-Wiederherstellung und Zurückspielen.
  Alles **AES-256-GCM-verschlüsselt** (Format `RIMPBAK1`, Notfall-Entschlüsselung ohne RIMPERIO:
  `docs/backup/rimperio-decrypt.py`), Zeitplan, Aufbewahrung, Meldung bei Fehlschlag und Überfälligkeit.
- **Zugangsdaten in Vaultwarden:** NAS-Anmeldungen (mit TOTP und Geräte-Token), Backup-Passwort und Zugänge zu
  Backup-Orten liegen in deinem Vaultwarden – angesprochen nur per HTTPS, ver-/entschlüsselt in RIMPERIO.
  Ohne Vaultwarden lokal AES-verschlüsselt; ein Klick verschiebt alles in den Tresor.
- **Raspberry Pi & Spezialsysteme:** Agent auch für 32-Bit-ARM (armv7, armv6 – bis Pi Zero), Modell,
  SoC-Temperatur und Drosselung (Unterspannung!) in der Inventur und auf eigener Seite; Pis ohne Agent erkennt
  die Netzwerksuche an der MAC.
- **App:** neue Bereiche *NAS* (Zustand, DSM-/Paket-Updates anstoßen) und *Backup* (Aufträge, jetzt sichern,
  Verlauf, Prüfen).

## v2026.11.25.22.00.00 (2026-11-25) – Patchmanagement mit Stufen und Dringlichkeit

- **Drei Stufen** für Betriebssystem- und Docker-Updates: **Normal** läuft immer von selbst, **Wichtig** läuft von
  selbst und braucht nur dann eine Freigabe, wenn es Fehler auslösen könnte (KI sieht Risiko oder Probleme,
  Hauptversion, anderswo fehlgeschlagen), **Kritisch** nie ohne Freigabe – Datenbanken, Webserver/Reverse-Proxys,
  Anmeldung und Zugang (SSH, PAM, LDAP, SSO, VPN), Proxmox, Funktionsupdates, Versionssprünge.
- **Drei Dringlichkeiten:** **sofort** (aktiv ausgenutzte Lücke, per Regel oder KI) wird direkt installiert, auch
  außerhalb des Wartungsfensters – bei Kritischem direkt nach der Freigabe; **zeitnah** im nächsten Fenster;
  **irgendwann** nach einigen Tagen Rückstellung.
- **Ein Fehlschlag bremst den Rest:** schlägt ein Update auf einem Rechner fehl, läuft es auf den anderen erst nach
  einer Freigabe.
- **Datenbanken:** Sicherung und Probelauf laufen schon vor der Freigabe; die Freigabe kommt mit Ergebnis.
- Vorhandene Richtlinien mit den mitgelieferten Regeln bekommen die neuen automatisch; eigene Regeln bleiben
  (automatisch → Normal, Freigabe → Kritisch).

## v2026.11.23.21.00.00 (2026-11-23) – Proxmox-Knoten patchen mit Zeitplan, Menü: Integrationen als Oberbegriff

- **Proxmox-Knoten patchen** (Geräte → Proxmox VE → Knoten patchen & Konsole): „Alle Knoten patchen“ geht einen
  Host oder Cluster **Knoten für Knoten** durch – Paketlisten auffrischen, `pveupgrade`, Neustart nach neuem Kernel
  (einstellbar: nie / bei neuem Kernel / nach jedem Upgrade), warten bis der Knoten wieder online ist, erst dann der
  nächste. Vor jedem Neustart im Cluster wird das Quorum geprüft; bei einem Fehler hält der Lauf an.
- **Zeitplan je Proxmox-Host:** Wochentage, Beginn, Dauer des Wartungsfensters, Zeitzone, nur bestimmte Knoten,
  „nur bei Sicherheitsupdates“. Nach dem Fenster wird kein weiterer Knoten mehr angefangen. Ergebnis als Meldung
  (auch in der App) und im Verlauf.
- **Patch-Center:** eigene Kachel mit den offenen Updates der Proxmox-Knoten.
- **Menü:** **Proxmox VE** steht jetzt unter **Geräte** (Hosts & Gäste, Knoten patchen & Konsole). **Integrationen**
  ist der Oberbegriff für alles, was an RIMPERIO angebunden wird, mit Untermenüs: *Anmeldung & Verzeichnisdienste*
  (Microsoft 365 / Entra ID, Active Directory / LDAP), *E-Mail* (Postfix, SMTP, Microsoft 365), *KI*.
  Alte Adressen (`/integrations/proxmox…`, `/rmm/proxmox`) leiten weiter.
- **Release kommt nicht mehr abhanden.** Bisher musste nach jedem Merge von Hand ein Tag gesetzt werden – fehlte es,
  bot der Kanal „Stabil“ den neuen Stand nie an. Jetzt legt `.github/workflows/auto-release.yml` Tag und Release
  selbst an, sobald auf `main` eine neue `VERSION` liegt (`vJJJJ.MM.TT`, am selben Tag `.2`, `.3` …), und startet den
  Agent-Build darauf.

## v2026.11.23.06.00.00 (2026-11-23) – Logs verständlich und ohne Rauschen, DB-Updates mit Probelauf, Proxmox-Updates, App-Fernzugriff

- **Logs auf Deutsch erklärt.** Jede Zeile bekommt einen Klartext („SSH-Anmeldung als root von
  203.0.113.7 fehlgeschlagen“), einen Themenbereich (Anmeldung, Dienste, Netzwerk, Hardware …) und –
  wo sinnvoll – einen Hinweis, was zu tun ist. Rund 50 Muster (sshd, PAM, sudo, systemd, Kernel/OOM,
  Platten/SMART/ZFS, UFW/Netfilter, Fail2ban, DHCP/WLAN, Cron, apt, Docker, Postfix, Webserver,
  Proxmox) plus die wichtigsten Windows-Ereignis-IDs. Für den Einzelfall: **„KI erklärt“**.
- **Log-Handling** (Logs → Log-Handling & Rauschen): **Rausch-Erkennung** zeigt, welche Info/Hinweis-Meldungen
  den Platz fressen; **Sperrregeln** verwerfen Unnötiges schon beim Empfang (HTTPS und Syslog) oder
  behalten es nur kurz – mit einem Klick aus der Rausch-Liste oder aus einer Logzeile. Fehler und
  Kritisches lassen sich bewusst nicht sperren.
- **Aufbewahrung nach Stufen.** Debug 1 Tag, Info 7, Hinweis 14, Warnung 60, Fehler 180, Kritisch 365 Tage
  (einstellbar); die allgemeine Aufbewahrung bleibt die Obergrenze.
- **Dubletten über Lieferungen hinweg.** Dieselbe Info/Hinweis-Meldung (Zahlen, IPs, IDs egal)
  innerhalb von 5 Minuten wird keine neue Zeile, sondern zählt die erste hoch.
- **App-Meldungen kommen an.** Bisher landeten nur Patch- und SNMP-Ereignisse im App-Eingang. Jetzt alles,
  was Aufmerksamkeit braucht – Rechner offline, fehlgeschlagene Checks, volle Platte, neue kritische und
  Fehler-Logzeilen, RIMPERIO-Update … – mit eigener Auswahl (Meldungen → „📱“). Die App holt Meldungen mit
  einem eigenen Geräteschlüssel ab, der nicht nach 24 Stunden abläuft.
- **Freigaben tauchen wieder auf.** Schlug in der KI-Prüfung die Websuche fehl, blieben Updates für immer
  „in Prüfung“ und erschienen nie zur Freigabe. Das ist behoben; hängende Prüfungen werden nach 2 h
  aufgelöst.
- **DB-Updates mit Probelauf** (Patchmanagement → DB-Updates): Datenbank-Container (PostgreSQL, MariaDB/MySQL,
  MongoDB, Redis/Valkey) werden nie mehr blind aktualisiert. Analyse → Sicherung → Probelauf mit dem neuen
  Image in einem Wegwerf-Container → Vergleich jeder Tabelle → KI-Prüfung und Anpassungen → Freigabe →
  Ausführung (bei Hauptversion: Abzug, Archiv des Datenverzeichnisses, neu einspielen) → automatischer
  Rückweg. Auch Patch-Läufe leiten Datenbank-Container dorthin um. Siehe [docs/updates/db-updates.md](../updates/db-updates.md).
- **Proxmox-Knoten aktualisieren** (Integrationen → Proxmox-Updates & Konsole): verfügbare Pakete,
  Paketlisten auffrischen, Upgrade mit mitgeschnittener Ausgabe, Neustart – in der Weboberfläche und in der App.
- **Konsole für Proxmox:** Shell auf dem Knoten, Konsole von LXC-Containern, serielle Konsole von VMs –
  im Browser und in der App. **Agent in LXC per `pct exec`** automatisch installieren.
- **App:** Updates je Rechner/Container installieren, Proxmox, DB-Updates, RIMPERIO-Update, Fernzugriff
  (Shell als `rimperio`, PowerShell, RDP) – siehe RIMPERIO-App.

## v2026.11.21.12.00.00 (2026-11-21) – Menü neu, Startpasswort-Pflicht, M365-Automatik, externe Datenbank

- **Menü neu gegliedert.** Eigener Bereich **Logs** (Ansicht, Quellen, Aufbewahrung, Archivierung),
  **Proxmox VE** unter dem neuen Bereich **Integrationen** statt im Patchmanagement,
  **Benutzer & Anmeldung** mit Active Directory/LDAP und Microsoft 365 gleichrangig. Alle Bereiche
  sind ab Werk zugeklappt, Sprache und Design stehen unten untereinander.
- **Startpasswort muss ersetzt werden.** admin/admin gilt nie mehr; das Zufallspasswort aus der
  Installation gilt für genau eine Anmeldung, danach verlangt RIMPERIO ein eigenes. Die
  Anmeldeseite zeigt bis dahin, wo das Startpasswort steht (nie das Passwort selbst).
  Beim Ändern des eigenen Passworts in der Benutzerverwaltung gibt es jetzt das Feld „Aktuelles Passwort“.
- **Microsoft 365 automatisch einrichten.** Ein Microsoft-Anmeldefenster genügt: RIMPERIO legt
  die App-Registrierung samt Rückadresse, Zustimmung, Admin-Rolle und Geheimnis selbst an.
  Von Hand eintragen geht weiterhin.
- **Eigener Datenbankserver.** Unter Einstellungen → Datenbank lässt sich auf einen externen
  PostgreSQL-Server umziehen (Test, Datenübernahme, Umschalten) und wieder zurück.
- **Netzwerksuche findet mehr SNMP-Geräte.** Gefragt wird jetzt jede Adresse, mit allen
  hinterlegten Zugangsdaten (v1, v2c, v3), mehreren Communities und Wiederholung – auch Geräte,
  die Ping sperren. Weitere Netze (VLANs, VM-Netze) lassen sich mit Name und Gateway eintragen;
  vor der Aufnahme wird getestet, ob sie erreichbar sind, dann startet die Suche.
- **SNMP-Gerät hinzufügen** öffnet ein eigenes Fenster mit Abbrechen; die Reiter bleiben bedienbar.
- **Agent hinzufügen** erzeugt den Zugangsschlüssel selbst (Einladung, änderbar) und setzt ihn in
  die Einzeiler ein; jeder Befehl lässt sich mit einem Klick kopieren.
- **Proxmox-Gäste als Rechner einbinden.** IPs der VMs (QEMU-Gastagent) und Container werden
  gelesen; VMs mit Gastagent bindet RIMPERIO direkt über Proxmox ein, Container per `pct exec`-Befehl.

## v2026.11.21.02.00.00 (2026-11-21) – Proxmox per Login verbinden

- **Proxmox-Host mit root + Passwort einrichten.** RIMPERIO meldet sich einmal an, legt sich
  den API-Token selbst an und speichert nur diesen. Adressen ohne Port nutzen jetzt 8006
  (bisher 443 → „All connection attempts failed“), Verbindungsfehler sagen, woran es liegt.

## v2026.11.20.23.00.00 (2026-11-20) – Update-Prüfung trotz GitHub-API-Limit

- **Updates werden auch beim GitHub-API-Limit erkannt.** Bisher stand dann „aktuell“ da,
  obwohl ein neuer Stand bereitlag. Jetzt vergleicht der Server die VERSION-Datei über
  einen Weg ohne Limit und zeigt „unbekannt“, wenn gar nichts lesbar ist.

## v2026.11.20.22.00.00 (2026-11-20) – SSH-Einbindung mit RMM-Agent, Linux-Agents ohne root

- **Automatisch einbinden (SSH) richtet jetzt auch den RMM-Agent ein.** Bisher kam nur
  der Log-Agent auf das System, es erschien deshalb nur als Log-Quelle. Jetzt landen beide
  Agents darauf, und das System taucht unter *Geräte → Rechner* auf. Der Haken lässt sich
  im Einbinden-Dialog abwählen.
- **Fehler beim Einbinden stehen im Backend-Log** (`docker logs rimperio-app-backend`).
- **Bitte einmal neu einbinden:** Systeme, die schon per SSH eingebunden sind, auf „Systeme
  im Netz“ erneut automatisch einbinden. Der alte Log-Agent (root, `/opt/rimperio-logship`
  oder `/opt/rimperio-agent`) wird dabei übernommen.
- **Kein root mehr auf den Rechnern:** Fernwartungs- und Log-Agent laufen unter Linux als
  eigenes Dienstkonto (Standard `rimperio`, wählbar mit `--user`, beim automatischen
  Einbinden per SSH direkt in der Oberfläche). Fehlt das Konto, legt der Installer es an.
- **Ein Ort:** Programm, Hilfsskript, Konfiguration und Zustand liegen unter
  `/opt/RMM/rimperio`; außerhalb nur die Unit-Dateien und die sudo-Regel.
- **Rechte nur, wo nötig:** Updates, Neustart und Deinstallation gehen über ein festes
  Hilfsskript per sudo, das jede Angabe prüft und jede Aufgabe ins Journal schreibt
  (`--sudo limited`, Standard). `full` erlaubt Befehlen aus der Oberfläche sudo, `none`
  nimmt alle Rechte.
- **Aktualisieren ohne neue Anmeldung**; ältere Installationen, die als root liefen, werden
  übernommen — samt Anmeldung, Schlüssel und Leseposition.
- **Behoben:** Log- und Fernwartungs-Agent hießen als Dienst gleich und schlossen sich aus;
  die Einzeiler auf „Systeme im Netz“ zeigten auf einen alten Pfad.
- **Bitte einmal neu ausrollen:** den Linux-Installer über die vorhandenen Agents laufen
  lassen (ohne Schlüssel — die Anmeldung bleibt).

## v2026.11.07.23.00.00 (2026-11-07) – Oberfläche als RMM, HTTPS hinter NPM, App-QR

- **Neues Menü:** nach RMM-Arbeitsbereichen gegliedert (Geräte, Überwachung,
  Patchmanagement, Automatisierung, Benutzer & Zugang, Mein Konto, RIMPERIO-Server,
  Einstellungen). Jeder Menüpunkt ist eine Seite, ohne Reiterleisten dazwischen.
  Dazu Suchfeld, Zähler für Alarme und Freigaben und eine neue Übersicht.
- **HTTPS hinter Nginx Proxy Manager & Co.:** wird jetzt auch über die
  Browser-Adresse erkannt und automatisch übernommen, sobald ein Administrator die
  Oberfläche über den Proxy öffnet.
- **App verbinden repariert:** Der QR-Code nennt die https-Adresse statt `http://`,
  und der Countdown steht nicht mehr sofort auf „abgelaufen“.
- **Öffentliche Adresse** lässt sich unter *Einstellungen → HTTPS & Adresse*
  eintragen.

## v2026.11.07.02.30.00 (2026-11-07) – Agent sauber deinstallieren

- **Deinstallieren heißt jetzt: alles weg.** Am Rechner (MSI oder
  `rimperio-agent uninstall`) meldet sich der Agent am Server ab, Dienst, Programm und
  Konfiguration verschwinden. Wer den Eintrag behalten will: `KEEP_RECORD=1` bzw.
  `-keep-record`. Ein Gerät mit Logs bleibt mit ihnen unter *Geräte* stehen.
- **Aus der Oberfläche deinstallieren:** *Agent entfernen* fragt, ob der Agent auch
  auf dem Rechner deinstalliert werden soll (Standard). Er erledigt das beim nächsten
  Check-in selbst; die Liste zeigt bis dahin „wird deinstalliert“.
- **MSI:** Der Zugangsschlüssel verschwindet nach der Anmeldung aus der Registry, eine
  Neuinstallation mit korrigierter Adresse greift auch vor der ersten Anmeldung, die
  Ereignisanzeige zeigt lesbare Meldungen, und `C:\ProgramData\RIMPERIO` bleibt nach
  dem Deinstallieren nicht mehr liegen.
- **CI:** Das MSI wird bei jedem Push gebaut, auf Windows installiert und wieder
  entfernt; der Smoke-Test spielt alle drei Deinstallationswege durch.

## v2026.11.06.23.28.43 (2026-11-06) – LogBot und RIMPERIO werden eins

- **Ein System statt zwei.** Der Log-Server LogBot ist in RIMPERIO aufgegangen; alles,
  was LogBot kann, kann RIMPERIO. LogBot bleibt nutzbar, wird aber nicht weiterentwickelt.
- **Fernwartung (RMM)** als eigener Bereich: Rechner, Befehle, Skript-Bibliothek, Checks,
  Patches, Rechner-Alarme, Dashboard-Kacheln. Ein Gerät ist eine Zeile für Logs *und*
  Fernwartung. Anmeldung der Agents über die vorhandenen Zugangsschlüssel/Einladungen.
- **Meldungen** für Rechner (offline, Schwelle, Check, Updates) über Mail/Telegram/n8n.
- **Sicherung** mit eigenem Bereich „Fernwartung (RMM)“.
- **HTTPS gleich bei der Installation:** Assistent und Installer fragen die Domain ab,
  direkt per `--domain`, `--tls`, `--email`. Hinweise nennen `sudo docker compose`.
- **Aufgeräumtes Repository:** `server/` (Backend, Oberfläche, Syslog, Caddy, DB),
  `agent/` (RMM-Agent, Installer, Log-Agents), `docs/`. Marke in Gold/Nachtblau.

## v2026.10.18.22.00.00 (2026-10-18)

- **Hochgeladenes Zertifikat wurde nicht genutzt.** „Zertifikat speichern“
  meldete Erfolg, Caddy lieferte aber weiter das alte aus: Die neue Datei heißt
  wieder `custom.crt`, die Konfiguration blieb gleich — und bei gleicher
  Konfiguration überspringt Caddy das Neuladen. Caddy wird jetzt immer neu
  geladen; ist der Modus „Eigenes Zertifikat“ aktiv, direkt nach dem Hochladen.
- **Zertifikat und Key werden vor dem Speichern geprüft:** ungültig,
  vertauscht/nicht zusammengehörig oder passwortgeschützt gibt eine klare
  Fehlermeldung. Die Erfolgsmeldung nennt das Ablaufdatum.

## v2026.10.11.21.00.00 (2026-10-11)

- **„Auf Updates prüfen“ sah ein frisch veröffentlichtes Release nicht.** Die
  Release-Liste lag 15 Minuten im Zwischenspeicher, der Knopf fragte nur den
  Commit neu ab — beim Kanal „Stabil“ blieb der alte Stand stehen. Der Knopf holt
  jetzt auch die Release-Liste frisch. Der automatische Beobachter (alle 120 s)
  lässt sie bewusst im Zwischenspeicher, sonst wäre das GitHub-Limit für anonyme
  Abfragen (60/h) allein durch ihn verbraucht; er sieht neue Releases also nach
  spätestens 15 Minuten.

## v2026.10.11.20.00.00 (2026-10-11)

Die restlichen Funde aus der Code-Prüfung nach dem Ausfall vom 10.10. — alles
dieselbe Fehlerklasse: Dinge, die still verloren gehen oder still wachsen.

- **Windows-Agent verlor Ereignisse.** Er holte je Kanal die *neuesten* 100 und
  filterte nach Zeit — kamen zwischen zwei Durchläufen mehr, waren die älteren
  weg. Ein gescheitertes Senden verwarf das Paket. Jetzt liest er lückenlos ab
  einer gemerkten Position je Kanal (RecordId, gespeichert in `positions.json`,
  übersteht Neustarts), die erst nach dem erfolgreichen Senden vorrückt; wachsende
  Pause nach Fehlern, `Retry-After` wird beachtet, dauerhaft abgelehnte Pakete
  blockieren nichts. Zeitstempel und Event-ID gehen mit (Duplikat-Erkennung).
  Auf einem Windows-Rechner getestet: 450 von 450 Ereignissen trotz simuliertem
  Serverausfall, nichts doppelt. Die Aufgabenplanung beendete den Agent nach 365
  Tagen und gab nach drei Abstürzen auf — beides behoben.
- **Ingest-Limit pro Agent statt pro IP.** Hinter NAT teilten sich alle Agents ein
  Limit und bekamen gemeinsam 429.
- **Update-Skript:** kein Datenbank-Abzug mehr, wenn er nicht auf die Platte passt
  (er hätte sie vollgeschrieben); alte Sicherungen werden auch nach Fehlschlägen
  aufgeräumt — vorher häufte jeder gescheiterte Versuch einen vollen Abzug an.
- **Aufbewahrung je Gerät** löscht häppchenweise statt mit einem riesigen DELETE.
- **Abgewiesene Lieferungen** (zurückgezogener Schlüssel) schreiben höchstens alle
  10 Minuten einen Tagebucheintrag statt alle 5 Sekunden.
- **Syslog:** höchstens 5.000 UDP-Meldungen gleichzeitig in Arbeit (vorher ohne
  Grenze, wenn die Datenbank langsam war); Geräte-Zwischenspeicher wird ausgedünnt.
- **Zusatzdienste** (n8n, Open WebUI, Postfix, Portainer, Tugtainer) haben jetzt
  auch eine Log-Obergrenze.

> **Windows-Agents:** Installer einfach erneut ausführen. Beim ersten Start beginnt
> jeder Kanal „ab jetzt“ — es gibt keine Flut alter Ereignisse.

## v2026.10.11.00.15.00 (2026-10-11)

- **Konsole: Rechtsklick bot nur „Kopieren“.** Das unsichtbare Eingabefeld wurde über
  Vue unter den Mauszeiger geschoben — das kam erst nach dem Rechtsklick-Menü an,
  der Browser sah nur Text. Jetzt wird es sofort direkt am Element verschoben (wie
  xterm.js): über HTTP zeigt das Browsermenü „Einfügen“, über HTTPS fügt der
  Rechtsklick direkt ein. Lehnt man die Zwischenablage-Freigabe ab, kommt danach das
  Browsermenü statt nichts.

## v2026.10.10.23.45.00 (2026-10-10)

- **Konsole: Einfügen mit Strg+V und Rechtsklick.** Der Bildschirm war ein `div` —
  dort löst der Browser weder bei Strg+V ein Einfügen aus noch bietet er im
  Rechtsklick-Menü „Einfügen“ an. Die Tastatur läuft jetzt über ein unsichtbares
  Eingabefeld (wie bei xterm.js). Rechtsklick fügt direkt ein wie in PuTTY; über
  HTTP, wo der Browser die Zwischenablage nicht direkt herausgibt, erscheint das
  normale Menü mit „Einfügen“. Dazu Umschalt+Einfg, Strg+Umschalt+C und
  Handy-Tastaturen.
- Hinweis unter der Konsole: LogBot-Updates nicht dort starten — das Update baut den
  Container neu, über den die Konsole läuft.

## v2026.10.10.23.30.00 (2026-10-10)

- **Kanalauswahl verschwand beim zweiten Öffnen der Update-Seite.** Die Antwort
  aus dem Zwischenspeicher der Release-Liste enthielt die drei Kanäle nicht — übrig
  blieb nur „Übernehmen“, man kam nicht mehr von „Stabil“ weg. Behoben im Server;
  die Oberfläche kennt die Kanäle zusätzlich selbst und hakt den gespeicherten an,
  auch wenn GitHub gerade nicht antwortet.

## v2026.10.10.23.00.00 (2026-10-10)

Kleine Korrektur an der Update-Seite, gefunden beim ersten Test:

- **„Entspricht GitHub“ stimmte nicht immer.** Beim Kanal „Stabil“ wird gegen das
  neueste *Release* geprüft. Liegt auf `main` schon ein neuerer Stand ohne Release,
  stand dort trotzdem „aktuell“ — und als Quelle `…@main`, obwohl gegen das
  Release-Tag geprüft wurde. Jetzt steht dort „Geprüft gegen …@&lt;Tag&gt;“, und ein
  Hinweis nennt den neueren Stand auf `main` samt Weg dorthin.
- **Uhrzeiten passten scheinbar nicht zusammen.** Sicherungen heißen nach der
  Serverzeit (meist UTC), „Update vom“ zeigte die Zeit des Browsers — zwei Stunden
  auseinander. Die Sicherungsliste zeigt jetzt die Browserzeit (Name daneben),
  die Zeilen im Update-Protokoll tragen ihre Zeitzone.

## v2026.10.10.22.00.00 (2026-10-10)

Ein Release aus einem echten Ausfall. Am 10.10. reagierte LogBot „nicht mehr“:
Die Platte war zu 100 % voll, Postgres startete nicht mehr, und **seit dem 23.09.
war kein einziger Log gespeichert worden — ohne dass es jemand gemerkt hat.**
Die Oberfläche lud, `/api/health` meldete „healthy“. Ursache war eine
Endlosschleife im Linux-Agent, die einen Proxmox-Host 14 Millionen Zeilen am Tag
schicken ließ. Der rote Faden dieses Releases: **ein Log-Sammler darf nie still
stehen bleiben — und wenn doch, muss er es laut sagen.**

### Die Ursache: Wiederholschleifen

- **Linux-Agent schickte bei jedem Fehler alles noch einmal.** Scheiterte ein
  Paket mitten im Rückstand (Server kurz weg, „zu viele Anfragen“, ein abgelehntes
  Paket), rückte die Position nicht vor — beim nächsten Durchlauf ging der ganze
  Rückstand erneut raus, alle 5 s, für immer. Jetzt rückt die Position nach jedem
  angekommenen Paket vor, Fehler führen zu wachsender Wartezeit (5 s … 5 min),
  Rückstand wird gedrosselt nachgeholt, und ein dauerhaft abgelehntes Paket
  blockiert nicht mehr alles dahinter.
- **Der Agent schickt jetzt den echten Zeitstempel mit.** Der Server erkennt damit
  doppelt gelieferte Einträge und verwirft sie, und nachgeholte Logs landen zur
  richtigen Uhrzeit statt alle „jetzt“.
- **Server lehnt keine ganzen Pakete mehr wegen Kleinigkeiten ab:** zu lange
  Quellnamen werden gekürzt (vorher 422 für das ganze Paket), NUL-Zeichen
  entfernt (vorher 500), große Lieferungen in Stücken gespeichert (vorher 500 ab
  ~2.700 Einträgen). Gilt auch für ältere Agents, sofort.
- **Windows-Agent:** mehrzeilige Meldungen gingen fast alle verloren, Umlaute
  ließen den Server ganze Pakete ablehnen, und zwischen den Kanälen gingen
  Ereignisse durch die Lücke.

### Nie wieder unbemerkt

- **Benachrichtigungen per Mail, Telegram oder Webhook (n8n)** — neue Seite
  System → Benachrichtigungen. Gemeldet wird: Datenbank weg, Platte voll,
  keine neuen Logs mehr, ein Gerät flutet, ein Gerät verstummt, neues Update.
  Mit Entwarnung, sobald es wieder passt. **Funktioniert auch ohne Datenbank** —
  die Einstellungen liegen zusätzlich als Datei auf dem Server.
- **Ehrlicher Health-Check.** `/api/health` meldet jetzt `degraded` samt Grund,
  wenn die Datenbank fehlt oder nichts mehr ankommt. Neu: `/api/health/ready`
  für Uptime Kuma & Co. — 503, sobald LogBot nicht sammelt.
- **Die alten Mail-Haken „Benachrichtigen bei …“ hatten nie eine Wirkung** (es gab
  keinen Aufrufer). Ihre Einstellung wird übernommen.

### Die Platte darf den Server nicht mehr umbringen

- **Notreserve:** LogBot legt eine Platzhalter-Datei an (Standard 1 GB, höchstens
  5 % der Platte) und gibt sie bei 97 % frei — dann hat Postgres Luft zum Weiterlaufen
  und der Wächter zum Aufräumen. Vorher half nur Handarbeit per SSH.
- **Annahme-Stopp ab 95 %:** Agents bekommen „später nochmal“ und puffern bei
  sich, statt die Datenbank zu ersticken.
- **Die eingestellte Aufbewahrung gilt jetzt immer** — stündlich. Bisher wurde sie
  erst durchgesetzt, wenn die Platte schon zu 80 % voll war.
- **INFO/DEBUG dürfen früher altern** als Warnungen und Fehler (Einstellungen →
  Aufbewahrung). Gespeichert wird weiterhin alles.
- **Plattenwächter kürzt sanfter:** Zwischen 80 und 88 % halbierte er jede Minute
  weiter, bis nur noch 24 h übrig waren — auch wenn ganz andere Dateien die Platte
  füllten.
- **Docker-Protokolle haben eine Obergrenze** (5 × 10 MB je Container). Vorher wuchsen
  sie ohne Grenze — 1,3 GB beim Ausfall.

### Wiederholungen zusammenfassen statt wegwerfen

- Dieselbe Meldung mehrfach innerhalb einer Minute wird **eine Zeile mit Anzahl**
  („×5.000“ in der Logliste). Die Information bleibt vollständig, der Platz nicht.
  Gilt für HTTPS-Agents und Syslog; die FRITZ!Box ist ausgenommen.

### Updates: Konsole wie bei Proxmox

- Die Update-Seite hat jetzt ein Terminal: die fertige Befehlszeile steht da,
  **Enter** → Rückfrage `[J/n]` zur Sicherung → das Update läuft, und die Ausgabe
  vom Server läuft live mit. Das Update-Protokoll beginnt pro Lauf neu (vorher
  wuchs es endlos und die Live-Ansicht zeigte zuerst den alten Lauf).

### Weitere Fehler aus der Code-Prüfung

- Halb gebaute Indizes (abgebrochener Start) ließen jede Lieferung mit Zeitstempel
  scheitern — werden jetzt erkannt und neu gebaut.
- Mail-Benachrichtigungs-Schalter, Archivierungs-Verlauf und „Gerät stilllegen“
  zeigten „gespeichert“, speicherten aber nichts.
- Ein Syslog-Stapel scheiterte komplett an einer einzigen kaputten Meldung.
- Der Live-Kanal ins Browserfenster konnte unbemerkt abreißen.
- Ein Geräteschlüssel für das falsche Gerät bekam 500 statt 403.
- Das Systemtagebuch wurde bei häufigen Neustarts nie aufgeräumt.

> **Für bestehende Linux-Agents:** den Installations-Einzeiler einfach noch einmal
> ausführen. Er ersetzt das Agent-Skript, behält die Position und startet neu.

## v2026.10.08.22.00.00 (2026-10-08)

**Was im Netz hängt, findet und bindet sich selbst ein.**

- **Systeme im Netz** (*Überwachung → Systeme im Netz*). LogBot sucht das Netz
  ab — eigene Subnetze, eingetragene Bereiche und **subnetzübergreifend über
  Router** (SNMP: ARP-, Adress- und Routingtabelle). Jedes gefundene System
  wird mit den Geräten abgeglichen, die schon liefern, und für den Rest sagt
  LogBot, wie man es einbindet: HTTPS-Agent für Linux und Windows, Syslog für
  Netzwerkgeräte, Drucker und NAS, der n8n-Sammler für die FRITZ!Box.
  Smartphones werden als „nicht einbindbar“ erkannt. Gesucht wird automatisch
  (einmal nach dem Start, danach täglich) oder auf Knopfdruck.
- **Linux per SSH selbst einbinden.** Fingerabdruck bestätigen, Benutzer und
  Passwort eingeben — den Rest macht der Server: verbinden (normaler Benutzer
  mit sudo, nicht root), prüfen, Installer über dieselbe SSH-Verbindung
  übertragen und ausführen, warten bis Logs kommen. Die Zugangsdaten gelten nur
  für den einen Vorgang und werden danach verworfen; nichts davon landet in der
  Datenbank oder im Tagebuch.
- **Installer vom Server.** Der Einzeiler funktioniert auch ohne GitHub-Zugang:
  erst GitHub, sonst dieser LogBot-Server.

Nur Administratoren. Jeder Suchlauf und jedes Einbinden steht im Systemtagebuch
(neuer Bereich „Netzwerksuche“). Im gehärteten Betrieb bleibt die Suche auf
eingetragene Bereiche und Router beschränkt.

---

## v2026.09.23.10.00.00 (2026-09-23)

Ein großes Release. Der rote Faden: **es soll auf diesem Server nichts mehr
passieren, das hinterher niemand nachvollziehen kann** — und nichts mehr
stillschweigend schiefgehen.

### Sicherheit

- **Agent-Schlüssel waren für jedes angemeldete Konto im Klartext lesbar.** Das
  war eine echte Lücke: ein Konto mit reinen Leserechten auf die Logs kam an den
  Generalschlüssel. Die Schlüsselverwaltung ist jetzt Administratoren
  vorbehalten.
- **Jedes Gerät bekommt einen eigenen Schlüssel.** Bisher lag auf jedem Rechner
  derselbe. Wer einen aufmachte, hatte den Schlüssel für alle — und konnte im
  Namen jedes beliebigen Geräts Logzeilen erfinden oder Geräte samt Logs
  löschen. Die Agent-Installer holen sich beim Einrichten ihren eigenen.
- **Kein Schlüssel liegt mehr im Klartext in der Datenbank.** Nur noch ein
  SHA-256-Abdruck; angezeigt wird der Schlüssel genau einmal nach dem Erzeugen.
  Bestehende Schlüssel funktionieren unverändert weiter und lassen sich mit
  einem Klick überführen.
- **Der Generalschlüssel bleibt** — für Sammler wie n8n und für den Notfall —,
  ist aber eingrenzbar auf Absenderbereiche, mit Ablaufdatum versehbar, und
  jede Benutzung wie jeder Fehlversuch steht im Systemtagebuch.
- **Anmeldung über Microsoft 365** (OpenID Connect). Ohne Zusatzkosten: SAML für
  eine eigene Anwendung verlangt bei Microsoft einen kostenpflichtigen
  Entra-Plan, eine OIDC-App-Registrierung ist in jedem Tarif enthalten. Andere
  Anbieter (Keycloak, Authentik, Google Workspace, Okta) gehen genauso.

### Behoben

- **Die Aufräum-Automatik versagte genau ab 95 % — also dann, wenn man sie
  braucht.** Ursache: Sie rief bei 90 % `VACUUM FULL`. Das schreibt die Tabelle
  komplett neu und braucht dafür noch einmal so viel freien Platz, wie sie groß
  ist. Bei 90 % Belegung ist der nicht da; der Lauf brach ab oder trieb die
  Belegung über 95 %, und ab dort half nur noch „alle Logs weg“. Dazu kam der
  erste Blick auf die Platte erst fünf Minuten nach dem Start.

  Der Plattenwächter ist neu geschrieben: sieht im Minutentakt nach und sofort
  nach dem Start, rechnet wie `df` statt zu optimistisch, fängt ab 80 % an,
  löscht in Häppchen statt in einer Riesentransaktion, und `VACUUM FULL` läuft
  nur noch, wenn der Platz dafür wirklich reicht. **Ein automatisches „alles
  weg“ gibt es nicht mehr:** die letzten 24 Stunden bleiben immer stehen.

### Neu

- **Systemtagebuch.** Jeder Eingriff steht dort: Update, Sicherung,
  Aufräumlauf, Container-Aktion, Terminal-Sitzung, Anmeldung und abgewiesene
  Anmeldung, geänderte Einstellung, erzeugter Schlüssel. Eigene Tabelle, damit
  ein Aufräumlauf die eigene Spur nicht mitnimmt. Läuft live mit.
- **Live-Ausgabe beim Update.** Ein Fortschrittsbalken sagt „43 %“ — er sagt
  nicht, woran es hängt. Jetzt läuft mit, was das Wartungsskript auf dem Server
  tatsächlich ausgibt.
- **Container-Übersicht.** Für jeden Container steht da, *wie* er aktualisiert
  wird: LogBot-eigen (aus dem Quellcode) oder fremdes Image. Die Prüfung fragt
  die Registry direkt, ohne Zusatzdienst; eingespielt wird auf Klick.
- **Konsole im Browser**, wie in Proxmox VE — eine echte Shell auf dem Server,
  ab Werk verfügbar und lückenlos protokolliert.
- **Lesbare Logs.** Der Anzeige-Parser wirkt jetzt auch in der Liste: statt der
  Rohzeile ein Satz plus die wichtigsten Angaben als Abzeichen. Die Rohzeile
  bleibt darunter stehen.
- **Open WebUI als KI-Anbieter.** Mit einem lokalen Modell (Ollama) dahinter
  verlässt bei der Auswertung keine Logzeile den Server.
- **Speicherplatz-Seite** mit Belegung, Schwellen und einem Bericht darüber, was
  beim Aufräumen getan wurde — und was bewusst nicht.
- **Über LogBot & FAQ**: Herkunft, Lizenz, Verweise ins Repository, und wie man
  prüft, dass hier wirklich das läuft, was auf GitHub steht.

### Geändert

- **Die Container heißen jetzt so, dass man ihnen ansieht, wem sie gehören.**
  `logbot-app-*` wird aus diesem Quellcode gebaut (Update über System →
  Updates), `logbot-ext-*` sind fremde Images wie PostgreSQL und Caddy (Update
  über System → Container). Vorher hieß alles `logbot-…`, und damit sah es so
  aus, als gehörte PostgreSQL zu LogBot. Alte Namen bleiben im Docker-Netz als
  Alias erreichbar.
- **Menüstruktur nach Fragen statt nach Technik** — fünf Bereiche, sauber
  verschachtelt, jeder mit einer klaren Zuständigkeit.
- Die Fußzeile sagt nicht mehr „All rights reserved“. Bei einer MIT-Lizenz sind
  die Rechte eingeräumt, nicht vorbehalten.

### Entfernt

- **Watchtower.** Es hat Container eigenmächtig ausgetauscht — nachts, ohne
  Ansage, hinterher schwer zuzuordnen. **Tugtainer** nimmt seinen Platz ein und
  macht nur eines: nachsehen und melden. Der Docker-Socket ist dort nur lesend
  eingehängt, es *kann* also gar nichts austauschen.

---

## v2026.09.15.20.30.00 (2026-09-15)

Erstes Release seit `v2026.09.10.20.00.00`. Es enthält auch die Stände
`2026.09.12.12.00.00` und `2026.09.15.20.00.00` (unten), die nicht einzeln
veröffentlicht wurden.

### Geändert

- **Doku zum Kopieren gebaut.** In allen READMEs steht jeder Befehl in einem
  eigenen Codeblock, die Erklärung als Text darüber. Der Kopier-Knopf nimmt damit
  immer genau einen lauffähigen Befehl mit, ohne Kommentare. `.env`- und
  rsyslog-Ausschnitte enthalten nur die einzutragenden Zeilen, die Liste der
  Log-Endpunkte in der API-Doku ist eine Tabelle.
- **Agents deinstallieren als Einzeiler.** Die Agents-README beginnt den Abschnitt
  mit den fertigen Befehlen für Linux und Windows („komplett“ oder „nur hier“)
  und einer Tabelle, was jeweils entfernt wird. Die Technik der Zuordnung auf dem
  Server ist eingeklappt.

### Aus 2026.09.12.12.00.00

- **`--ref` im Installer:** `install.sh` holt ein bestimmtes Release, Tag oder
  Commit, beim Installieren wie beim Aktualisieren. Vorher verwarf der Installer
  den Schalter und aktualisierte trotzdem auf den neuesten Stand. Die Update-Seite
  gibt genau diesen Einzeiler aus.
- `install.sh` setzt `safe.directory` vor Git-Zugriffen. Sonst bricht `git pull`
  als root mit „dubious ownership“ ab.
- README und `docs/updates` mit allen Update-Einzeilern an einem Ort.

## v2026.09.15.20.00.00 (2026-09-15)

### Neu

- **Setup-Assistent** für Linux: `curl -sSL …/setup.sh | sudo bash`. Ein Menü für Server
  und Linux-Agent (installieren, aktualisieren, testen, deinstallieren, komplett
  entfernen) plus Systemprüfung. Alle Optionen werden abgefragt, und vor dem Start
  steht der passende direkte Einzeiler.
- README: **Deinstallieren** als eigener Abschnitt, mit einer Tabelle, was bleibt und was
  gelöscht wird, für Server, Linux- und Windows-Agent.
- Linux-Agent: `--proto udp|tcp` für den Syslog-Modus.

### Behoben

- **Linux-Agent erschien als „Windows-Agent“ mit einer Docker-IP wie `172.18.0.3`.**
  Die IP gehörte zu Caddy: Das Backend nahm die Adresse des Proxys statt der des
  Geräts. Der Typ fiel mangels Angabe auf „Windows“ zurück. Der Server nimmt jetzt
  die echte Absender-IP. Die Agents melden Geräteart und eigene IP selbst, das
  funktioniert auch hinter NPM. Schon vorhandene falsche Karten korrigiert der
  Server beim nächsten Eingang von selbst.

### Sicherheit

- Login- und Webhook-Rate-Limits zählten für alle Nutzer gemeinsam (alle kamen
  „von Caddy“). Jetzt zählen sie pro Client.

## v2026.09.09.22.00.00 (2026-09-09)

### Neu

- **Sicherung und Wiederherstellung** unter *System → Sicherung*. Sicherungen sind
  ZIP-Dateien, granular nach sechs Bereichen (Einstellungen, Erscheinungsbild,
  Benutzer, Geräte, Webhooks, Logdaten) — beim Sichern wie beim Zurückspielen.
  Optional mit Passwort verschlüsselt (AES-256-GCM, PBKDF2). Das Manifest bleibt
  dabei immer lesbar, damit die **Versionsprüfung vor** der Passwortabfrage läuft:
  eine Sicherung, die neuer ist als der Server, wird abgewiesen. Herunterladen,
  hochladen und auf einem anderen Server einspielen inbegriffen.
- **Sicherungsfrage vor jedem Systemeingriff.** Update, Rückfall, Zurückspielen und
  das Zu- oder Abschalten eines Zusatzdienstes laufen durch denselben Dialog:
  vorher sichern — ja oder nein? Die Frage hängt am Endpunkt, nicht an der
  Oberfläche: ohne beantwortete Entscheidung antwortet der Server mit HTTP 400.
  Scheitert die Sicherung, läuft der Eingriff gar nicht erst an.
- **Sofortmeldung bei neuem Stand.** Der Server sieht selbst alle zwei Minuten bei
  GitHub nach und meldet einen neuen Stand per Server-Sent Events in jedes offene
  Fenster — ohne Neuladen. Wer den Server aus dem Internet erreichbar hat, trägt
  zusätzlich einen **GitHub-Webhook** ein (HMAC-signiert); dann kommt die Meldung
  im Moment des Pushes.
- **Release-Auswahl.** Drei Kanäle: *Stabil* (letztes Release), *Aktuell* (Kopf des
  Zweiges) und *Festgelegt* (ein bestimmtes Release, Tag oder Commit). Das
  Wartungsskript kennt dafür `--ref`.
- **KI-Auswertung** unter *System → KI-Auswertung*, mit vier Wegen: aus (Vorgabe),
  Claude direkt, ChatGPT direkt, n8n extern per Webhook oder n8n als Container
  daneben. Vorher zeigt eine Vorschau genau, was den Server verlassen würde.
  Standardmäßig dürfen nur Administratoren fragen.
- **Zusatzdienste** unter *System → Zusatzdienste*: Portainer, Watchtower, n8n und
  Postfix, je einzeln zuschaltbar (`deploy/optional.yml`, Compose-Profile). Die
  Zugangsdaten sind dort für Administratoren jederzeit einsehbar — ein Passwort,
  das man nur beim Installieren einmal sieht, ist zwei Wochen später verloren.
- **Mailversand** unter *System → Mail*. Die gesamte Postfix-Konfiguration entsteht
  im Browser; das Backend schreibt daraus `data/postfix/settings.env`. Wahlweise
  über den mitgelieferten Container (mit Smarthost) oder direkt an einen
  vorhandenen Mailserver. Mit Probemail und Benachrichtigungen je Ereignis.
- **Terminal im Browser** unter *System → Terminal*: eine Root-Shell auf dem Server,
  über WebSocket. Bewusst standardmäßig **aus** (`LOGBOT_WEBSHELL=true`), nur für
  Administratoren, mit Sitzungsgrenze, Leerlauf-Abbruch und Protokollierung.
- **Sprachumschaltung** (Deutsch / English) unten im Seitenmenü. Gilt sofort, wird
  im Browser gemerkt. Fehlt eine Übersetzung, greift Deutsch.
- **Anzeige-Parser für Rohzeilen** (`backend/app/logparse.py`): macht aus RFC 5424 und
  3164, UniFi, Cisco IOS, `key=value` (Fortinet, Netfilter), JSON und journald eine
  lesbare Zusammenfassung samt benannten Feldern und Abzeichen. Die Rohzeile bleibt
  unverändert daneben stehen; die Datenbank wird nie angefasst.
- **Eigene Schnittstelle für die App** unter `/api/app`: Blättern per Cursor statt
  Seitenzahl, Nachlaufen per `since_id`, kompakte Antworten ohne Rohzeilen und
  lesbar aufbereitete Logzeilen. `bootstrap` liefert alles für den Start in einem
  Aufruf und meldet `api_level` samt `capabilities`.
- **Systemprüfung vor der Installation** (`install/preflight.sh`): Architektur,
  Kernel, RAM, Platte, Kerne, Docker, Ports, DNS, Uhrzeit — gerechnet gegen die
  Auswahl an Zusatzdiensten. Dreistufige Antwort: passt / wird knapp / geht nicht.
- **Feature-Auswahl im Installer**: `--with portainer,watchtower`, `--no-addons`,
  `--skip-preflight`. Im manuellen Modus als Menü.
- **Windows-Agent als Einzeiler**: `install-windows.ps1` nimmt jetzt Parameter
  (`-Action`, `-Fqdn`, `-Token`, `-Mode`, `-Yes`, `-PurgeServer`) und läuft ohne
  Menü durch.

### Geändert

- **Seitenmenü vollständig links.** Die Einstellungen haben ihre Unterpunkte jetzt
  im linken Baum statt als Reiterleiste rechts im Inhalt — drei Ebenen: Bereich,
  Eintrag, Unterpunkt. Alte Adressen wie `/settings/ldap` funktionieren weiter.
- **Einklappen klappt wirklich ein.** Vorher blieben Text und Unterpunkte stehen,
  weil nur einzelne Elemente ausgeblendet wurden; jetzt schaltet die Leiste auf
  reine Icons um. Der Pfeil ist immer sichtbar und zeigt in die Richtung, in die
  es geht.
- **Repository aufgeräumt.** Compose-Varianten nach `deploy/`, der n8n-Ablauf nach
  `n8n/telegram-chat-flow.json`, die Dokumentation nach `docs/`. Jedes Verzeichnis
  hat eine eigene README; die Haupt-README beschreibt nur noch, was LogBot ist und
  kann — ohne Version und ohne Changelog.
- **Release-Verlauf aus der Haupt-README** hierher verschoben.
- Das **LogBot-Zeichen** aus der Android-App ist jetzt Standard-Favicon und
  Kopfbild der README.

### Behoben

- **Agent-Installer blieb an Rückfragen stehen.** `ask` wartete unbegrenzt — über
  eine Pipe, per SSH ohne Terminal oder aus einem Automatismus heraus blieb das
  Skript an der ersten Frage hängen. Jetzt: 60 s Zeitlimit
  (`LOGBOT_ASK_TIMEOUT`), ohne Terminal wird gar nicht erst gefragt.
- **Deinstallation des Agents hing.** `systemctl stop` bekommt jetzt 20 s, danach
  wird der Dienst abgeschossen; der Aufruf an den Server hat ein Zeitlimit von
  20 s statt gar keines. Beim Abmelden wird nur noch gefragt, was wirklich fehlt.
- **Aufräumen auf dem Server traf womöglich den Falschen.** Der Agent merkt sich
  jetzt die Gerätenummer, die der Server beim ersten Senden zurückmeldet
  (`agent_id` in der Ingest-Antwort), und nennt sie beim Deinstallieren. Zusätzlich
  räumt `all_for_hostname` alle weiteren Einträge desselben Hostnamens ab — nach
  einem IP-Wechsel blieben sonst Karteileichen samt Logs liegen.
- **Zurückspielen scheiterte an Zeitstempeln.** In JSON gibt es keinen
  Datumstyp; der Treiber verlangte beim Einfügen aber echte `datetime`-Objekte.
  Jeder Wert wird jetzt als Text übergeben und per doppeltem `CAST` von PostgreSQL
  selbst umgewandelt. ID-Zähler werden nach dem Einspielen nachgezogen.

---

## v2026.08.14.14.00.00 (2026-08-14)
- FIX: **Systemzustand zeigte die Datenbank rot, obwohl sie verbunden war.** Die vier Kacheln teilten sich eine Farbregel, die für Auslastung gedacht ist (ab 80 % rot) — die Datenbank-Kachel setzte bei „verbunden" aber 100 als vollen Balken. Reiner Anzeigefehler, der Zustand war immer korrekt. Jede Kachel bringt ihre Farbe jetzt selbst mit; die Datenbank steht auf grün/„Verbunden" bzw. rot/„Nicht erreichbar".

## v2026.08.14.12.00.00 (2026-08-14)
- **Systemcheck** unter *System → Systemzustand*: 24 Prüfungen in fünf Bereichen (Kern, Dienste, Sicherheit, Betrieb, Netz & Updates) auf einen Knopfdruck. Zu jedem Fund steht, was nicht geht, woran das gemessen wurde und was zu tun ist — angezeigt werden zuerst nur die Auffälligkeiten.
- **Patchmanagement** unter *System → Updates*: vergleicht den installierten Stand mit GitHub, spielt das Update ein und kann auf eine vorherige Sicherung zurückfallen. Vor jedem Eingriff steht eine Rückfrage, die auf möglichen Datenverlust hinweist; die Datenbank lässt sich vorher sichern. Schlägt das Update fehl, fährt das System **selbsttätig** auf den alten Stand zurück. Als Kommandozeilen-Weg bleibt der Einzeiler `curl -sSL … | sudo bash -s -- update -y` — ein Update von Hand mit `docker compose build` ist nicht mehr nötig.
- **Linkes Menü aufgeräumt**: sichtbar sind nur noch *Überwachung*, *Verwaltung* und *System*; die Unterpunkte klappen bei Bedarf auf.
- **System entwirrt**: *Verzeichnis (LDAP)*, *Archivierung*, *Erscheinungsbild* und *Anmeldesicherheit* sind keine eigenen Menüpunkte mehr, sondern Reiter der Einstellungen. Alte Links wie `/settings/ldap` funktionieren weiter.
- ENTFERNT: Impressum, Datenschutzerklärung und Cookie-Hinweis. LogBot ist ein internes Werkzeug, keine Website.

## v2026.08.02.20.00.00 (2026-08-02)
- FIX: **Backend startete nicht, alles antwortete mit HTTP 502** (Oberfläche, Login und Agenten-Ingest). `backend/app/branding.py` lag als Windows-1252 statt UTF-8 vor — ein einzelnes Byte statt „ü". Python liest Quelldateien immer als UTF-8 und brach beim Import ab. Datei zurück auf UTF-8 gebracht; alle übrigen Dateien wurden byteweise geprüft.

## v2026.08.02.18.00.00 (2026-08-02)
- **Anmeldung mit Passkey** (Windows Hello, Face ID, Fingerabdruck, Sicherheitsschlüssel). Einrichten unter *System → Anmeldesicherheit*, anmelden über den Knopf auf der Login-Seite. Der geheime Teil bleibt auf dem Gerät, die Signatur gilt nur für diese Adresse — eine nachgebaute Anmeldeseite bekommt nichts Verwertbares. Voraussetzung: HTTPS mit gültigem Zertifikat.
- SICHERHEIT: **PostgreSQL war auf allen Netzwerkschnittstellen erreichbar** — der Port ist jetzt auf `127.0.0.1` beschränkt (`DB_BIND=0.0.0.0` hebt das bewusst wieder auf).
- SICHERHEIT: Neues **`docker-compose.hardened.yml`** nimmt dem Backend die weitreichenden Container-Rechte (`privileged`, `pid: host`, `SYS_BOOT`). Sie existieren nur für den Neustart-Knopf und die DNS-Übernahme, heben aber die Trennung zwischen Container und Server praktisch auf. Start: `docker compose -f docker-compose.yml -f docker-compose.hardened.yml up -d`.
- PERFORMANCE: Die Systemzustand-Seite zählt die Logzeilen nicht mehr einzeln durch, sondern nimmt die Schätzung der Datenbank.

## v2026.08.02.16.00.00 (2026-08-02)
- **Externe Datenbank:** LogBot kann die Daten auf einem eigenen Datenbankserver ablegen und selbst nur noch als Anwendung laufen. Konfiguration über `DATABASE_URL` (oder `DB_HOST`/`DB_PORT`) und `DB_SSLMODE` in der `.env`, Start mit `docker compose -f docker-compose.yml -f docker-compose.external-db.yml up -d`. Der mitgelieferte Postgres-Container bleibt dabei stehen, das Volume unangetastet — der Rückweg ist offen. Unter *Systemzustand* steht, welche Datenbank tatsächlich aktiv ist und ob die Verbindung verschlüsselt läuft.
- **Anmeldung über LDAP / Active Directory** (optional, unter *System → Verzeichnis*): Schlägt die lokale Anmeldung fehl, wird zusätzlich das Verzeichnis gefragt — lokale Konten bleiben unberührt. Gruppen lassen sich auf Rollen abbilden, eine Pflichtgruppe kann den Zugang begrenzen, neue Benutzer werden auf Wunsch beim ersten Anmelden angelegt. Ein Testfeld spielt eine echte Anmeldung durch und zeigt Gruppen und Rolle.
- **Archivierung alter Logs** (unter *System → Archivierung*): Logs ab einem einstellbaren Alter werden gepackt auf **SFTP, FTPS, FTP, SMB** oder in einen eingebundenen Ordner geschrieben — täglich zur festgelegten Stunde oder auf Knopfdruck, auf Wunsch mit anschließendem Löschen in der Datenbank. Mit Verbindungstest und Historie der letzten Läufe.

## v2026.08.02.14.00.00 (2026-08-02)
- **Oberfläche neu gestaltet.** Neues Design-System (Farb-Tokens, Karten, Knöpfe, Formularfelder, Abzeichen, Tabellen) — die Zustandsfarben leiten sich aus der Markenfarbe ab, eine im Branding geänderte Primärfarbe zieht überall mit. Dunkles Schema kontrastreicher, helles ruhiger.
- **Seitenmenü** mit gruppierter Navigation (Überwachung / Verwaltung / System), eigenen Icons statt Emoji und klar erkennbarem aktivem Eintrag — auch im angedockten Zustand. Darüber eine Kopfleiste mit dem Titel der aktuellen Seite.
- **Anmeldung** zweispaltig mit Markenseite; **Dashboard** mit Kennzahl-Kacheln, die in die passend gefilterte Log-Ansicht führen, plus Verteilung nach Schweregrad und aktivsten Quellen; **Geräte** als Karten mit Statuspunkt.
- SICHERHEIT: **Branding-Endpunkte waren ohne Anmeldung beschreibbar** — inklusive `custom_css`, das jedem Besucher ausgeliefert wird. Jetzt nur noch für Admins. Ebenfalls behoben: Pfad-Ausbruch beim Asset-Abruf und Uploads ohne Größenlimit.
- FIX: Zoom auf Mobilgeräten war gesperrt; weißes Aufblitzen beim Start; Tastatur-Fokus jetzt durchgängig sichtbar.
- PERFORMANCE: Der globale CSS-Übergang galt für jedes Element im Dokument und bremste lange Loglisten — gilt jetzt nur noch für die Bausteine, die beim Theme-Wechsel wirklich umfärben.

## v2026.07.31.23.30.00 (2026-07-31)
- **FRITZ!Box-Logs anbindbar:** `POST /api/agents/ingest` nimmt jetzt Lieferungen von Sammlern (z. B. n8n) an — `ip_address`, `device_type` und pro Eintrag `timestamp`/`event_id`/`group`/`facility`. Das gemeldete Gerät erscheint mit eigener IP und eigenem Namen in der Geräteliste statt unter der IP des Sammlers. Paketgröße 50 → 1000.
- **Keine doppelten Logs mehr:** Einträge mit eigenem Zeitstempel bekommen einen `dedup_key`; wiederholte Lieferungen derselben Ereignisse werden verworfen (`ON CONFLICT DO NOTHING`). Die Antwort meldet `accepted` und `duplicates`. Bestands-Datenbanken bekommen Spalte + Index beim Start automatisch.
- **Einstufung von FRITZ!Box-Ereignissen** (`backend/app/fritzbox.py`): die Box liefert keinen Schweregrad — bekannte Ereignis-IDs werden über eine Tabelle eingestuft, unbekannte über Stichwörter. Die Dienstnamen (`fritzbox-net`, `-wlan`, `-sys`, `-auth`, `-audit`) zählen zu den vorhandenen Logtyp-Kategorien.
- **UI:** Geräteart „FRITZ!Box" mit Klarnamen in Geräteliste, Geräte-Ansicht und Log-Filter.

## v2026.07.31.23.00.00 (2026-07-31)
- **Reverse Proxy:** Port 80 bleibt in jeder Konfiguration ein vollwertiger Zugang (kein Zwangs-Redirect mehr) – IP und FQDN funktionieren parallel auf 80 und 443. Konfiguration wird vor dem Anwenden geprüft, bei Fehler automatischer Rollback. Neu: selbstsigniertes HTTPS (interne CA), zusätzliche HTTPS-Adressen, „Zurück auf HTTP" und Notausstieg `CADDY_FORCE_HTTP=true`. FIX: manuelle Änderungen im Caddyfile-Editor wurden verworfen.
- **Logs:** Filter nach **Logtypen** – Schweregrad-Gruppen, Kategorie (Auth, Kernel, Netzwerk, Firewall, Container, Cron, Mail, System, Audit), Syslog-Facility und Geräteart. Filter stehen in der URL und gelten auch für den Export.
- **Log-Ansicht pro Gerät** unter `/devices/<hostname>` mit Steckbrief; erreichbar per Klick auf Agent-Karte, Dashboard- oder Listen-Hostname.
- **UI:** Seitenmenü lässt sich zur Icon-Leiste einklappen (Zustand wird gemerkt); Hinweisbalken bei unverschlüsselter Verbindung.
- **Installation:** `install.sh` als One-Liner (`curl … | sudo bash`) mit `install`/`update`/`uninstall`/`uninstall-purge`. FIX: bestehende `.env` wird nicht mehr überschrieben (das neue DB-Passwort passte nicht zum vorhandenen Postgres-Volume).
- **Aufräumen:** `portainer-agent` ist nicht mehr Teil des Stacks (mountete den Docker-Socket = Root-Zugriff auf den Host).
- FIX: CSV-/JSON-Export der Logs funktionierte nicht – der Endpoint `/api/logs/export` fehlte im Backend.

## v2026.07.18.18.30.00 (2026-07-18)
- FIX: **Linux-Installer ignorierte Tastatureingabe beim One-Liner.** Statt 5-s-Timeout pro Abfrage jetzt **ein** Countdown am Start: Taste drücken = manueller Modus (alle Werte werden blockierend abgefragt), sonst automatischer Ablauf. Details: [agents.md](agents.md).

## v2026.07.18.16.00.00 (2026-07-18)
- NEU: **Linux-Agent One-Liner-Installation** (`curl … | sudo bash`), teilautomatisch (5 s-Timeout je Abfrage), **Standard = HTTPS** (verschlüsselt + Token, DNS/FQDN, auch übers Internet). FQDN/Token via Parameter, Env-Variable oder Platzhalter. Alle Agent-Daten unter `/opt/logbot-agent/*`. Details: [agents/README.md](../../agent/logship/README.md).
- FIX: Linux-Installer Deinstallation/Menü (fehlerhafte Umlaut-Ausgaben, kaputte awk-MAC-Regex); Uninstall räumt Syslog- **und** HTTPS-Modus auf.
- BACKEND: Ingest setzt `device_type` dynamisch aus dem Agent-Token (`linux` → Linux-Agent). UI: Gerätetyp „Linux-Agent" ergänzt.

## v2026.05.30.18.02.35 (2026-05-30)
- UI: Benutzer-Bearbeiten-Modal scrollbar mit fixiertem Header & Footer (max. 90 % Viewport-Höhe) – verhindert dass MFA + App-QR den Bildschirm sprengen.

## v2026.05.30.17.22.26 (2026-05-30)
- NEU: MFA / 2FA via TOTP (Backend-Teil) – kompatibel mit allen gängigen Authenticator-Apps (Google Authenticator, Authy, 1Password, Aegis, Bitwarden, …)
  - Endpoints `/api/auth/mfa/setup`, `/verify`, `/disable`, `/status`, `/backup-codes/regenerate`
  - 10 Einmal-Backup-Codes (bcrypt-gehasht)
  - Zwei-Stufen-Login: `/api/auth/login` liefert bei aktivem MFA ein `mfa_token`, `POST /api/auth/login/mfa` tauscht es gegen Access-Token
  - Lockout: 10 Falschversuche → 15 Min Sperre
  - Admin-Notfall-Reset: `POST /api/users/{id}/mfa/reset`
  - Schema-Migrationen laufen automatisch beim Start

## v2026.05.13.20.58.33 (2026-05-13)
- NEU: MIT-Lizenz hinzugefügt
- DOCS: GitHub Badges in README (Stars, Forks, Issues, letzter Commit, Release)

## v2026.04.17.15.17.18 (2026-04-17)
- FIX: QR-Code App-Login Timezone-Bug (Countdown zeigte sofort "Abgelaufen")
- FIX: SITE_URL wird jetzt korrekt an Backend-Container weitergegeben (docker-compose)
- UI: App-Login QR-Code in Benutzer-Edit-Modal integriert (statt eigenem Nav-Tab)
- DOCS: SITE_URL in .env.example dokumentiert

## v2026.03.31.17.26.46 (2026-03-31)
- Version-Bump Settings-View + Backend-App-Version auf 2026.04.02.16.32.39.

## v2026.03.31.10.48.35 (2026-03-31)
- NEU: Agent-Decommission/Purge Endpoint + Installer-Option „Server + Logs entfernen“.
- NEU: Installer-Hauptmenü (Installieren/Deinstallieren/Test) und FQDN-Check.
- FIX: Umlaute/Encoding in README, Syslog-Server, Agents-UI.
- UI: Delete-Prompt + Label „Löschen“ korrigiert.

## v2026.03.30.10.40.54 (2026-03-19)
- Admin-Button „System neu starten“ ergänzt (Backend führt Reboot über SysRq/nsenter/reboot/shutdown aus; Container pid:host/privileged).
- Health-Uptime bleibt in der Health-Ansicht; System-Karte in den Einstellungen ohne Uptime.
- Backend/Frontend-Versionen auf 2026.03.19.13.26.52 angehoben.

## v2026.03.03.17.18.19 (2026-03-03)
- Datenbank-Passwort im Einstellungsbereich (nur Admins) anzeigen/ausblenden/kopieren; neuer API-Endpoint `/api/settings/database`.

## v2026.02.20 (2026-02-20)
- NEU: Web-UI Seite „Agent Token“ zeigt/erneuert den HTTPS-Agent-Token und Kopierlink.
- NEU: Backend erzeugt beim Start automatisch ein Default-Agent-Token (falls keins vorhanden).
- FIX: Robustere Login-Fehlerbehandlung im Frontend (verhindert JSON-Parse-Fehler).

## v2026.02.16 (2026-02-16)
- FIX: Agent löschen schlug fehl (async SQLAlchemy + FK-Konflikt)
- FIX: Health-Seite nicht erreichbar bei hoher DB-Last
- PERFORMANCE: Syslog Server überarbeitet
  - Agent-Cache im Speicher (vermeidet DB-Lookup pro Nachricht)
  - Batch-Inserts via PostgreSQL COPY
  - Gebündelte `last_seen` Updates (alle 2 s)
  - Ergebnis: ~96 DB-Ops/s → ~2 DB-Ops/s
- PERFORMANCE: Dashboard/Logs/Health `COUNT(*)` über Millionen Zeilen eliminiert
  - Gesamtzahl via `pg_class.reltuples` (Schätzung)
  - Unique Hosts aus `agents` statt `COUNT(DISTINCT)` über `logs`
  - Level/Source-Statistiken nur für heute (nutzt timestamp-Index)
- PERFORMANCE: Index `idx_logs_agent_id` ergänzt

## v2026.01.30.17.30.00 (2026-01-30)
- NEU: Whitelabel-System mit Dark/Light Mode
- NEU: Branding-Einstellungen im Web-Interface
- NEU: Logo- und Favicon-Upload
- NEU: Custom CSS Support
- NEU: Theme-Toggle Komponente

## v2026.01.30.13.30.00 (2026-01-30)
- UniFi Netconsole Parsing Fix (Hex-ID ≠ Hostname)
- Öffentliche Webhook-Endpoints ohne Bearer Token
- Verbessertes Health Monitoring
- Settings-Verwaltung im Web-Interface
- Log-Retention Funktion

## v1.1.0
- Webhook-Integration für n8n
- PostgreSQL statt SQLite
- Verbessertes Agent-Management

## v1.0.0
- Initiale Version
- Basis Syslog-Empfang
- Web-Interface

