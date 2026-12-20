# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.20.09.00.00
# Beschreibung: RIMPERIO - Backend API Dockerfile. Seit 0.41 ohne Sonderrechte:
#               laeuft als eigenes Konto (UID 10020, siehe entrypoint.sh) auf
#               schreibgeschuetztem Dateisystem.
# ==============================================================================

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
# gcc wird nur zum Bauen der Python-Pakete gebraucht und fliegt danach wieder
# raus: ein Compiler im laufenden Container ist ein Werkzeug fuer Angreifer,
# nicht fuer uns. util-linux bringt setpriv (Wechsel auf das eigene Konto) und
# nsenter (nur fuer das Notfall-Overlay server/deploy/privileged.yml).
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc util-linux && \
    pip install --no-cache-dir -r requirements.txt && \
    apt-get purge -y --auto-remove gcc && \
    rm -rf /var/lib/apt/lists/* && \
    groupadd --system --gid 10020 rimperio && \
    useradd --system --uid 10020 --gid 10020 --home-dir /nonexistent --no-create-home \
        --shell /usr/sbin/nologin rimperio
COPY . .
# Das Dateisystem ist im Betrieb schreibgeschuetzt: Bytecode jetzt erzeugen,
# zur Laufzeit keinen schreiben.
ENV PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp
RUN python -m compileall -q app && chmod 0755 /app/entrypoint.sh && \
    rm -rf /app/tests /app/.pytest_cache
EXPOSE 8000
ENTRYPOINT ["/app/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
