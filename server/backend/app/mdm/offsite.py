# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Sicherungen der Handys an einem Backup-Ort (Cloud, NAS) statt auf dem Server ablegen (nur Family)
# ==============================================================================
"""
Mit der Einstellung ``backup_target`` ist der Server für die Sicherungen der Handys nur noch Durchgang: ``appbackup.receive``
nimmt eine Datei an, ``loop`` bringt sie verschlüsselt an den Ort und löscht sie hier. Das Handy bekommt nie Zugang zum Ort.

* Hier stauen sich höchstens ``BACKLOG`` Bytes, bei wenig freiem Platz weniger (``limit``). Danach wartet das Handy (``room``).
* Was fort ist, steht in ``MdmBlob``. Die Tabelle ist Teil der RIMPERIO-Sicherung: Ist der Server weg, findet ein neuer alles wieder.
* Am Ort liegt jede Datei in Stücken von höchstens ``PART``, jedes für sich verschlüsselt (``RIMPBAK1``, Schlüssel wie bei
  ``databackup``) und unter zufälligem Namen. So braucht auch das Zurückholen großer Dateien hier kaum Platz.
* Gelesen wird überall über ``source``: Es liefert die Datei, egal wo sie liegt.
* Gelöscht wird am Ort nebenher (``gone``) - er kann gerade nicht erreichbar sein.
"""
from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import os
import secrets
import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, AsyncIterator, BinaryIO, Dict, Iterable, Iterator, List, Optional, Set, Tuple
from urllib.parse import quote

from fastapi.responses import StreamingResponse
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from .. import journal, live, tenancy
from ..models import BackupTarget, MdmBlob, MdmOrg
from . import appbackup
from . import org as orgs

ALL = tenancy.ALL_TENANTS
logger = logging.getLogger("rimperio.mdm.offsite")
PART = 32 * 1024 ** 2
CHUNK = 1024 ** 2
TRANSIT = 1024 ** 3                             # so viel bleibt frei, solange der Server nur Durchgang ist
BACKLOG = 2 * 1024 ** 3                         # so viel darf hier höchstens auf den Weg zum Ort warten ...
PIECE = 256 * 1024 ** 2                         # ... und so viel immer. Größere Dateien zählen nur so viel, sonst kämen sie nie dran
WAIT = 8 * 60                                   # so lange wartet eine Übertragung auf Platz (das Handy hat 10 Minuten Geduld)
BATCH = 200                                     # Dateien je Durchgang
RETRY = 5 * 60                                  # Pause nach einem Fehler am Ort (Sekunden)
STORE_LIFE = 5 * 60
_IDS = 5000                                     # Namen je Abfrage


class Unreachable(appbackup.BackupError):
    """Vom Ort kam die Datei nicht oder nicht heil an."""


class _State:
    """Stand eines Mandanten, nur im Speicher."""

    def __init__(self) -> None:
        self.error, self.retry, self.waiting, self.count = "", 0.0, 0, 0
        self.incoming = 0                       # kommt gerade vom Handy an
        self.closed = False                     # der Ort nimmt nur zu bestimmten Zeiten etwas an


_states: Dict[Optional[int], _State] = {}       # nur Mandanten, die einen Ort gewählt haben
_stores: Dict[int, Tuple[Any, float]] = {}
_folders: Set[Tuple[int, str]] = set()          # am Ort schon angelegt
_held = 0


def place(org: Optional[MdmOrg]) -> int:
    """Nummer des gewählten Orts. 0 = alles bleibt auf dem Server."""
    return orgs.settings(org)["backup_target"]


def _of(tenant_id: Optional[int]) -> Any:
    return MdmBlob.tenant_id.is_(None) if tenant_id is None else MdmBlob.tenant_id == tenant_id


# =============================================================================
# Platz auf dem Server
# =============================================================================
def limit(state: _State) -> int:
    """So viel darf gerade warten. Bei wenig freiem Platz weniger: Sonst füllte der Stau die Platte, bis der Server keine Logs mehr annimmt."""
    from .. import diskguard
    disk = shutil.disk_usage(appbackup.DATA_DIR)
    spare = disk.total * (101 - diskguard.INGEST_STOP) / 100
    return int(max(PIECE, min(BACKLOG, disk.free + state.waiting - spare)))


def _jam(state: _State, size: int) -> bool:
    """Wartet schon so viel, dass diese Datei nicht mehr dazu darf? Allein darf jede."""
    backlog = state.waiting + state.incoming
    return backlog > 0 and backlog + min(size, PIECE) > limit(state)


def full(org: Optional[MdmOrg], sizes: Iterable[int], least: int = 0) -> str:
    """Warum lassen sich Dateien dieser Größen nicht annehmen? "" = es geht. ``least``: so groß zählen sie mindestens."""
    sizes = list(sizes)
    total = max(sum(sizes), least) if sizes else 0
    reason = appbackup.full(total) if sizes else ""
    if not place(org):
        return reason
    state = _states.get(org.tenant_id) or _State()
    # Der Ort nimmt nichts an: Dann sammelt sich hier nicht alles. Kleines (Kontakte) darf noch.
    if total > appbackup.SMALL and (state.error or state.closed) and _jam(state, max(sizes)):
        return f"Der Ablageort nimmt gerade nichts an ({state.error or 'außerhalb seiner Übertragungszeit'}), und auf dem Server wartet schon genug."
    if not reason:
        return ""
    if state.error:
        return f"Der Ablageort nimmt gerade nichts an ({state.error}). {reason}"
    # Was noch wartet, macht gleich Platz; darauf wartet dann ``room``.
    if shutil.disk_usage(appbackup.DATA_DIR).free + (0 if state.closed else state.waiting) - max(sizes) >= TRANSIT:
        return ""
    return reason


async def room(tenant_id: Optional[int], size: int) -> Optional[_State]:
    """Vor dem Annehmen: warten, bis genug an den Ort gebracht ist. None = es gibt keinen Ort."""
    state, until = _states.get(tenant_id), time.monotonic() + WAIT
    appbackup.DATA_DIR.mkdir(parents=True, exist_ok=True)
    while state is not None and (shutil.disk_usage(appbackup.DATA_DIR).free - size < TRANSIT or _jam(state, size)):
        if state.error or state.closed or not (state.waiting or state.incoming) or time.monotonic() > until:
            raise appbackup.BackupError("Auf dem Server ist gerade zu wenig Platz zum Weiterreichen an den Ablageort"
                                        + (f" ({state.error})" if state.error else "") + ". Die nächste Sicherung versucht es wieder.")
        await asyncio.sleep(2)
    return state


@contextlib.asynccontextmanager
async def passing(tenant_id: Optional[int], size: int) -> AsyncIterator[None]:
    """Solange kommt eine Datei an. Sie zählt vom ersten Byte an zum Stau, bis ``loop`` sie weggebracht hat."""
    state = await room(tenant_id, size) or _State()
    state.incoming += size
    try:
        yield
        state.waiting, state.count = state.waiting + size, state.count + 1
    finally:
        state.incoming -= size


# =============================================================================
# Lesen
# =============================================================================
async def _rows(db: AsyncSession, tenant_id: Optional[int], names: Iterable[str]) -> Dict[str, MdmBlob]:
    wanted, out = sorted(set(names)), {}
    for start in range(0, len(wanted), _IDS):
        for row in (await db.execute(select(MdmBlob).where(_of(tenant_id), MdmBlob.name.in_(wanted[start:start + _IDS]), MdmBlob.gone.is_(False))
                                     .execution_options(**ALL))).scalars():
            out[row.name] = row
    return out


async def present(db: AsyncSession, tenant_id: Optional[int], names: Iterable[str]) -> Set[str]:
    """Welche dieser Dateien gibt es - hier oder am Ort?"""
    # Erst hier, dann am Ort: Umgekehrt fiele durch, was dazwischen umzieht.
    wanted = set(names)
    here = await asyncio.to_thread(lambda: {n for n in wanted if appbackup.blob(tenant_id, n) is not None})
    return here | set(await _rows(db, tenant_id, wanted - here))


async def store_for(db: AsyncSession, target_id: int) -> Any:
    """Zugang zum Ort. Wirft BackupError mit Klartext."""
    from .. import backupjobs
    known = _stores.get(target_id)
    if known is not None and known[1] > time.monotonic():
        return known[0]
    target = (await db.execute(select(BackupTarget).where(BackupTarget.id == target_id).execution_options(**ALL))).scalar_one_or_none()
    if target is None:
        raise appbackup.BackupError("Den Ablageort der Sicherungen gibt es nicht mehr.")
    try:
        store = await backupjobs.store_for(db, target)
    except Exception as exc:                    # Tresor gesperrt, Anmeldung abgelaufen ...
        raise appbackup.BackupError(f"„{target.name}“: {_text(exc)}") from exc
    _stores[target_id] = store, time.monotonic() + STORE_LIFE
    return store


def _text(exc: BaseException) -> str:
    return (str(exc) or exc.__class__.__name__)[:300]


def _work() -> Path:
    from .. import backupjobs
    backupjobs.WORK_DIR.mkdir(parents=True, exist_ok=True)
    return backupjobs.WORK_DIR / f"handy-{os.urandom(8).hex()}"


@dataclass
class Source:
    """Eine Datei, egal wo sie liegt. ``open`` und ``blocks`` blockieren."""
    path: Path
    size: int
    store: Any = None
    secret: str = ""
    folder: str = ""
    object: str = ""
    parts: int = 0

    def open(self) -> BinaryIO:
        try:
            return self.path.open("rb")
        except FileNotFoundError:
            if self.store is None:
                raise
        return io.BufferedReader(_Remote(self), CHUNK)

    def blocks(self) -> Iterator[bytes]:
        with self.open() as handle:
            while block := handle.read(CHUNK):
                yield block


class _Remote(io.RawIOBase):
    """Holt die Stücke nacheinander. Auf der Platte liegt immer nur eines, verschlüsselt."""

    def __init__(self, source: Source) -> None:
        super().__init__()
        self.source, self.next, self.rest, self.stream = source, 1, b"", iter(())

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        while not self.rest:
            block = next(self.stream, None)
            if block is not None:
                self.rest = block
            elif self.next > self.source.parts:
                return 0
            else:
                self.stream, self.next = self._part(self.next), self.next + 1
        count = min(len(buffer), len(self.rest))
        buffer[:count], self.rest = self.rest[:count], self.rest[count:]
        return count

    def _part(self, number: int) -> Iterator[bytes]:
        from .. import backupjobs
        source, temp = self.source, _work()
        try:
            source.store.get(source.folder, _name(source.object, number), temp)
            with temp.open("rb") as handle:
                temp.unlink()
                header = backupjobs.read_header(handle)
                if (header.get("object"), header.get("part"), header.get("parts")) != (source.object, number, source.parts):
                    raise appbackup.BackupError("falsches Stück")
                handle.seek(0)
                yield from backupjobs.decrypt_blocks(handle, source.secret)
        except Exception as exc:
            logger.error("Handy-Sicherung %s, Stück %s nicht lesbar: %s", source.object, number, exc)
            raise Unreachable(f"Die Datei ließ sich nicht vom Ablageort holen: {_text(exc)}") from exc
        finally:
            temp.unlink(missing_ok=True)


def _name(object_id: str, number: int) -> str:
    return f"{object_id}.{number:04d}"


async def sources(db: AsyncSession, tenant_id: Optional[int], names: Iterable[str]) -> Dict[str, Source]:
    """Zu jedem Namen, den es gibt, seine Datei. Wer damit lange arbeitet, tut das in ``hold``."""
    wanted, out = set(names), {}
    here = await asyncio.to_thread(lambda: {n: p.stat().st_size for n in wanted if (p := appbackup.blob(tenant_id, n)) is not None})
    away = await _rows(db, tenant_id, wanted)
    stores = {}
    for name in wanted:
        path, row = appbackup._folder(tenant_id) / name[:2] / name, away.get(name)
        if name in here:                        # liegt hier: Dafür muss der Ort nicht erreichbar sein
            out[name] = Source(path, here[name])
        elif row is not None:
            if row.target_id not in stores:
                stores[row.target_id] = await store_for(db, row.target_id)
            out[name] = Source(path, row.size, stores[row.target_id], await _secret(db, tenant_id), row.folder, row.object, row.parts)
    return out


async def source(db: AsyncSession, tenant_id: Optional[int], name: str) -> Optional[Source]:
    return (await sources(db, tenant_id, [name])).get(name)


async def _secret(db: AsyncSession, tenant_id: Optional[int]) -> str:
    from . import databackup
    return await databackup.key(db, await orgs.ensure(db, tenant_id))


async def eager(blocks: Iterator[bytes]) -> AsyncIterator[bytes]:
    """Zum Ausliefern: Der erste Block kommt sofort. Ist der Ort nicht erreichbar, wirft das hier und nicht mitten in der Antwort."""
    first = await asyncio.to_thread(next, blocks, b"")

    async def rest() -> AsyncIterator[bytes]:
        block = first
        while block:
            yield block
            block = await asyncio.to_thread(next, blocks, b"")
    return rest()


async def deliver(db: AsyncSession, tenant_id: Optional[int], name: str, title: str = "") -> Optional[StreamingResponse]:
    """Datei als Antwort (beendet die Transaktion). None = es gibt sie nicht. ``title``: als Download unter diesem Namen."""
    with hold():                                # bis sie offen ist
        found = await source(db, tenant_id, name)
        await db.commit()
        if found is None:
            return None
        blocks = await eager(found.blocks())
    headers = {"Content-Length": str(found.size), "Content-Encoding": "identity"}
    if title:
        headers["Content-Disposition"] = f"attachment; filename*=utf-8''{quote(title)}"
    return StreamingResponse(blocks, media_type="application/octet-stream", headers=headers)


@contextlib.contextmanager
def hold() -> Iterator[None]:
    """Solange bleibt jede Datei liegen, wo sie ist."""
    global _held
    _held += 1
    try:
        yield
    finally:
        _held -= 1


# =============================================================================
# Löschen
# =============================================================================
async def forget(db: AsyncSession, tenant_id: Optional[int], names: Iterable[str]) -> None:
    """Diese Dateien braucht niemand mehr (ohne commit). Am Ort löscht sie ``loop``."""
    wanted = sorted(set(names))
    for start in range(0, len(wanted), _IDS):
        await db.execute(update(MdmBlob).where(_of(tenant_id), MdmBlob.name.in_(wanted[start:start + _IDS])).values(gone=True)
                         .execution_options(synchronize_session=False, **ALL))


async def cleanup(db: AsyncSession) -> None:
    """Täglich: was am Ort liegt und zu nichts mehr gehört (ohne commit)."""
    limit = datetime.utcnow() - appbackup.STALE
    for tenant_id in list((await db.execute(select(MdmBlob.tenant_id).distinct().execution_options(**ALL))).scalars()):
        names = set((await db.execute(select(MdmBlob.name).where(_of(tenant_id), MdmBlob.gone.is_(False), MdmBlob.created_at < limit)
                                      .execution_options(**ALL))).scalars())
        await forget(db, tenant_id, names - await appbackup._referenced(db, tenant_id))


async def _purge(db: AsyncSession) -> None:
    """Gelöschtes auch am Ort löschen."""
    rows = list((await db.execute(select(MdmBlob).where(MdmBlob.gone.is_(True)).order_by(MdmBlob.id).limit(BATCH)
                                  .execution_options(**ALL))).scalars())
    todo: Dict[int, List[Tuple[int, str, str, int]]] = {}
    for row in rows:
        todo.setdefault(row.target_id, []).append((row.id, row.folder, row.object, row.parts))
    known = set((await db.execute(select(BackupTarget.id).execution_options(**ALL))).scalars())
    await db.commit()
    for target_id, items in todo.items():
        done = []
        try:
            store = await store_for(db, target_id) if target_id in known else None
            await db.commit()
            for row_id, folder, object_id, parts in items:
                for number in range(1, parts + 1) if store is not None else ():
                    await asyncio.to_thread(store.delete, folder, _name(object_id, number))
                done.append(row_id)
        finally:
            await db.execute(delete(MdmBlob).where(MdmBlob.id.in_(done or [0])).execution_options(synchronize_session=False, **ALL))
            await db.commit()


# =============================================================================
# An den Ort bringen
# =============================================================================
def _local(tenant_id: Optional[int]) -> List[Tuple[float, int, Path]]:
    """Was hier liegt, Ältestes zuerst: (Zeit, Größe, Datei)."""
    out = []
    for path in appbackup._folder(tenant_id).glob("*/*"):
        if appbackup._SHA.fullmatch(path.name):
            with contextlib.suppress(FileNotFoundError):
                stat = path.stat()
                out.append((stat.st_mtime, stat.st_size, path))
    return sorted(out)


def _send(store: Any, secret: str, path: Path, folder: str, object_id: str) -> Optional[Tuple[int, int]]:
    """Verschlüsselt in Stücken ablegen: (Größe, Zahl der Stücke). None = die Datei ist inzwischen gelöscht."""
    from .. import backupjobs
    from .databackup import ITERATIONS
    try:
        source = path.open("rb")
    except FileNotFoundError:
        return None
    sent = 0
    with source:
        size = os.fstat(source.fileno()).st_size
        parts = max(1, -(-size // PART))
        try:
            for number in range(1, parts + 1):
                temp = _work()
                try:
                    with temp.open("wb") as handle:
                        out = backupjobs.Encryptor(handle, secret, {"content": "rimperio-mobile", "object": object_id, "part": number, "parts": parts},
                                                   ITERATIONS)
                        left = PART
                        while left and (block := source.read(min(CHUNK, left))):
                            out.write(block)
                            left -= len(block)
                        out.close()
                    sent = number
                    store.put(temp, folder, _name(object_id, number))
                finally:
                    temp.unlink(missing_ok=True)
        except Exception:
            for number in range(1, sent + 1):   # nichts Halbes liegen lassen
                with contextlib.suppress(Exception):
                    store.delete(folder, _name(object_id, number))
            raise
    return size, parts


async def _move(tenant_id: Optional[int], target_id: int, store: Any, secret: str, path: Path, folder: str) -> None:
    from ..database import async_session
    object_id = secrets.token_hex(16)
    sent = await asyncio.to_thread(_send, store, secret, path, folder, object_id)
    if sent is None:
        return
    async with async_session() as db:           # erst eintragen, dann hier löschen
        db.add(MdmBlob(tenant_id=tenant_id, name=path.name, target_id=target_id, folder=folder, object=object_id, size=sent[0], parts=sent[1]))
        await db.commit()
    if not _held:
        path.unlink(missing_ok=True)


async def _bring(db: AsyncSession, tenant_id: Optional[int], target_id: int, state: _State) -> bool:
    """Ein Durchgang für einen Mandanten. Rückgabe: Ist noch etwas zu tun?"""
    from .. import backupjobs
    found = await asyncio.to_thread(_local, tenant_id)
    if found:
        keep = await appbackup._referenced(db, tenant_id)
        found = [f for f in found if f[2].name in keep]
    away = await _rows(db, tenant_id, [f[2].name for f in found])
    todo = []
    for entry in found:
        if entry[2].name not in away:
            todo.append(entry)
        elif not _held:                         # ist schon dort
            entry[2].unlink(missing_ok=True)
    state.waiting, state.count = sum(f[1] for f in todo), len(todo)
    state.closed = False
    if not todo or _held:
        return False
    target = (await db.execute(select(BackupTarget).where(BackupTarget.id == target_id).execution_options(**ALL))).scalar_one_or_none()
    if target is None or not target.enabled:
        raise appbackup.BackupError("Den gewählten Ablageort gibt es nicht mehr." if target is None else f"„{target.name}“ ist ausgeschaltet.")
    if not backupjobs.window_open(backupjobs.transfer_window(target), datetime.utcnow()):
        state.closed = True                     # macht vorerst keinen Platz
        return False
    label, kind = target.name, target.kind
    store, secret = await store_for(db, target_id), await _secret(db, tenant_id)
    await db.commit()
    seen = _seen(tenant_id, label)
    seen.progress(step=f"Noch {state.count} Dateien ({live.size(state.waiting)})")
    folder, batch = f"Handys/t{tenant_id or 0}/{datetime.utcnow():%Y-%m}", todo[:BATCH]
    lanes = asyncio.Semaphore(4 if kind == "s3" or store.cloud is not None else 2)

    async def one(entry: Tuple[float, int, Path]) -> None:
        async with lanes:
            await _move(tenant_id, target_id, store, secret, entry[2], folder)
            state.waiting, state.count = max(0, state.waiting - entry[1]), max(0, state.count - 1)
            seen.got(entry[1])
            seen.progress(step=f"Noch {state.count} Dateien ({live.size(state.waiting)})")

    results: List[Any] = []
    if (target_id, folder) not in _folders:     # den Ordner legt genau eine Übertragung an: Google Drive nähme sonst zwei gleichen Namens
        results += await asyncio.gather(one(batch[0]), return_exceptions=True)
        batch = batch[1:]
        if results[0] is None:
            _folders.add((target_id, folder))
        else:
            batch = []
    results += await asyncio.gather(*(one(e) for e in batch), return_exceptions=True)
    failed = [r for r in results if r is not None]
    seen.say(f"{len(results) - len(failed)} Dateien nach „{label}“ gebracht, noch {state.count} ({live.size(state.waiting)})")
    if failed:
        logger.warning("%s von %s Dateien nicht nach „%s“ gebracht: %s", len(failed), len(results), label, failed[0])
        raise appbackup.BackupError(f"„{label}“: {_text(failed[0])}")
    return state.count > 0


def _seen(tenant_id: Optional[int], label: str = "") -> Optional[live.Run]:
    """Lauf zum Zusehen: Während ein Handy sichert, geht es in vielen kleinen Schüben an den Ort - das ist ein Lauf."""
    about = f"place:{tenant_id or 0}"
    if label:
        return live.start("phone", about, "Handy-Sicherungen an den Ablageort bringen", target=label, tenant_id=tenant_id, link="/mdm/backups", again=900)
    return live.find("phone", about)


async def run(db: AsyncSession) -> bool:
    """Ein Durchgang für alle. Rückgabe: Ist noch etwas zu tun?"""
    more, wanted = False, {}
    for org in (await db.execute(select(MdmOrg).order_by(MdmOrg.id.desc()).execution_options(**ALL))).scalars():
        wanted[org.tenant_id] = place(org) if orgs.is_home(org) else 0
    for tenant_id, target_id in wanted.items():
        if not target_id:
            _states.pop(tenant_id, None)
            continue
        state = _states.setdefault(tenant_id, _State())
        if state.retry > time.monotonic():
            continue
        try:
            left = await _bring(db, tenant_id, target_id, state)
            more, state.error = left or more, ""
            if not left and (seen := _seen(tenant_id)) is not None:
                seen.finish("done", "Alles liegt am Ort.")
        except Exception as exc:                # Ort nicht erreichbar, voll, Zugang abgelaufen ...
            await db.rollback()
            _stores.pop(target_id, None)
            if not state.error:
                logger.warning("Handy-Sicherungen: %s", exc)
                journal.fire(category="mdm", event="backup.place_failed", level="warning",
                             message=f"Sicherungen der Handys kommen nicht an ihren Ablageort: {_text(exc)}")
            state.error, state.retry = _text(exc), time.monotonic() + RETRY
            if (seen := _seen(tenant_id)) is not None:
                seen.finish("error", state.error)
    return more


def again(tenant_id: Optional[int], target_id: int = 0) -> None:
    """Einstellung geändert: gleich neu versuchen."""
    _states.pop(tenant_id, None)
    _stores.pop(target_id, None)


async def loop() -> None:
    from .. import modules
    from ..database import async_session
    tenancy.set_scope(None)
    purge = 0.0
    while True:
        await modules.wait_active("mdm")
        more = False
        try:
            async with async_session() as db:
                more = await run(db)
                if purge < time.monotonic():
                    purge = time.monotonic() + RETRY
                    await _purge(db)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Ablageort der Handy-Sicherungen: %s", exc)
        await asyncio.sleep(0 if more else 5)


# =============================================================================
# Darstellung und Einstellung
# =============================================================================
async def check(db: AsyncSession, tenant_id: Optional[int], target_id: int) -> None:
    """Taugt dieser Ort als Ablage? Wirft ValueError mit Klartext."""
    target = (await db.execute(select(BackupTarget).where(BackupTarget.id == target_id).execution_options(**ALL))).scalar_one_or_none()
    if target is None or target.tenant_id != tenant_id:
        raise ValueError("Diesen Ablageort gibt es nicht.")
    if target.kind == "local":
        raise ValueError("Bitte einen Ort außerhalb des Servers wählen.")
    if not target.enabled:
        raise ValueError(f"„{target.name}“ ist ausgeschaltet.")


async def status(db: AsyncSession, org: Optional[MdmOrg]) -> Dict[str, Any]:
    """Für die Oberfläche: wohin, was dort liegt, was noch wartet, was klemmt."""
    tenant_id, target_id = org.tenant_id if org else None, place(org)
    count, size = (await db.execute(select(func.count(MdmBlob.id), func.coalesce(func.sum(MdmBlob.size), 0)).where(_of(tenant_id), MdmBlob.gone.is_(False))
                                    .execution_options(**ALL))).one()
    name = (await db.execute(select(BackupTarget.name).where(BackupTarget.id == target_id).execution_options(**ALL))).scalar_one_or_none()
    state = _states.get(tenant_id) or _State()
    return {"id": target_id, "name": name or "", "away": int(count), "away_size": int(size), "waiting": state.count, "waiting_size": state.waiting,
            "error": state.error}


async def in_use(db: AsyncSession, target_id: int) -> bool:
    """Braucht jemand diesen Ort für die Sicherungen der Handys?"""
    if (await db.execute(select(MdmBlob.id).where(MdmBlob.target_id == target_id, MdmBlob.gone.is_(False)).limit(1).execution_options(**ALL))).first():
        return True
    return any(place(org) == target_id for org in (await db.execute(select(MdmOrg).execution_options(**ALL))).scalars())
