# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.25.11.54.25
# Beschreibung: RIMPERIO - Backend API Dockerfile; laeuft seit 0.46 ohne
#               Sonderrechte (eigenes Konto UID 10020, siehe entrypoint.sh,
#               schreibgeschuetztes Dateisystem) und bringt Claude Code
#               (offizielles CLI aus Anthropics signiertem apt-Repository)
#               fuer den KI-Weg "Claude-Abo" mit; dazu rclone (Ablage des
#               Wiederherstellungsschluessels, Rueckfall)
# ==============================================================================

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
# gcc wird nur zum Bauen der Python-Pakete gebraucht und fliegt danach wieder
# raus: ein Compiler im laufenden Container ist ein Werkzeug fuer Angreifer,
# nicht fuer uns. util-linux bringt setpriv (Wechsel auf das eigene Konto) und
# nsenter (nur fuer das Notfall-Overlay server/deploy/privileged.yml). rclone:
# Rueckfall-Ort fuer Teile des Wiederherstellungsschluessels (app/recoveryshares.py).
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc util-linux rclone && \
    pip install --no-cache-dir -r requirements.txt && \
    apt-get purge -y --auto-remove gcc && \
    rm -rf /var/lib/apt/lists/* && \
    groupadd --system --gid 10020 rimperio && \
    useradd --system --uid 10020 --gid 10020 --home-dir /nonexistent --no-create-home \
        --shell /usr/sbin/nologin rimperio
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
# Das Dateisystem ist im Betrieb schreibgeschuetzt: Bytecode jetzt erzeugen,
# zur Laufzeit keinen schreiben.
ENV PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp
RUN python -m compileall -q app && chmod 0755 /app/entrypoint.sh && \
    rm -rf /app/tests /app/.pytest_cache
EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
# Agents halten Warte-Anfragen bis zu 25 s offen. Ohne Frist wartet uvicorn auf
# sie, Docker beendet nach 10 s hart - und das Aufraeumen beim Stopp entfaellt.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--timeout-graceful-shutdown", "4"]
