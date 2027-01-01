# Mobilgeräte (MDM)

Telefone und Tablets verwalten: einstellen, Apps verteilen, aktuell halten, Regeln prüfen, sperren, wiederfinden.
Zu finden unter **Mobilgeräte** im Menü.

| System | Stand |
|--------|-------|
| iPhone und iPad | ab iOS/iPadOS 15, volle Funktion ab 17 |
| Android | ab Android 9, volle Funktion ab 14 – mit eigener Verwaltungs-App, ohne Google-Konto |

Regeln für Kinder: [Kindersicherung](../family/README.md).

← [Dokumentation](../README.md)

---

## Enterprise oder Family

Jede RIMPERIO-Instanz (und jeder [Mandant](../tenants/README.md) für sich) ist eines von beiden. Gefragt wird beim ersten Öffnen,
ändern lässt es sich unter *Mobilgeräte → Einrichtung*.

| | Enterprise | Family |
|---|---|---|
| Gedacht für | Firmen | zu Hause, Familie, Homelab |
| Bereiche | ein Bereich für alle Geräte | **Familiengeräte** und **Kindersicherung** getrennt |
| [Kindersicherung](../family/README.md) | nein | ja |
| [Sicherungen](#sicherungen-family) des Handys | nein – Apps und Daten der Mitarbeiter gehen die Firma nichts an | ja, auf Android |
| Vorlagen | Grundschutz, Trennung von Firma und Privat, WLAN mit Zertifikat, Kiosk, Compliance, Update-Frist | Grundschutz, „Unser WLAN“, eigener DNS (Pi-hole, AdGuard Home), Wandtablet mit Dashboard, Zertifikat des Homelabs, Updates nachts |
| Zurücksetzen und Abmelden | erst nach Freigabe durch einen zweiten Administrator | sofort, nach Eingabe des Gerätenamens |
| Apple Business | steht in der Einrichtung | ausgeblendet, auf Wunsch da |

Richtlinien, Apps, Gruppen, Regeln, Updates und Fernbefehle gibt es in beiden; bei Family stehen die selteneren unter *Erweitert*.

**Die zwei Bereiche bei Family:**

- **Familiengeräte** – das ganze Handy verwalten: Einstellungen, Apps, WLAN, Updates, Hilfe bei Verlust, Sicherungen. Keine Zeiten und Sperren.
- **Kindersicherung** – Geräte, die einem Kind zugeordnet sind. Für sie gelten zusätzlich dessen Regeln. Wählen lässt sich das
  gleich beim Registrieren („Für wen?“) oder später beim Kind unter *Geräte*.

**Zurück zu Enterprise** geht es erst, wenn keine Kinder und keine Sicherungen von Handys mehr da sind.

## Einrichten

Die Übersicht führt durch diese Schritte und zeigt, was noch fehlt.

1. **Adresse mit HTTPS.** Die Geräte melden sich von überall, auch aus dem Mobilfunknetz. Die Adresse muss von außen
   erreichbar sein und bleiben: Ein registriertes iPhone kann sie nicht mehr wechseln. Nötig ist nur Port 443.
2. **Push-Zertifikat von Apple** – nur für iPhone und iPad. Damit weckt RIMPERIO die Geräte. Kostenlos, gilt ein Jahr – siehe unten.
3. **Erste Richtlinie** – am schnellsten mit einer Vorlage.
4. **Erstes Gerät einladen** – per E-Mail, Link oder QR-Code, siehe [Gerät einladen](#gerät-einladen).

Ausgehend braucht der Server `api.push.apple.com` (443), für die App-Suche `itunes.apple.com`, für die Versionsliste
`gdmf.apple.com`, mit Apple Business außerdem `mdmenrollment.apple.com` und `vpp.itunes.apple.com`. Für Android braucht er
`api.github.com` und `github.com`, um die Verwaltungs-App zu holen – oder sie wird unter *Einrichtung → Android* hochgeladen.

### Push-Zertifikat

Apple stellt es nur aus, wenn ein zugelassener MDM-Anbieter die Anfrage gegengezeichnet hat. Es gibt drei Wege:

- **Eigene Zulassung:** Mitglieder im Apple Developer Program können bei Apple ein „MDM CSR“-Zertifikat beantragen
  ([Anleitung von Apple](https://developer.apple.com/help/account/certificates/mdm-vendor-csr-signing-certificate)).
  Einmal unter *Gegenzeichnung* hinterlegt, zeichnet RIMPERIO alle Anfragen selbst.
- **Signaturdienst:** ein Dienst wie [mdmcert.download](https://mdmcert.download) zeichnet gegen. Er vergibt dafür einen
  Schlüssel je MDM-Software; den gibt es beim Betreiber des Dienstes, RIMPERIO bringt keinen mit.
- **Vorhandenes Zertifikat** mit Schlüssel (`.p12`) aus einem anderen MDM hochladen.

**Ohne Gegenzeichnung geht es nicht.** Zwei Dateien sehen ähnlich aus, Apple nimmt nur die zweite:

| Datei aus RIMPERIO | Inhalt | Wofür |
|---|---|---|
| `rimperio-push.csr` | rohe Anfrage, beginnt mit `-----BEGIN CERTIFICATE REQUEST-----` | nur für einen Anbieter, der sie gegenzeichnet |
| `rimperio-push-anfrage.plist` | gegengezeichnete Anfrage, beginnt mit `PD94` | bei [identity.apple.com/pushcert](https://identity.apple.com/pushcert/) hochladen |

#### Eigene Zulassung beantragen

Die Mitgliedschaft im Apple Developer Program allein reicht nicht, Apple muss das „MDM CSR“-Zertifikat freigeben. Anfragen kann
nur der **Account Holder**, also der Inhaber des Developer-Accounts.

1. **Bei Apple anfragen.** Auf [developer.apple.com/contact](https://developer.apple.com/contact/) anmelden, dann
   *Themen anzeigen → Entwicklung und Technik → Zertifikate, Kennungen und Bereitstellungsprofile*. Text zum Beispiel:

   ```text
   Subject: Request: MDM Vendor CSR Signing Certificate

   Hello,

   I am the Account Holder of our Apple Developer Program membership. We develop our own MDM solution (RIMPERIO)
   and would like to request an MDM Vendor CSR Signing Certificate. Please enable the MDM CSR option for our account.

   Thank you.
   ```

   Fallnummer notieren und auf die Freigabe warten. Der Stand steht auf der Kontaktseite unter
   *Zuletzt eingereichte Anfragen anzeigen*.
2. **Schlüssel und Anfrage erzeugen**, zum Beispiel unter Linux oder in Git Bash:

   ```bash
   openssl req -new -newkey rsa:2048 -nodes -keyout mdm-vendor.key -out mdm-vendor.csr
   ```

3. **Zertifikat erstellen.** Nach der Freigabe im Developer-Account unter *Certificates* ein neues Zertifikat vom Typ
   „MDM CSR“ anlegen, `mdm-vendor.csr` hochladen und die `.cer` herunterladen. Apple kann die Menüpunkte anders nennen.
4. **In `.p12` umwandeln** (hier heißt die Datei von Apple `mdm.cer`):

   ```bash
   openssl x509 -inform DER -in mdm.cer -out mdm.pem
   openssl pkcs12 -export -inkey mdm-vendor.key -in mdm.pem -out mdm-vendor.p12
   ```

5. **In RIMPERIO hinterlegen:** *Gegenzeichnung* aufklappen, Kennwort der `.p12` eintragen, *Zulassung (.p12) hochladen*.

`mdm-vendor.key` und `mdm-vendor.p12` sicher aufbewahren und nicht weitergeben: Damit lassen sich Anfragen im Namen der
eigenen Zulassung gegenzeichnen.

#### Zertifikat bei Apple holen

1. In RIMPERIO die gegengezeichnete Anfrage holen: mit eigener Zulassung über *Anfrage herunterladen*, mit Signaturdienst
   durch Hochladen des Mail-Anhangs (`.p7`).
2. Auf [identity.apple.com/pushcert](https://identity.apple.com/pushcert/) *Create a Certificate* wählen (beim Verlängern
   *Renew*) und `rimperio-push-anfrage.plist` hochladen. Das Feld *Notes* ist nur für eine eigene Notiz, die Anfrage gehört
   nicht hinein.
3. Das Zertifikat (`.pem`) herunterladen und in RIMPERIO bei Schritt 3 mit dem benutzten Apple-Account hochladen.

Solange eine Anfrage offen ist, keine neue erzeugen: Sie ersetzt die alte samt Schlüssel, und ein Zertifikat zur alten
Anfrage passt dann nicht mehr. Android-Geräte brauchen das alles nicht und lassen sich schon vorher einrichten.

> **Jedes Jahr verlängern, immer mit demselben Apple-Account.** Mit einem anderen Account entsteht ein neues Thema – dann
> müssen alle Geräte neu registriert werden. RIMPERIO notiert den Account und warnt 30 Tage vorher.

### Homelab ohne öffentliches Zertifikat

Hat der Server ein Zertifikat der eigenen Zertifizierungsstelle, gehört deren Stammzertifikat nach *Einrichtung → Grunddaten →
Eigene Zertifizierungsstelle*. Es kommt mit ins Registrierungsprofil. Die Einladungsseite selbst öffnet Safari davor nur mit
einer Warnung; einfacher ist ein Zertifikat von Let’s Encrypt.

## Gerät einladen

In MGMT RIMPERIO, der App fürs eigene Handy, unter *Mobilgeräte → Gerät hinzufügen*, im Web unter *Mobilgeräte → Registrieren*. Beide zeigen dieselbe
Auswahl; was es gibt, hängt von [Enterprise oder Family](#enterprise-oder-family) ab.

1. Art des Geräts wählen, Name und **E-Mail** der Person eintragen.
2. *Einladung schicken*: Die Person bekommt eine Mail mit dem Link und den Schritten für ihr Gerät. Dafür muss der Mailversand
   eingerichtet sein (*Einstellungen → E-Mail*). Ohne ihn, oder ohne Adresse: QR-Code zeigen, Link kopieren oder in der App per
   WhatsApp, SMS oder Mail-App teilen.
3. An der Einladung steht, wie weit das Gerät ist: Mail verschickt, Link geöffnet, App geöffnet, angemeldet – oder woran es hängt.

- **Mail verloren, Adresse vertippt oder abgelaufen?** *Erneut schicken* oder *Neuer Link* an der offenen Einladung. Der alte Link
  gilt danach nicht mehr. *Zurückziehen* macht die Einladung ungültig.
- Eine Einladung gilt sieben Tage und für ein Gerät (im Web einstellbar). Link und QR-Code zeigt RIMPERIO nur einmal;
  gespeichert ist nur ihr Abdruck.
- Die Seite hinter dem Link sagt der Person in klaren Worten, was die Verwaltung sieht und was nicht.
- Name, Person und Notiz eines Geräts lassen sich später ändern. Ein iPhone heißt, wie es am Gerät steht (Befehl *Umbenennen*).

## iPhone und iPad registrieren

| | Profil von Hand | Betreut | Privates iPhone |
|---|---|---|---|
| Weg | Einladung im Browser öffnen | Apple Business oder Apple Configurator | verwalteter Apple-Account in den Einstellungen |
| WLAN, Mail, VPN, Zertifikate | ja | ja | ja |
| Apps | mit Rückfrage | von selbst | mit Rückfrage |
| Kamera, App Store, Safari sperren, Kiosk | nur teilweise | ja | nein |
| Verloren-Modus, Standort | nein | ja | nein |
| Alles löschen | ja | ja | nein, nur Firmendaten |

**Betreut** heißt: Das Gerät wurde als verwaltetes Gerät eingerichtet. Das geht nur bei der Einrichtung – ein Gerät in
Benutzung muss dafür zurückgesetzt werden.

- **Apple Business** (kostenlos für Firmen): Schlüssel aus RIMPERIO dort hochladen, Token zurück in RIMPERIO, Geräte
  zuweisen. Danach richtet sich jedes neue iPhone beim ersten Einschalten selbst ein. Zusammen mit den App-Lizenzen
  installieren sich Apps ohne Rückfrage und ohne Apple-Account.
- **Apple Configurator** (kostenlos, Mac nötig): Gerät anschließen, „Vorbereiten“ mit „Geräte betreuen“ und als Server den Link
  einer Einladung angeben. Der Weg für Zuhause.

## Android registrieren

**Ein Arbeitsprofil gibt es nur bei Enterprise.** Bei Family läuft die Verwaltung immer im privaten Bereich des Handys, auch mit
Einladungen aus der Zeit vor dem Wechsel zu Family. Solange weder Family noch Enterprise gewählt ist, fragt RIMPERIO zuerst danach.

| | Vollständig verwaltet | Arbeitsprofil (nur Enterprise) | Ohne Arbeitsprofil |
|---|---|---|---|
| Gedacht für | Geräte, die uns gehören: Diensthandy, Kindergerät, Wandtablet | private Geräte mit Firmen-Apps | das eigene Handy, das schon in Benutzung ist |
| Weg | QR-Code beim ersten Einschalten oder USB-Kabel | Link öffnen, jederzeit | Link öffnen, jederzeit |
| Sieht und verwaltet | das ganze Gerät | nur die Apps im Arbeitsprofil | die Apps im privaten Bereich |
| Richtlinien: WLAN, Zertifikate, Code … | ja | ja | nein |
| Apps installieren, aktualisieren, entfernen | ohne Rückfrage | ohne Rückfrage, im Arbeitsprofil | die Person bestätigt |
| Apps sperren, Kindersicherung | ja | nur im Arbeitsprofil, keine Kindersicherung | nein |
| Bildschirm sperren, Standort | ja | nur sperren | nach Freigabe am Gerät |
| [Einstellungen des Handys](#einstellungen-steuern-android) | alle, dazu Verbote | nein | einfache sofort, die übrigen nach einmaliger Freischaltung am Handy |
| Kiosk, Verloren-Modus, Systemupdates | ja | nein | nein |
| Alles löschen | ja | nein, nur das Arbeitsprofil | nein |

RIMPERIO bringt eine eigene Verwaltungs-App mit (*MDM RIMPERIO*, Quelltext im Repository der App; früher hieß
sie *RIMPERIO Verwaltung*). Der Server holt die neueste Version aus den Releases, prüft Paket und Signatur und verteilt sie samt Updates an die Geräte.

**MDM RIMPERIO ist bis Version 2.0.0 eine Beta:** Nicht alles läuft auf jedem Handy zuverlässig ([Versionsschema](../changelog/README.md#hauptversion)).

**Warum eine zweite App?** Android gibt Verwaltungsrechte nur einer App, die auf dem verwalteten Gerät selbst sitzt und das
Arbeitsprofil angelegt hat. MGMT RIMPERIO (blaues Logo mit Monitor) ist die Fernbedienung für die Administration; *MDM RIMPERIO* (grünes Logo mit Handy) gehört auf die
Geräte der anderen und kommt ohne Anmeldung am Server aus.

**Stand der Anmeldung:** Unter *Registrieren* und *Geräte* steht, wie weit ein eingeladenes Gerät ist und woran es hängt. Dafür
meldet die App Modell und Android-Version, sobald jemand die Einladung darin öffnet.

**Ohne Arbeitsprofil** (Server ab 0.84.0, „MDM RIMPERIO“ ab 1.8.0): In der Einladung *Android-Handy, das schon benutzt
wird* wählen, in Firmen *Android ohne Arbeitsprofil*. Link am Handy öffnen, App installieren, *Jetzt anmelden* tippen. Am Handy
ändert sich nichts, es entsteht kein zweiter Bereich.

- Die App ist hier eine gewöhnliche App. Android gibt ihr nur, was die Person unter *Freigaben* einschaltet: Benachrichtigungen,
  Systemeinstellungen, „Bitte nicht stören“, Apps installieren, Bildschirm sperren, Standort, Dateizugriff.
- **Jede Installation und jedes Entfernen bestätigt die Person.** Updates für Apps, die RIMPERIO installiert hat, laufen ab
  Android 12 meist ohne Rückfrage.
- Den Standort gibt es nur, wenn das Gerät laut *Übersicht → Zuordnung* nicht der Person gehört.
- Das Gerät meldet sich etwa alle 15 Minuten und beim Öffnen der App. Dafür unter *Freigaben* „Im Hintergrund melden“ einschalten,
  sonst verschiebt Android die Meldungen um Stunden.
- Die Person kann die App jederzeit löschen. Wer mehr braucht, muss das Gerät **vollständig verwalten**: am Handy selbst
  [ohne Zurücksetzen](#volle-verwaltung-ohne-zurücksetzen), per USB-Kabel oder per QR-Code nach dem Zurücksetzen.

**Altes Arbeitsprofil loswerden** (Family): Steckt ein Handy noch in einem Arbeitsprofil von früher, gibt es zwei Wege. Private
Apps und Daten bleiben bei beiden unberührt, gelöscht wird nur das Arbeitsprofil.

- **Am Handy:** *MDM RIMPERIO* mit dem kleinen Koffer im Symbol öffnen, *Jetzt umziehen* antippen, im privaten Bereich
  *Jetzt anmelden*. Danach verschwindet das Arbeitsprofil von selbst.
- **Aus der Ferne:** beim Gerät *Jetzt umstellen*. Das legt eine neue Einladung an; meldet sich das Handy damit an, übernimmt es
  Notiz und Gruppen, und das Arbeitsprofil verschwindet.

Liegt ein Arbeitsprofil auf dem Handy, das in RIMPERIO nicht mehr steht, bietet die App im privaten Bereich *Arbeitsprofil
entfernen* an.

**QR-Code:** Neues oder zurückgesetztes Gerät einschalten, auf dem Begrüßungsbildschirm sechsmal auf dieselbe Stelle tippen,
Code scannen. Er steht auch auf der Seite hinter dem Link – die öffnet man dafür auf einem anderen Gerät. Ein WLAN lässt sich im
Web in den Code legen; sein Kennwort speichert RIMPERIO nicht.

> **Freigabe durch Google.** Beim Einrichten lässt Google Play Protect nur Verwaltungs-Apps zu, die Google geprüft hat
> ([Erklärung von Google](https://support.google.com/work/android/answer/16694822)). Bis RIMPERIO freigegeben ist, können Geräte
> mit Google-Diensten den QR-Code ablehnen. Dann hilft das USB-Kabel.

> **Ab 2027: Entwicklerprüfung.** Google verlangt dann weltweit, dass jede App von einem registrierten Entwickler stammt, auch wenn sie
> nicht aus Google Play kommt ([Erklärung von Google](https://developer.android.com/developer-verification)). Das betrifft *MDM RIMPERIO*
> und MGMT RIMPERIO als APK. Registrieren muss sie, wer sie herausgibt; wer RIMPERIO nur
> benutzt, hat nichts zu tun. Ohne Registrierung lassen sie sich nur noch mit einer Freischaltung am Handy (ein Tag Wartezeit) oder per
> ADB installieren und aktualisieren.

**USB-Kabel (adb):** Für ein Handy, auf dem RIMPERIO noch nicht ist – sonst geht es [am Handy selbst](#volle-verwaltung-ohne-zurücksetzen).
Geht ohne Zurücksetzen, solange auf dem Gerät **kein Konto** und kein Arbeitsprofil eingerichtet ist. Konten
lassen sich dafür in den Einstellungen entfernen und danach wieder anlegen. Die Einladung zeigt die drei
fertigen Befehle:

```bash
adb install rimperio-mdm.apk
adb shell dpm set-device-owner de.phytech.rimperio.mdm/.Admin
adb shell "am start -a android.intent.action.VIEW -d 'rimperio-mdm://enroll?…'"
```

**Homelab mit eigener Zertifizierungsstelle:** Ist sie unter *Einrichtung → Grunddaten* hinterlegt, steckt ihr Fingerabdruck in
QR-Code und Link. Die App nimmt dann genau dieses Zertifikat an und kein anderes.

**Erreichbarkeit:** Ab Werk läuft *MDM RIMPERIO* nur bei Bedarf (Server ab 0.95.0): Sie meldet sich etwa alle 15 Minuten, erledigt, was
ansteht, und ruht wieder. Liegt das Handy lange unbenutzt, verschiebt Android die Meldung weiter. **Auch „Sperren“, „Orten“ und „Verloren“
warten so lange.** Am Handy geht es sofort: *MDM RIMPERIO* öffnen und abgleichen.

Wer Befehle in Sekunden braucht, schaltet unter *Einrichtung → Vorgaben* ein: *Android-Geräte halten dauernd eine Verbindung offen*. Dann läuft
die App ununterbrochen, ohne volle Verwaltung mit einer festen Benachrichtigung, und braucht mehr Akku. Unabhängig davon läuft sie dauerhaft

- auf Kindergeräten, denn sie zählt die Zeit und sperrt; die Verbindung hält sie auf vollständig verwalteten nur bei eingeschaltetem Bildschirm,
- im Verloren-Modus, damit Orten und Aufheben sofort gehen,
- auf vollständig verwalteten Geräten und im Arbeitsprofil, solange Einstellungen festgehalten werden oder Regeln für Apps gelten.

Damit Android die App auch auf vollständig verwalteten Geräten zwischendurch beendet, braucht es *MDM RIMPERIO* ab 1.17.0.

## Einstellungen steuern (Android)

*Geräte → Gerät → Einstellungen*, in der App wie im Web (Server ab 0.85.0, App ab 0.47.0, „MDM RIMPERIO“ ab 1.9.0): sehen,
was am Handy gerade gilt, und es aus der Ferne ändern. Änderungen kommen mit der nächsten Meldung an, siehe *Erreichbarkeit* oben.

| Bereich | Beispiele |
|---|---|
| Anzeige | Helligkeit, Bildschirm aus nach, Schriftgröße, dunkles Design, Nachtlicht |
| Töne | Klingelmodus, „Bitte nicht stören“, jede Lautstärke, Klingelton, Vibration |
| Internet | Filter fürs ganze Handy (Privates DNS: Jugendschutz, Werbung, eigener Server), WLAN, Bluetooth |
| Sicherheit | Standort, Sperrbildschirm, Gerätecode, USB-Debugging, Entwickleroptionen |
| Akku, Zeit, Eingabe | Energiesparen, Uhr, Name des Handys, Tastatur |
| Bedienungshilfen | Fettschrift, Kontrast, Farbkorrektur, Vergrößern |
| Erlauben und verbieten | Kamera, Installieren, Werksreset, Konten, Tethering und rund 50 weitere |
| Weitere Werte | alles Übrige aus Androids Tabellen, auch vom Hersteller – für alle, die den Namen des Werts kennen |

- **Einmal umstellen oder festhalten:** Ohne *Festhalten* stellt RIMPERIO einmal um, danach darf die Person es wieder ändern.
  Mit *Festhalten* kommt der Wert nach wenigen Sekunden zurück. Verbote gelten immer, bis sie jemand aufhebt.
- **Auf andere Handys übertragen:** alle Vorgaben eines Handys auf einmal. Was dort nicht geht, steht danach dabei.
- **Vorgabe aufheben** ändert am Handy nichts. Sie gibt den Punkt nur wieder frei.
- Gibt eine [Richtlinie](#richtlinien) etwas vor, steht das am Punkt. Ändern lässt es sich dann nur dort.
- Am Handy zeigt *MDM RIMPERIO* unter *Einstellungen*, was gerade vorgegeben ist.

### Was geht wann?

| Stufe | Was geht | Was dafür nötig ist |
|---|---|---|
| einfache Einstellungen | Helligkeit, Schriftgröße, Töne, Lautstärke, Klingelmodus | *Freigaben* in der App einschalten |
| alle Einstellungen | dazu Nachtlicht, Internet-Filter, Standort, Energiesparen, Bedienungshilfen, weitere Werte | einmal am Handy [freischalten](#alle-einstellungen-freischalten) |
| volle Verwaltung | dazu Verbote, Gerätecode, WLAN, Bluetooth, Richtlinien, Kindersicherung, Zurücksetzen | [volle Verwaltung](#volle-verwaltung-ohne-zurücksetzen) |

### Alle Einstellungen freischalten

Einmal am Handy, ab Android 12 ohne Computer. Nichts wird gelöscht, es ist kein Root und kein Eingriff ins System. Android verlangt
diesen Schritt von Hand, damit keine App ihn heimlich gehen kann. Er dauert etwa zwei Minuten:

1. Am Handy *MDM RIMPERIO* öffnen, *Alle Einstellungen freischalten* antippen, lesen und zustimmen.
2. Die App führt durch den Rest: mit einem WLAN verbinden, *Entwickleroptionen* einschalten (siebenmal auf „Build-Nummer“ tippen)
   und darin *Debugging über WLAN*.
3. Dort *Gerät über einen Kopplungscode koppeln* wählen und die sechs Ziffern in die Benachrichtigung von RIMPERIO eintragen.

Danach schaltet die App das Debugging und die Entwickleroptionen wieder aus, falls sie vorher aus waren. Die Freischaltung
übersteht Neustarts und Updates. Stilllegen geht jederzeit in der App; ganz weg ist sie, sobald die App entfernt wird.

**Android 11 und älter** kann das nur mit einem Computer: *USB-Debugging* einschalten, anschließen und
`adb shell pm grant de.phytech.rimperio.mdm android.permission.WRITE_SECURE_SETTINGS` ausführen. Der Befehl steht auch in RIMPERIO
beim Handy unter *Einstellungen → So schalte ich alles frei*.

### Volle Verwaltung ohne Zurücksetzen

Für Kinder-Handys und Geräte, die ihr ganz verwaltet. Im selben Ablauf *Volle Verwaltung gleich mit einrichten* ankreuzen, oder
später *Volle Verwaltung einrichten*. Android macht dabei zwei Vorgaben, solange das Handy umgestellt wird:

- **Kein aktives Konto.** Abmelden muss man trotzdem nichts: Ab Verwaltungs-App 1.12.0 pausiert RIMPERIO nach Rückfrage die Apps, zu
  denen Konten gehören (Google, Samsung, WhatsApp …), für höchstens drei Minuten und weckt sie wieder. Die Konten bleiben
  gespeichert. Danach können Symbole auf dem Startbildschirm fehlen, und einzelne Apps fragen neu nach Rechten, etwa als
  Standard-App. Nur wenn ein Handy das nicht zulässt, nennt die App die Konten, die kurz entfernt werden müssen.
- **Kein zweiter Bereich**: kein Arbeitsprofil, kein „Sicherer Ordner“, kein weiterer Benutzer. Das lässt sich nicht umgehen. Mit ihm gehen dessen Daten verloren.
  Die App nennt den Bereich und den Weg, ihn zu entfernen.

Apps, Fotos und Einstellungen bleiben. Beenden lässt sich die volle Verwaltung in RIMPERIO (*Verwaltung beenden*), ohne das
Handy zurückzusetzen.

### Was Android nicht freigibt

- Flugmodus, mobile Daten und Hotspot lassen sich nicht fernsteuern, bei voller Verwaltung aber verbieten.
- WLAN und Bluetooth schaltet nur die volle Verwaltung.
- Eigene Schalter der Hersteller (z. B. „Augenkomfort“ bei Samsung) gehen nur, soweit sie unter *Weitere Werte* stehen.
- Bedienungshilfen-Dienste, Zugriff auf Benachrichtigungen, Assistent und Passwort-Manager stellt nur die Person selbst ein.
  Damit ließe sich mitlesen, darum lehnt RIMPERIO sie ab.
- Einstellungen in den Apps selbst (WhatsApp, Instagram …) gehören den Apps.

## Richtlinien

Eine Richtlinie besteht aus **Bausteinen** – WLAN, Gerätecode, Einschränkungen, Mail, VPN, Kiosk, Webfilter und viele mehr.
Der Katalog stammt aus Apples eigener Beschreibung und kennt über 170 Einschränkungen. Gesucht wird nach dem Schalter, nicht
nach dem Baustein: „Kamera“ genügt.

- **Nicht festgelegt** heißt: Die Richtlinie sagt dazu nichts. Das ist etwas anderes als „Nein“.
- **Platzhalter** wie `{{user.email}}` oder `{{device.serial}}` ersetzt RIMPERIO je Gerät.
- **Kennwörter und Zertifikate** liegen verschlüsselt und kommen nie zurück in die Oberfläche.
- **Eigene Gerätezertifikate:** RIMPERIO stellt jedem Gerät ein Zertifikat aus und erneuert es – für WLAN mit EAP-TLS, VPN, Mail.
- **Android** hat einen eigenen Katalog: Einschränkungen, Code, WLAN, Zertifikate, DNS, VPN, Kiosk, App-Regeln, Chrome,
  Arbeitsprofil und Schutz nach dem Zurücksetzen. Gelten mehrere Richtlinien, gewinnt je Einstellung die strengere.
- Was auf einem Gerät nicht geht (nicht betreut, zu alt), lässt RIMPERIO weg und sagt es beim Gerät dazu.

Ab iOS 16 nutzt RIMPERIO die **deklarative Verwaltung**: Das Gerät hält seinen Zustand selbst und meldet Änderungen sofort.

Eine Richtlinie gilt für alle Geräte, für Gruppen oder einzelne Geräte; Ausnahmen gehen vor. **Gruppen** füllt man von Hand oder
per Regel („System ist iPad“).

## Apps

- **App Store:** suchen, aufnehmen, zuweisen – als Pflicht, freiwillig oder zum Entfernen.
- **Google Play:** Link oder Paketname eintragen. Die Person installiert die App mit einem Tipp auf die Benachrichtigung; still
  geht das ohne Vertrag mit Google nicht. Sperren, Rechte und Vorgaben wirken trotzdem.
- **Eigene Apps:** `.ipa` oder `.apk` hochladen, RIMPERIO liest Name und Version, bei `.ipa` auch den Ablauf der Signatur.
  `.apk` installieren und aktualisieren sich auf Android ohne Rückfrage.
- **Konfiguration:** Werte wie Serveradresse oder Anmeldename mitgeben, geheime verschlüsselt.
- **Lizenzen** aus Apple Business werden je Gerät vergeben und beim Abmelden wieder frei.

Ohne Lizenzen fragt das Gerät nach dem Apple-Account der Person. Eigene App-Dateien sind **nicht** Teil der Sicherung.

### Einzelne App auf einem Gerät (Android)

*Geräte → Gerät → Apps → Verwalten*: sperren, freigeben, anbieten, installiert halten, löschen oder vor dem Löschen schützen. Das
gilt nur für dieses Gerät und geht den Richtlinien vor. Eine Sperre bleibt, auch wenn die App gelöscht und neu geladen wird.
Eine App, die dabei neu in den Katalog kommt, bleibt beim Ende der Verwaltung samt ihren Daten auf dem Gerät.

- Einstellungen, Play Store, Telefon, Startbildschirm und Tastatur lassen sich nicht sperren.
- Im Arbeitsprofil geht das nur mit den Apps im Profil.
- Ohne Arbeitsprofil gehen nur Anbieten und Löschen, und die Person bestätigt am Gerät.

## Regeln und Updates

**Regeln** prüfen Code, Verschlüsselung, Mindestversion, Kontakt, Pflicht- und verbotene Apps. Bei einem Verstoß folgen
Maßnahmen in Stufen: Alarm, Mail an die Person, Sperren, Richtlinien entziehen, aus der Verwaltung entlassen. Entzogene
Richtlinien kommen von selbst zurück, sobald alles stimmt.

**Update-Pläne** setzen eine Frist: neueste Version, neueste derselben Hauptversion oder eine bestimmte. Das Gerät erinnert und
installiert am Stichtag selbst. Geht ab iOS 17 und nicht auf privaten Geräten.

Auf **Android** legt der Plan fest, *wann* ein Update kommt: sofort, in einem Zeitfenster oder 30 Tage später, dazu Sperrzeiten
im Jahr. *Welche* Version kommt, bestimmt der Hersteller. Die Regel „Sicherheitsstand höchstens … Tage alt“ zeigt Geräte, die
keine Updates mehr bekommen.

> Die Regel „kein Root“ wertet Anzeichen aus. Ein gut getarnter Root bleibt unentdeckt – sie ist ein Hinweis, kein Beweis.

## Befehle

Abgleichen, sperren, Code zurücksetzen, Verloren-Modus mit Standort und Ton, neu starten, umbenennen, Aktivierungssperre
umgehen, zurücksetzen, Verwaltung beenden. Ist das Gerät aus, wartet der Befehl und läuft beim nächsten Kontakt.

**Zurücksetzen** und **Verwaltung beenden** verlangen den Namen des Geräts und – wenn eingeschaltet und ein zweiter
Administrator da ist – dessen Freigabe unter *Freigaben*. Alles steht im [Systemtagebuch](../operate/README.md#systemtagebuch).

> iPhones geben ihren **Standort** nur im Verloren-Modus heraus. Das legt Apple fest, kein MDM kann es ändern. Bei Android gilt
> dasselbe als Voreinstellung; unter *Einrichtung* lässt es sich ändern.

## Alle Daten und Logs (Android)

- **Alle Daten** zeigt, was Android über das Gerät herausgibt: Hardware, Akku, Netzwerk, SIM, Sensoren, Konten, Fähigkeiten und
  lesbare Einstellungen. Nur auf Geräten der Firma bzw. des Haushalts, abschaltbar unter *Einrichtung → Vorgaben*.
- **Logs** sind von Haus aus **aus** und gehen nur auf vollständig verwalteten Geräten. Dort stehen Entsperren und Fehlversuche,
  App-Starts, Installationen, USB, WLAN und das Protokoll der Verwaltungs-App; auf Wunsch jede Netzwerkverbindung. Sehen dürfen
  sie nur Admins. Android gibt sie gebündelt heraus, das kann einige Stunden dauern.
- **Nicht dabei:** Meldungen, die Apps in Androids internes Protokoll (logcat) schreiben – das lässt Android Verwaltungs-Apps
  nicht dauerhaft lesen. Auch Nachrichten, Passwörter und Inhalte von Apps bleiben außen vor. Bilder, Dateien und Kontakte
  kommen nur mit den [Sicherungen](#sicherungen-family) auf den Server.
- Solange es weitere Benutzer oder einen „sicheren Ordner“ (Samsung) gibt, kann Android das Mitschreiben verweigern. Der Grund
  steht dann im Protokoll des Agents.
- Voraussetzung ist „MDM RIMPERIO“ ab 1.3.0. Logs sind nicht Teil der Sicherung.

## Sicherungen (Family)

Android-Handys der Familie sichern einmal am Tag auf den RIMPERIO-Server: im WLAN, am Ladekabel und nur, was sich geändert hat.
Geht etwas verloren oder kommt ein neues Handy, holen Sie es von dort zurück. Ab Werk ist alles **aus**.

**Einschalten:** *Mobilgeräte → Sicherungen → Alles sichern*, in MGMT RIMPERIO wie im Web. Einzeln geht es in der App über das Symbol
oben rechts auf derselben Seite, im Web unter *Einrichtung → Sicherungen*.

### Dreimal Ja, vorher passiert nichts

1. **Sie** schalten in RIMPERIO ein, was gesichert werden soll.
2. **Die Person am Handy** erlaubt es: *MDM RIMPERIO → Sicherung → Ansehen und entscheiden*, alles auf einmal oder einzeln.
   Bis dahin erinnert sie eine Benachrichtigung.
3. **Android** fragt für Kontakte, Kalender, Anrufliste und Dateien noch einmal selbst.

Was fehlt, steht in RIMPERIO beim Handy. Die Person kann am Handy jeden dieser Punkte wieder ausschalten und dabei löschen lassen, was
davon auf dem Server liegt. Auf dem Handy eines Kindes entscheiden die Eltern: Ausschalten geht dort nur in RIMPERIO.
Ohne eigene Rückfrage sichert RIMPERIO, was es ohnehin schon weiß oder was keine persönlichen Inhalte hat: die Apps mit ihren Rechten
und die Einstellungen.

### Was gesichert wird

| Was | Einzelheiten |
|---|---|
| Apps | in genau der installierten Fassung, mit ihren Rechten. Ohne sie geht das Übrige nicht. Apps, die das Handy mitbringt, sind nicht dabei |
| Dateien der Apps | was eine App offen ablegt, z. B. die Chat-Sicherung von WhatsApp. Weitere Ordner, etwa die Sicherung von Signal, im Web unter *Einrichtung → Sicherungen*: `Paketname = Ordner` |
| Bilder und Videos | `DCIM`, `Pictures` und `Movies` |
| Alle Dateien | der ganze freigegebene Speicher: Downloads, Dokumente, Musik, Medien aus Messengern |
| Kontakte | Namen, Nummern, Adressen, Geburtstage, Notizen und Bilder. Was WhatsApp, Telegram und andere selbst dazutun, legen sie nach der Anmeldung wieder an |
| Kalender | Termine und Erinnerungen aus allen Kalendern, in die sich am Handy etwas eintragen lässt |
| Anrufliste | wer wann angerufen hat, keine Gespräche |
| Hintergrundbild | Start- und Sperrbildschirm |
| Einstellungen | alles, was sich [aus der Ferne einstellen](#einstellungen-steuern-android) lässt |

**Nicht dabei**, weil Android es keiner anderen App herausgibt: Chats, Spielstände und Anmeldungen **in** den Apps, dazu WLAN-Kennwörter,
Wecker und die Anordnung auf dem Startbildschirm. Für einen Teil davon gibt es die Sicherung von Google; RIMPERIO lässt sie zu, einschalten
muss die Person sie selbst.

**iPhone und iPad:** Apple erlaubt einer Verwaltung nichts davon. Dort hilft nur die iCloud-Sicherung.

### SMS

**Vorerst sichert und überträgt RIMPERIO keine SMS.** Google Play Protect kann Apps sperren, die SMS
lesen dürfen und nicht aus einem App-Store kommen
([Erklärung von Google](https://developers.google.com/android/play-protect/warning-dev-guidance)). Ab 1.15.0 hat „MDM RIMPERIO“ die Rechte
dafür nicht mehr.

- **Schon gesicherte SMS** bleiben auf dem Server. Beim Gerät unter *Sicherungen* stehen sie weiter und lassen sich dort löschen.
  Zurückholen geht gerade nicht.
- **„RIMPERIO SMS“ von früher** kann weg: in „MDM RIMPERIO“ auf *„RIMPERIO SMS“ entfernen* tippen. Bei voller Verwaltung verschwindet sie
  von selbst.

### Zurückholen

| Was | So geht es |
|---|---|
| Kontakte, Termine, Anrufliste, Hintergrundbild, Einstellungen | beim Handy unter *Sicherungen* den Stand wählen, *Zurückholen*. Dazu kommt, was am Handy fehlt. Überschrieben oder gelöscht wird dabei nichts, nur Hintergrundbild und Einstellungen werden ersetzt |
| Gelöschte Bilder und Dateien | *Sicherungen → Bilder und Dateien → Am Gerät gelöscht*, einzeln oder mehrere. Sie kommen an ihren alten Platz. Liegt dort inzwischen etwas anderes, bleibt es, und das Alte bekommt den Zusatz „(RIMPERIO)“ |
| Eine App | *Sicherungen → Apps → Wiederherstellen*: die App, ihre Rechte oder nur ihre Dateien. Gleichnamige Dateien werden überschrieben, andere bleiben |

- **Selbst am Handy** geht es auch, nur nicht bei den Einstellungen: *MDM RIMPERIO → Sicherung*. Abschaltbar; auf Kindergeräten
  geht es nie.
- Auf eine **ältere Fassung** einer App geht Android nur zurück, wenn die neuere vorher entfernt wird. Dabei gehen die Daten in der App
  verloren, darum fragt RIMPERIO danach eigens.
- **Gerettet werden kann nur, was schon gesichert war.** Ein Bild, das vor der nächsten Sicherung gelöscht wird, ist weg.

### Neues Handy

Das alte ist kaputt, verloren oder zurückgesetzt? So kommt alles auf das neue:

1. Das neue Handy mit dem gewohnten Google-Konto einrichten und [mit RIMPERIO verbinden](#android-registrieren).
2. *Sicherungen → Auf ein anderes Handy übertragen*: altes und neues Handy wählen und was mitkommen soll.
3. Am neuen Handy auf den Hinweis tippen, dann auf *Jetzt zurückholen*. Der Hinweis kommt spätestens nach etwa 15 Minuten, sofort beim
   Öffnen von *MDM RIMPERIO*. Android fragt bei jeder App einmal nach.
4. Die Apps erst öffnen, wenn dort „Fertig“ steht. WhatsApp bietet seine Chats an, sobald man sich mit derselben Nummer anmeldet.

- Kontakte, Termine, Anrufe und SMS gehen nur auf ein Handy **derselben Person** (dasselbe Kind, sonst dieselbe E-Mail-Adresse oder derselbe Name).
- Fehlt auf dem neuen Handy das Konto zu einem Kalender, legt RIMPERIO ihn als „… (gesichert)“ an.
- Das alte Handy in RIMPERIO erst löschen, wenn alles angekommen ist. Mit ihm verschwinden seine Sicherungen.

### Ablageort: Cloud oder NAS statt Server

Ohne Weiteres liegt alles Gesicherte auf dem RIMPERIO-Server. Ist dort zu wenig Platz, wählen Sie unter *Einrichtung → Sicherungen →
Ablageort* einen Ihrer [Orte](../backup/jobs.md#orte--wohin) (OneDrive, Google Drive, HiDrive, S3, NAS …). Der Server ist dann nur noch
Durchgang: Er nimmt eine Datei an, bringt sie verschlüsselt an den Ort und löscht sie bei sich.

- **Auch was schon auf dem Server liegt**, zieht um. Der Platz dort wird nach und nach frei.
- **Der Server läuft dabei nicht voll:** Es geht Datei für Datei. Höchstens 2 GB warten dort auf den Weg zum Ort, bei wenig freiem Platz
  weniger (dazu höchstens eine einzelne große Datei). Ist das Handy schneller als der Ort, wartet es. So passt auch ein Handy mit 300 GB
  durch einen kleinen Server.
- **Ganz ohne Server geht es nicht:** Das Handy bekommt bewusst keinen Zugang zu Ihrer Cloud. Frei bleiben muss auf dem Server 1 GB,
  dazu der Platz für die größte einzelne Datei, etwa die Chat-Sicherung von WhatsApp. Sonst wartet die Übertragung, bis wieder Platz ist.
- **Zurückholen** geht wie immer. Der Server holt die Datei dann vom Ort; Vorschaubilder brauchen dadurch etwas länger.
- **Am Ort** liegen die Dateien im Ordner `Handys` unter zufälligen Namen. Dort bitte nichts von Hand löschen oder umbenennen: RIMPERIO
  bemerkt das erst beim Zurückholen. Öffnen lassen sie sich nur mit RIMPERIO; ohne RIMPERIO lesbar ist die
  [zweite Kopie](#zweite-kopie-an-anderen-orten).
- **Server verloren?** Mit der [RIMPERIO-Sicherung](../backup/README.md) (Bereich Mobilgeräte, dazu die Backup-Orte und Schlüssel) findet
  ein neuer Server die Dateien am Ort wieder.
- **Ort nicht erreichbar oder voll?** Dann bleibt, was schon da ist, vorerst auf dem Server, die Seite *Sicherungen* nennt den Grund, und
  RIMPERIO versucht es alle fünf Minuten wieder. Warten 2 GB, nimmt es bis dahin nichts Großes mehr an.
- **Anderen Ort wählen:** Neues geht dorthin, Vorhandenes bleibt, wo es ist. Einen Ort, an dem noch etwas liegt, lässt RIMPERIO nicht löschen.
- Sagen Sie den Personen, dass ihre Daten nun auch bei einem Anbieter liegen. Lesen kann er sie nicht.

### Zweite Kopie an anderen Orten

Alles Gesicherte eines Handys geht als [Backup-Auftrag](../backup/jobs.md) an beliebig viele [Orte](../backup/jobs.md#orte--wohin)
(NAS, HiDrive, S3 …), immer verschlüsselt. In der App: beim Handy unter *Sicherungen → Zweite Kopie*. Im Web: beim Gerät unter
*Sicherungen → Backup-Auftrag anlegen*.

| Im Paket | Voraussetzung |
|---|---|
| Gerätedaten, zugewiesene Richtlinien, Liste der Apps | jedes Gerät, auch iPhone und Enterprise |
| alles aus der Tabelle oben, was eingeschaltet und am Handy erlaubt ist | Android, Family |

- Dafür wird das ganze Handy auf dem Server gepackt: Kurz braucht es dort gut das Doppelte seiner Größe an freiem Platz. Fehlt der, reicht
  oft ein [Ablageort](#ablageort-cloud-oder-nas-statt-server) ohne zweite Kopie.
- Vor jedem Lauf bittet RIMPERIO das Handy um den neuesten Stand und wartet höchstens 30 Minuten. Meldet es sich nicht, geht der
  letzte Stand vom Server weg; das steht im Lauf.
- Jede Sicherung enthält **alles**. Darum sind wöchentlich und zwei Stände vorgeschlagen.
- **Zurück:** *Backup → Verlauf*, beim Lauf *Zurückholen*. Danach steht alles wieder beim Handy unter *Sicherungen*, auch für ein neues.
- Das Paket ist ein ZIP und lässt sich mit dem Backup-Schlüssel auch ohne RIMPERIO öffnen. Kontakte (`.vcf`) und Kalender (`.ics`)
  liegen dafür zusätzlich in einer Form darin, die jedes Handy versteht, SMS (`sms.xml`) in der von
  [SMS Backup & Restore](https://synctech.com.au/sms-backup-restore/fields-in-xml-backup-files/).

### Gut zu wissen

- **Wer sieht was?** Von Kontakten, Kalender, Anrufliste und SMS zeigt RIMPERIO nur die Anzahl, auch Administratoren. Sie liegen verschlüsselt
  auf dem Server. **Bilder und Dateien können Administratoren ansehen**, und sie liegen wie die Apps auf dem Server **unverschlüsselt** im
  Datenverzeichnis (`mdm/backups`), an einem [Ablageort](#ablageort-cloud-oder-nas-statt-server) verschlüsselt. Das steht auch am Handy und auf der Seite der Einladung. Trotzdem: vorher darüber reden.
- **Wer den Backup-Schlüssel hat**, kann in einer zweiten Kopie auch Kontakte, Kalender, Anrufliste und SMS lesen.
- **Wie lange?** Kontakte, Kalender und Co.: eine Woche jeden Tag, einen Monat jede Woche, ein Jahr jeden Monat. Am Handy gelöschte Bilder und
  Dateien: 90 Tage. Apps: drei Fassungen.
- **Wie viel Platz?** Je Handy höchstens 100 GB für Bilder und Dateien und 20 GB für Apps, Dateien einer App bis 2 GB. Ist der Platz voll,
  kommt nichts Neues dazu, und RIMPERIO sagt es. Alles einstellbar.
- Nichts davon ist Teil der RIMPERIO-Sicherung. Wer den Server verliert, verliert auch die Sicherungen der Handys, außer es gibt einen
  [Ablageort](#ablageort-cloud-oder-nas-statt-server) außerhalb oder eine [zweite Kopie](#zweite-kopie-an-anderen-orten).
- Die erste Sicherung vieler Bilder kann mehrere Tage brauchen.
- Gehört ein Gerät laut *Übersicht → Zuordnung* der Person, wird nichts gesichert. Arbeitsprofile sichert RIMPERIO nie.
- Ohne volle Verwaltung bestätigt die Person jede App, die zurückkommt, und erteilt die Rechte selbst.
- Braucht „MDM RIMPERIO“ ab 1.10.0, für Apps ab 1.4.0, für Bilder ab 1.5.0. Sie aktualisiert sich selbst.

### Der Sicherung zusehen

Beim Gerät und unter *Mobilgeräte → Sicherungen* steht oben „Läuft gerade“, sobald ein Handy sichert, etwas zurückholt oder umzieht: welche App,
welche Datei, wie viel schon da ist und was nicht ging. Nach „Jetzt sichern“ steht dort „Wartet auf das Handy“, bis es sich meldet, ohne
dauernde Verbindung also bis zu etwa 15 Minuten. Mit MDM RIMPERIO ab 1.18.0 sagt das Handy auch, was es gerade prüft oder packt; bei älteren
Fassungen ist nur zu sehen, was beim Server ankommt. Alles andere, was gerade läuft: [Live zusehen](../operate/README.md#live-zusehen).

## Datenschutz

Im Arbeitsprofil sieht RIMPERIO keine privaten Apps, Daten oder Rufnummern. **Ohne Arbeitsprofil** gibt es diese Trennung nicht.
Auf Geräten, die der Person gehören, listet RIMPERIO nur die Apps auf, die es selbst installiert hat. Kontakte, Kalender, Anrufliste, SMS
und Dateien verlassen ein Handy nur, wenn es [dreimal erlaubt](#dreimal-ja-vorher-passiert-nichts) ist. Bei privat registrierten
iPhones bekommt der Server weder Seriennummer noch Standort. In Firmen gehört die Einführung vorher zu Betriebsrat und
Datenschutz.

## Mandanten, Lizenz, Sicherung

- Jeder [Mandant](../tenants/README.md) hat eigene Geräte, Richtlinien, Zertifizierungsstelle und auf Wunsch ein eigenes
  Push-Zertifikat. Ohne eigenes gilt das des Betreibers.
- Ein verwaltetes Gerät zählt als „Mobilgerät“ in [Lizenz & Abrechnung](../license/README.md).
- Die [Sicherung](../backup/README.md) enthält Geräte, Richtlinien, Schlüssel und Zertifikate. Ohne sie wären nach einem
  Totalausfall alle Geräte neu zu registrieren. Was von den Handys gesichert ist, gehört nicht dazu; dafür gibt es
  die [zweite Kopie](#zweite-kopie-an-anderen-orten).

## Fehlersuche

| Zeichen | Ursache |
|---------|---------|
| „nicht zu wecken“ | Push-Zertifikat abgelaufen oder `api.push.apple.com` gesperrt |
| Profil lässt sich nicht installieren | Adresse von außen nicht erreichbar oder Zertifikat ungültig |
| Richtlinie „passt nicht“ | Baustein braucht ein betreutes Gerät oder ein neueres iOS – der Grund steht beim Gerät |
| App „wartet auf die Person“ | keine Lizenz aus Apple Business oder App aus Google Play; die Person muss zustimmen |
| Android lehnt die Verwaltungs-App beim QR-Code ab | Freigabe durch Google fehlt – über das USB-Kabel einrichten |
| `Not allowed to set the device owner` | auf dem Gerät ist noch ein Konto oder ein zweiter Bereich – [am Handy selbst einrichten](#volle-verwaltung-ohne-zurücksetzen), dann bleiben die Konten |
| Einstellung „Fehlt am Handy“ | in *MDM RIMPERIO* unter *Freigaben* einschalten oder [alles freischalten](#alle-einstellungen-freischalten); die Änderung kommt dann von selbst an |
| Freischalten: keine Benachrichtigung für den Code | Bildschirm teilen (oben die Einstellungen, unten RIMPERIO) und den Code dort eintragen; im Gäste-WLAN klappt die Suche oft nicht |
| Freischalten: „verweigert“ (Xiaomi, Redmi, POCO) | in den Entwickleroptionen zusätzlich „USB-Debugging (Sicherheitseinstellungen)“ einschalten |
| Banking-App startet nicht mehr | *Einstellungen → Standort und Sicherheit*: USB-Debugging und Entwickleroptionen ausschalten |
| „Android lässt kein neues Arbeitsprofil zu“ | es gibt schon eins – oft ein angefangenes aus Fassung 1.1.0 oder älter: Verwaltungs-App über den Link neu laden und darüber installieren, dann geht die Anmeldung weiter. Sonst das alte Arbeitsprofil in den Einstellungen entfernen |
| „Diese Einladung gibt es nicht“, obwohl sie in RIMPERIO steht | am Handy steckt noch eine ältere, gelöschte Einladung, meist in einem alten Arbeitsprofil. *MDM RIMPERIO* ab 1.6.0 bietet dort *Anderen Link einfügen* und *Arbeitsprofil entfernen* an. Sonst: Arbeitsprofil in den Einstellungen entfernen und den neuen Link öffnen |
| „Die Verwaltungs-App auf dem Gerät ist zu alt“ | App über den Link der Einladung neu laden und darüber installieren |
| „Der Server braucht erst ein Update“ (am Handy) | der Server ist älter als 0.84.0 und sagt nicht, ob es um die Familie oder eine Firma geht – ohne diese Angabe legt die App kein Arbeitsprofil an |
| Trotz Family ein Arbeitsprofil auf dem Handy | es stammt von einer Fassung vor 1.8.0 – siehe *Altes Arbeitsprofil loswerden* unter [Android registrieren](#android-registrieren) |
| Einladung kommt nicht an | Grund steht an der Einladung; Mailversand prüfen (*Einstellungen → E-Mail*), Spam-Ordner ansehen, *Erneut schicken* |
| Gerät fehlt unter *Geräte* | noch nicht angemeldet – der Stand steht unter *Registrieren* an der Einladung |
| Gelöschtes Bild oder gelöschte Datei steht nicht zur Auswahl | es wurde vor der nächsten Sicherung gelöscht, oder das Gerät hat seither nicht gesichert (*Sicherungen → Jetzt sichern*) |
| „Am Handy noch nicht erlaubt“ | *MDM RIMPERIO → Sicherung → Ansehen und entscheiden*; das kann nur die Person am Handy |
| „Für Dateien fehlt der Dateizugriff“ | am Gerät in *MDM RIMPERIO* einschalten – Android lässt das nur von Hand zu |
| „MDM RIMPERIO“ lässt sich nicht installieren oder aktualisieren | Google Play Protect sperrt sie, bei 1.14 vermutlich wegen der [SMS](#sms): 1.15.0 oder neuer nehmen. Eine schon installierte Fassung läuft weiter. Beim ersten Einrichten hilft das USB-Kabel (ADB) |
| „Auf dem Server ist zu wenig Speicher frei“ | 5 GB bleiben auf dem Server immer frei. Am einfachsten einen [Ablageort](#ablageort-cloud-oder-nas-statt-server) außerhalb wählen. Sonst Platz schaffen, etwa alte Sicherungen löschen, oder die Festplatte vergrößern. Kontakte, SMS und anderes Kleines sichert RIMPERIO weiter, bis nur noch 0,5 GB frei sind |
| Kontakte, Anrufliste oder SMS lassen sich nicht übertragen | die zwei Handys gehören laut RIMPERIO nicht derselben Person: beim neuen Handy unter *Übersicht → Zuordnung* eintragen |
| „Eine andere Fassung mit fremder Signatur ist installiert“ | die App stammt aus einer anderen Quelle – erst von Hand entfernen, dann wiederherstellen |
| Android meldet sich selten | Akku-Optimierung des Herstellers – für *MDM RIMPERIO* ausschalten |
| Android meldet sich gar nicht mehr | jemand hat die App mit *Beenden erzwingen* gestoppt – am Handy einmal *MDM RIMPERIO* öffnen, dann meldet und sichert es wieder von selbst (vor Fassung 1.11.0 erst nach einem Neustart) |
| Befehl „Gerät gesperrt – später“ | normal, läuft nach dem Entsperren |
