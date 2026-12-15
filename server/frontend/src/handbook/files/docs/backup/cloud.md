# SharePoint, OneDrive, Google Drive und Dropbox als Backup-Ort

*Backup → Orte → Ort anlegen → Art unter „Cloud – mit Assistent“* – Sicherungen verschlüsselt in den
Cloud-Speicher von Microsoft 365, Google oder Dropbox. Der Assistent erledigt die Anmeldung, legt bei Microsoft
eine eigene App mit RIMPERIO-Logo an und lässt den Ort **auswählen oder gleich anlegen** – Website, Bibliothek,
geteilte Ablage, Ordner. Nichts davon muss vorher existieren.

← [Backup-Bereich](jobs.md) · [Alle Dokumente](../README.md)

---

## Kurz

| Art | Anmeldung | Was der Assistent anlegen kann | Recht am Ende |
|---|---|---|---|
| **SharePoint** | Entra-Administrator per Gerätecode | Website (Microsoft-365-Gruppe mit Teamwebsite), Bibliothek, Ordner | nur diese Website (`Sites.Selected`, Schreiben) |
| **OneDrive for Business** | Entra-Administrator per Gerätecode | Ordner im OneDrive eines Benutzers | nur dieses OneDrive (`Sites.Selected`, Schreiben) |
| **OneDrive (privat)** | Entra-Administrator legt die App an, dann das private Microsoft-Konto | Ordner | das eine Konto (`Files.ReadWrite`) |
| **Google Drive** | eigener OAuth-Client (Google-Konto) oder Dienstkonto (Workspace) | Ordner, geteilte Ablage (Dienstkonto) | nur eigene Dateien (`drive.file`) bzw. die geteilte Ablage |
| **Dropbox** | eigener App-Key, Freigabe per Code | Ordner (auch im Team-Bereich) | App-Ordner oder ganze Dropbox – je nach App |

Wie bei jedem Ort gilt: Jede Datei ist **vor** dem Hochladen mit AES-256-GCM verschlüsselt (Backup-Schlüssel des
Servers). Microsoft, Google und Dropbox sehen nur verschlüsselte Daten. Hochgeladen wird in Stücken über die
Schnittstelle des Anbieters (Microsoft 10 MB, Google 16 MB, Dropbox 32 MB) – auch Sicherungen von mehreren
hundert GB gehen, ohne in den Speicher zu müssen.

Je Auftrag entsteht am Ort ein Unterordner, Aufbewahrung, Holen, Probe-Wiederherstellung und *Testen* funktionieren
wie bei allen anderen Orten.

---

## SharePoint

1. *Ort anlegen* → Art **SharePoint (Microsoft 365)** → **Mit Microsoft anmelden**. Ein Fenster mit der
   Microsoft-Anmeldung geht auf, der Code steht schon in der Zwischenablage.
2. Mit einem Konto anmelden, das App-Registrierungen anlegen und Admin-Zustimmungen erteilen darf
   (**Globaler Administrator** oder *Anwendungsadministrator* + *Administrator für privilegierte Rollen*).
3. RIMPERIO legt an – live in der Liste zu sehen:
   * die App-Registrierung **„RIMPERIO Backup SharePoint (&lt;Server&gt;)“** mit RIMPERIO-Logo und Dienstprinzipal,
   * **vorläufig** die Rechte `Sites.FullControl.All`, `User.Read.All` und `Group.ReadWrite.All` – nur, damit der
     Assistent Websites zeigen und anlegen kann,
   * ein Client-Geheimnis (24 Monate, bei strengeren Richtlinien kürzer).

   Bis Microsoft die Rechte verteilt hat, vergeht meist eine halbe bis zwei Minuten.
4. **Website** suchen und anklicken – oder unter *Neue Website* einen Namen eingeben und **Website anlegen**.
   Eine neue Website ist eine Microsoft-365-Gruppe mit Teamwebsite (privat oder öffentlich), der anmeldende
   Administrator wird Besitzer. Microsoft braucht dafür bis zu drei Minuten.
5. **Bibliothek** wählen (meist „Dokumente“) oder eine neue anlegen, z. B. „Backups“.
6. **Ordner**: durch die Ordner klicken, mit *Ordner anlegen und öffnen* neue anlegen (vorgeschlagen:
   `RIMPERIO-Backup`). Gesichert wird in den Ordner, der oben in der Pfadleiste zuletzt steht.
7. Name des Orts prüfen, **Diesen Ort verwenden**. RIMPERIO
   * gibt der App `Sites.Selected` und auf **genau dieser Website** das Recht *Schreiben*,
   * entzieht die vorläufigen Rechte wieder,
   * speichert den Ort und testet Schreiben, Lesen, Löschen (bis Microsoft das Schreibrecht verteilt hat, testet
     RIMPERIO bis zu drei Minuten lang erneut).

Wer *RIMPERIO darf nur hier schreiben* abhakt, behält statt `Sites.Selected` das Recht `Files.ReadWrite.All` – die
App darf dann in **alle** Bibliotheken und OneDrives des Mandanten schreiben. Das ist nur für Sonderfälle gedacht.
Klappt das Beschränken nicht (z. B. weil die Website nicht ermittelbar ist), nimmt RIMPERIO dieses Recht und sagt
das in der Liste.

In der Ortskarte steht danach *Recht der App* und bis wann das Geheimnis gilt. Läuft es ab: **Bearbeiten →
Neu einrichten (Assistent)**. Die neue App ersetzt die alte, die alte wird gelöscht.

## OneDrive for Business

Wie SharePoint, statt Website und Bibliothek wird der **Benutzer** gewählt, in dessen OneDrive gesichert wird
(Suche nach Name oder E-Mail). Dann den Ordner wählen oder anlegen.

* Am saubersten ist ein eigenes Konto nur für Sicherungen (z. B. `backup@firma.de` mit einer Lizenz, die OneDrive
  enthält) – dann liegen die Sicherungen nicht im OneDrive einer Person, die das Unternehmen verlässt.
* Das OneDrive muss es schon geben: Der Benutzer braucht eine Lizenz und muss OneDrive einmal geöffnet haben
  (oder ein Administrator richtet es im SharePoint Admin Center vorab ein). Sonst sagt der Assistent das.
* Am Ende darf die App nur in diesem einen OneDrive schreiben (`Sites.Selected`).

## OneDrive (privat)

Für ein privates Microsoft-Konto (outlook.com, hotmail.de, live.de …). Private Konten melden sich nur an einer App an,
die das ausdrücklich erlaubt – Microsoft bietet keine fertige an.

**Weg 1 – App automatisch anlegen (Vorgabe):**

1. **Mit Microsoft anmelden** – zuerst mit einem **Entra-Administrator** (irgendein Microsoft-365- bzw.
   Entra-Mandant, auch ein kostenloser). RIMPERIO legt die App **„RIMPERIO Backup OneDrive (&lt;Server&gt;)“** mit Logo
   an: öffentlicher Client, „Konten in allen Organisationsverzeichnissen und persönliche Microsoft-Konten“,
   Rechte `Files.ReadWrite`, `offline_access`, `User.Read`. Kein Geheimnis.
2. Nach bis zu zwei Minuten erscheint ein **zweiter Code**: jetzt mit dem **privaten** Konto anmelden, dessen
   OneDrive genutzt wird, und zustimmen.
3. Ordner wählen oder anlegen, **Diesen Ort verwenden**.

**Weg 2 – eigene App:** *Eigene App-Registrierung verwenden* und die Anwendungs-ID eintragen. Die App braucht:
Kontotypen „… und persönliche Microsoft-Konten“, *Authentifizierung → Öffentliche Clientflows zulassen: Ja*,
delegierte Rechte `Files.ReadWrite` und `offline_access`.

RIMPERIO speichert nur den Refresh-Token des Kontos und erneuert ihn bei jeder Verwendung. Widerruft der
Kontoinhaber die Freigabe (account.live.com → Datenschutz → Apps und Dienste), schlägt der nächste Lauf mit einem
klaren Hinweis fehl – dann *Neu einrichten*.

## Google Drive

Google lässt Sicherungs-Apps nur nach einer Prüfung durch Google für alle zu. Darum braucht es einen eigenen
Zugang im eigenen Google-Cloud-Projekt – einmalig, die Schritte stehen auch im Assistenten.

### Google-Konto (Meine Ablage)

1. [console.cloud.google.com](https://console.cloud.google.com) → Projekt wählen oder anlegen.
2. *APIs und Dienste → Bibliothek* → **Google Drive API** aktivieren.
3. *Google Auth Platform* (bzw. *OAuth-Zustimmungsbildschirm*): App-Name „RIMPERIO Backup“, Nutzertyp *Extern*
   (privates Konto) oder *Intern* (Workspace).
4. Bei *Extern*: unter *Zielgruppe* **App veröffentlichen** („In Produktion“). Im Status „Test“ läuft die Freigabe
   nach 7 Tagen ab. Eine Prüfung durch Google ist nicht nötig – RIMPERIO fragt nur das nicht sensible Recht
   `drive.file` an.
5. *Clients → Client erstellen* → Typ **„Fernseher und Geräte mit begrenzter Eingabe“** → Client-ID und
   Clientschlüssel im Assistenten eintragen, **Weiter**.
6. Im Google-Fenster den Code eingeben, anmelden, zulassen.
7. Ordner anlegen (vorgeschlagen `RIMPERIO-Backup`) bzw. einen früher von RIMPERIO angelegten wählen.

Mit `drive.file` sieht RIMPERIO **nur, was es selbst angelegt hat** – keinen anderen Ordner und keine andere Datei
der Ablage. Darum zeigt der Assistent anfangs keine Ordner; einen neuen anlegen.

### Google Workspace (geteilte Ablage, Dienstkonto)

Für Firmen der bessere Weg – unabhängig von einer Person, ohne Ablaufzeit.

1. Im Google-Cloud-Projekt die **Google Drive API** aktivieren.
2. *IAM und Verwaltung → Dienstkonten → Dienstkonto erstellen* (z. B. `rimperio-backup`), keine Rollen nötig.
3. Beim Dienstkonto *Schlüssel → Schlüssel hinzufügen → JSON*; die Datei im Assistenten hochladen.
4. Geteilte Ablage: eine vorhandene in Google Drive öffnen → *Mitglieder verwalten* → die E-Mail des Dienstkontos als
   **Inhaltsverwalter** hinzufügen – oder im Assistenten **eine neue anlegen** und dabei eine Person als Verwalter
   eintragen (sonst sieht sie in Google Drive niemand außer dem Dienstkonto). Ob ein Dienstkonto Ablagen anlegen
   darf, legt die Workspace-Verwaltung fest.
5. Ablage wählen, Ordner wählen oder anlegen.

Dienstkonten haben keinen eigenen Speicherplatz; sie sichern nur in geteilte Ablagen.

## Dropbox

1. [dropbox.com/developers/apps](https://www.dropbox.com/developers/apps) → *Create app* → *Scoped access*.
2. Zugriff: **App folder** (RIMPERIO sieht nur seinen Ordner unter *Apps/…*) oder **Full Dropbox** (beliebiger
   Ordner, bei Dropbox-Teams auch der Team-Bereich). Name z. B. „RIMPERIO Backup Firma“, Logo optional unter
   *Branding*.
3. Reiter *Permissions*: `account_info.read`, `files.metadata.read`, `files.metadata.write`,
   `files.content.read`, `files.content.write` anhaken → *Submit*.
4. Reiter *Settings*: den **App key** in den Assistenten eintragen, **Bei Dropbox freigeben**.
5. Im Dropbox-Fenster *Zulassen*, den angezeigten Code kopieren und im Assistenten **Code einlösen**.
6. Bei Dropbox-Teams: *eigener Ordner* oder *Team-Bereich* wählen. Ordner wählen oder anlegen.

Die Freigabe läuft über PKCE – das App-Secret braucht es nicht (wer es trotzdem einträgt, dem schadet es nicht).
Gespeichert wird der Refresh-Token; die Freigabe lässt sich unter *Einstellungen → Verbundene Apps* widerrufen.

---

## Wenn etwas nicht klappt

| Meldung | Ursache und Abhilfe |
|---|---|
| *Dieses Konto hat nicht genug Rechte in Entra ID* | mit einem Globalen Administrator anmelden |
| *Eine Richtlinie für bedingten Zugriff blockiert die Anmeldung per Gerätecode* | Richtlinie für die Einrichtung kurz ausnehmen |
| *Microsoft hat die Rechte nach 4 Minuten noch nicht verteilt* | selten; *Neu starten* (die halb angelegte App wird entfernt) |
| *Test noch nicht ok* nach dem Speichern | Microsoft verteilt das Schreibrecht manchmal langsamer – in ein paar Minuten *Testen* |
| *Für diesen Benutzer gibt es noch kein OneDrive* | Lizenz prüfen, OneDrive einmal öffnen lassen |
| *Das Client-Geheimnis ist abgelaufen* | *Bearbeiten → Neu einrichten (Assistent)* |
| Google: *falscher Typ* / `invalid_client` | Client vom Typ „Fernseher und Geräte mit begrenzter Eingabe“ anlegen |
| Google: *Freigabe abgelaufen* nach einer Woche | App unter *Zielgruppe* auf „In Produktion“ stellen, dann neu einrichten |
| Google: `storageQuotaExceeded` mit Dienstkonto | Dienstkonto sichert nur in **geteilte** Ablagen |
| Dropbox: *Code passt nicht* | Code ist nur kurz gültig und nur einmal – im Dropbox-Fenster neu freigeben |
| Dropbox: `missing_scope` | Rechte unter *Permissions* anhaken, *Submit*, dann neu freigeben |

Ein abgebrochener oder abgelaufener Assistent (45 Minuten) entfernt eine halb angelegte Entra-App wieder. Wird ein
Ort gelöscht, bleibt seine App in Entra stehen – unter *App-Registrierungen* „RIMPERIO Backup …“ von Hand löschen.

## API

| Methode | Pfad | |
|---|---|---|
| POST | `/api/backups/cloud/start` | `kind` (`sharepoint`, `onedrive_biz`, `onedrive`, `gdrive`, `dropbox`), optional `target_id` (neu einrichten), `client_id`/`client_secret` (Google bzw. eigene OneDrive-App), `service_account` (JSON), `app_key`/`app_secret` (Dropbox) |
| GET | `/api/backups/cloud/{flow}` | Stand: `status` (`waiting` mit `user_code`, `code` mit `auth_url`, `preparing`, `ready`, `working`, `done`, `error`), `steps`, `result.target` |
| POST | `/api/backups/cloud/{flow}/code` | Dropbox: `code` |
| GET | `/api/backups/cloud/{flow}/browse` | `what` = `sites` (`q`), `drives` (`site`), `users` (`q`), `userdrive` (`user_id`), `folders` (`drive`, `path` bzw. Google `parent`, Dropbox `space`) |
| POST | `/api/backups/cloud/{flow}/create` | `what` = `site` (`name`, `private`), `library` (`site`, `name`), `folder` (`name` + Ort wie bei *browse*), `shared_drive` (`name`, `member`) |
| POST | `/api/backups/cloud/{flow}/finish` | `name`, `enabled`, `restrict`, `place` (`site_id`, `drive_id`, `path` … bzw. Google `folder_id`, Dropbox `space`) |
| DELETE | `/api/backups/cloud/{flow}` | abbrechen, halb angelegte App entfernen |

Gespeichert wird ein gewöhnlicher Ort (`/api/backups/targets`) der Art `sharepoint`, `onedrive_biz`, `onedrive`,
`gdrive` oder `dropbox`; dort lassen sich nur Name und *aktiv* ändern. Die geheimen Teile (Client-Geheimnis,
Refresh-Token, Dienstkonto-Schlüssel) liegen im Zugang des Orts – in Vaultwarden bzw. lokal verschlüsselt.
