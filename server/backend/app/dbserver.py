# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Datenbankserver: PostgreSQL-Datenbanken auf einer
#               eigenen VM verwalten (server/dbserver/rimperio-db.sh)
# ==============================================================================
"""
Datenbankserver
===============

Auf der VM verwaltet ``rimperio-db`` jede Datenbank in einem eigenen Container.
RIMPERIO ruft ueber den Agent dieselben Befehle auf wie ein Mensch an der
Konsole: ``sudo -n /usr/local/sbin/rimperio-db --json <befehl> …``. Mehr darf
das Dienstkonto dort nicht (sudo-Regel von ``rimperio-db install``).

* **Lesen** (Liste, Sicherungen, Zugang) wartet kurz auf die Antwort.
* **Aendern** (anlegen, sichern, zurueckspielen, loeschen …) kann dauern: Der
  Auftrag wird eingereiht, die Oberflaeche fragt seinen Stand ab (``job``).
  Ist der Rechner offline, wird gar nicht erst eingereiht - ein Loeschen soll
  nicht Stunden spaeter noch loslaufen. Aus demselben Grund verfaellt ein
  Auftrag, den der Agent nicht binnen CLAIM_SECONDS abholt (``stale``, geprueft
  beim Zustellen in routes/rmm.py).
* **Passwort:** Auftraege samt Ausgabe stehen in der Datenbank. Darum geht das
  Passwort nur verpackt darueber: RIMPERIO erzeugt je Abruf ein RSA-Paar, der
  Rechner verschluesselt (OAEP), der private Schluessel bleibt im Speicher.
"""

from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import re
from datetime import datetime, timedelta
from typing import Any, List, Optional

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from . import agentwake, journal, rmm
from .compose import _fail_text, _markers, _q
from .models import Agent, Command, Setting

BIN = "/usr/local/sbin/rimperio-db"
SETTING = "db_servers"
SOURCE = "Datenbankserver: "
OPEN = ("pending", "running")
READ_TIMEOUT = 60          # lesende Befehle; alles darueber ist ein aendernder Auftrag

# Ohne Live-Verbindung holt ein Agent Auftraege beim Check-in (alle 60 s).
CLAIM_SECONDS = 180

NAME_OK = re.compile(r"^[a-z]([a-z0-9-]{0,28}[a-z0-9])?$")
FILE_OK = re.compile(r"^[a-z0-9-]+\.dump$")

# Befehl -> (Bezeichnung, Zeitlimit). Das Skript wartet selbst bis zu 300 s,
# wenn gerade ein anderer Vorgang laeuft (Nachtlauf) - alles darueber.
ACTIONS = {
    "create": ("Anlegen", 1800),
    "rotate": ("Neues Passwort", 420),
    "allow": ("Erlaubte Netze", 420),
    "start": ("Starten", 600),
    "stop": ("Anhalten", 600),
    "restart": ("Neustart", 600),
    "backup": ("Sicherung", 4 * 3600),
    "restore": ("Zurückspielen", 6 * 3600),
    "delete": ("Löschen", 4 * 3600),
}


class DbServerError(Exception):
    pass


# --- Pruefungen (das Skript prueft dasselbe noch einmal) ----------------------
def check_name(name: str) -> str:
    if not NAME_OK.fullmatch(name or ""):
        raise DbServerError("Name: Kleinbuchstaben, Ziffern und Bindestrich, höchstens 30 Zeichen, "
                            "am Anfang ein Buchstabe.")
    return name


def check_nets(value: str) -> str:
    nets = [n.strip() for n in re.split(r"[,;\s]+", value or "") if n.strip()]
    if not nets:
        raise DbServerError("Bitte mindestens ein Netz angeben, z. B. 192.0.2.10/32.")
    try:
        return ",".join(str(ipaddress.IPv4Network(n, strict=False)) for n in nets)
    except ValueError as exc:
        raise DbServerError(f"Ungültiges Netz (nur IPv4, z. B. 192.0.2.10/32): {exc}") from exc


def check_file(name: str) -> str:
    if not FILE_OK.fullmatch(name or ""):
        raise DbServerError("Ungültiger Name einer Sicherung.")
    return name


def script(*args: str) -> str:
    return (f'[ -x {BIN} ] || {{ echo "@@FAIL=Auf diesem Rechner ist der Datenbankserver nicht eingerichtet '
            f'({BIN} fehlt)."; exit 2; }}\n'
            f"exec sudo -n {BIN} --json " + " ".join(_q(a) for a in args))


def fail_text(cmd: Command) -> str:
    err = cmd.stderr or ""
    if re.search(r"^sudo:", err, re.M) or "not allowed to execute" in err:
        return ("Der Agent darf rimperio-db nicht aufrufen. Auf dem Rechner einmal "
                "„sudo rimperio-db install --agent-user <Dienstkonto des Agents>“ ausführen (üblich: rimperio).")
    return _fail_text(cmd, _markers(cmd.stdout or ""))


# --- Welche Rechner sind Datenbankserver? -------------------------------------
async def _row(db: AsyncSession) -> Optional[Setting]:
    return (await db.execute(select(Setting).where(Setting.key == SETTING))).scalar_one_or_none()


async def known(db: AsyncSession) -> List[str]:
    row = await _row(db)
    return list((row.value or {}).get("agents") or []) if row else []


async def remember(db: AsyncSession, uid: str, on: bool = True) -> None:
    row = await _row(db)
    uids = [u for u in ((row.value or {}).get("agents") or []) if u != uid] if row else []
    if on:
        uids.append(uid)
    if row is None:
        db.add(Setting(key=SETTING, value={"agents": uids}, description="Rechner mit rimperio-db (Datenbankserver)"))
    else:
        row.value = {"agents": uids}
    await db.commit()


def ours(cmd: Command) -> bool:
    return (cmd.source or "").startswith(SOURCE)


def stale(cmd: Command) -> bool:
    """Nicht rechtzeitig abgeholt? Dann nicht mehr ausfuehren."""
    return (cmd.status == "pending" and ours(cmd)
            and datetime.utcnow() - cmd.created_at > timedelta(seconds=CLAIM_SECONDS))


def drop(cmd: Command) -> None:
    cmd.status, cmd.finished_at, cmd.exit_code = "error", datetime.utcnow(), -1
    cmd.stderr = "Der Rechner hat den Auftrag nicht rechtzeitig abgeholt. Er wurde verworfen und nicht ausgeführt."
    on_results([cmd])


def on_results(cmds: List[Command]) -> None:
    """Ergebnis aendernder Auftraege ins Systemtagebuch."""
    for c in cmds:
        if not ours(c) or c.timeout <= READ_TIMEOUT:
            continue
        ok = c.status == "done"
        journal.fire(category="rmm", event="dbserver.result", actor=c.created_by or "system", target=f"#{c.id}", ok=ok,
                     level="info" if ok else "error",
                     message=f"Datenbankserver, {c.source[len(SOURCE):]}: " + ("fertig" if ok else "fehlgeschlagen – " + fail_text(c)))


# --- Auftraege -----------------------------------------------------------------
def _mine(agent: Agent):
    return (Command.agent_id == agent.id, Command.source.startswith(SOURCE, autoescape=True))


async def _queue(db: AsyncSession, agent: Agent, user: str, label: str, args: List[str], timeout: int) -> Command:
    if not agent.agent_uid or (agent.platform or "").lower() != "linux":
        raise DbServerError("Das geht nur auf Linux-Rechnern mit RIMPERIO-Agent.")
    if not rmm.is_online(agent, int((await rmm.get_thresholds(db))["offline_after"])):
        raise DbServerError(f"{agent.hostname} ist offline.")
    # Der Agent arbeitet Auftraege nacheinander ab - nicht hinten anstellen.
    busy = await active_job(db, agent)
    if busy is not None:
        raise DbServerError(f"Auf {agent.hostname} läuft noch: {busy['title']}.")
    cmd = Command(agent_id=agent.id, shell="sh", command=script(*args), timeout=timeout, kind="shell",
                  source=(SOURCE + label)[:128], created_by=user[:64])
    db.add(cmd)
    await db.commit()
    await db.refresh(cmd)
    agentwake.notify(agent.id)
    return cmd


async def ask(db: AsyncSession, agent: Agent, user: str, label: str, *args: str, wait: float = 45.0) -> Any:
    """Lesender Befehl: warten und das JSON zurueckgeben."""
    cmd = await _queue(db, agent, user, label, list(args), READ_TIMEOUT)
    deadline = asyncio.get_running_loop().time() + wait
    while cmd.status in OPEN:
        if asyncio.get_running_loop().time() > deadline:
            # Nicht abgeholt: zurueckziehen, sonst blockiert er die naechste Anfrage.
            await db.execute(update(Command).where(Command.id == cmd.id, Command.status == "pending")
                             .values(status="error", stderr="Nicht rechtzeitig abgeholt."))
            await db.commit()
            raise DbServerError(f"{agent.hostname} hat nicht rechtzeitig geantwortet.")
        await asyncio.sleep(0.5)
        await db.refresh(cmd)
    if cmd.status != "done":
        raise DbServerError(fail_text(cmd))
    try:
        return json.loads(cmd.stdout or "")
    except ValueError as exc:
        raise DbServerError("Unerwartete Antwort von rimperio-db.") from exc


async def start(db: AsyncSession, agent: Agent, user: str, action: str, name: str, *args: str) -> dict:
    """Aendernder Befehl: einreihen, Stand ueber job()."""
    label, timeout = ACTIONS[action]
    return job_public(await _queue(db, agent, user, f"{label} {name}", [action, check_name(name), *args], timeout))


def job_public(cmd: Command) -> dict:
    done = cmd.status not in OPEN
    ok = cmd.status == "done"
    return {"id": cmd.id, "title": (cmd.source or "")[len(SOURCE):], "done": done, "ok": ok,
            "message": "" if ok or not done else fail_text(cmd),
            "output": [ln for ln in (cmd.stderr or "").splitlines() if ln.strip()][-40:]}


async def job(db: AsyncSession, agent: Agent, job_id: int) -> Optional[dict]:
    cmd = (await db.execute(select(Command).where(*_mine(agent), Command.id == job_id))).scalar_one_or_none()
    return await _shown(db, cmd)


async def _shown(db: AsyncSession, cmd: Optional[Command]) -> Optional[dict]:
    if cmd is None:
        return None
    if stale(cmd):
        # Mit Bedingung: holt der Agent ihn genau jetzt ab, gewinnt der Agent.
        await db.refresh(cmd, with_for_update=True)
        if stale(cmd):
            drop(cmd)
        await db.commit()
    return job_public(cmd)


async def active_job(db: AsyncSession, agent: Agent) -> Optional[dict]:
    cmd = (await db.execute(select(Command).where(*_mine(agent), Command.status.in_(OPEN),
                                                    Command.timeout > READ_TIMEOUT)
                            .order_by(Command.id).limit(1))).scalar_one_or_none()
    res = await _shown(db, cmd)
    return res if res and not res["done"] else None


# --- Zugang --------------------------------------------------------------------
async def credentials(db: AsyncSession, agent: Agent, user: str, name: str) -> dict:
    key = await asyncio.to_thread(rsa.generate_private_key, public_exponent=65537, key_size=3072)
    pub = key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
    data = await ask(db, agent, user, f"Zugang {name}", "credentials", check_name(name), "--seal",
                     base64.b64encode(pub).decode())
    try:
        password = key.decrypt(base64.b64decode(data.pop("password_sealed")), padding.OAEP(
            mgf=padding.MGF1(hashes.SHA256()), algorithm=hashes.SHA256(), label=None)).decode()
    except (KeyError, ValueError, AttributeError) as exc:
        raise DbServerError("Das Passwort ließ sich nicht auspacken.") from exc
    url = (f"postgresql://{data['user']}:{password}@{data['host']}:{data['port']}/{data['database']}"
           "?sslmode=verify-full&sslrootcert=/pfad/zu/root.crt")
    return {**data, "password": password, "url": url}
