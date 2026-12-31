# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.31.12.00.00
# Beschreibung: RIMPERIO - Handy-Sicherungen live: was das Handy gerade sichert oder zurückholt
# ==============================================================================
"""
Führt den Lauf (``app/live.py``), dem man beim Sichern, Zurückholen und beim Umzug eines Handys zusehen kann.

Das meiste ergibt sich aus dem, was das Handy ohnehin schickt: welche App, welche Datei, wie viele Bytes schon da sind.
Darum geht es auch mit älteren Fassungen der Verwaltungs-App. Ab 1.18.0 meldet sie dazu, was der Server nicht wissen
kann (``phone``): die wievielte App gerade geprüft wird, dass sie Dateien packt.

Von Kontakten, SMS und Ähnlichem steht hier nur die Anzahl, nie ein Inhalt. Und: Zusehen darf eine Sicherung nie
stören - ein Fehler in dieser Datei landet im Log und sonst nirgends.
"""
from __future__ import annotations

import functools
import logging
from datetime import timedelta
from typing import Any, AsyncIterator, Callable, Dict, Optional

from .. import live
from ..models import MdmCommand, MdmDevice

logger = logging.getLogger("rimperio.mdm")

BACKUP, RESTORE, TRANSFER = "backup", "restore", "transfer"
TITLES = {BACKUP: "Handy-Sicherung", RESTORE: "Zurückholen", TRANSFER: "Umzug auf dieses Handy"}
COMMANDS = {"app_backup": BACKUP, "app_restore": RESTORE, "file_restore": RESTORE, "data_restore": RESTORE, "transfer": TRANSFER}
QUIET = {BACKUP: timedelta(minutes=20), RESTORE: timedelta(minutes=10), TRANSFER: timedelta(minutes=30)}


def _safe(work: Callable) -> Callable:
    @functools.wraps(work)
    def inner(*args: Any, **kwargs: Any) -> Any:
        try:
            return work(*args, **kwargs)
        except Exception:
            logger.exception("Live-Protokoll des Handys: %s", work.__name__)
            return None
    return inner


def _find(device_id: int, kind: str) -> Optional[live.Run]:
    return next((r for r in reversed(live.every()) if r.open and r.extra.get("phone") == (device_id, kind)), None)


def _open(device: MdmDevice, kind: str) -> live.Run:
    from . import alerting
    run = _find(device.id, kind)
    if run is None:
        run = live.start("phone", f"mdm:{device.id}", TITLES[kind], target=alerting.device_name(device), tenant_id=device.tenant_id,
                         link=f"/mdm/devices/{device.id}", quiet=QUIET[kind])
        run.extra.update(phone=(device.id, kind), names={}, apps={}, saved=0, files=0)
        run.say({BACKUP: "Das Handy sichert.", RESTORE: "Das Handy holt etwas zurück.", TRANSFER: "Der Umzug läuft."}[kind])
        if kind == RESTORE:                     # ob noch etwas kommt, sagt die Person am Handy niemandem
            run.quiet_state, run.quiet_text = "done", "Fertig: Das Handy fragt nichts mehr an."
    return run


def _remember(run: live.Run, sha256: str, name: str) -> None:
    names: Dict[str, str] = run.extra["names"]
    names[sha256] = name
    while len(names) > 2000:
        names.pop(next(iter(names)))


# =============================================================================
# Sichern
# =============================================================================
@_safe
def comparing(device: MdmDevice, known: int) -> None:
    """Das Handy hat gefragt, welche Apps schon gesichert sind."""
    run = _open(device, BACKUP)
    run.say(f"Apps: Das Handy vergleicht mit den {known} gesicherten." if known else "Apps: Hier liegt noch keine, das Handy sichert alle.")
    run.progress(step="Apps werden verglichen")


@_safe
def app(device: MdmDevice, data: Dict[str, Any], answer: Dict[str, Any]) -> None:
    run, name = _open(device, BACKUP), live.clean(data.get("name") or data.get("package"), 120)
    parts = {str(p.get("sha256")): p for p in [*(data.get("apks") or []), data.get("data")] if isinstance(p, dict)}
    missing = [s for s in answer.get("missing") or [] if s in parts]
    for sha256 in missing:
        what = "Dateien der App" if data.get("data") and parts[sha256] is data["data"] else live.clean(parts[sha256].get("name"), 80)
        _remember(run, sha256, f"{name} – {what}")
    run.extra["apps"][answer.get("id")] = name
    count = sum(int(parts[s].get("size") or 0) for s in missing)
    run.say(f"App „{name}“ {live.clean(data.get('version'), 40)}".rstrip() + (f": {live.size(count)} neu" if missing else ": Dateien sind schon da"))
    if data.get("note"):
        run.say(f"App „{name}“: {data['note']}", "warning")
    run.progress(step=f"App „{name}“")


@_safe
def app_saved(device: MdmDevice, backup_id: int) -> None:
    run = _open(device, BACKUP)
    run.extra["saved"] += 1
    run.say(f"App „{run.extra['apps'].pop(backup_id, '')}“ gesichert", "success")


@_safe
def files(device: MdmDevice, known: int) -> None:
    run = _open(device, BACKUP)
    run.say(f"Bilder und Dateien: Das Handy vergleicht mit den {known} gesicherten.")
    run.done = run.total = None
    run.progress(step="Bilder und Dateien werden verglichen")


@_safe
def file(device: MdmDevice, data: Dict[str, Any], answer: Dict[str, Any]) -> None:
    run, path = _open(device, BACKUP), live.clean(data.get("path"), 300)
    if answer.get("missing"):
        _remember(run, str(data.get("sha256")), path)
    else:
        run.say(f"{path}: Inhalt ist schon da")
    run.progress(step=path)


@_safe
def file_saved(device: MdmDevice, name: str, size: int) -> None:
    run = _open(device, BACKUP)
    run.extra["files"] += 1
    run.say(f"{name or 'Datei'} ({live.size(size)})", "success")


@_safe
def gone(device: MdmDevice, count: int) -> None:
    if count:
        _open(device, BACKUP).say(f"{count} Dateien sind am Handy gelöscht. Hier bleiben sie noch eine Zeit lang liegen.")


@_safe
def record(device: MdmDevice, kind: str, count: Any, missing: bool) -> None:
    from . import databackup
    spec = databackup.KINDS.get(kind)
    if spec is None:
        return
    run, amount = _open(device, BACKUP), spec.one if count == 1 else spec.many.format(count if isinstance(count, int) else 0)
    run.say(f"{spec.label}: {amount}" + (", neuer Stand" if missing else ", unverändert"), "success")
    run.progress(step=spec.label)


@_safe
def refused(device: Optional[MdmDevice], what: Any, reason: Any) -> None:
    run = _find(device.id, BACKUP) if device is not None else None
    if run is not None:
        run.say(f"{live.clean(what, 200)}: {reason}", "warning")


def incoming(device: MdmDevice, sha256: str, size: int, chunks: AsyncIterator[bytes], fallback: str = "Datei") -> tuple:
    """(Datenstrom mit Zähler, Name der Datei)"""
    try:
        run = _open(device, BACKUP)
        name = run.extra["names"].pop(sha256, "") or fallback
        return live.counted(run, chunks, name, size), name
    except Exception:
        logger.exception("Live-Protokoll des Handys: incoming")
        return chunks, fallback


@_safe
def reported(device: MdmDevice, data: Dict[str, Any]) -> None:
    """Das Handy meldet das Ende seines Laufs."""
    run = _open(device, BACKUP)
    for entry in [f for f in data.get("failed") or [] if isinstance(f, dict)][:100]:
        run.say(f"{live.clean(entry.get('name') or entry.get('package'), 120)}: {live.clean(entry.get('text'), 300)}", "warning")
    for kind, row in (data.get("data") or {}).items() if isinstance(data.get("data"), dict) else ():
        if isinstance(row, dict) and row.get("error"):
            refused(device, _label(kind), live.clean(row["error"], 300))
    if data.get("partial") is not True and data.get("access") is False:
        run.say("Der Dateizugriff ist am Handy nicht erlaubt: Bilder und Dateien der Apps fehlen in dieser Sicherung.", "warning")
    if data.get("error"):
        run.finish("error", live.clean(data["error"], 300))
        return
    got = [_count(run.extra["saved"], "App", "Apps"), _count(run.extra["files"], "Datei", "Dateien")]
    said = ", ".join(x for x in got if x)
    run.finish("done", f"Fertig: {said} neu, {live.size(run.bytes)} übertragen." if said else "Fertig: Sonst war alles schon gesichert."
               if data.get("partial") is not True else "Fertig.")


def _count(number: int, one: str, many: str) -> str:
    return "" if not number else f"{number} {one if number == 1 else many}"


def _label(kind: str) -> str:
    from . import databackup
    return databackup.KINDS[kind].label if kind in databackup.KINDS else live.clean(kind, 40)


# =============================================================================
# Zurückholen und Umzug
# =============================================================================
def _back(device: MdmDevice) -> live.Run:
    return _find(device.id, TRANSFER) or _open(device, RESTORE)


@_safe
def fetching(device: MdmDevice, name: str, size: int, response: Any) -> None:
    """Das Handy lädt etwas vom Server: mitschreiben und mitzählen."""
    run = _back(device)
    run.say(f"Wird geladen: {name} ({live.size(size)})")
    run.progress(step=name)
    if hasattr(response, "body_iterator"):
        response.body_iterator = live.counted(run, response.body_iterator, name, size)


@_safe
def restored(device: MdmDevice, name: str, error: str) -> None:
    """Von der Person am Handy selbst angestoßen und fertig."""
    run = _find(device.id, RESTORE)
    if run is not None:
        run.finish("error" if error else "done", f"„{name}“: {error}" if error else f"„{name}“ ist wiederhergestellt.")


@_safe
def moving(device: MdmDevice, text: str, state: str) -> None:
    run = _open(device, TRANSFER)
    if state in ("done", "stopped"):
        run.finish("done" if state == "done" else "canceled", text or ("Fertig." if state == "done" else "Am Handy abgebrochen."))
    else:
        if text and text != run.step:
            run.say(text)
        run.progress(step=text)


# =============================================================================
# Meldungen der Verwaltungs-App (ab 1.18.0) und Ende des Befehls
# =============================================================================
LEVELS = ("info", "success", "warning", "error")


def _number(value: Any) -> Optional[int]:
    return value if type(value) is int and 0 <= value < 10 ** 9 else None


@_safe
def phone(device: MdmDevice, data: Dict[str, Any]) -> None:
    """``what`` (backup, restore, transfer), ``step`` mit ``done``/``total`` für den Balken, ``lines`` [{text, level}] fürs Protokoll."""
    kind = data.get("what") if data.get("what") in TITLES else BACKUP
    run = _open(device, kind)
    for entry in [x for x in data.get("lines") or [] if isinstance(x, dict)][:50]:
        run.say(live.clean(entry.get("text"), 300), entry.get("level") if entry.get("level") in LEVELS else "info")
    if "step" in data:
        run.done, run.total = None, None
        run.progress(_number(data.get("done")), _number(data.get("total")), str(data.get("step") or ""))


@_safe
def finished(command: MdmCommand) -> None:
    """Der Befehl ist erledigt. Lief dazu etwas, endet es spätestens hier."""
    run = _find(command.device_id, COMMANDS[command.kind]) if command.kind in COMMANDS else None
    if run is not None:
        text = command.error or (command.result or {}).get("text") or ""
        run.finish(command.status if command.status in ("done", "canceled") else "error", text or ("Fertig." if command.status == "done" else "Abgebrochen."))
