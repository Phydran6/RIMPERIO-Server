# Integrationen

Webhooks, KI, Mail, Vaultwarden (Zugangsdaten) und die Zusatzdienste.

← [Übersicht](../../README.md) · [Alle Dokumente](../README.md)

---

## Webhooks

Zugriff auf gefilterte Logs **ohne Anmeldung** — gedacht für Abholdienste wie
n8n, Make oder Zapier.

```
GET /api/webhook/{id}/call?token={token}
```

Einrichten unter *Webhooks → Neuer Webhook*: Filter festlegen (Hostname,
Quelle, Level), Höchstzahl der Ergebnisse, ob die Rohzeilen mitkommen. Die
fertige URL kommt in den HTTP-Request-Knoten.

Gebremst auf 60 Aufrufe pro Minute: Der Endpunkt ist ohne Anmeldung erreichbar
und liefert Logdaten — das reicht für Abholdienste und begrenzt zugleich, was
jemand mit geratenen Tokens anrichten kann.

---

## Vaultwarden (Zugangsdaten)

*Integrationen → Zugangsdaten → Vaultwarden* — nur für Administratoren.

Alle Zugänge, die RIMPERIO braucht, liegen an **einer** Stelle – in deinem Vaultwarden:

* NAS-Anmeldungen (Benutzer, Passwort, TOTP-Geheimnis, Geräte-Token der Synology),
* Proxmox-Logins (API-Token oder Benutzer + Passwort; „RIMPERIO · Proxmox <Host>“),
* das Passwort der verschlüsselten Sicherungen („RIMPERIO · Backup-Schlüssel“),
* Zugänge zu Backup-Orten (SMB, SFTP, FTP).

RIMPERIO spricht Vaultwarden **nur per HTTPS** an – über dieselbe Schnittstelle wie die Bitwarden-Apps
(`/identity/connect/token`, `/api/sync`, `/api/ciphers`). Ver- und entschlüsselt wird in RIMPERIO mit dem
Schlüssel des Kontos (PBKDF2 oder Argon2id, AES-256-CBC + HMAC wie Bitwarden); **Vaultwarden sieht nie
einen Klartext**. Die Einträge heißen „RIMPERIO · …“ und liegen im Ordner *RIMPERIO* oder in einer
Sammlung einer Organisation. Wer sie in Vaultwarden ändert (neues NAS-Passwort, neues TOTP), ändert sie
für RIMPERIO – beim nächsten Gebrauch gilt der neue Wert (zwischengespeichert höchstens 5 Minuten).

**Einrichten:**

1. In Vaultwarden ein eigenes Konto für RIMPERIO anlegen (oder eine Organisation, deren Sammlung das Team
   mitliest).
2. Dort *Konto → Sicherheit → Schlüssel → API-Schlüssel anzeigen*: `client_id` (`user.…`) und
   `client_secret`. Damit meldet sich RIMPERIO auch bei aktivem Zwei-Faktor ohne Code an.
3. In RIMPERIO Adresse, E-Mail, **Master-Passwort** (nur damit lassen sich die Einträge entschlüsseln)
   und den API-Schlüssel eintragen → *Verbinden und speichern*. Ohne API-Schlüssel geht auch E-Mail +
   Master-Passwort; bei Zwei-Faktor wird dann einmal ein Code abgefragt und das Gerät gemerkt.
4. Liegen schon Zugänge lokal: *Alle nach Vaultwarden verschieben*.

**Wo der Zugang zu Vaultwarden selbst liegt:** irgendwo muss der erste Schlüssel wohnen. Master-Passwort
und `client_secret` liegen mit AES-256-GCM verschlüsselt in der Datenbank. Der Schlüssel dazu liegt
**außerhalb** des Volumes `app_data` und damit außerhalb jeder Sicherung:

| Reihenfolge | Quelle | |
|---|---|---|
| 1 | `RIMPERIO_SECRET_KEY_FILE` – im Stack `/run/rimperio-secrets/secret_key`, auf dem Host `<install>/secrets/secret_key` (chmod 600) | Standard, legt `install.sh` bzw. das Update an |
| 2 | Umgebungsvariable `RIMPERIO_SECRET_KEY` (≥ 32 Zeichen) | |
| 3 | `secret.key` im Volume `app_data` | Altbestand, nur mit Warnung |

Ohne Vaultwarden liegen auch alle anderen Zugänge so – lokal, aber nie im Klartext.

> **Schlüssel (`secrets/secret_key` bzw. `RIMPERIO_SECRET_KEY`) separat sichern!** Die Sicherung von RIMPERIO
> enthält ihn seit 0.20.0 bewusst **nicht** mehr: wer eine Sicherung erbeutet, soll nicht an das
> Vaultwarden-Master-Passwort kommen. Ohne den Schlüssel sind die lokal abgelegten Zugänge einer Sicherung
> nach dem Zurückspielen nicht lesbar (RIMPERIO meldet dann „Schlüssel fehlt, bitte hinterlegen“).

**Wechsel vom alten Schlüssel im Volume:** Ist ein externer Schlüssel gesetzt und liegt daneben noch die
alte `secret.key`, bleibt sie als Altschlüssel lesbar. Beim Start schreibt RIMPERIO alles auf den neuen
Schlüssel um (auch Klartext-Altbestand wird dabei verschlüsselt). Danach unter *Integrationen → Vaultwarden →
Schlüssel für lokale Geheimnisse* **Alten Schlüssel entfernen**. Einen neuen Schlüssel setzt man genauso:
alte Datei als `RIMPERIO_SECRET_KEY` (oder im Volume) lassen, neue als `secrets/secret_key` hinterlegen,
Backend neu starten, *Neu verschlüsseln*. Einen stillen Rückfall auf ein aus `JWT_SECRET` abgeleitetes
Geheimnis gibt es nicht mehr. `RIMPERIO_SECRETBOX_STRICT=true` lehnt unverschlüsselten Altbestand ab.

> **Rückfall auf eine Version vor 0.20.0** kennt den externen Schlüssel nicht. Das Wartungsskript spielt beim
> Rückfall den Datenbank-Abzug von vor dem Update zurück – das passt. Später von Hand zurückgehen geht nur,
> solange die alte `secret.key` im Volume noch liegt und die Datenbank von davor stammt.

**Master-Passwort nicht speichern (Entsperren nach dem Neustart):** Empfohlen, wenn RIMPERIO aus dem
Internet erreichbar ist. Mit dem Schalter *Master-Passwort nicht speichern* lebt es nur im Arbeitsspeicher –
weder Datenbank noch Volume noch Sicherung enthalten es. Nach jedem Neustart ist der Tresor **gesperrt**:

- Meldung **„Tresor gesperrt“** (Ereignis `vault_locked`, unter *Benachrichtigungen* abschaltbar).
- Backup-Aufträge (Zeitplan), NAS- und FRITZ!Box-Abfragen **pausieren**, sofern Zugänge in Vaultwarden
  liegen. Fällige Aufträge laufen nach dem Entsperren nach. Von Hand Gestartetes scheitert mit klarer Meldung.
- Ein Administrator entsperrt unter *Integrationen → Vaultwarden* mit Master-Passwort **und eigenem
  Zweitfaktor** (TOTP oder Backup-Code). Das Konto braucht dafür Zwei-Faktor; ebenso zum Einschalten.
- *Jetzt sperren* wirft das Passwort sofort aus dem Speicher.
- Abschalten des Schalters speichert das Master-Passwort wieder verschlüsselt (dazu muss der Tresor entsperrt
  sein oder das Passwort neu eingegeben werden).

Auch eine Sicherung vor einem Eingriff braucht bei gesperrtem Tresor ein eigenes Passwort, wenn der
Backup-Schlüssel des Servers in Vaultwarden liegt.

**Eigenes Vaultwarden-Konto!** Mit dem hinterlegten Master-Passwort lässt sich der *ganze* Tresor des Kontos
öffnen. Deshalb ein Konto nur für RIMPERIO (z. B. `rimperio@…`) mit nur den nötigen Einträgen – nie das
persönliche. *Verbinden* und *Testen* zählen die Einträge außerhalb des RIMPERIO-Ordners bzw. der Sammlung
und warnen, wenn es welche gibt.

**Abschalten** stellt nur neue Zugänge wieder auf lokal; vorhandene Einträge werden weiter aus Vaultwarden
gelesen. Entfernt RIMPERIO einen Zugang (NAS entfernt), landet der Eintrag im **Papierkorb** von Vaultwarden.

| Methode | Pfad | |
|---|---|---|
| GET/PUT/DELETE | `/api/vault/config` | Einstellung (Geheimnisse leer = unverändert); PUT verbindet und prüft, 409 `need_totp: …` bei fehlendem Code |
| POST | `/api/vault/test` | anmelden und Tresor lesen |
| POST | `/api/vault/migrate` | lokale Zugänge nach Vaultwarden |
| GET | `/api/vault/entries` | alle Zugänge mit Verwendung (ohne Inhalt) |
| POST | `/api/vault/entries/{id}/check` | lesbar? (ohne Inhalt) |
| GET | `/api/vault/key` | Schlüssel für lokale Geheimnisse: Quelle, Altschlüssel, unlesbare Einträge |
| POST | `/api/vault/key/reencrypt` | alles auf den aktuellen Schlüssel umschreiben |
| POST | `/api/vault/key/retire-legacy` | alte `secret.key` aus dem Volume entfernen (nur wenn danach alles lesbar ist) |
| POST | `/api/vault/unlock` | `{master_password, mfa_code, totp?}` – Tresor nach Neustart entsperren (5/min) |
| POST | `/api/vault/lock` | Master-Passwort sofort aus dem Arbeitsspeicher werfen |

---

## KI-Auswertung

*Automatisierung → KI-Auswertung* — einrichten dürfen nur Administratoren.

Mehrere Wege, keiner davon voreingestellt (eigene KI wie Open WebUI oder Ollama: [weiter unten](#in-rimperio-einrichten)):

| Weg | Was passiert | Wann sinnvoll |
|-----|--------------|---------------|
| **Aus** | nichts verlässt den Server | Voreinstellung |
| **Claude-Abo (Pro/Max)** | über das offizielle Claude Code im Backend, angemeldet mit dem eigenen Abo | Claude ohne API-Guthaben – wie in der Claude-App ([unten](#claude-über-das-abo-ohne-api-guthaben)) |
| **Claude (Anthropic)** | direkt an die API (braucht Guthaben in der Console) | „Erklär mir diese 200 Zeilen“ |
| **ChatGPT (OpenAI)** | direkt an die API | dasselbe, anderer Anbieter |
| **Gemini (Google)** | direkt an die Gemini-API | dasselbe, Schlüssel aus Google AI Studio |
| **OpenRouter** | über openrouter.ai an das gewählte Modell | ein Schlüssel für Claude, GPT, Gemini, Llama, Mistral, DeepSeek … |
| **n8n extern** | an einen Webhook außerhalb | wenn n8n schon läuft |
| **n8n als Container** | an das n8n daneben | alles auf einer Maschine |

**Warum so viele?** n8n kann mehr — Telegram, Ticketsystem, Datenbanken. Es ist
aber ein weiteres System, das laufen und gepflegt werden muss. Wer nur eine
Erklärung zu ein paar Logzeilen will, braucht das nicht.

> **Was den Server verlässt:** Bei jedem Weg außer „Aus“ gehen die
> **ausgewählten Logzeilen** an den eingestellten Empfänger. Das steht auch so
> in der Oberfläche. Der Knopf *Vorschau* zeigt vorher genau, was gesendet
> würde — Zeichenzahl, geschätzte Token und die ersten Zeilen im Klartext.

### Claude über das Abo (ohne API-Guthaben)

Die Anthropic-API rechnet über Guthaben in der Console ab – ein Claude-Abo (Pro, Max) gilt dort nicht
(Meldung „Your credit balance is too low“). Das Abo gilt aber für Claude Code. Der Weg **Claude-Abo (Pro/Max)**
startet deshalb das offizielle Claude Code im Backend-Container.

**Einrichten mit dem Assistenten (ab 0.49.0, ohne Kommandozeile)** – im Browser unter *Integrationen →
KI-Anbieter* oder in der App unter *Mehr → KI verbinden*:

1. „Claude-Abo (Pro/Max)“ wählen, **Mit Claude-Konto anmelden** tippen.
2. Die Anmeldeseite von Claude öffnet sich. Mit dem Konto anmelden, das das Abo hat, „Autorisieren“ klicken.
3. Den Code, den Claude danach zeigt, kopieren und in RIMPERIO einfügen, **Fertig**. RIMPERIO speichert das
   Token und testet die Verbindung.

Dahinter startet RIMPERIO das unveränderte `claude setup-token` im Backend und gibt den Code weiter – genau
wie man ihn sonst ins Terminal tippen würde. Angemeldet wird bei Anthropic, RIMPERIO sieht kein Passwort.

**Von Hand** (wie bisher, z. B. wenn das Backend claude.ai nicht erreicht): auf einem eigenen Rechner Claude
Code installieren (`curl -fsSL https://claude.ai/install.sh | bash`, Windows: `irm https://claude.ai/install.ps1 | iex`),
`claude setup-token` ausführen und das Token (`sk-ant-oat…`) unter „Token lieber von Hand einfügen“ eintragen.

Modell: `sonnet` schont das Limit, `opus` ist gründlicher.

**Token-Ablauf:** Das Token gilt ein Jahr. RIMPERIO zeigt, bis wann („Token gültig bis …, noch N Tage“), und
erinnert 30, 7 und 1 Tag vorher sowie beim Ablauf (Glocke und App). Erneuern = den Assistenten noch einmal
durchlaufen; ganz automatisch geht es nicht, weil Anthropic dafür eine Anmeldung im Browser verlangt. Lehnt
Claude das Token vorher ab (z. B. abgemeldet), steht dort „Token ungültig“. Für Tokens, die vor 0.49.0
gespeichert wurden, ist das Datum geschätzt.

**Nutzungslimit wie in der Claude-App:** Jede Anfrage zählt gegen die Limits des Abos – auch die automatischen
(Update-Einschätzung, Analyse-Chat per Telegram). RIMPERIO zeigt die Auslastung (Balken in den Einstellungen,
Hinweis ab „fast erreicht“). Ist das Limit erreicht, steht im KI-Chat, in der Log-Auswertung und in der App
„Limit erreicht – wieder verfügbar um 15:45 Uhr“, und bis dahin geht keine Anfrage raus (HTTP 429).

Gut zu wissen:

- Claude Code läuft **ohne Werkzeuge** (kein Terminal, keine Dateien, kein MCP), nur bei der Update-Einschätzung
  mit Websuche – der Backend-Container steuert den Host, da gehört keine KI mit Shell hinein.
- Nur für das **eigene Abo und die eigene Nutzung**. Ein Abo für andere bereitzustellen (z. B. für Kunden),
  erlaubt Anthropic nicht – dafür einen API-Schlüssel nehmen.
- Claude Code kommt mit dem Backend-Image. Meldet der Test „nicht installiert“, war beim letzten Update
  `downloads.claude.ai` nicht erreichbar: RIMPERIO erneut aktualisieren.

### Einrichten

1. Weg wählen.
2. API-Schlüssel bzw. Webhook-Adresse eintragen. Der Schlüssel wird **nie**
   zurückgegeben — die Oberfläche zeigt nur, *dass* einer hinterlegt ist. Ein
   leeres Feld beim Speichern heißt „unverändert lassen“.
3. Höchstzahl der Zeilen festlegen (Standard 100, Maximum 500). Ohne Grenze
   schickt ein unbedachter Klick den halben Logbestand ins Internet — und die
   Rechnung kommt später.
4. *Verbindung testen* — läuft mit einer **erfundenen** Logzeile, nicht mit
   echten Daten.
5. Optional für alle angemeldeten Benutzer freigeben. Standardmäßig dürfen nur
   Administratoren fragen.

### Mehrere KIs zugleich und Ausweichen

Neben der **Haupt-KI** (oben eingerichtet) lassen sich unter *Weitere KIs* bis zu zehn weitere anlegen –
jede mit eigenem Weg, Modell und Schlüssel, z. B. das Claude-Abo als Haupt-KI und **Ollama** im eigenen Netz
dazu. Unter *KI je Bereich* legt man fest:

- **Ausweichen (allgemein):** die KIs, die der Reihe nach gefragt werden, wenn die erste scheitert. Typisch:
  Ollama anhaken.
- **Je Bereich** (Logs auswerten, Logzeile erklären, Updates einschätzen, DB-Update prüfen, Analyse-Chat):
  welche KI zuerst fragt („Haupt-KI“ oder eine weitere) und worauf ausgewichen wird („wie allgemein“,
  „nicht ausweichen“ oder eine bestimmte KI). Darunter steht, wer in welcher Reihenfolge fragt.

Ausgewichen wird, wenn eine KI nicht antwortet: **Claude-Abo-Limit erreicht** (dann fragt RIMPERIO das Abo bis
zum Zurücksetzen gar nicht erst und geht gleich zur nächsten KI), Gegenstelle nicht erreichbar, Zeitüberschreitung
oder ein Fehler des Anbieters. Die Antwort zeigt, welche KI geantwortet hat, und z. B. „„Claude-Abo“ Limit
erreicht – geantwortet hat „Ollama““. Der Hinweis „Limit erreicht“ in Chat und App wird dann zur Info, gefragt
werden kann weiter.

**Je Anfrage wählen:** Im KI-Chat und bei *Fragen* (KI-Auswertung) gibt es die Auswahl *KI: automatisch*
(Zuordnung mit Ausweichen) oder *nur …* – dann fragt genau diese KI, ohne Ausweichen.

Gut zu wissen:

- Anweisungen (Prompts), Höchstzahl der Zeilen und die Freigabe für Benutzer gelten für alle KIs gemeinsam.
- Das Claude-Abo gibt es nur einmal (ein Abo, ein Limit) – als Haupt-KI oder als weitere KI.
- Bei den Updates fällt die Websuche über die KI weg, wenn eine KI ohne Websuche einspringt; eingeschätzt wird
  trotzdem.
- Lokale KIs (Ollama, Open WebUI mit lokalem Modell) sind meist langsamer und weniger gründlich – als Ausweich
  aber genau richtig, und die Logzeilen bleiben im Haus.

### Gemini (Google)

Ein Schlüssel aus Google AI Studio (<https://aistudio.google.com/api-keys>, beginnt meist mit
`AIza…`). RIMPERIO spricht Googles OpenAI-kompatible Schnittstelle
(`generativelanguage.googleapis.com/v1beta/openai/`), eine Adresse muss man nicht eintragen.
Vorgabemodell ist `gemini-helium`; *Modelle laden* zeigt die Text-Modelle des Schlüssels
(Gemini und Gemma, ohne Sprach-, Bild-, Live-, Decision- und Einbettungsmodelle). Google listet
auch Modelle, die der Schlüssel nicht (mehr) benutzen darf; RIMPERIO probiert deshalb jedes mit
einer winzigen Anfrage (nur „ok“, keine Logs) und blendet gesperrte aus. Das Ergebnis gilt eine
Stunde. Modelle, die nur gerade überlastet sind (HTTP 503), bleiben in der Liste.

- **Kostenlose Stufe:** geht ohne Abrechnung, mit Ratenlimits. Google darf die Eingaben dort aber
  zur Verbesserung seiner Produkte nutzen – bei Logdaten mit Benutzernamen und internen Adressen
  abwägen.
- **Bezahlte Stufe:** Abrechnung im Google-Cloud-Projekt des Schlüssels aktivieren; dann werden
  die Eingaben nicht dafür verwendet.
- Websuche bei der Update-Einschätzung gibt es über diesen Weg nicht; eingeschätzt wird ohne.
- Antwortet Google mit „API key not valid“, stimmt der Schlüssel nicht; HTTP 429 heißt
  Ratenlimit (kostenlose Stufe) erreicht.

### OpenRouter

Ein Schlüssel (`sk-or-…`, unter <https://openrouter.ai/settings/keys>) für viele Modelle.
*Modelle laden* zeigt alle Modelle mit Preis je 1 Mio. Token (Eingabe / Ausgabe), die
kostenlosen stehen oben; der Name hat die Form `anbieter/modell`.

**Kostenlos (Vorgabe):** `openrouter/free` nimmt jeweils eines der kostenlosen Modelle, dazu
alle Modelle mit `:free` am Ende (z. B. `google/gemma-4-31b-it:free`). Dafür braucht der
Schlüssel **kein Guthaben**. Es gilt ein Tageslimit für Anfragen, und die Anbieter dürfen die
Eingaben je nach Modell zum Training verwenden – für vertrauliche Logdaten abwägen.

**Bezahlt:** alle anderen Modelle, z. B. `anthropic/claude-sonnet-4.5`, auch der Router
`openrouter/auto` (sucht selbst ein Modell aus, meist ein bezahltes). Dafür muss bei
OpenRouter Guthaben (*Credits*) aufgeladen sein, sonst antwortet OpenRouter mit HTTP 402.

- Die Logzeilen gehen an OpenRouter **und** an den Anbieter des Modells. Was dort gespeichert
  wird, legt man in den OpenRouter-Einstellungen fest (*Privacy*: Logging, Training).
- RIMPERIO meldet sich bei OpenRouter nur mit dem Namen „RIMPERIO“ (`X-Title`), nicht mit der
  Adresse des Servers.
- Websuche bei der Update-Einschätzung (*Update-Quellen → Websuche → über die KI*): läuft über
  das Web-Plugin von OpenRouter und kostet je Anfrage Guthaben – deshalb nur bei bezahlten
  Modellen; bei kostenlosen wird ohne Websuche eingeschätzt.
- HTTP 402 heißt: Guthaben aufgebraucht – Credits aufladen oder ein kostenloses Modell wählen.

### Was gesendet wird

Nicht die Rohzeilen, sondern die **zerlegte** Fassung: Zeitstempel, Host, Level,
Quelle, die lesbare Zusammenfassung und die erkannten Felder. Eine
Firewall-Zeile mit dreißig `key=value`-Paaren kostet sonst mehr Zeichen, als sie
an Erkenntnis bringt. Rohzeilen kommen nur mit, wenn man es anhakt.

### Fertiger n8n-Workflow

Unter [`n8n/`](../../server/n8n/README.md) liegt ein Telegram-Bot, der Logs vom
Webhook holt, von Claude auswerten lässt und die Antwort in den Chat schickt.

---

## Analyse-Chat

„Was ist los?“ fragen – und RIMPERIO sucht **selbst** zusammen, was dazugehört,
statt dass man vorher Logzeilen markiert. Die KI antwortet mit *„Das hier könnte
es sein: …“*, belegt mit den passenden Logzeilen (`[#ID]`) und sagt, was zu tun ist.

**Was RIMPERIO zu jeder Frage prüft** (`server/backend/app/chat.py`):

| Teil | Was |
|------|-----|
| Geräte | in der Frage genannte (Name, Kurzname, IP) mit letzter Meldung, CPU/RAM/Platte, Wartung; alle offline Rechner |
| Logzeilen | vom genannten Gerät (Fehler zuerst, dann das Neueste), Zeilen mit den Stichworten der Frage, Warnungen und Fehler im Zeitraum – höchstens `max_logs` aus der KI-Einstellung |
| Häufungen | über **alle** Zeilen im Zeitraum: Fehler je Gerät, häufigste Meldungen |
| Zustände | aktive Alarme, fehlgeschlagene Prüfungen, NAS mit Problemen, fehlgeschlagene Patch-Läufe, offene Meldungen; für Betreiber das Systemtagebuch |

Der Zeitraum ist 24 h – oder steht in der Frage („letzte 3 Stunden“, „seit 2 Tagen“,
„heute Nacht“, „diese Woche“). Die KI ist die oben eingestellte (Claude, ChatGPT,
OpenRouter, Open WebUI, Ollama … oder ein n8n-Workflow); die Anweisung lässt sich unter
*KI-Auswertung → Anweisungen → Analyse-Chat* anpassen. Wer fragen darf: wie bei der
KI-Auswertung (Admins, oder alle, wenn freigegeben). Kunden-Konten bekommen nur
ihren eigenen Lagebericht.

> **Was den Server verlässt:** der Lagebericht (Gerätenamen, Alarme, ausgewählte
> Logzeilen) geht an die eingestellte KI – mit Open WebUI/Ollama im eigenen Netz
> bleibt alles im Haus.

### Drei Wege

| Weg | Einrichten | Endpunkt |
|-----|-----------|----------|
| **App** | nichts – *Übersicht → „Was ist los?“* bzw. *Mehr → Analyse-Chat*, auch *Gerät → Fragen* | `POST /api/app/chat` |
| **Telegram, nativ** | *Meldungen → Telegram*: Bot-Token, **Analyse-Chat** einschalten, erlaubte Chat-IDs (leer = Chat-ID der Meldungen). Eigene ID: dem Bot `/id` schreiben | Long-Polling, kein offener Port |
| **n8n** | Webhook anlegen (*Automatisierung → Webhooks*), Workflow [`analyse-chat-telegram.json`](../../server/n8n/README.md#analyse-chat-per-telegram-über-n8n) importieren – oder eigenen Bot (Teams, Slack, Signal …) bauen | `POST /api/webhook/{id}/chat?token=…` |

Telegram-Befehle: `/neu` (Verlauf vergessen), `/stunden 6` (Zeitraum), `/id`, `/hilfe`.
Nativ und n8n **nicht am selben Bot**: Telegram liefert entweder an einen Webhook
(n8n) oder an den Abholer (RIMPERIO). Den Konflikt zeigt *Meldungen → Telegram* an.

**n8n-Endpunkt** – Anfrage und Antwort:

```http
POST /api/webhook/3/chat?token=…
{"question": "Warum ist nas2 offline?", "conversation": "123456789"}

→ {"answer": "Das hier könnte es sein: …", "text": "…", "summary": "Geprüft: 96 Logzeilen (von 8.412) · 1 Alarm · 24 h",
   "evidence": [{"id": 4711, "ts": "…", "host": "nas2", "level": "error", "text": "…"}],
   "checked": {…}, "focus_hosts": ["nas2"], "hours": 24, "model": "…", "provider": "anthropic"}
```

Ohne `history` merkt sich RIMPERIO den Verlauf je `conversation` eine Stunde lang,
`"reset": true` vergisst ihn. Ein Hostnamen-Filter des Webhooks grenzt die Logzeilen
ein. 20 Aufrufe je Minute.

**n8n als KI dahinter:** Steht die KI-Auswertung auf *n8n*, bekommt der Workflow
`{"kind": "chat", "system", "question" (Frage + Lagebericht, fertig für die KI),
"messages" (Verlauf), "user_question", "report", "stats", "logs"}` und antwortet mit
`{"answer": "…"}`. Vorlage: [`ki-backend.json`](../../server/n8n/README.md#ki-über-n8n).

---

## Mail

*Einstellungen → E-Mail* — nur für Administratoren.

**Anbieter anklicken, der Assistent erledigt den Rest.** Für jeden gängigen
Anbieter gibt es eine Kachel mit eigenem Assistenten. Gespeichert wird erst,
wenn die Anmeldung geprüft ist; danach lässt sich direkt eine Probemail
schicken.

| Anbieter | Wie | Was du tust |
|----------|-----|-------------|
| **Microsoft 365** | Microsoft Graph, App-Registrierung entsteht automatisch | mit einem Globalen Administrator bei Microsoft anmelden |
| **Google / Gmail** | smtp.gmail.com:587 | App-Passwort anlegen (Link im Assistenten) |
| **GMX** | mail.gmx.net:587 | im Postfach „POP3 und IMAP Zugriff erlauben“ einschalten |
| **WEB.DE** | smtp.web.de:587 | im Postfach „POP3 und IMAP Zugriff erlauben“ einschalten |
| **T-Online** | securesmtp.t-online.de:465 | separates E-Mail-Passwort anlegen |
| **IONOS, STRATO, Posteo, mailbox.org** | fester Server | Adresse + Passwort |
| **iCloud, Yahoo** | fester Server | App-Passwort anlegen |
| **Anderer Mailserver** | SMTP, alles von Hand | Server, Port, Anmeldung |
| **Postfix auf diesem Server** | eigener Container, optional Smarthost | Profil `postfix` einschalten |

### Microsoft 365 ohne Entra-Portal

1. Absenderpostfach wählen (leer = das Konto des anmeldenden Admins; ein
   freigegebenes Postfach ohne Lizenz geht auch).
2. *Bei Microsoft anmelden* zeigt einen Code. Auf
   <https://microsoft.com/devicelogin> eingeben, mit einem **Globalen
   Administrator** anmelden und *Im Namen Ihrer Organisation zustimmen*
   anhaken. Das Verfahren braucht keine Redirect-Adresse, funktioniert also
   auch, wenn RIMPERIO nur im LAN erreichbar ist.
3. RIMPERIO legt an: App-Registrierung *RIMPERIO Mailversand*, das
   Anwendungsrecht `Mail.Send` mit Admin-Zustimmung und ein Client-Geheimnis
   (24 Monate; kürzer, wenn eine Richtlinie das verlangt). Eine frühere
   RIMPERIO-App im selben Mandanten wird gelöscht.
4. Das Admin-Token wird verworfen. Gespeichert werden nur Mandant, App-ID und
   Geheimnis.

Angemeldet wird über die öffentliche Microsoft-App *Microsoft Graph Command
Line Tools* (die von `Connect-MgGraph`) mit den Rechten
`Application.ReadWrite.All` und `AppRoleAssignment.ReadWrite.All`.

`Mail.Send` als Anwendungsrecht darf von **jedem** Postfach im Mandanten
senden. Begrenzen lässt sich das nur in Exchange Online. Den fertigen
PowerShell-Befehl (`New-ApplicationAccessPolicy`) zeigt die Mail-Seite nach
der Einrichtung an.

Blockiert eine Richtlinie für bedingten Zugriff die Anmeldung per Gerätecode,
gibt es im Assistenten *Vorhandene App-Registrierung eintragen* (Mandant,
App-ID, Geheimnis).

Läuft das Geheimnis ab, warnt die Seite 30 Tage vorher. Zum Erneuern den
Assistenten einfach noch einmal durchlaufen.

### Warum Google kein „Anmelden und fertig“ hat

Google erlaubt nicht, OAuth-Clients für Gmail per API anzulegen, und für
Gmail-Rechte ist das Gerätecode-Verfahren gesperrt. Ein gemeinsamer
RIMPERIO-Client müsste eine kostenpflichtige Sicherheitsprüfung bei Google
durchlaufen. Das App-Passwort ist der Weg, den Google für genau diesen Fall
vorsieht.

### Postfix-Container

Was eingetragen wird, schreibt das Backend nach `data/postfix/settings.env`;
der Container liest das beim Start. Der Knopf *Erzeugte Postfix-Konfiguration*
zeigt, was in der Datei steht.

Beim Container lässt sich zusätzlich ein **Smarthost** eintragen. Meist nötig:
Die wenigsten Anschlüsse dürfen selbst zustellen (Port 25 gesperrt, kein
PTR-Eintrag). Dann übergibt Postfix an den Provider.

Der Container nimmt nur aus dem Docker-Netz an. Ein offenes Relay im Internet
ist binnen Stunden als Spamschleuder in Benutzung.

Braucht das Profil `postfix` unter *RIMPERIO-Server → Zusatzdienste*.

**Benachrichtigungen:** Wann eine Mail verschickt wird, steht für alle Wege
gemeinsam unter *Benachrichtigungen*.

---

## Portainer

Container-Oberfläche im Browser: Zustände, Protokolle, Konsole.

Standardmäßig nur vom Server selbst erreichbar (`127.0.0.1:9000`). Wer aus dem
Netz herankommen will, setzt `PORTAINER_BIND=0.0.0.0` — und sollte vorher HTTPS
einrichten.

Zugangsdaten: *RIMPERIO-Server → Zusatzdienste → Zugangsdaten anzeigen*. Dort lässt sich
auch ein neues Passwort setzen.

> Portainer bekommt den Docker-Socket **nur lesend**. Die Oberfläche zeigt damit
> alles an, kann aber nichts starten, stoppen oder löschen. Wer auch verwalten
> will, nimmt das `:ro` in [`server/deploy/optional.yml`](../../server/deploy/optional.yml)
> heraus — und weiß, worauf er sich einlässt: Schreibzugriff auf den Socket ist
> faktisch root auf dem Server.

---

## Open WebUI

KI-Oberfläche, die dieselbe Schnittstelle spricht wie OpenAI — dahinter aber
das Modell hat, das man selbst wählt.

**Warum das interessant ist:** Mit einem lokalen Modell über Ollama verlässt
bei der KI-Auswertung **keine einzige Logzeile den Server**. Für Logdaten, in
denen Benutzernamen, interne Adressen und Fehlermeldungen stehen, ist das oft
der Unterschied zwischen „geht“ und „geht nicht“.

Ollama selbst ist bewusst **nicht** Teil dieses Stacks: Ein Sprachmodell will
mehrere Gigabyte Arbeitsspeicher und möglichst eine Grafikkarte, und das gehört
nicht nebenbei auf einen Log-Server. In die `.env` kommt die Adresse einer
vorhandenen Installation:

```
OLLAMA_BASE_URL=http://192.168.1.50:11434
```

### In RIMPERIO einrichten

*Integrationen → KI-Anbieter*. Drei Wege zu einer eigenen KI – alle mit
Modellauswahl („Modelle laden“ zeigt die Modelle der Gegenstelle als Liste; der
Name lässt sich auch von Hand eintragen):

| Weg | Adresse | Schlüssel |
|---|---|---|
| **Open WebUI** | die Adresse, unter der Open WebUI im Browser aufgeht, z. B. `https://ki.firma.de` – ohne `/api`. Läuft der Zusatzdienst auf dem RIMPERIO-Server: `http://openwebui:8080` | Pflicht: in Open WebUI *Profil → Einstellungen → Konto → API-Schlüssel* (`sk-…`). Fehlt der Punkt: *Admin-Bereich → Einstellungen → Allgemein → API-Schlüssel aktivieren* |
| **Ollama direkt** | `http://IP-DES-KI-RECHNERS:11434` oder die HTTPS-Adresse eines Reverse Proxys. Ollama muss von außen erreichbar sein: `OLLAMA_HOST=0.0.0.0` | nur, wenn ein Proxy einen Token verlangt |
| **OpenAI-kompatibel** | LM Studio, vLLM, LiteLLM, LocalAI … – mit oder ohne `/v1` | je nach Dienst |

- `localhost`/`127.0.0.1` geht nicht: aus Sicht von RIMPERIO ist das der eigene Container.
- Selbst signiertes Zertifikat: „Zertifikat prüfen“ ausschalten.
- Ältere Fassungen schlugen `http://rimperio-openwebui:8080` vor – das antwortet nur, wenn
  Open WebUI als Zusatzdienst auf demselben Server läuft.

### Anweisungen je Bereich

Für jeden Bereich, in dem RIMPERIO die KI fragt (Logs auswerten, Logzeile erklären,
Updates einschätzen, DB-Update prüfen), gibt es Vorlagen – z. B. „Sicherheit /
Angriffe“ oder „Ausführlich für Einsteiger“ – und eine frei änderbare Anweisung.
Bei Bereichen mit fester Antwortform wird die eigene Anweisung angehängt, das
Antwortformat bleibt.

---

## n8n als Container

Läuft neben RIMPERIO, erreichbar unter `127.0.0.1:5678`. Anmeldung ist Pflicht —
ohne stünde die Oberfläche offen, und mit ihr jeder hinterlegte Zugang zu
Telegram, Mail oder KI-Anbietern.

Zugangsdaten wie bei Portainer unter *RIMPERIO-Server → Zusatzdienste*.

Für die KI-Auswertung ist die interne Adresse
`http://rimperio-n8n:5678/webhook/rimperio` einzutragen — dann bleiben die Daten im
Docker-Netz, solange der Workflow sie nicht weitergibt.

---

## Weiter

- [API](../api/README.md)
- [Installation → Zusatzdienste](../install/README.md#zusatzdienste)
- [n8n-Workflows](../../server/n8n/README.md)
