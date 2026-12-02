# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Container auf dem NAS: Synology Container Manager
#               (bzw. Docker-Paket) und TrueNAS-Apps - lesen, Start/Stopp/
#               Neustart, Image-Updates, Projekte (Compose) ansehen und aendern
# ==============================================================================
"""
Container auf dem NAS - ueber dieselbe HTTPS-Schnittstelle wie der Rest (app/nas.py).

Auf einem NAS laeuft Docker unter der Regie des Herstellers: bei Synology im Paket
*Container Manager* (DSM 7.2, davor *Docker*), bei TrueNAS SCALE als *Apps*. Der
Docker-Socket ist dort root vorbehalten; auch der RIMPERIO-Agent als DSM-Paket
kommt nicht heran. RIMPERIO spricht deshalb mit der Verwaltung des NAS selbst -
mit genau den Aufrufen, die auch dessen Oberflaeche benutzt.

Synology (``SYNO.Docker.*``, nicht offiziell dokumentiert)
---------------------------------------------------------
* **Lesen:** ``SYNO.Docker.Container.list`` (Container, Zustand, Image),
  ``SYNO.Docker.Image.list`` (je Image ``upgradable`` - Container Manager prueft
  die Registry selbst), ``SYNO.Docker.Project.list`` (Compose-Projekte).
  Meldet Container Manager ``upgradable`` nicht (aelteres Docker-Paket), fragt
  RIMPERIO die Registry selbst (app/containers.py, nur der Abdruck, nichts wird
  geladen) und vergleicht mit dem ``digest`` des Images auf dem NAS.
* **Start/Stopp/Neustart:** ``SYNO.Docker.Container.start|stop|restart`` mit
  ``name`` (so wie die DSM-Oberflaeche: JSON-kodiert, sonst zweiter Versuch
  ohne). Projekte: ``SYNO.Docker.Project.start_stream|stop_stream``.
* **Update eines Containers:**
    1. Container Manager selbst (Image -> Aktualisieren), falls angeboten -
       er laedt das Image und erzeugt alle Container damit neu.
    2. Sonst Image laden (``SYNO.Docker.Image.pull_start`` -> ``pull_status``) und
       neu erzeugen: Container aus einem **Projekt** ueber das Projekt
       (anhalten, starten - Compose erzeugt Container mit neuem Image neu);
       **einzelne Container** nur, wenn ``container_recreate`` eingeschaltet ist:
       Einstellungen exportieren (``SYNO.Docker.Container.Profile.export``,
       im Vorgang aufbewahrt), anhalten, loeschen, mit denselben Einstellungen
       neu anlegen. Daten in eingebundenen Ordnern bleiben.
    Danach wird nachgelesen: laeuft der Container, ist das Update weg?
* **Projekt aendern:** ``SYNO.Docker.Project.get`` (Compose-Text) und
  ``update`` (neuer Text), danach auf Wunsch neu starten.

Jeder Schritt schreibt ins Protokoll des Vorgangs, was gefragt und was
geantwortet wurde. Faellt ein Aufruf in einer neuen Version von Container
Manager weg, steht dort genau, welcher.

TrueNAS SCALE (ab 24.10, REST v2.0)
-----------------------------------
``GET /app`` (``upgrade_available``, ``image_updates_available``),
``POST /app/start|stop|redeploy``, ``/app/upgrade`` (neue Version aus dem
Katalog), ``/app/pull_images`` mit ``redeploy`` (neues Image, gleiche Version).
Diese Aufrufe sind Auftraege (Jobs); RIMPERIO wartet auf ihr Ende.

Ausgenommen sind Container, die ein DSM-Paket selbst mitbringt (``is_package``),
und alles, was in ``automation.container_exclude`` steht (nur fuer die
Automatik - von Hand geht es immer).
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("rimperio.nascontainers")

Log = Callable[[str], None]

# Zustaende, die auf ein Problem deuten (alles klein geschrieben).
BAD_STATES = {"dead", "restarting", "crashed", "error", "unhealthy", "removing"}
ACTIONS = ("start", "stop", "restart")


class ContainerError(Exception):
    pass


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() + "Z" if dt else None


async def _wait(seconds: float) -> None:
    await asyncio.sleep(seconds)


def split_image(image: str) -> Tuple[str, str]:
    """'ghcr.io/foo/bar:1.2' -> ('ghcr.io/foo/bar', '1.2'); ohne Tag 'latest'."""
    image = (image or "").strip().split("@", 1)[0]
    head, sep, tag = image.rpartition(":")
    if not sep or "/" in tag:
        return image, "latest"
    return head, tag


def _norm_repo(repo: str) -> str:
    """docker.io/library/nginx == library/nginx == nginx."""
    r = (repo or "").strip().lower()
    for p in ("docker.io/", "index.docker.io/", "registry-1.docker.io/", "registry.hub.docker.com/"):
        if r.startswith(p):
            r = r[len(p):]
    if r.startswith("library/"):
        r = r[len("library/"):]
    return r


def image_key(image: str) -> str:
    repo, tag = split_image(image)
    return f"{_norm_repo(repo)}:{tag}"


def _js(v: Any) -> Any:
    """Wie die DSM-Oberflaeche: Zeichenketten JSON-kodiert ("name" statt name)."""
    return json.dumps(v) if isinstance(v, str) else v


async def _call_any(dsm, api: str, method: str, log: Optional[Log] = None, **params) -> Any:
    """Aufruf erst JSON-kodiert (wie die DSM-Oberflaeche), bei 'Angabe ungueltig' ohne."""
    from .nas import NasError
    try:
        return await dsm.call(api, method, **{k: _js(v) for k, v in params.items()})
    except NasError as exc:
        if exc.code not in (101, 114, 120):
            raise
        if log:
            log(f"{api}.{method}: zweiter Versuch ohne JSON-Kodierung ({exc})")
        return await dsm.call(api, method, **params)


# =============================================================================
# Synology: lesen
# =============================================================================
def _status(c: dict) -> str:
    s = c.get("status")
    if isinstance(s, str) and s:
        return s.lower()
    st = c.get("State") or c.get("state")
    if isinstance(st, dict):
        if st.get("Status"):
            return str(st["Status"]).lower()
        return "running" if st.get("Running") else "stopped"
    if isinstance(st, str) and st:
        return st.lower()
    return ""


def _labels(c: dict) -> dict:
    for src in (c.get("labels"), c.get("Labels"), (c.get("Config") or {}).get("Labels")):
        if isinstance(src, dict):
            return src
    return {}


def _as_list(data: Any, *keys: str) -> List[dict]:
    """DSM liefert Listen mal direkt, mal unter einem Schluessel, Projekte als Dict je ID."""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if not isinstance(data, dict):
        return []
    for k in keys:
        v = data.get(k)
        if isinstance(v, list):
            return [x for x in v if isinstance(x, dict)]
        if isinstance(v, dict):
            return [dict(x, id=x.get("id") or i) for i, x in v.items() if isinstance(x, dict)]
    vals = [dict(x, id=x.get("id") or i) for i, x in data.items() if isinstance(x, dict) and ("name" in x or "status" in x)]
    return vals


def _image_index(images: List[dict]) -> Dict[str, dict]:
    idx: Dict[str, dict] = {}
    for im in images:
        repo = im.get("repository") or im.get("repo") or ""
        tags = im.get("tags") or ([im["tag"]] if im.get("tag") else [])
        if isinstance(tags, str):
            tags = [tags]
        for t in tags or ["latest"]:
            # Manche Staende fuehren den Tag als "repo:tag".
            key = image_key(t if ":" in str(t) and "/" in str(t) else f"{repo}:{t}")
            idx[key] = im
    return idx


async def synology_read(dsm) -> dict:
    """Container, Images und Projekte. Gibt es Container Manager nicht: ``supported=False``."""
    out: Dict[str, Any] = {"vendor": "synology", "supported": False, "items": [], "projects": [],
                           "errors": {}, "read_at": _iso(datetime.utcnow())}
    if not dsm.has("SYNO.Docker.Container"):
        out["reason"] = "Container Manager (bzw. Docker) ist auf diesem NAS nicht installiert."
        return out
    out["supported"] = True
    out["engine"] = "Container Manager" if dsm.has("SYNO.Docker.Project") else "Docker"
    data, err = await dsm.try_call("SYNO.Docker.Container", "list", limit=-1, offset=0, type="all")
    if err:
        out["errors"]["containers"] = err
    containers = _as_list(data, "containers")
    images: List[dict] = []
    if dsm.has("SYNO.Docker.Image"):
        data, err = await dsm.try_call("SYNO.Docker.Image", "list", limit=-1, offset=0, show_dsm=False)
        if err:
            out["errors"]["images"] = err
        images = _as_list(data, "images")
    projects: List[dict] = []
    if dsm.has("SYNO.Docker.Project"):
        data, err = await dsm.try_call("SYNO.Docker.Project", "list")
        if err:
            out["errors"]["projects"] = err
        projects = _as_list(data, "projects")

    by_id: Dict[str, str] = {}
    for p in projects:
        for cid in p.get("containerIds") or p.get("container_ids") or []:
            by_id[str(cid)] = str(p.get("name") or "")
    idx = _image_index(images)

    for c in containers:
        name = str(c.get("name") or c.get("Name") or "").lstrip("/")
        if not name:
            continue
        image = str(c.get("image") or c.get("Image") or (c.get("Config") or {}).get("Image") or "")
        cid = str(c.get("id") or c.get("Id") or "")
        labels = _labels(c)
        project = labels.get("com.docker.compose.project") or next(
            (pn for pid, pn in by_id.items() if cid and (pid.startswith(cid) or cid.startswith(pid))), None)
        im = idx.get(image_key(image)) if image else None
        update: Optional[bool] = None
        source = ""
        if im is not None and "upgradable" in im:
            update, source = bool(im.get("upgradable")), "container_manager"
        status = _status(c)
        out["items"].append({
            "name": name, "id": cid[:12], "kind": "container", "image": image, "status": status,
            "running": status in ("running", "up", "healthy"), "uptime": c.get("up_status") or "",
            "project": project or None, "package": bool(c.get("is_package")),
            "update": update, "update_source": source,
            "digest": (im or {}).get("digest") or "", "remote_digest": (im or {}).get("remote_digest") or "",
            "image_size": (im or {}).get("size"),
        })
    out["items"].sort(key=lambda x: (x["project"] or "~", x["name"].lower()))
    out["projects"] = [{
        "id": str(p.get("id") or ""), "name": p.get("name") or "", "status": str(p.get("status") or "").lower(),
        "path": p.get("path") or p.get("share_path") or "",
        "containers": [i["name"] for i in out["items"] if i["project"] == p.get("name")],
    } for p in projects]
    return out


async def registry_check(cont: dict) -> dict:
    """Wo Container Manager kein ``upgradable`` liefert: die Registry fragen (nur den Abdruck)."""
    from . import containers as regs
    cache: Dict[str, Tuple[str, str]] = {}
    for it in cont.get("items") or []:
        if it.get("update") is not None or it.get("kind") != "container" or not it.get("image"):
            continue
        local = it.get("digest") or ""
        if not local.startswith("sha256:"):
            continue
        img = it["image"]
        if img not in cache:
            cache[img] = await regs.remote_digest(img)
        remote, err = cache[img]
        if err:
            it["update_info"] = err
            continue
        it["remote_digest"] = remote
        it["update"], it["update_source"] = remote != local, "registry"
    return cont


def pending(cont: Optional[dict]) -> List[dict]:
    """Container (bzw. Apps), fuer die ein Update ansteht."""
    out = []
    for it in (cont or {}).get("items") or []:
        if it.get("update") and not it.get("package"):
            out.append({"name": it["name"], "kind": it.get("kind", "container"), "image": it.get("image", ""),
                        "project": it.get("project"), "source": it.get("update_source", ""),
                        "version": it.get("version", ""), "available": it.get("available", ""),
                        "digest": (it.get("remote_digest") or "")[:19]})
    return out


def problems(cont: Optional[dict]) -> List[dict]:
    out = []
    for it in (cont or {}).get("items") or []:
        if (it.get("status") or "").lower() in BAD_STATES:
            out.append({"level": "warning", "what": f"container:{it['name']}",
                        "text": f"Container {it['name']}: {it['status']}"})
    return out


# =============================================================================
# Synology: Aktionen
# =============================================================================
async def synology_action(dsm, name: str, action: str, log: Log) -> None:
    if action not in ACTIONS:
        raise ContainerError(f"Unbekannte Aktion {action}.")
    log(f"{name}: {action}")
    await _call_any(dsm, "SYNO.Docker.Container", action, log, name=name)
    log(f"{name}: {action} erledigt")


async def _project_call(dsm, project_id: str, verbs: Tuple[str, ...], log: Log, **extra) -> None:
    """Projekt-Aufruf; die DSM-Oberflaeche nutzt *_stream (Antwort ist Text, kein JSON)."""
    from .nas import NasError
    last: Optional[Exception] = None
    for verb in verbs:
        for enc in (_js, lambda v: v):
            try:
                res = await dsm.call("SYNO.Docker.Project", verb, raw=True, timeout=900,
                                     id=enc(project_id), **extra)
                text = (res.decode("utf-8", "replace") if isinstance(res, (bytes, bytearray)) else str(res)).strip()
                if text:
                    tail = [ln for ln in text.splitlines() if ln.strip()][-6:]
                    for ln in tail:
                        log(f"  {ln[:300]}")
                    if '"success":false' in text.replace(" ", ""):
                        raise NasError(f"SYNO.Docker.Project.{verb}: {tail[-1][:300] if tail else text[:300]}")
                return
            except NasError as exc:
                last = exc
                if exc.code == 103:                    # Methode gibt es nicht -> naechste
                    break
                if exc.code not in (101, 114, 120):
                    raise
    raise ContainerError(f"Projekt: {last}")


async def synology_project_action(dsm, project: dict, action: str, log: Log) -> None:
    pid, name = project.get("id") or "", project.get("name") or ""
    if not pid:
        raise ContainerError(f"Projekt {name}: keine ID von Container Manager.")
    if action in ("stop", "restart"):
        log(f"Projekt {name}: anhalten")
        await _project_call(dsm, pid, ("stop_stream", "stop"), log)
    if action in ("start", "restart"):
        log(f"Projekt {name}: starten")
        await _project_call(dsm, pid, ("start_stream", "start"), log)
    log(f"Projekt {name}: {action} erledigt")


async def synology_project_get(dsm, project_id: str) -> dict:
    data = await _call_any(dsm, "SYNO.Docker.Project", "get", id=project_id)
    if not isinstance(data, dict):
        raise ContainerError("Container Manager hat das Projekt nicht geliefert.")
    return {"id": project_id, "name": data.get("name", ""), "path": data.get("path") or data.get("share_path") or "",
            "status": str(data.get("status") or "").lower(), "content": data.get("content") or "",
            "services": data.get("services") or []}


async def synology_project_save(dsm, project_id: str, content: str, log: Log) -> None:
    cur = await synology_project_get(dsm, project_id)
    log(f"Projekt {cur['name']}: neue Compose-Datei ({len(content)} Zeichen, vorher {len(cur['content'])})")
    await _call_any(dsm, "SYNO.Docker.Project", "update", log, id=project_id, content=content)
    log(f"Projekt {cur['name']}: gespeichert")


async def _task_wait(dsm, api: str, method: str, task_id: Any, log: Log, what: str, minutes: int = 30) -> dict:
    st: dict = {}
    for _ in range(minutes * 12):
        st = await _call_any(dsm, api, method, task_id=task_id) or {}
        if not isinstance(st, dict):
            return {}
        state = str(st.get("status") or st.get("state") or "").lower()
        if state in ("error", "failed", "fail") or st.get("success") is False:
            raise ContainerError(f"{what}: fehlgeschlagen ({json.dumps(st, ensure_ascii=False)[:300]})")
        if st.get("finished") or state in ("finished", "finish", "done", "success", "complete"):
            return st
        await _wait(5)
    raise ContainerError(f"{what}: nach {minutes} Minuten nicht fertig.")


def _task_id(res: Any) -> Any:
    return (res.get("task_id") or res.get("taskid")) if isinstance(res, dict) else None


async def _native_upgrade(dsm, repo: str, tag: str, log: Log) -> bool:
    """Container Manager: Image -> Aktualisieren (laedt und erzeugt die Container neu)."""
    from .nas import NasError
    if not dsm.has("SYNO.Docker.Image"):
        return False
    for method, status in (("upgrade_start", "upgrade_status"), ("upgrade", "")):
        try:
            res = await _call_any(dsm, "SYNO.Docker.Image", method, log, repository=repo, tag=tag)
        except NasError as exc:
            if exc.code in (102, 103):
                continue
            log(f"Container Manager: Aktualisieren abgelehnt ({exc})")
            return False
        task = _task_id(res)
        if task and status:
            await _task_wait(dsm, "SYNO.Docker.Image", status, task, log, f"{repo}:{tag} aktualisieren")
        log(f"{repo}:{tag}: von Container Manager aktualisiert")
        return True
    return False


async def _pull(dsm, repo: str, tag: str, log: Log) -> None:
    log(f"{repo}:{tag}: Image laden")
    res = await _call_any(dsm, "SYNO.Docker.Image", "pull_start", log, repository=repo, tag=tag)
    task = _task_id(res)
    if task:
        await _task_wait(dsm, "SYNO.Docker.Image", "pull_status", task, log, f"{repo}:{tag} laden")
    log(f"{repo}:{tag}: geladen")


async def _recreate_single(dsm, item: dict, log: Log, keep: Callable[[str, Any], None]) -> None:
    """Einzelnen Container mit denselben Einstellungen neu anlegen (Profil von Container Manager)."""
    name = item["name"]
    raw = await dsm.call("SYNO.Docker.Container.Profile", "export", raw=True, name=_js(name))
    try:
        profile = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    except (ValueError, AttributeError) as exc:
        raise ContainerError(f"{name}: Einstellungen nicht lesbar – nichts geändert ({exc}).") from exc
    if not isinstance(profile, dict) or not profile:
        raise ContainerError(f"{name}: Container Manager lieferte keine Einstellungen – nichts geändert.")
    keep(name, profile)
    log(f"{name}: Einstellungen gesichert (im Vorgang, zum Import in Container Manager)")
    if item.get("running"):
        await _call_any(dsm, "SYNO.Docker.Container", "stop", log, name=name)
        log(f"{name}: angehalten")
    await _call_any(dsm, "SYNO.Docker.Container", "delete", log, name=name, force=True)
    log(f"{name}: alter Container gelöscht")
    last: Optional[Exception] = None
    for attempt in (1, 2):
        try:
            await dsm.call("SYNO.Docker.Container", "create", is_run_instantly=bool(item.get("running")),
                           profile=json.dumps(profile))
            log(f"{name}: neu angelegt" + (" und gestartet" if item.get("running") else ""))
            return
        except Exception as exc:                                    # noqa: BLE001 - zweiter Versuch
            last = exc
            log(f"{name}: Anlegen (Versuch {attempt}): {exc}")
            await _wait(5)
    raise ContainerError(f"{name}: ließ sich nicht neu anlegen ({last}). Die Einstellungen stehen im Vorgang – "
                         "in Container Manager unter Container → Einstellungen → Importieren einspielen.")


async def synology_update(dsm, items: List[dict], projects: List[dict], log: Log, *,
                          recreate_single: bool, keep: Callable[[str, Any], None]) -> List[str]:
    """Container aktualisieren. Gibt die Namen der fehlgeschlagenen zurueck."""
    failed: List[str] = []
    done_images: Dict[str, bool] = {}
    restart_projects: Dict[str, dict] = {}
    by_project = {p["name"]: p for p in projects}
    for it in items:
        name, image = it["name"], it.get("image") or ""
        if it.get("package"):
            log(f"{name}: gehört zu einem DSM-Paket – Update über das Paket.")
            continue
        if not image:
            failed.append(name)
            log(f"{name}: FEHLER kein Image bekannt")
            continue
        repo, tag = split_image(image)
        try:
            if image_key(image) not in done_images:
                native = await _native_upgrade(dsm, repo, tag, log)
                if not native:
                    await _pull(dsm, repo, tag, log)
                done_images[image_key(image)] = native
            if done_images[image_key(image)]:
                continue                                    # Container Manager hat neu erzeugt
            if it.get("project"):
                p = by_project.get(it["project"])
                if not p:
                    raise ContainerError(f"Projekt {it['project']} nicht gefunden.")
                restart_projects[p["name"]] = p
            elif recreate_single:
                await _recreate_single(dsm, it, log, keep)
            else:
                log(f"{name}: Image ist geladen. Neu erzeugen ist für einzelne Container (ohne Projekt) aus – "
                    "in Container Manager: Container → Aktion → Zurücksetzen, oder unter Automatik einschalten.")
        except Exception as exc:                                    # noqa: BLE001 - je Container weiter
            failed.append(name)
            log(f"{name}: FEHLER {exc}")
    for p in restart_projects.values():
        try:
            await synology_project_action(dsm, p, "restart", log)
        except Exception as exc:                                    # noqa: BLE001
            failed.extend(n for n in p.get("containers") or [] if n not in failed)
            log(f"Projekt {p['name']}: FEHLER {exc}")
    return failed


# =============================================================================
# TrueNAS SCALE: Apps
# =============================================================================
async def truenas_read(t) -> dict:
    from .nas import NasError
    out: Dict[str, Any] = {"vendor": "truenas", "supported": False, "items": [], "projects": [],
                           "errors": {}, "read_at": _iso(datetime.utcnow())}
    try:
        apps = await t.req("GET", "/app")
    except NasError as exc:
        out["reason"] = f"Apps nicht lesbar (TrueNAS SCALE ab 24.10): {exc}"
        return out
    out["supported"], out["engine"] = True, "TrueNAS Apps"
    for a in apps or []:
        if not isinstance(a, dict):
            continue
        work = a.get("active_workloads") or {}
        imgs = sorted({str(c.get("image")) for c in work.get("container_details") or [] if c.get("image")})
        state = str(a.get("state") or "").lower()
        upgrade, images_new = bool(a.get("upgrade_available")), bool(a.get("image_updates_available"))
        out["items"].append({
            "name": a.get("name") or a.get("id"), "id": a.get("id") or a.get("name"), "kind": "app",
            "title": (a.get("metadata") or {}).get("title") or a.get("name"),
            "image": ", ".join(imgs), "status": state, "running": state == "running",
            "uptime": "", "project": None, "package": False,
            "version": a.get("human_version") or a.get("version") or "",
            "available": a.get("latest_version") or "",
            "update": upgrade or images_new,
            "update_source": "catalog" if upgrade else ("images" if images_new else ""),
            "containers": work.get("containers"),
        })
    out["items"].sort(key=lambda x: str(x["name"]).lower())
    return out


async def _truenas_job(t, job: Any, log: Log, what: str, minutes: int = 30) -> None:
    if not isinstance(job, int):
        return
    for _ in range(minutes * 12):
        rows = await t.req("GET", "/core/get_jobs", params={"id": job})
        j = (rows or [{}])[0] if isinstance(rows, list) else (rows or {})
        state = str(j.get("state") or "").upper()
        if state == "SUCCESS":
            return
        if state in ("FAILED", "ABORTED"):
            raise ContainerError(f"{what}: {j.get('error') or state}")
        prog = j.get("progress") or {}
        if prog.get("description"):
            log(f"  {prog.get('percent', '')}% {prog['description']}"[:300])
        await _wait(5)
    raise ContainerError(f"{what}: nach {minutes} Minuten nicht fertig.")


async def truenas_action(t, name: str, action: str, log: Log) -> None:
    if action not in ACTIONS:
        raise ContainerError(f"Unbekannte Aktion {action}.")
    log(f"App {name}: {action}")
    if action == "restart":
        await _truenas_job(t, await t.req("POST", "/app/stop", json=name), log, f"{name} anhalten")
        await _truenas_job(t, await t.req("POST", "/app/start", json=name), log, f"{name} starten")
    else:
        await _truenas_job(t, await t.req("POST", f"/app/{action}", json=name), log, f"{name} {action}")
    log(f"App {name}: {action} erledigt")


async def truenas_update(t, items: List[dict], log: Log) -> List[str]:
    failed: List[str] = []
    for it in items:
        name = it["name"]
        try:
            if it.get("update_source") == "catalog":
                log(f"App {name}: neue Version aus dem Katalog ({it.get('version')} → {it.get('available') or 'neu'})")
                job = await t.req("POST", "/app/upgrade", json={"app_name": name, "options": {}})
            else:
                log(f"App {name}: neue Images laden und neu bereitstellen")
                job = await t.req("POST", "/app/pull_images", json={"name": name, "options": {"redeploy": True}})
            await _truenas_job(t, job, log, f"{name} aktualisieren", minutes=60)
            log(f"App {name}: aktualisiert")
        except Exception as exc:                                    # noqa: BLE001 - je App weiter
            failed.append(name)
            log(f"App {name}: FEHLER {exc}")
    return failed
