# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Endpunkte fuer die Container-Uebersicht und -Updates
# ==============================================================================
"""
Container ansehen und aktualisieren.

Alles hier ist Administratoren vorbehalten - wer einen Container neu erzeugen
kann, kann diesen Server anhalten.

Zwei Dinge sind bewusst getrennt:

* **Pruefen** (``/check``) fragt nur die Registry und veraendert nichts. Das
  darf und soll oft passieren.
* **Einstellungen** (``/{component}/config``) lesen und aendern die
  Compose-Anpassung eines fremden Dienstes (app/container_config.py). Anwenden
  laeuft wie ein Update als Auftrag und nimmt sich bei Fehlschlag selbst zurueck.
* **Einspielen** (``/{component}/update``) holt ein Image und erzeugt genau
  einen Container neu. Das passiert nur auf Klick, verlangt vorher eine
  Antwort auf die Sicherungsfrage und landet im Systemtagebuch. Es laeuft als
  Auftrag im Hintergrund; ``/jobs`` zeigt, wie weit er ist.

Es gibt hier keinen Schalter "automatisch aktualisieren". Das ist kein
Versehen: auf einem Log-Server will niemand, dass sich nachts die Datenbank
austauscht und am Morgen keiner weiss, warum.
"""

import logging
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from .. import container_config, containers, journal
from ..auth import get_current_admin
from ..database import async_session, get_db
from ..events import STACK_CHANGED, bus
from ..guard import BackupDecision, ensure_backup_decision
from ..limiter import client_ip as real_client_ip

logger = logging.getLogger("rimperio.routes.containers")

router = APIRouter(prefix="/api/containers", tags=["Container"])


class UpdateRequest(BaseModel):
    """Ein Image holen und den Container damit neu erzeugen."""
    confirm: str = Field(..., description="Muss der Name des Containers sein")
    backup: Optional[BackupDecision] = None


class ConfigRequest(BaseModel):
    """Neuer Abschnitt fuer docker-compose.override.yml (leer = Anpassung entfernen)."""
    content: str = Field("", max_length=container_config.MAX_BYTES)
    apply: bool = Field(True, description="Container gleich mit der neuen Einstellung neu erzeugen")


class LifecycleRequest(BaseModel):
    action: str = Field(..., pattern="^(start|stop|restart)$")


@router.get("")
async def overview(include_foreign: bool = Query(True, description="Auch fremde Container zeigen"),
                   _=Depends(get_current_admin)):
    """Welche Container laufen hier — und wie wird welcher aktualisiert?"""
    return await containers.inventory(include_foreign=include_foreign)


@router.post("/check")
async def check(force: bool = Query(False, description="Zwischenspeicher übergehen"),
                request: Request = None,
                db: AsyncSession = Depends(get_db),
                admin=Depends(get_current_admin)):
    """Fragt die Registries: liegt für ein fremdes Image etwas Neueres bereit?

    Es wird nichts heruntergeladen und nichts ausgetauscht — nur nachgesehen.
    """
    data = await containers.check_updates(force=force)
    # Nur das ausdrueckliche Pruefen kommt ins Tagebuch - das Nachsehen im
    # Zwischenspeicher beim Oeffnen der Seite waere nur Rauschen.
    if data.get("available") and force:
        pending = data.get("updates_pending") or []
        await journal.record(
            db, category="container", event="containers.checked",
            level=("notice" if pending else "info"),
            message=(f"Image-Prüfung: {len(pending)} Update(s) verfügbar."
                     if pending else "Image-Prüfung: alles aktuell."),
            actor=admin.username,
            source_ip=real_client_ip(request) if request else "",
            detail={"pending": pending})
    return data


@router.get("/{name}/logs")
async def container_logs(name: str, lines: int = Query(200, ge=10, le=2000),
                         _=Depends(get_current_admin)):
    """Die letzten Protokollzeilen eines Containers."""
    try:
        return {"name": name, "lines": await containers.logs(name, lines=lines)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


async def begin_update(component: str, backup: Optional[BackupDecision], *,
                       actor: str, source_ip: str = "", via: str = "") -> dict:
    """Prueft, ob der Container ein Image-Update kann, und startet den Auftrag.

    Sicherung, Holen und Neu-Erzeugen laufen im Hintergrund - das Image von
    Open WebUI ist mehrere GB gross, darauf wartet weder Browser noch App.
    Gemeinsam fuer die Oberflaeche und die App (/api/app/server/containers).
    """
    operation = f"Container-Update ({component})"
    if backup is None or backup.create is None:
        # Wie ensure_backup_decision: ohne Antwort auf die Sicherungsfrage
        # laeuft nichts an. Hier vorab, damit der Fehler sofort kommt und
        # nicht erst im Auftrag.
        raise HTTPException(
            status_code=400,
            detail=(f"Vor '{operation}' muss die Sicherungsfrage beantwortet werden. "
                    "Erwartet wird 'backup': {'create': true, ...} für eine Sicherung "
                    "oder 'backup': {'create': false} für den bewussten Verzicht."))

    inventory = await containers.inventory()
    if not inventory.get("available"):
        raise HTTPException(status_code=409, detail=inventory.get("reason", "Kein Host-Zugriff."))

    target = next((item for item in inventory["containers"]
                   if item["component"] == component), None)
    if target is None:
        raise HTTPException(status_code=404, detail=f"Container '{component}' gibt es hier nicht.")
    if target["update_path"] != "image" or not target.get("service"):
        raise HTTPException(
            status_code=409,
            detail=("Dieser Container wird aus dem Quellcode gebaut — es gibt kein Image "
                    "zu holen. Aktualisiert wird er unter RIMPERIO-Server → Updates."
                    if target["update_path"] != "image" else
                    "Dieser Container gehört nicht zu RIMPERIO — angefasst wird er hier nicht."))

    before = await containers.probe_version(component) or target.get("version_label") or ""

    async def prepare() -> dict:
        # Erst sichern, dann anfassen. Besonders bei PostgreSQL ist das keine
        # Formalie: ein Major-Upgrade ohne Sicherung ist ein Wagnis.
        async with async_session() as db:
            return await ensure_backup_decision(db, backup, operation, created_by=actor)

    async def finish(state: dict) -> None:
        if state["status"] == "done":
            journal.fire(
                category="container", event="container.updated", level="warning",
                message=f"Container '{component}' mit einem neueren Image neu erzeugt{via}.",
                actor=actor, source_ip=source_ip, target=component,
                detail={"image": target["image"], "version_before": before,
                        "backup": (state.get("pre_backup") or {}).get("created")})
            bus.publish(STACK_CHANGED, {"component": component, "action": "updated"}, sticky=False)
        else:
            journal.fire(
                category="container", event="container.update.failed", level="error",
                message=f"Update von '{component}' fehlgeschlagen{via}: {state['message'][:500]}",
                actor=actor, source_ip=source_ip, target=component, ok=False)

    try:
        return containers.start_update(component, actor=actor, prepare=prepare, on_finish=finish)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


def _config_error(exc: Exception) -> HTTPException:
    if isinstance(exc, container_config.ConfigError):
        return HTTPException(status_code=422, detail=str(exc))
    return HTTPException(status_code=409, detail=str(exc))


async def read_config(component: str) -> dict:
    """Gemeinsam fuer Oberflaeche und App (/api/app/server/containers/{component}/config)."""
    try:
        return await container_config.read(component)
    except (ValueError, RuntimeError) as exc:
        raise _config_error(exc) from exc


async def check_config(component: str, content: str) -> dict:
    try:
        _, section = await container_config.check(component, content)
    except (ValueError, RuntimeError) as exc:
        raise _config_error(exc) from exc
    return {"ok": True, "customized": bool(section),
            "message": "Compose akzeptiert die Einstellung." if section
            else "Ohne Anpassung gilt die Grundeinstellung."}


async def save_config(component: str, content: str, apply: bool, *, actor: str,
                      source_ip: str, via: str = "") -> dict:
    """Pruefen, alten Stand sichern, schreiben - und auf Wunsch anwenden (Auftrag)."""
    try:
        result = await container_config.save(component, content)
    except (ValueError, RuntimeError) as exc:
        raise _config_error(exc) from exc

    if result["changed"]:
        journal.fire(
            category="container", event="container.config.saved", level="warning",
            message=(f"Einstellungen von '{component}' geändert{via}." if result["customized"]
                     else f"Anpassungen von '{component}' entfernt{via}."),
            actor=actor, source_ip=source_ip, target=component,
            detail={"file": container_config.OVERRIDE_NAME, "backup": result["backup"]})

    job = None
    if apply:
        previous = result["previous"]

        async def finish(state: dict) -> None:
            ok = state["status"] == "done"
            journal.fire(
                category="container", event="container.config.applied" if ok else "container.config.failed",
                level="warning" if ok else "error", ok=ok, actor=actor, source_ip=source_ip,
                target=component, message=(f"'{component}' mit geänderten Einstellungen neu erzeugt{via}."
                                           if ok else f"Einstellungen von '{component}' nicht angewendet{via}: "
                                           f"{state['message'][:500]}"))
            bus.publish(STACK_CHANGED, {"component": component, "action": "configured"}, sticky=False)

        try:
            job = containers.start_job(
                component, kind="config", actor=actor, step="apply",
                message="Container wird mit der neuen Einstellung neu erzeugt …",
                work=lambda: container_config.apply(component, previous), on_finish=finish)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    if not result["changed"]:
        message = "Keine Änderung." + (" Container wird trotzdem neu erzeugt." if apply else "")
    elif apply:
        message = "Gespeichert – der Container wird jetzt neu erzeugt."
    else:
        message = "Gespeichert. Wirksam, sobald der Container neu erzeugt wird."
    return {"component": component, "saved": result["changed"], "customized": result["customized"],
            "backup": result["backup"], "job": job, "message": message}


@router.get("/{component}/config")
async def get_config(component: str, _=Depends(get_current_admin)):
    """Compose-Anpassung eines fremden Dienstes und die wirksame Einstellung."""
    return await read_config(component)


@router.post("/{component}/config/check")
async def post_config_check(component: str, data: ConfigRequest, _=Depends(get_current_admin)):
    """Nur pruefen (docker compose config), nichts schreiben."""
    return await check_config(component, data.content)


@router.put("/{component}/config")
async def put_config(component: str, data: ConfigRequest, request: Request,
                     admin=Depends(get_current_admin)):
    """Anpassung speichern und auf Wunsch anwenden (Fortschritt ueber ``/jobs``)."""
    return await save_config(component, data.content, data.apply, actor=admin.username,
                             source_ip=real_client_ip(request))


@router.get("/jobs")
async def update_jobs(_=Depends(get_current_admin)):
    """Laufende und kürzlich beendete Container-Updates."""
    return {"jobs": containers.jobs()}


@router.post("/{component}/update", status_code=202)
async def update_container(component: str, data: UpdateRequest, request: Request,
                           admin=Depends(get_current_admin)):
    """Holt ein neueres Image und erzeugt diesen einen Container damit neu.

    Antwortet sofort mit dem Auftrag; den Fortschritt liefert ``/jobs``.
    """
    if data.confirm.strip() != component:
        raise HTTPException(
            status_code=400,
            detail=(f"Bestätigung fehlt: 'confirm' muss '{component}' lauten. "
                    f"Ein Container wird nicht aus Versehen ausgetauscht."))
    return await begin_update(component, data.backup, actor=admin.username,
                              source_ip=real_client_ip(request))


@router.post("/{component}/lifecycle")
async def container_lifecycle(component: str, data: LifecycleRequest, request: Request,
                              db: AsyncSession = Depends(get_db),
                              admin=Depends(get_current_admin)):
    """Startet, stoppt oder startet einen Container neu."""
    try:
        result = await containers.lifecycle(component, data.action)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    await journal.record(
        db, category="container", event=f"container.{data.action}", level="warning",
        message=f"Container '{component}': {data.action}.",
        actor=admin.username, source_ip=real_client_ip(request), target=component)
    bus.publish(STACK_CHANGED, {"component": component, "action": data.action}, sticky=False)
    return result


@router.post("/prune-images")
async def prune_images(request: Request, db: AsyncSession = Depends(get_db),
                       admin=Depends(get_current_admin)):
    """Räumt Images weg, die kein Container mehr benutzt.

    Nach ein paar Updates liegen die alten Stände sonst als Karteileichen herum
    und fressen genau den Platz, den der Plattenwächter gerade freigeräumt hat.
    """
    try:
        result = await containers.prune_images()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    await journal.record(
        db, category="container", event="images.pruned",
        message=f"Ungenutzte Images weggeräumt. {result['message']}",
        actor=admin.username, source_ip=real_client_ip(request),
        detail={"reclaimed": result.get("reclaimed", "")})
    return result
