# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Beschreibung: RIMPERIO - Smoke: Live-Shell über den Agent-Tunnel wie Browser
#               und App - Sitzung anlegen, WebSocket öffnen, tippen, Ausgabe lesen.
# ==============================================================================
"""Aufruf (im Backend-Container, dort gibt es httpx und websockets):

    docker compose exec -T -e TOKEN=... -e AGENT_UID=... backend python - < live_shell.py

Gibt die Ausgabe der Shell aus und endet mit 0, wenn die Antwort binnen
30 s live zurückkam - sonst 1.
"""
import asyncio
import json
import os
import re
import sys
import time

import httpx
import websockets

BASE = os.environ.get("BASE", "http://127.0.0.1:8000")
HEADERS = {"Authorization": "Bearer " + os.environ["TOKEN"]}
UID = os.environ["AGENT_UID"]
# Rechnet die Shell aus - das Echo der Eingabe enthält die Marke so noch nicht.
INPUT = 'echo "LIVE_$((40+2))_$(id -un)"\r'


async def main() -> int:
    started = time.monotonic()
    async with httpx.AsyncClient(base_url=BASE, headers=HEADERS, timeout=20) as client:
        r = await client.post(f"/api/remote/{UID}/sessions", json={"kind": "shell", "cols": 100, "rows": 30})
        r.raise_for_status()
        session = r.json()
        ticket = (await client.post("/api/auth/ticket", json={"purpose": "console"})).json()["ticket"]
    url = BASE.replace("http", "ws", 1) + session["ws"] + "?token=" + ticket
    out = b""
    async with websockets.connect(url) as ws:
        while time.monotonic() - started < 30:
            try:
                msg = await asyncio.wait_for(ws.recv(), 30 - (time.monotonic() - started))
            except asyncio.TimeoutError:
                break
            if isinstance(msg, bytes):
                out += msg
                if re.search(rb"LIVE_42_\w+\r?\n", out):
                    break
                continue
            ctl = json.loads(msg)
            print("steuer:", ctl)
            if ctl.get("type") == "ready":
                await ws.send(json.dumps({"type": "input", "data": INPUT}))
            elif ctl.get("type") in ("error", "closed"):
                break
        await ws.send(json.dumps({"type": "input", "data": "exit\r"}))
    text = out.decode("utf-8", "replace")
    print(text[-800:])
    print("dauer: %.1fs" % (time.monotonic() - started))
    return 0 if re.search(r"LIVE_42_\w+\r?\n", text) else 1


sys.exit(asyncio.run(main()))
