# Mobilgeräte (MDM)

Telefone und Tablets verwalten: einstellen, Apps verteilen, aktuell halten, Regeln prüfen, sperren, wiederfinden.
Zu finden unter **Mobilgeräte** im Menü.

| System | Stand |
|--------|-------|
| iPhone und iPad | ab iOS/iPadOS 15, volle Funktion ab 17 |
| Android | folgt mit einer eigenen Verwaltungs-App |

← [Dokumentation](../README.md)

---

## Firma oder Zuhause

Beim ersten Öffnen fragt RIMPERIO, wofür die Verwaltung gedacht ist. Es fehlt in keiner Betriebsart eine Funktion – es ändern
sich Vorlagen, Vorgaben und Wortwahl. Wechseln geht jederzeit unter *Mobilgeräte → Einrichtung*.

| | Firma | Zuhause / Homelab |
|---|---|---|
| Vorlagen | Grundschutz, Trennung von Firma und Privat, WLAN mit Zertifikat, Kiosk, Compliance, Update-Frist | Grundschutz, „Unser WLAN“, eigener DNS (Pi-hole, AdGuard Home), Zertifikat des Homelabs, Updates nachts |
| Zurücksetzen und Abmelden | erst nach Freigabe durch einen zweiten Administrator | sofort, nach Eingabe des Gerätenamens |
| Apple Business | steht in der Einrichtung | ausgeblendet, auf Wunsch da |

## Einrichten

Die Übersicht führt durch diese Schritte und zeigt, was noch fehlt.

1. **Adresse mit HTTPS.** Die Geräte melden sich von überall, auch aus dem Mobilfunknetz. Die Adresse muss von außen
   erreichbar sein und bleiben: Ein registriertes iPhone kann sie nicht mehr wechseln. Nötig ist nur Port 443.
2. **Push-Zertifikat von Apple.** Damit weckt RIMPERIO die Geräte. Kostenlos, gilt ein Jahr – siehe unten.
3. **Erste Richtlinie** – am schnellsten mit einer Vorlage.
4. **Erstes Gerät registrieren** – Einladung anlegen, Link öffnen oder QR-Code lesen.

Ausgehend braucht der Server `api.push.apple.com` (443), für die App-Suche `itunes.apple.com`, für die Versionsliste
`gdmf.apple.com`, mit Apple Business außerdem `mdmenrollment.apple.com` und `vpp.itunes.apple.com`.

### Push-Zertifikat

Apple stellt es nur aus, wenn ein zugelassener MDM-Anbieter die Anfrage gegengezeichnet hat. Es gibt drei Wege:

- **Eigene Zulassung:** Mitglieder im Apple Developer Program können bei Apple ein „MDM CSR“-Zertifikat beantragen
  ([Anleitung von Apple](https://developer.apple.com/help/account/certificates/mdm-vendor-csr-signing-certificate)).
  Einmal unter *Gegenzeichnung* hinterlegt, zeichnet RIMPERIO alle Anfragen selbst.
- **Signaturdienst:** ein Dienst wie [mdmcert.download](https://mdmcert.download) zeichnet gegen. Er vergibt dafür einen
  Schlüssel je MDM-Software; den gibt es beim Betreiber des Dienstes, RIMPERIO bringt keinen mit.
- **Vorhandenes Zertifikat** mit Schlüssel (`.p12`) aus einem anderen MDM hochladen.

> **Jedes Jahr verlängern, immer mit demselben Apple-Account.** Mit einem anderen Account entsteht ein neues Thema – dann
> müssen alle Geräte neu registriert werden. RIMPERIO notiert den Account und warnt 30 Tage vorher.

### Homelab ohne öffentliches Zertifikat

Hat der Server ein Zertifikat der eigenen Zertifizierungsstelle, gehört deren Stammzertifikat nach *Einrichtung → Grunddaten →
Eigene Zertifizierungsstelle*. Es kommt mit ins Registrierungsprofil. Die Einladungsseite selbst öffnet Safari davor nur mit
einer Warnung; einfacher ist ein Zertifikat von Let’s Encrypt.

## Geräte registrieren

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

Eine Einladung zeigt Link und QR-Code nur einmal; gespeichert ist nur ihr Abdruck. Die Seite sagt der Person in klaren
Worten, was die Verwaltung sieht und was nicht.

## Richtlinien

Eine Richtlinie besteht aus **Bausteinen** – WLAN, Gerätecode, Einschränkungen, Mail, VPN, Kiosk, Webfilter und viele mehr.
Der Katalog stammt aus Apples eigener Beschreibung und kennt über 170 Einschränkungen. Gesucht wird nach dem Schalter, nicht
nach dem Baustein: „Kamera“ genügt.

- **Nicht festgelegt** heißt: Die Richtlinie sagt dazu nichts. Das ist etwas anderes als „Nein“.
- **Platzhalter** wie `{{user.email}}` oder `{{device.serial}}` ersetzt RIMPERIO je Gerät.
- **Kennwörter und Zertifikate** liegen verschlüsselt und kommen nie zurück in die Oberfläche.
- **Eigene Gerätezertifikate:** RIMPERIO stellt jedem Gerät ein Zertifikat aus und erneuert es – für WLAN mit EAP-TLS, VPN, Mail.
- Was auf einem Gerät nicht geht (nicht betreut, zu alt), lässt RIMPERIO weg und sagt es beim Gerät dazu.

Ab iOS 16 nutzt RIMPERIO die **deklarative Verwaltung**: Das Gerät hält seinen Zustand selbst und meldet Änderungen sofort.

Eine Richtlinie gilt für alle Geräte, für Gruppen oder einzelne Geräte; Ausnahmen gehen vor. **Gruppen** füllt man von Hand oder
per Regel („System ist iPad“).

## Apps

- **App Store:** suchen, aufnehmen, zuweisen – als Pflicht, freiwillig oder zum Entfernen.
- **Eigene Apps:** `.ipa` hochladen, RIMPERIO liest Name, Version und Ablauf der Signatur.
- **Konfiguration:** Werte wie Serveradresse oder Anmeldename mitgeben, geheime verschlüsselt.
- **Lizenzen** aus Apple Business werden je Gerät vergeben und beim Abmelden wieder frei.

Ohne Lizenzen fragt das Gerät nach dem Apple-Account der Person. Eigene App-Dateien sind **nicht** Teil der Sicherung.

## Regeln und Updates

**Regeln** prüfen Code, Verschlüsselung, Mindestversion, Kontakt, Pflicht- und verbotene Apps. Bei einem Verstoß folgen
Maßnahmen in Stufen: Alarm, Mail an die Person, Sperren, Richtlinien entziehen, aus der Verwaltung entlassen. Entzogene
Richtlinien kommen von selbst zurück, sobald alles stimmt.

**Update-Pläne** setzen eine Frist: neueste Version, neueste derselben Hauptversion oder eine bestimmte. Das Gerät erinnert und
installiert am Stichtag selbst. Geht ab iOS 17 und nicht auf privaten Geräten.

## Befehle

Abgleichen, sperren, Code zurücksetzen, Verloren-Modus mit Standort und Ton, neu starten, umbenennen, Aktivierungssperre
umgehen, zurücksetzen, Verwaltung beenden. Ist das Gerät aus, wartet der Befehl und läuft beim nächsten Kontakt.

**Zurücksetzen** und **Verwaltung beenden** verlangen den Namen des Geräts und – wenn eingeschaltet und ein zweiter
Administrator da ist – dessen Freigabe unter *Freigaben*. Alles steht im [Systemtagebuch](../operate/README.md#systemtagebuch).

> iPhones geben ihren **Standort** nur im Verloren-Modus heraus. Das legt Apple fest, kein MDM kann es ändern.

## Datenschutz

Auf Geräten, die der Person gehören, listet RIMPERIO nur die Apps auf, die es selbst installiert hat. Bei privat registrierten
iPhones bekommt der Server weder Seriennummer noch Standort. In Firmen gehört die Einführung vorher zu Betriebsrat und
Datenschutz.

## Mandanten, Lizenz, Sicherung

- Jeder [Mandant](../tenants/README.md) hat eigene Geräte, Richtlinien, Zertifizierungsstelle und auf Wunsch ein eigenes
  Push-Zertifikat. Ohne eigenes gilt das des Betreibers.
- Ein verwaltetes Gerät zählt als „Mobilgerät“ in [Lizenz & Abrechnung](../license/README.md).
- Die [Sicherung](../backup/README.md) enthält Geräte, Richtlinien, Schlüssel und Zertifikate. Ohne sie wären nach einem
  Totalausfall alle Geräte neu zu registrieren.

## Fehlersuche

| Zeichen | Ursache |
|---------|---------|
| „nicht zu wecken“ | Push-Zertifikat abgelaufen oder `api.push.apple.com` gesperrt |
| Profil lässt sich nicht installieren | Adresse von außen nicht erreichbar oder Zertifikat ungültig |
| Richtlinie „passt nicht“ | Baustein braucht ein betreutes Gerät oder ein neueres iOS – der Grund steht beim Gerät |
| App „wartet auf die Person“ | keine Lizenz aus Apple Business; die Person muss zustimmen |
| Befehl „Gerät gesperrt – später“ | normal, läuft nach dem Entsperren |
