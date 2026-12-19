# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.19.18.30.00
# Beschreibung: RIMPERIO - Backend API Dockerfile; bringt Claude Code (offizielles
#               CLI aus Anthropics signiertem apt-Repository) fuer den KI-Weg
#               "Claude-Abo" mit
# ==============================================================================

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
# gcc wird nur zum Bauen der Python-Pakete gebraucht und fliegt danach wieder
# raus: ein Compiler im laufenden (privilegierten) Container ist ein Werkzeug
# fuer Angreifer, nicht fuer uns.
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc busybox-static util-linux && \
    pip install --no-cache-dir -r requirements.txt && \
    apt-get purge -y --auto-remove gcc && \
    rm -rf /var/lib/apt/lists/*
# Claude Code fuer den KI-Weg "Claude-Abo" (Pro/Max statt API-Guthaben, siehe
# app/claude_code.py): aus Anthropics signiertem apt-Repository, Kanal "stable",
# ohne Node. Der Schluessel kommt per Python, weil das Image kein curl hat.
# Schlaegt der Download fehl (z. B. offline), baut das Image trotzdem - der
# KI-Weg meldet dann, dass Claude Code fehlt.
RUN install -d -m 0755 /etc/apt/keyrings && \
    if python -c "import urllib.request as u; u.urlretrieve('https://downloads.claude.ai/keys/claude-code.asc', '/etc/apt/keyrings/claude-code.asc')"; then \
      echo "deb [signed-by=/etc/apt/keyrings/claude-code.asc] https://downloads.claude.ai/claude-code/apt/stable stable main" \
        > /etc/apt/sources.list.d/claude-code.list && \
      { (apt-get update && apt-get install -y --no-install-recommends claude-code) \
        || { echo "Hinweis: Claude Code nicht installiert"; rm -f /etc/apt/sources.list.d/claude-code.list; }; }; \
    else echo "Hinweis: Claude Code nicht installiert (keine Verbindung zu downloads.claude.ai)"; fi; \
    rm -rf /var/lib/apt/lists/*
COPY . .
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
