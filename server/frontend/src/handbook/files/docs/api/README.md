# API

Die vollständige, immer aktuelle Referenz steht am laufenden Server unter
**Hilfe → API-Referenz** (`/help/api`): alle Endpunkte nach Bereichen,
durchsuchbar, mit Parametern, Anfrage-Rumpf, Antworten, curl-Befehl und
**Ausprobieren** mit der eigenen Anmeldung. Von dort öffnen sich auch
**Swagger UI** (`/api/docs`) und **ReDoc** (`/api/redoc`) in einem neuen Tab.

Alles das ist **nur für Administratoren** erreichbar – das Schema ist ein
Lageplan aller Endpunkte. Swagger und ReDoc öffnen sich mit einem Ticket, das
eine Minute gilt. Das Schema als Datei gibt es über den Knopf `openapi.json`
oder per `GET /api/openapi.json` mit `Authorization: Bearer <Admin-Token>`
(bzw. `?token=<Ticket>`).

Wer die Doku offen haben will, setzt `RIMPERIO_API_DOCS=public` in der `.env`.
Mit `RIMPERIO_API_DOCS=off` ist sie ganz abgeschaltet.

Ob alle Dienste laufen, zeigt **RIMPERIO-Server → Dienste & Endpunkte** – mit
Prüfschritten je Dienst. Für externe Monitore: `GET /api/health` (immer 200,
Zustand im Rumpf) und `GET /api/health/ready` (200/503), beide ohne Anmeldung.

Hier steht das, was man vorher wissen will.

← [Übersicht](../../README.md) · [Alle Dokumente](../README.md)

---

## Anmeldung

```bash
curl -X POST https://rimperio.example.com/api/auth/login \
  -F "username=admin" -F "password=geheim"
```

Antwort: `{"access_token": "…", "token_type": "bearer"}` — oder bei aktivem MFA
`{"mfa_required": true, "mfa_token": "…"}`, dann Schritt zwei über
`POST /api/auth/login/mfa`.

Danach überall:

```
Authorization: Bearer <access_token>
```

**Ausnahmen von der Kopfzeile:** Ereignisströme (`EventSource`), das Terminal
(`WebSocket`) und der Backup-Download-Link können keine eigenen Kopfzeilen
mitschicken. Dort geht in `?token=` **nicht** der Sitzungs-Token, sondern ein
Ticket, das 60 Sekunden gilt und nur für einen Zweck taugt:

```
POST /api/auth/ticket          (Authorization: Bearer <access_token>)
{"purpose": "shell" | "journal" | "updates" | "update-log" | "backup-download"}
→ {"ticket": "...", "expires_in_seconds": 60}
```

So steht nie der volle Token in Proxy-Protokollen oder im Browserverlauf. Der
Backup-Download nimmt für Skripte weiterhin den normalen `Authorization`-Kopf.

---

## Logs von Agents annehmen

```
POST /api/agents/ingest
Authorization: Bearer <AGENT-TOKEN>
```

```json
{
  "hostname": "srv01",
  "ip_address": "10.0.0.5",
  "device_type": "linux_agent",
  "events": [
    {
      "message": "sshd: Accepted publickey for alice",
      "level": "info",
      "source": "sshd",
      "timestamp": "2026-09-09T12:00:00Z",
      "facility": 4
    }
  ]
}
```

Antwort:

```json
{ "accepted": 1, "duplicates": 0, "message": "ok", "agent_id": 42 }
```

`duplicates` zählt alles, was angenommen, aber nicht gespeichert wurde: Dubletten,
bekannte Routine ([Rauschfilter](../operate/logs.md#rauschfilter)) und Treffer von
Sperrregeln. Der Agent darf das Paket in jedem Fall abhaken.

**Bereit für Agents über HTTPS — was dafür da ist:**

| Punkt | Umsetzung |
|-------|-----------|
| Verschlüsselung | TLS über Caddy: Let's Encrypt, eigenes Zertifikat oder interne CA |
| Anmeldung | Agent-Token (Bearer), mehrere möglich, einzeln zurückziehbar |
| Paketgröße | bis 5000 Ereignisse je Aufruf |
| Doppelte Lieferungen | Einträge mit eigenem Zeitstempel bekommen einen `dedup_key` (SHA-256 aus Host, Zeit, Ereignis-ID und Text); Wiederholungen verwirft die Datenbank per `ON CONFLICT DO NOTHING` |
| Fremde Geräte melden | Sammler dürfen `hostname`, `ip_address` und `device_type` des **gemeldeten** Geräts mitschicken — dann erscheint es mit eigener Identität, nicht unter der IP des Sammlers |
| Zuordnung | `agent_id` in der Antwort: der Agent merkt sie sich und räumt beim Deinstallieren genau seinen Eintrag ab |
| Kompression | GZip ab 1 KB Antwortgröße |
| Zeitzonen | Zeitstempel mit Zone werden nach UTC gerechnet |

**Was fehlt:** eine Bremse speziell für den Ingest. Der globale Rate-Limiter
greift, ein eigenes Kontingent pro Token gibt es nicht. Bei vielen Agents
gehört vor den Server ohnehin ein Reverse Proxy — Caddy ist dabei.

---

## Abmelden (Deinstallation)

```
POST /api/agents/decommission
Authorization: Bearer <AGENT-TOKEN>
```

```json
{
  "agent_id": 42,
  "hostname": "srv01",
  "ip_address": "10.0.0.5",
  "mac_address": "aa:bb:cc:dd:ee:ff",
  "purge": true,
  "all_for_hostname": true
}
```

`purge: true` löscht Gerät **und** Logs. Ohne wird das Gerät nur stillgelegt.

Zuordnung vom Genauesten zum Ungenauesten — welcher Weg gegriffen hat, steht in
der Antwort als `matched_by`:

1. `agent_id` · 2. `mac_address` · 3. `hostname` + `ip_address` · 4. `hostname`

`all_for_hostname: true` nimmt zusätzlich alle weiteren Einträge desselben
Hostnamens mit. Nötig, weil ein Rechner nach einem IP-Wechsel mehrfach in der
Liste steht — ohne das blieben die alten als Karteileichen mit ihren Logs
liegen.

---

## Schnittstelle für die App

Eigener Zweig unter **`/api/app`** — schlanker als die Browser-API, weil eine
App andere Sorgen hat:

| Endpunkt | Wofür |
|----------|-------|
| `GET /api/app/bootstrap` | alles für den Start in einem Aufruf: Server, Benutzer, Farben, Filterwerte |
| `GET /api/app/logs` | Logzeilen, per Cursor blätterbar (`before_id`) |
| `GET /api/app/logs/tail` | nur, was seit `since_id` dazukam |
| `GET /api/app/logs/{id}` | eine Zeile vollständig samt Rohtext |
| `GET /api/app/summary` | Zahlen für den Startbildschirm |
| `GET /api/app/devices` | kompakte Geräteliste mit Online-Zustand |

**Warum eine eigene Schnittstelle:**

- **Wenig Daten.** Über Mobilfunk zählt jedes Kilobyte. Rohzeilen kommen erst
  mit, wenn jemand eine Zeile aufklappt.
- **Cursor statt Seitenzahl.** Bei `page=42` verschiebt sich alles, sobald
  währenddessen neue Logs eintreffen — man sieht Zeilen doppelt oder
  überspringt welche. Mit `before_id` passiert das nicht.
- **Nachlaufen statt neu laden.** `since_id` liefert nur das Neue.
- **Lesbare Logs.** Jede Zeile kommt durch den Anzeige-Parser und bringt eine
  Zusammenfassung (`summary`) und Abzeichen (`badges`) mit.

`bootstrap` meldet `api_level` und `capabilities` — daran kann eine ältere App
ablesen, was dieser Server kann, statt es auszuprobieren.

---

## Logs lesen und filtern

| Anfrage | Liefert |
|---|---|
| `GET /api/logs?hostname=srv01&min_severity=error&page=1&page_size=100` | Logs, gefiltert und seitenweise |
| `GET /api/logs/count?min_severity=error` | Zahl der Treffer; die Liste dazu mit `total=false` abrufen, dann kommt sie sofort |
| `GET /api/logs/filter-options` | verfügbare Werte für die Filter |
| `GET /api/logs/{id}/parsed` | eine Zeile zerlegt: Felder, Abzeichen |
| `GET /api/logs/export?format=csv` | Export, auch `json`, mit denselben Filtern |
| `GET /api/logs/stats` | Statistik |
| `GET /api/log-handling/noise-filter?days=7` | Rauschfilter: Stufe, Regeln, was sie weggelassen haben |
| `PUT /api/log-handling/noise-filter` | Stufe und abgeschaltete Regeln setzen (Administratoren): `{ "mode": "standard", "keep": ["cron"] }` |

---

## Verwaltung

| Bereich | Prefix |
|---------|--------|
| Updates, Releases, Kanal, Webhook | `/api/updates` |
| Sicherung und Wiederherstellung | `/api/backup` |
| KI-Auswertung | `/api/ai` |
| Zusatzdienste | `/api/stacks` |
| Mail | `/api/mail` |
| Terminal | `/api/shell` |
| Systemcheck | `/api/diagnostics` |
| Reverse Proxy und TLS | `/api/caddy` |
| Netzwerk und DNS | `/api/network` |

Alles davon ist Administratoren vorbehalten – und zwar Betreiber-Administratoren
(Konten ohne Mandant).

### Sicherungen hochladen

`POST /api/backup/upload` nimmt als `multipart/form-data` das Feld `file` (`.zip` oder `.rimpbak`, erkannt am Inhalt,
höchstens 1,5 GB) und für `.rimpbak` das Feld `passphrase`: den Backup-Schlüssel des Servers, der sie gemacht hat. Ohne
`passphrase` gilt der dieses Servers. Abgelegt wird immer verschlüsselt, zurückgespielt erst mit `POST /api/backup/restore`.

| Antwort | Bedeutung |
|---|---|
| `200` | angenommen, mit den Angaben aus dem Manifest |
| `400` | keine oder eine beschädigte RIMPERIO-Sicherung; bei fremden steht dabei, was darin steckt |
| `409` | Schlüssel fehlt oder passt nicht: mit `passphrase` noch einmal senden |
| `413` | Datei oder entschlüsselter Inhalt zu groß |

`GET /api/backup` nennt je Sicherung `open: true`, wenn ihr Inhalt noch offen liegt (Altbestand). `POST
/api/backup/{name}/seal` verschlüsselt sie an Ort und Stelle.

`GET /api/backup/overview` nennt unter `waiting` die Sicherungen, die der Assistent des ISO gefunden hat und die noch
verschlossen sind. `POST /api/backup/waiting/{name}/take` mit `{ "passphrase": "…" }` übernimmt sie (Antworten wie beim Hochladen),
`DELETE /api/backup/waiting/{name}` verwirft sie.

### Mandanten

| Weg | Wer | Was |
|---|---|---|
| `GET /api/tenants/context` | alle | an/aus, eigener Mandant, wohin umschaltbar |
| `GET /api/tenants` | Betreiber-Admin | Liste mit Bestand je Mandant und `unassigned` |
| `POST /api/tenants` | Betreiber-Admin | anlegen (`name`, optional `slug`, `contact_*`, `alert_emails`, `adopt_unassigned`) |
| `PUT /api/tenants/{id}` | Betreiber-Admin | ändern, `is_active: false` sperrt |
| `DELETE /api/tenants/{id}?move_to=&delete_users=` | Betreiber-Admin | löschen, Bestand an `move_to` (0 = Betreiber) |
| `POST /api/tenants/enable` | Betreiber-Admin | `{ "enabled": true }` |
| `GET /api/tenants/assignable` · `POST /api/tenants/assign` | Betreiber-Admin | Geräte, Schlüssel, Proxmox, SNMP, Skripte, Checks, Richtlinien zuordnen |

Mit dem Kopf `X-Rimperio-Tenant: <id>` sieht ein Betreiber jede andere Anfrage so, wie
dieser Mandant sie sieht (`0` = nur ohne Mandant, leer = alles). Konten mit Mandant
sehen immer nur ihren; Wege außerhalb ihres Mandanten (Server, Instanz-Einstellungen)
beantwortet der Server mit 403. `POST /api/users` und `POST /api/agent-tokens` nehmen
`tenant_id` (nur Betreiber). Einzelheiten: [Mandanten](../tenants/README.md).

**Systemeingriffe verlangen zwei Dinge im Rumpf:** ein Bestätigungswort
(`confirm: "UPDATE"`, `"ROLLBACK"`, `"RESTORE"`, `"CHANGE"`) und die
beantwortete Sicherungsfrage:

```json
{
  "confirm": "UPDATE",
  "backup": { "create": true, "scopes": ["settings", "users"], "passphrase": "" }
}
```

oder, für den bewussten Verzicht:

```json
{ "confirm": "UPDATE", "backup": { "create": false } }
```

Fehlt `backup`, antwortet der Server mit 400. Die Rückfrage lässt sich also
nicht dadurch umgehen, dass man die Oberfläche wegläßt.

---

## Mobilgeräte (MDM)

Alle Wege unter `/api/mdm`; lesen darf jede angemeldete Person des Mandanten, ändern nur ein Admin. Die vollständige Liste mit
Feldern steht unter *Hilfe → API-Referenz*. Bedienung: [Mobilgeräte](../mdm/README.md).

| Weg | Zweck |
|-----|-------|
| `GET /api/mdm/overview` | Zahlen, offene Einrichtungsschritte, letzte Ereignisse |
| `GET /api/mdm/devices[?q=&status=&platform=&compliance_state=&group=&area=family\|child]` | Geräte |
| `GET /api/mdm/devices/{id}`, `…/apps`, `…/history` | ein Gerät mit Richtlinien, Apps, Verlauf |
| `POST /api/mdm/devices/{id}/commands` | Befehl (`kind`, `values`); `wipe` und `unenroll` verlangen den Gerätenamen in `confirm` |
| `GET /api/mdm/approvals`, `POST …/{id}/approve\|reject` | Freigaben durch eine zweite Person |
| `GET /api/mdm/backups`, `GET …/devices/{id}/backups`, `POST …/devices/{id}/backups/run` | Sicherungen (Family, nur Admins): alle Handys mit Stand und Hinweisen (`kinds`: was sich sichern lässt), Apps eines Handys, jetzt sichern |
| `POST /api/mdm/backups/{id}/restore`, `DELETE …/backups/{id}` | App zurückspielen (`app`, `permissions`, `files`, `replace`, `device_id`), löschen |
| `GET /api/mdm/devices/{id}/media[?deleted=&q=&what=media\|files&limit=&offset=]`, `GET …/media/{id}/thumb\|file` | gesicherte Bilder, Videos und andere Dateien (nur Admins) |
| `POST …/devices/{id}/media/restore\|delete`, `DELETE …/devices/{id}/media` | Dateien zurückholen (`ids`, `device_id`), vom Server löschen |
| `GET /api/mdm/devices/{id}/data`, `DELETE …/devices/{id}/data[?kind=]` | Kontakte, Kalender, Anrufliste, SMS, Hintergrundbild, Einstellungen: Stände mit Anzahl, nie mit Inhalt; löschen (nur Admins) |
| `POST /api/mdm/data/{id}/restore`, `DELETE …/data/{id}` | Stand zurückholen (`device_id`, leer = dasselbe Handy; bei SMS geht es am Handy weiter), löschen |
| `GET /api/mdm/devices/{id}/transfer?to=`, `POST …/devices/{id}/transfer` | alles auf ein anderes Handy: was möglich ist; loslegen (`device_id`, `apps`, `data`, `files`). Abbrechen: `DELETE /api/mdm/commands/{id}` |
| `GET /api/mdm/devices/{id}/controls[?ask=true]` | Einstellungen eines Android-Handys: was gilt, was vorgegeben ist, was am Handy fehlt. `ask` fragt beim Handy nach, wenn der Stand älter ist (`asked`) |
| `PUT /api/mdm/devices/{id}/controls` | ändern: `set` (`{Punkt: {value, hold}}`), `clear` (Vorgaben aufheben). Beliebige Werte: `raw:system/…`, `raw:secure/…`, `raw:global/…` |
| `GET …/devices/{id}/controls/raw`, `POST …/devices/{id}/controls/copy` | alle übrigen Werte; Vorgaben auf andere Handys übertragen (`device_ids`) |
| `GET /api/mdm/devices/{id}/jobs` | Backup-Aufträge des Geräts, letzte Läufe, was dabei ist |
| `PUT /api/mdm/devices/{id}` | Name (nur Android), Person, E-Mail, Notiz, Besitz, Gruppen |
| `GET /api/mdm/enrollments`, `GET …/enrollments/options` | Einladungen mit Stand (`progress`); was sich hinzufügen lässt (`kinds`), Kinder, Gruppen, ob Mails gehen |
| `POST /api/mdm/enrollments` | Einladung (`user_email` und `send_mail` verschicken sie, `child_id` ordnet das Gerät einem Kind zu, `replaces` stellt ein altes Arbeitsprofil um); Link und QR-Code stehen nur in dieser Antwort |
| `POST /api/mdm/enrollments/{id}/resend`, `DELETE …/enrollments/{id}` | neuer Link, der alte gilt nicht mehr (`send_mail`, `user_email`, `days`); zurückziehen |
| `/api/mdm/profiles`, `/apps`, `/groups`, `/compliance`, `/updates` | anlegen, ändern, löschen |
| `PUT /api/mdm/assignments/{art}/{id}` | Zuweisung ersetzen |
| `GET /api/mdm/catalog?platform=apple\|android` | Einstellungen, die eine Richtlinie enthalten kann |
| `GET /api/mdm/android-agent`, `POST …/refresh`, `POST …/upload` | Verwaltungs-App für Android (nur Betreiber) |

Die Wege `/api/mdm/enroll`, `/api/mdm/apple`, `/api/mdm/android` und `/api/mdm/scep` benutzen nur die Geräte selbst.

## Proxmox verwalten

Unter `/api/pve/manage` lässt sich Proxmox VE komplett steuern – die App nutzt dieselben Wege
(Fähigkeit `pve-manage`). Lesen dürfen alle angemeldeten Benutzer, alles Schreibende nur
Administratoren. Schreibende Aufrufe liefern `{"upid": "UPID:…"}`; Status und Protokoll stehen
dann unter `GET /api/pve/manage/{id}/task?upid=…`.

| Weg | Was |
|---|---|
| `GET /api/pve/manage` | alle Hosts live: Knoten, Gäste (mit zugeordnetem Rechner), Vorlagen, Speicher, Cluster/Quorum |
| `GET /api/pve/manage/{id}/nodes/{node}` · `POST …/action` | Knoten-Zustand, Speicher, Dienste, Tasks · `reboot` (`REBOOT`), `shutdown` (`SHUTDOWN`), `startall`, `stopall` (`STOPALL`) |
| `GET /api/pve/manage/{id}/guests/{node}/{qemu\|lxc}/{vmid}` | Status, Konfiguration, Laufwerke, Netzwerk, Snapshots, Sicherungen, Tasks |
| `POST …/{vmid}/power` | `start`, `shutdown`, `reboot`, `suspend`, `resume`, `stop` (`STOP`), `reset` (nur VM, `RESET`) |
| `PUT …/{vmid}/config` · `POST …/resize` | `{"changes": {…}}` – Name/Hostname, Kerne, Sockel, RAM, Ballooning/Swap, Autostart, Startreihenfolge, Schutz, Gastagent, Tags, Notiz · `{"disk": "scsi0", "size": "+10G"}` |
| `POST …/snapshots` · `POST …/snapshots/{name}/rollback` (`ROLLBACK`) · `DELETE …/snapshots/{name}` | Snapshots |
| `POST …/snapshots/delete` `{"names": [...]}` · `GET /api/pve/manage/{id}/snapshot-jobs/{job}` | mehrere Snapshots eines Gasts löschen – nacheinander im Hintergrund (Proxmox sperrt den Gast je Löschung); Antwort `{"job": {id, status, items, done, failed, total}}` |
| `POST …/backup` | vzdump: `storage`, `mode`, `compress`, `notes`, `protected` |
| `POST …/migrate` · `POST …/clone` · `POST …/destroy` | Migration · Klon (nächste freie ID) · Löschen (`confirm` = VM-ID) |
| `POST /api/pve/manage/{id}/restore` | Sicherung als neuer Gast oder mit `overwrite` über den vorhandenen (`RESTORE`) |
| `POST /api/pve/manage/{id}/backups/delete` | Sicherungsdatei löschen (`DELETE`) |
| `GET /api/pve/manage/{id}/tasks` · `GET …/task?upid=` · `POST …/task/stop` | Tasks, Protokoll, Abbrechen |

Proxmox-Hosts verbinden, ändern und entfernen: `/api/patching/pve/hosts` (Anmeldung mit
Benutzer und Passwort über `POST /api/patching/pve/hosts/connect`; gespeichert wird nur der
API-Token). Bestätigungswörter in Klammern prüft der Server selbst.

## Ereignisstrom

```
GET /api/updates/stream?token=<ticket, Zweck "updates">
```

Server-Sent Events. Ereignisse: `update.available`, `update.cleared`,
`update.state`, `backup.done`, `stack.changed`. Alle 20 Sekunden ein
Lebenszeichen, damit Proxys die Verbindung nicht kappen.

Bewusst kein WebSocket: Es fließt nur in eine Richtung, und SSE läuft ohne
Sonderbehandlung durch jeden Reverse Proxy.

---

## Live zusehen

Nur für Administratoren, regelmäßig abzufragen (die Oberfläche fragt alle 1,5 bis 4 Sekunden).

| Methode | Pfad | Zweck |
|---|---|---|
| `GET` | `/api/live?about=&area=` | Was läuft und was in der letzten Stunde fertig wurde. `about` z. B. `mdm:12`, `nas:3`, `agent:<uid>`; `area` z. B. `phone,backup` |
| `GET` | `/api/live/{id}?after=&mark=` | Ein Vorgang mit Protokoll. `after` und `mark` aus der letzten Antwort mitschicken; bei `reset: true` ersetzt `lines` alles Bisherige |

## GitHub-Webhook

```
POST /api/updates/webhook
X-Hub-Signature-256: sha256=…
```

Von außen erreichbar, aber nicht offen: Ohne gültige HMAC-Signatur und ohne
gesetztes `RIMPERIO_WEBHOOK_SECRET` wird nichts angenommen. Siehe
[Updates](../updates/README.md#sofortmeldung).

---

## Öffentliche Webhooks

```
GET /api/webhook/{id}/call?token={token}
```

Der einzige Endpunkt, der ohne Anmeldung Logdaten liefert. Gebremst auf 60
Aufrufe pro Minute. Siehe [Integrationen](../integrations/README.md#webhooks).

---

## Weiter

- [Agents](../../agent/logship/README.md)
- [Integrationen](../integrations/README.md)
- [Backend](../../server/backend/README.md)
