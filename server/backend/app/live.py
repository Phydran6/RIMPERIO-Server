# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2027.01.01.04.00.00
# Beschreibung: RIMPERIO - Live zusehen: was gerade läuft und das Protokoll dazu, für Web und App
# ==============================================================================
"""
Eine Stelle für alles, dem man zusehen kann (Seite „Live“ im Web und in der App, ``/api/live``).

Zwei Arten von Vorgängen:

* **Eigene Läufe** (``start`` … ``finish``) führen ihr Protokoll hier im Speicher - für alles, was bisher keins hatte:
  Handy-Sicherungen, Sicherung von RIMPERIO, Archivierung, Aufräumen ... Startet das Backend neu, sind sie weg; was
  dabei herauskam, steht wie immer im Verlauf des jeweiligen Bereichs.
* **Fremde Aufträge** mit eigenem Zustand (Backup-Läufe, NAS-Vorgänge, Patch-Läufe, Proxmox, Container ...) übersetzt
  ``livesources`` erst beim Nachsehen in dieselbe Form.

Tief im Code reicht ``live.say("…")``: Die Zeile landet beim Lauf, in dem der Code gerade steckt, und sonst nirgends.
Das RIMPERIO-Backend läuft als ein Prozess (im Cluster bedient nur der aktive Knoten), der Speicher genügt also.
"""
from __future__ import annotations

import contextlib
import functools
import secrets
import time
from collections import OrderedDict, deque
from contextvars import ContextVar
from datetime import datetime, timedelta
from typing import Any, AsyncIterator, Callable, Deque, Dict, Iterator, List, Optional, Tuple

LINES = 1000                                # je Lauf
KEEP = timedelta(hours=6)                   # so lange bleibt ein fertiger Lauf stehen
MAX_RUNS = 300
MAX_OUTPUT = 200_000                        # Zwischenausgabe je Auftrag eines Agents

OPEN = ("waiting", "running")
STATES = OPEN + ("done", "error", "canceled")

_runs: "OrderedDict[str, Run]" = OrderedDict()
_here: ContextVar[Optional[Any]] = ContextVar("rimperio_live", default=None)


def iso(value: Optional[datetime]) -> Optional[str]:
    return value.isoformat(timespec="seconds") + "Z" if value else None


def clean(value: Any, limit: int = 500) -> str:
    """Eine Zeile ohne Steuerzeichen."""
    return "".join(c if c >= " " else " " for c in ("" if value is None else str(value))).strip()[:limit]


def size(value: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1000 or unit == "GB":
            break
        value /= 1000
    text = f"{value:.0f}" if unit == "B" or value >= 100 else f"{value:.1f}".replace(".", ",")
    return f"{text} {unit}"


class Run:
    """Ein Lauf, dem man zusehen kann."""

    def __init__(self, area: str, about: List[str], title: str, target: str, tenant_id: Optional[int], link: str, state: str,
                 quiet: Optional[timedelta]) -> None:
        now = datetime.utcnow()
        self.id, self.area, self.about = f"run:{secrets.token_hex(8)}", area, about
        self.title, self.target, self.tenant_id, self.link = title, target, tenant_id, link
        self.state, self.step = state, ""
        self.done: Optional[int] = None
        self.total: Optional[int] = None
        self.bytes = 0
        self.item: Optional[Dict[str, Any]] = None              # was gerade übertragen wird: {name, done, size}
        self.started_at, self.updated_at = now, now
        self.finished_at: Optional[datetime] = None
        self.quiet = quiet                                      # so lange ohne Lebenszeichen, dann endet er von selbst
        self.quiet_state, self.quiet_text = "canceled", "Abgebrochen: Es kam nichts mehr."
        self.extra: Dict[str, Any] = {}                         # gehört dem, der den Lauf führt
        self.lines: Deque[Dict[str, Any]] = deque(maxlen=LINES)
        self.count = 0
        self._pace: Deque[Tuple[float, int]] = deque(maxlen=60)

    @property
    def open(self) -> bool:
        return self.state in OPEN

    def say(self, text: Any, level: str = "info") -> None:
        text = clean(text)
        if not text:
            return
        self.count += 1
        self.updated_at = datetime.utcnow()
        self.lines.append({"n": self.count, "at": iso(self.updated_at), "level": level, "text": text})

    def progress(self, done: Optional[int] = None, total: Optional[int] = None, step: Optional[str] = None) -> None:
        """Balken und „was gerade passiert“, ohne eine Zeile im Protokoll."""
        self.updated_at = datetime.utcnow()
        self.state = "running" if self.open else self.state
        if done is not None:
            self.done = done
        if total is not None:
            self.total = total
        if step is not None:
            self.step = clean(step, 300)

    def got(self, count: int) -> None:
        """So viele Bytes sind dazugekommen."""
        self.bytes += count
        self.updated_at, now = datetime.utcnow(), time.monotonic()
        if self._pace and now - self._pace[-1][0] < 0.5:
            return
        self._pace.append((now, self.bytes))

    def rate(self) -> Optional[int]:
        """Bytes je Sekunde in den letzten zehn Sekunden. None = es fließt gerade nichts."""
        now = time.monotonic()
        recent = [p for p in self._pace if now - p[0] <= 10]
        if not self.open or not recent or now - recent[0][0] < 1:
            return None
        return int((self.bytes - recent[0][1]) / (now - recent[0][0])) or None

    def finish(self, state: str = "done", text: Any = "") -> None:
        if not self.open:
            return
        self.say(text, {"error": "error", "canceled": "warning"}.get(state, "success"))
        self.state, self.item, self.finished_at = state, None, datetime.utcnow()
        self.step = clean(text, 300)

    def public(self) -> Dict[str, Any]:
        return view(self.id, self.area, self.about, self.title, self.target, self.link, self.state, step=self.step, done=self.done,
                    total=self.total, size_done=self.bytes or None, rate=self.rate(), item=self.item, started=self.started_at,
                    finished=self.finished_at, updated=self.updated_at, last=self.lines[-1]["text"] if self.lines else "")


def view(run_id: str, area: str, about: List[str], title: str, target: str, link: str, state: str, *, step: str = "",
         done: Optional[int] = None, total: Optional[int] = None, percent: Optional[int] = None, size_done: Optional[int] = None,
         rate: Optional[int] = None, item: Optional[dict] = None, started: Optional[datetime] = None, finished: Optional[datetime] = None,
         updated: Optional[datetime] = None, last: str = "") -> Dict[str, Any]:
    """Die Form, in der Web und App jeden Vorgang bekommen."""
    if percent is None and total:
        percent = max(0, min(100, int(100 * (done or 0) / total)))
    return {"id": run_id, "area": area, "about": about, "title": title, "target": target, "link": link, "state": state,
            "open": state in OPEN, "step": step, "done": done, "total": total, "percent": percent, "bytes": size_done, "rate": rate,
            "item": item, "started_at": iso(started), "finished_at": iso(finished), "updated_at": iso(updated or finished or started),
            "last": last}


# =============================================================================
# Läufe führen
# =============================================================================
def start(area: str, about: Any, title: str, *, target: str = "", tenant_id: Optional[int] = None, link: str = "", state: str = "running",
          quiet: Optional[timedelta] = None, again: int = 0) -> Run:
    """Neuer Lauf. ``about``: worum es geht, etwa "mdm:12". ``again``: So viele Sekunden nach seinem Ende geht derselbe Lauf weiter."""
    about = [about] if isinstance(about, str) else list(about)
    if again:
        old = next((r for r in reversed(_runs.values()) if r.area == area and r.about == about and r.title == title), None)
        if old is not None and (old.open or datetime.utcnow() - old.finished_at < timedelta(seconds=again)):
            old.state, old.finished_at = state, None
            return old
    _sweep()
    run = Run(area, about, clean(title, 200), clean(target, 200), tenant_id, link, state, quiet)
    _runs[run.id] = run
    return run


def find(area: str, about: str) -> Optional[Run]:
    """Der laufende Lauf dazu."""
    _sweep()
    return next((r for r in reversed(_runs.values()) if r.area == area and r.open and about in r.about), None)


def get(run_id: str) -> Optional[Run]:
    _sweep()
    return _runs.get(run_id)


def every() -> List[Run]:
    _sweep()
    return list(_runs.values())


def _sweep() -> None:
    now = datetime.utcnow()
    for run in list(_runs.values()):
        if run.open and run.quiet is not None and now - run.updated_at > run.quiet:
            last = run.updated_at
            run.finish(run.quiet_state, run.quiet_text)
            run.finished_at = last
        if not run.open and now - run.finished_at > KEEP:
            _runs.pop(run.id, None)
    for run_id in [r.id for r in _runs.values() if not r.open][:max(0, len(_runs) - MAX_RUNS)]:
        _runs.pop(run_id, None)


@contextlib.contextmanager
def watch(area: str, about: Any, title: str, **more: Any) -> Iterator[Run]:
    """Lauf um einen Block Code. Was darin ``say``/``progress`` ruft, landet hier; ein Fehler beendet ihn als Fehler."""
    run = start(area, about, title, **more)
    token = _here.set(run)
    try:
        yield run
    except BaseException as exc:
        text = getattr(exc, "detail", None) or str(exc) or exc.__class__.__name__
        run.finish("error" if isinstance(exc, Exception) else "canceled", text)
        raise
    else:
        run.finish("done", "Fertig.")
    finally:
        _here.reset(token)
        if run.extra.pop("drop", False):
            _runs.pop(run.id, None)


@contextlib.contextmanager
def into(write: Callable[[str], Any]) -> Iterator[None]:
    """``say`` in diesem Block geht an ``write`` - für Aufträge, die ihr Protokoll selbst führen."""
    token = _here.set(write)
    try:
        yield
    finally:
        _here.reset(token)


def traced(area: str, about: Any, title: str, **more: Any) -> Callable:
    """Dekorator: Diese Funktion bekommt einen eigenen Lauf - außer sie läuft schon in einem, dann schreibt sie dort mit."""
    def wrap(work: Callable) -> Callable:
        @functools.wraps(work)
        async def inner(*args: Any, **kwargs: Any) -> Any:
            if _here.get() is not None:
                return await work(*args, **kwargs)
            from . import tenancy
            with watch(area, about, title, tenant_id=tenancy.current() or None, **more):
                return await work(*args, **kwargs)
        return inner
    return wrap


class Steps(list):
    """Liste von Schritten, die gleich mitschreibt."""

    def append(self, text: Any) -> None:
        super().append(text)
        say(text)

    def extend(self, texts: Any) -> None:
        for text in texts:
            self.append(text)


def close(state: str, text: Any) -> None:
    """Ergebnis des Laufs, in dem dieser Code steckt (sonst steht dort am Ende „Fertig.“)."""
    here = _here.get()
    if isinstance(here, Run):
        here.finish(state, text)


def drop() -> None:
    """Es gab gar nichts zu tun: Der Lauf verschwindet wieder."""
    here = _here.get()
    if isinstance(here, Run):
        here.extra["drop"] = True


def say(text: Any, level: str = "info") -> None:
    """Zeile in das Protokoll des Laufs, in dem dieser Code steckt. Ohne Lauf passiert nichts."""
    here = _here.get()
    if isinstance(here, Run):
        here.say(text, level)
        here.step = clean(text, 300)
    elif here is not None:
        here(clean(text))


def progress(done: Optional[int] = None, total: Optional[int] = None, step: Optional[str] = None) -> None:
    here = _here.get()
    if isinstance(here, Run):
        here.progress(done, total, step)


async def counted(run: Run, chunks: AsyncIterator[bytes], name: str, size_total: int) -> AsyncIterator[bytes]:
    """Reicht einen Datenstrom durch und zählt mit."""
    item = run.item = {"name": clean(name, 200), "done": 0, "size": size_total}
    try:
        async for block in chunks:
            item["done"] += len(block)
            run.got(len(block))
            yield block
    finally:
        if run.item is item:
            run.item = None


# =============================================================================
# Zwischenstände fremder Aufträge
# =============================================================================
# Protokolle in der Datenbank sieht ein anderer erst nach dem Commit, und der kommt oft erst mit dem nächsten Schritt.
_notes: "OrderedDict[str, List[dict]]" = OrderedDict()
_outputs: "OrderedDict[int, Dict[str, Any]]" = OrderedDict()
_flows: "OrderedDict[str, Dict[str, Any]]" = OrderedDict()


def _put(store: OrderedDict, key: Any, value: Any) -> None:
    store[key] = value
    store.move_to_end(key)
    while len(store) > 200:
        store.popitem(last=False)


def note(kind: str, row_id: Optional[int], entries: List[dict]) -> None:
    """Protokoll eines Auftrags, wie es gerade ist (auch vor dem Commit)."""
    if row_id is not None:
        _put(_notes, f"{kind}:{row_id}", list(entries))


def noted(kind: str, row_id: int) -> Optional[List[dict]]:
    return _notes.get(f"{kind}:{row_id}")


def flow(kind: str, row_id: int, done: int, total: Optional[int] = None, verb: str = "angekommen") -> None:
    """Datenmenge eines Auftrags: so viele Bytes sind angekommen, gepackt ..."""
    now, old = time.monotonic(), _flows.get(f"{kind}:{row_id}")
    pace = old["pace"] if old and old["verb"] == verb and done >= old["done"] else ()
    if not pace or now - pace[-1][0] >= 1:
        pace = (*pace[-40:], (now, done))           # neu statt geändert: Übertragungen melden sich aus Threads
    _put(_flows, f"{kind}:{row_id}", {"done": done, "total": total, "verb": verb, "at": now, "pace": pace})


def still(kind: str, row_id: int) -> None:
    """Dieser Abschnitt ist vorbei, es fließt nichts mehr."""
    _flows.pop(f"{kind}:{row_id}", None)


def flowing(kind: str, row_id: int) -> Optional[Dict[str, Any]]:
    out = _flows.get(f"{kind}:{row_id}")
    now = time.monotonic()
    if not out or now - out["at"] >= 60:
        return None
    recent = [p for p in out["pace"] if now - p[0] <= 30]
    took = now - recent[0][0] if recent else 0
    return {**out, "rate": int((out["done"] - recent[0][1]) / took) or None if took >= 2 else None}


def output(command_id: int, offset: int, text: str) -> int:
    """Teil der Ausgabe eines Agent-Auftrags ab ``offset`` (in Zeichen). Rückgabe: So weit ist sie hier."""
    row = _outputs.get(command_id) or {"start": 0, "text": ""}
    end = row["start"] + len(row["text"])
    if offset > end:                            # etwas ging verloren (Server neu gestartet): ab hier weiter
        row = {"start": offset, "text": ""}
        end = offset
    text = text[end - offset:]
    joined = row["text"] + text
    cut = max(0, len(joined) - MAX_OUTPUT)
    _put(_outputs, command_id, {"start": row["start"] + cut, "text": joined[cut:]})
    return end + len(text)


def shown(command_id: int) -> str:
    return (_outputs.get(command_id) or {}).get("text", "")


def forget_output(command_id: int) -> None:
    _outputs.pop(command_id, None)


def reset() -> None:
    """Für Tests."""
    for store in (_runs, _notes, _outputs, _flows):
        store.clear()
