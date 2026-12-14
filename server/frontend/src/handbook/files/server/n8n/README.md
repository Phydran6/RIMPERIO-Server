# n8n-Workflows

Fertige Abläufe für n8n. Importieren, Zugangsdaten zuweisen, aktivieren.

← [Übersicht](../../README.md) · [Integrationen](../../docs/integrations/README.md) · [Alle Dokumente](../../docs/README.md)

| Datei | Was sie tut |
|-------|-------------|
| [`rimperio.json`](rimperio.json) | Grundgerüst: Logs vom Webhook holen und weiterverarbeiten |
| [`analyse-chat-telegram.json`](analyse-chat-telegram.json) | **Analyse-Chat per Telegram:** Frage an RIMPERIO, RIMPERIO prüft Logs, Alarme, Checks selbst und antwortet |
| [`ki-backend.json`](ki-backend.json) | **KI über n8n:** RIMPERIO fragt (Analyse-Chat, Log-Auswertung), n8n antwortet mit Claude |
| [`telegram-chat-flow.json`](telegram-chat-flow.json) | Älterer Telegram-Bot: holt Logs vom Webhook, n8n analysiert selbst (unten beschrieben) |

## n8n selbst betreiben

Zwei Wege:

* **Vorhandenes n8n** — irgendwo im Netz. Für die KI-Auswertung im Web-UI unter
  *Automatisierung → KI-Auswertung* den Weg **„n8n extern"** wählen und die Webhook-Adresse
  eintragen.
* **Als Container neben RIMPERIO** — unter *RIMPERIO-Server → Zusatzdienste* einschalten.
  Die Adresse ist dann `http://rimperio-n8n:5678/webhook/rimperio`, und die Daten
  bleiben im Docker-Netz.

---

## Analyse-Chat per Telegram über n8n

Der Bot reicht die Frage an RIMPERIO weiter (`POST /api/webhook/{id}/chat`). RIMPERIO
stellt den Lagebericht selbst zusammen (genannte Geräte, Logzeilen, Häufungen, Alarme,
fehlgeschlagene Prüfungen, offline Geräte, NAS, Meldungen), fragt die unter
*KI-Auswertung* eingestellte KI und schickt die Antwort mit Belegen zurück.

> Geht auch **ohne n8n**: *Meldungen → Telegram → Analyse-Chat* einschalten. Nicht beides
> am selben Bot – Telegram liefert entweder an n8n (Webhook) oder an RIMPERIO.

1. In RIMPERIO unter *Automatisierung → Webhooks* einen Webhook anlegen (ID und Token
   stehen dort). Ein Hostnamen-Filter grenzt die Logzeilen ein.
2. In n8n **Import from File → `analyse-chat-telegram.json`**.
3. Im Node **„RIMPERIO prüft und fragt die KI“** die Adresse ersetzen:
   `REPLACE_WITH_YOUR_RIMPERIO_URL/api/webhook/REPLACE_WITH_WEBHOOK_ID/chat?token=REPLACE_WITH_WEBHOOK_TOKEN`.
4. Im Node **„Chat freigeschaltet?“** `REPLACE_WITH_ALLOWED_CHAT_ID` durch deine Chat-ID ersetzen –
   der Bot sieht alles, was ein Betreiber sieht. Wer nicht freigeschaltet ist, bekommt seine ID genannt.
5. Telegram-Credential in den drei Telegram-Nodes wählen, Workflow aktivieren.

`/neu` im Chat vergisst den Verlauf; sonst merkt sich RIMPERIO die letzten Runden je
Chat eine Stunde lang.

## KI über n8n

Steht *KI-Auswertung* auf **n8n extern** oder **n8n als Container**, schickt RIMPERIO
Analyse-Chat und Log-Auswertung an diesen Workflow (Webhook-Pfad `rimperio`, beim
Container also `http://rimperio-n8n:5678/webhook/rimperio`). `ki-backend.json` nimmt
`question` und `system`, fragt Claude und antwortet `{"answer": "…"}`.

| Feld | Inhalt |
|------|--------|
| `kind` | `chat` (Analyse-Chat), `text` (freie Anfrage) – fehlt bei der Log-Auswertung |
| `question` | fertige Nachricht für die KI (beim Chat: Frage + Lagebericht) |
| `system` | Anweisung aus *KI-Auswertung → Anweisungen* |
| `messages` | Chat: Verlauf `[{role, content}]`, letzte = `question` |
| `user_question`, `report`, `stats`, `logs`, `channel` | Chat: Frage ohne Bericht, Bericht als Text, Zahlen, Logzeilen, `app`/`telegram`/`n8n` |

---

## Telegram-Bot mit Claude-Analyse (älter)

Telegram-Bot, der auf Anfrage Logs von einem RIMPERIO-Webhook abholt und sie von Claude (Anthropic) analysieren lässt. Antwort kommt zurück in den Telegram-Chat.

## Flow

1. **Telegram-Trigger** — User schreibt dem Bot eine Frage.
2. **HTTP Request** — Logs werden vom RIMPERIO-Webhook geholt.
3. **IF-Node** — Prüft, ob überhaupt Logs zurückgekommen sind.
4. **Code-Node** — Formatiert die Logs für den LLM-Input.
5. **AI Agent (Claude Haiku 4.5)** — Beantwortet die User-Frage anhand der Logs.
6. **Code-Node** — Trennt `CHATID:` aus der Antwort heraus.
7. **Telegram** — Schickt die Analyse zurück an den User.

## Setup

### 1. Workflow importieren
In n8n: **Workflows → Import from File → `telegram-chat-flow.json`** auswählen.

### 2. Credentials anlegen
Folgende Credentials in n8n einrichten und im Workflow zuweisen:

| Credential-Typ        | Wofür                              |
|-----------------------|------------------------------------|
| `Anthropic API`       | Anthropic Chat Model (Claude)      |
| `Telegram Bot`        | Telegram Trigger + 2x Telegram Send|

Im JSON stehen aktuell die Platzhalter `REPLACE_WITH_YOUR_ANTHROPIC_CREDENTIAL_ID` und `REPLACE_WITH_YOUR_TELEGRAM_CREDENTIAL_ID`. Nach dem Import einfach in den jeweiligen Nodes die echten Credentials auswählen — die Platzhalter werden dann überschrieben.

### 3. RIMPERIO-Webhook eintragen
Im Node **„Logs werden vom RIMPERIO geholt"** den Platzhalter `REPLACE_WITH_YOUR_RIMPERIO_WEBHOOK_URL` durch deine eigene RIMPERIO-Webhook-URL ersetzen (inkl. Token, falls erforderlich).

### 4. Aktivieren
Workflow steht standardmäßig auf `active: false`. Nach dem Setup oben rechts in n8n aktivieren.

## Anpassen

- **Modell wechseln**: Im Node „Anthropic Chat Model" das Modell ändern (z.B. auf `claude-sonnet-4-5` für komplexere Analysen).
- **System-Prompt**: Im Node „AI Agent" unter `Options → System Message` — dort sind die Formatierungs- und Verhaltensregeln definiert.
- **Sprache**: Aktuell deutsch, im System-Prompt anpassbar.

## Hinweise

- Der Bot antwortet nur auf konkrete Fragen — keine ungefragten Gesamt-Zusammenfassungen.
- Telegram-Plaintext, kein Markdown (sonst Render-Probleme).
- Die `CHATID:`-Zeile am Ende der LLM-Antwort ist ein Workaround, um den Chat-Kontext durch den Agent-Node durchzureichen.

---

## Ohne n8n geht es auch

Wer nur „erklär mir diese Logzeilen" will, braucht n8n nicht: RIMPERIO kann Claude
und ChatGPT auch direkt ansprechen. Siehe
[Integrationen → KI-Auswertung](../../docs/integrations/README.md#ki-auswertung).
