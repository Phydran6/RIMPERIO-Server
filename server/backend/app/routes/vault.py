# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.23.10.00.00
# Beschreibung: RIMPERIO - API Zugangsdaten / Vaultwarden (Integrationen):
#               Tresor anbinden, Eintraege durchsuchen (alle, live) und den
#               Zugang eines Systems (FRITZ!Box, NAS, Proxmox, VMware) jederzeit aendern oder
#               zuordnen; Vorschlag des passenden Eintrags zum Bestaetigen;
#               OpenBao: Zustand, Entsperren und Wiederherstellungsschluessel
#               (erzeugen, Teile ablegen und pruefen)
# ==============================================================================
"""
`/api/vault/…` - nur Administratoren. Geheimnisse (Master-Passwort,
client_secret, Passwoerter der Eintraege, TOTP-Schluessel) werden nie
ausgeliefert.

Zugang eines Systems
--------------------
``GET /api/vault/systems/{art}/{id}`` zeigt, welcher Zugang benutzt wird
(Benutzer, ob Passwort und TOTP vorhanden sind, wo er liegt).
``PUT`` aendert ihn - entweder einen **vorhandenen Vaultwarden-Eintrag
zuordnen** (``cipher_id``; RIMPERIO liest ihn dann bei jedem Gebrauch, samt
TOTP) oder Benutzer, Passwort, TOTP-Schluessel direkt setzen. Bei einer
FRITZ!Box prueft RIMPERIO die Anmeldung vorher an der Box, bei Proxmox am
Host (Benutzer mit "!" = API-Token, sonst benutzer@realm + Passwort), bei
VMware am vCenter/ESXi (``vmware``, ab 0.40.0).

``GET /api/vault/systems/{art}/{id}/suggest`` schlaegt den passenden
Vaultwarden-Eintrag vor (Adresse, Name, bei der FRITZ!Box mit TOTP) - die
App zeigt ihn zum Bestaetigen, jeder andere Eintrag bleibt waehlbar.

Gespeichert wird in RIMPERIO nur die verschluesselte Referenz auf den
Eintrag; Benutzer, Passwort und TOTP liest RIMPERIO bei jedem Gebrauch live.
"""

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import bao, hostd, journal, secretbox, secretstore, vault
from ..auth import clear_mfa_failures, get_current_admin, is_user_mfa_locked, register_mfa_failure
from ..limiter import limiter
from ..database import get_db
from ..models import FritzDevice, NasDevice, PveHost, StoredSecret, User, VmwHost

router = APIRouter(prefix="/api/vault", tags=["Zugangsdaten"])


class VaultIn(BaseModel):
    enabled: bool = True
    url: str = Field(min_length=1, max_length=512)
    email: str = Field(min_length=3, max_length=255)
    master_password: str = Field(default="", description="Leer = unverändert")
    client_id: str = ""
    client_secret: str = Field(default="", description="Leer = unverändert")
    organization_id: str = ""
    collection_id: str = ""
    folder: str = vault.FOLDER_DEFAULT
    verify_tls: bool = True
    allow_http: bool = False
    totp: str = Field(default="", description="Nur falls das Konto Zwei-Faktor verlangt (einmalig)")
    unlock_on_boot: bool = Field(default=False, description="Master-Passwort nur im Arbeitsspeicher; "
                                                            "nach jedem Neustart entsperren")
    mfa_code: str = Field(default="", description="Eigener Zweitfaktor (TOTP oder Backup-Code) – nötig, "
                                                  "wenn unlock_on_boot aktiv ist und ein Master-Passwort gesetzt wird")


class UnlockIn(BaseModel):
    master_password: str = Field(min_length=1, max_length=1024)
    mfa_code: str = Field(min_length=6, max_length=32)
    totp: str = Field(default="", description="Zwei-Faktor-Code des Vaultwarden-Kontos, falls verlangt")


async def _require_mfa(db: AsyncSession, user: User, code: str, what: str) -> None:
    """Zweitfaktor des angemeldeten Administrators pruefen (wie beim Login)."""
    if not user.mfa_enabled:
        raise HTTPException(status_code=403, detail=f"{what} verlangt einen Zweitfaktor – bitte zuerst für "
                                                    "dein Konto Zwei-Faktor einrichten (Profil → Sicherheit).")
    if is_user_mfa_locked(user):
        raise HTTPException(status_code=423, detail="Zweitfaktor wegen Fehlversuchen vorübergehend gesperrt.")
    from .mfa import consume_totp_or_backup
    if not code or not await consume_totp_or_backup(db, user, code):
        register_mfa_failure(user)
        await db.commit()
        journal.fire(category="security", event="vault.mfa_failed", actor=user.username, level="warning",
                     message=f"{what}: falscher Zweitfaktor.")
        raise HTTPException(status_code=401, detail="Zweitfaktor-Code ungültig.")
    clear_mfa_failures(user)
    await db.commit()


class SecretIn(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    kind: str = "other"
    username: str = ""
    password: Optional[str] = None
    totp: Optional[str] = None
    uri: str = ""
    notes: str = ""


def _vault_error(exc: Exception) -> HTTPException:
    if isinstance(exc, vault.VaultNeedsTotp):
        return HTTPException(status_code=409, detail=f"need_totp: {exc}")
    return HTTPException(status_code=422, detail=str(exc))


@router.get("/config")
async def get_config(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    cfg = await vault.load_config(db)
    counts = {"local": 0, "openbao": 0, "vaultwarden": 0}
    for row in (await db.execute(select(StoredSecret))).scalars():
        counts[row.backend] = counts.get(row.backend, 0) + 1
    return {**vault.public_config(cfg), "counts": counts}


@router.put("/config")
async def put_config(data: VaultIn, db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    cfg = await vault.load_config(db)
    new = dict(cfg)
    try:
        new["url"] = vault.normalize_url(data.url, data.allow_http)
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    for k in ("enabled", "email", "client_id", "organization_id", "collection_id", "folder", "verify_tls", "allow_http"):
        new[k] = getattr(data, k)
    new["email"] = new["email"].strip().lower()
    if data.master_password:
        new["master_password"] = data.master_password
    if data.client_secret:
        new["client_secret"] = data.client_secret
    if not new["client_id"]:
        new["client_secret"] = ""
    if new["email"] != cfg.get("email") or new["url"] != cfg.get("url"):
        new["remember_token"] = ""
    new["unlock_on_boot"] = data.unlock_on_boot
    if data.unlock_on_boot and (data.master_password or not cfg.get("unlock_on_boot")):
        # Einschalten oder neues Master-Passwort im RAM = wie Entsperren: nur mit Zweitfaktor.
        await _require_mfa(db, user, data.mfa_code, "Entsperren nach dem Neustart")
    if not new.get("master_password"):
        raise HTTPException(status_code=422, detail="Bitte das Master-Passwort eingeben (der Tresor ist gesperrt "
                                                    "oder es ist noch keines hinterlegt).")
    try:
        info = await vault.test_connection(new, totp=data.totp)
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    new["last_ok_at"], new["last_error"] = datetime.utcnow().isoformat(timespec="seconds") + "Z", ""
    await vault.save_config(db, new)
    journal.fire(category="security", event="vault.configured", actor=user.username,
                 message=f"Vaultwarden angebunden: {new['url']} ({new['email']}).")
    return {**vault.public_config(new), "info": info}


@router.post("/test")
async def test(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    cfg = await vault.load_config(db)
    if not cfg.get("url"):
        raise HTTPException(status_code=422, detail="Vaultwarden ist nicht eingerichtet.")
    try:
        info = await vault.test_connection(cfg)
    except vault.VaultError as exc:
        return {"ok": False, "message": str(exc), "need_totp": isinstance(exc, vault.VaultNeedsTotp)}
    await vault._save_cfg_tokens(db, cfg)
    return {"ok": True, "message": f"Verbunden als {info.get('email')} – {info.get('ciphers')} Einträge im Tresor.", "info": info}


@router.post("/unlock")
@limiter.limit("5/minute")
async def unlock(request: Request, data: UnlockIn, db: AsyncSession = Depends(get_db),
                 user: User = Depends(get_current_admin)) -> dict:
    """Tresor nach einem Neustart entsperren: Master-Passwort + eigener Zweitfaktor."""
    cfg = await vault.load_config(db)
    if not cfg.get("url") or not cfg.get("unlock_on_boot"):
        raise HTTPException(status_code=409, detail="Entsperren ist nur bei „Master-Passwort nicht speichern“ nötig.")
    await _require_mfa(db, user, data.mfa_code, "Entsperren")
    trial = {**cfg, "master_password": data.master_password}
    try:
        info = await vault.test_connection(trial, totp=data.totp)
    except vault.VaultError as exc:
        journal.fire(category="security", event="vault.unlock_failed", actor=user.username, level="warning",
                     message=f"Vaultwarden nicht entsperrt: {exc}")
        raise _vault_error(exc) from exc
    vault.unlock_ram(data.master_password)
    await vault._save_cfg_tokens(db, trial)
    journal.fire(category="security", event="vault.unlocked", actor=user.username,
                 message="Vaultwarden entsperrt (Master-Passwort nur im Arbeitsspeicher).")
    # Was waehrend der Sperre liegen blieb: Proxmox-Logins (Altbestand) jetzt in den Tresor.
    try:
        from .. import pve
        await pve.move_logins_to_vault()
    except Exception as exc:                                        # defensiv: Entsperren gilt trotzdem
        journal.fire(category="security", event="pve.vault_move_failed", actor=user.username, level="warning",
                     message=f"Proxmox-Logins nicht in den Tresor verschoben: {exc}")
    return {**vault.public_config(await vault.load_config(db)), "info": info}


@router.post("/lock")
async def lock(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Master-Passwort sofort aus dem Arbeitsspeicher werfen (nur bei unlock_on_boot)."""
    cfg = await vault.load_config(db)
    if not cfg.get("unlock_on_boot"):
        raise HTTPException(status_code=409, detail="Sperren geht nur bei „Master-Passwort nicht speichern“ – "
                                                    "sonst liegt es verschlüsselt in der Datenbank.")
    vault.lock()
    journal.fire(category="security", event="vault.locked", actor=user.username,
                 message="Vaultwarden gesperrt.")
    return vault.public_config(await vault.load_config(db))


@router.delete("/config")
async def disable(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Abschalten. Vorhandene Eintraege bleiben in Vaultwarden und werden weiter von dort gelesen."""
    cfg = await vault.load_config(db)
    cfg["enabled"] = False
    await vault.save_config(db, cfg)
    journal.fire(category="security", event="vault.disabled", actor=user.username,
                 message="Vaultwarden für neue Zugänge abgeschaltet.")
    return vault.public_config(cfg)


@router.post("/migrate")
async def migrate(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    try:
        res = await vault.migrate_local(db)
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    journal.fire(category="security", event="vault.migrated", actor=user.username,
                 message=f"{res['moved']} lokale Zugänge nach Vaultwarden verschoben, {len(res['failed'])} fehlgeschlagen.")
    return res


@router.get("/openbao")
async def openbao_status(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    """Zustand des Tresors OpenBao - ohne Token, ohne Inhalt."""
    out = await bao.status()
    if bao.enabled():
        try:
            host = await hostd.call("bao.status", timeout=20.0) or {}
            out["host"] = {k: host.get(k) for k in ("key_on_host", "setup", "created", "shares")}
            out["db_host"] = host.get("db") or {}
            out["host"].update(pki=host.get("pki"), ssh_ca=host.get("ssh_ca"), mtls=host.get("mtls") or {},
                               seal=host.get("seal") or {},
                               recovery=host.get("recovery") or {"configured": False},
                               sealed=host.get("sealed"), cluster=host.get("cluster"))
        except hostd.HostdError as exc:
            out["host"] = {"error": str(exc)}
    out["hostd"] = hostd.tls_status()
    from .. import dbcreds
    out["db"] = dbcreds.status()
    counts: dict = {}
    for row in (await db.execute(select(StoredSecret))).scalars():
        counts[row.backend] = counts.get(row.backend, 0) + 1
    out["secrets"] = counts
    out["settings"] = await secretstore.report(db)
    return out


@router.post("/openbao/migrate")
async def openbao_migrate(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Jetzt nach OpenBao umziehen (sonst beim Start bzw. alle 5 Minuten)."""
    if not await bao.usable():
        raise HTTPException(status_code=409, detail=bao.status_error() or "OpenBao ist nicht erreichbar.")
    moved = await vault.migrate_to_bao(db)
    settings = await secretstore.migrate(db)
    journal.fire(category="security", event="openbao.migrated", actor=user.username,
                 message=f"Nach OpenBao umgezogen: {moved} Zugänge, Einstellungen: {', '.join(settings) or 'keine'}.")
    return {"moved": moved, "settings": settings}


class BaoUnsealIn(BaseModel):
    keys: List[str] = Field(min_length=1, max_length=5)


@router.post("/openbao/unseal")
@limiter.limit("5/minute")
async def openbao_unseal(request: Request, data: BaoUnsealIn, user: User = Depends(get_current_admin)) -> dict:
    """OpenBao mit dem Wiederherstellungsschluessel entsperren (alle noetigen
    Teile auf einmal). Konnte der Host allein nicht mehr entsperren (TPM
    getauscht, PCR geaendert), bindet der Host-Helfer die Teile danach neu."""
    try:
        res = await hostd.call("bao.unseal", timeout=70.0, keys=[k.strip() for k in data.keys]) or {}
    except hostd.HostdError as exc:
        journal.fire(category="security", event="openbao.unseal_failed", actor=user.username, level="warning",
                     message=f"OpenBao nicht entsperrt: {exc}")
        raise HTTPException(status_code=422, detail=str(exc))
    journal.fire(category="security", event="openbao.unsealed", actor=user.username, level="warning",
                 message="OpenBao mit dem Wiederherstellungsschlüssel entsperrt"
                         + (" – Teile des Hosts neu gebunden." if res.get("rebound") else "."))
    bao.forget()
    return {"sealed": bool(res.get("sealed")), "rebound": bool(res.get("rebound")),
            "already": bool(res.get("already"))}


class BaoRecoveryIn(BaseModel):
    scheme: str = Field(pattern=r"^(1|2of3|3of5)$")
    mfa_code: str = Field(default="", max_length=32)


@router.post("/openbao/recovery")
@limiter.limit("3/minute")
async def openbao_recovery(request: Request, data: BaoRecoveryIn, db: AsyncSession = Depends(get_db),
                           user: User = Depends(get_current_admin)) -> dict:
    """Neuen Wiederherstellungsschluessel erzeugen. Die Teile kommen genau
    einmal zurueck (danach kennt sie nur, wer sie abgelegt hat); ein
    aelterer Wiederherstellungsschluessel gilt nicht mehr. Verlangt den
    eigenen Zweitfaktor."""
    await _require_mfa(db, user, data.mfa_code, "Wiederherstellungsschlüssel")
    try:
        res = await hostd.call("bao.recovery", timeout=130.0, scheme=data.scheme) or {}
    except hostd.HostdError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    journal.fire(category="security", event="openbao.recovery_created", actor=user.username, level="warning",
                 message=f"Neuer Wiederherstellungsschlüssel für OpenBao ({data.scheme}); der alte gilt nicht mehr. "
                         f"Kennungen: {', '.join(res.get('ids') or [])}")
    shares = res.get("shares") or []
    from .mfa import _build_qr
    return {"scheme": res.get("scheme"), "threshold": res.get("threshold"), "shares": shares,
            "ids": res.get("ids") or [], "created": res.get("created"), "warning": res.get("warning") or "",
            # Ablage als Ausdruck/QR (der QR-Code enthaelt nur den Teil selbst).
            "qr": [_build_qr(x) for x in shares]}


class BaoPlaceIn(BaseModel):
    share: str = Field(min_length=40, max_length=200)
    kind: str = Field(pattern=r"^(target|github|rclone|manual)$")
    target_id: Optional[int] = None
    repo: str = Field(default="", max_length=210)
    token: str = Field(default="", max_length=400)
    rclone_config: str = Field(default="", max_length=20000)
    rclone_dest: str = Field(default="", max_length=400)
    passphrase: str = Field(default="", max_length=400)
    place: str = Field(default="", max_length=160)
    index: str = Field(default="", max_length=20)


@router.post("/openbao/recovery/place")
@limiter.limit("20/minute")
async def openbao_recovery_place(request: Request, data: BaoPlaceIn, db: AsyncSession = Depends(get_db),
                                 user: User = Depends(get_current_admin)) -> dict:
    """Einen Teil ablegen (Assistent): auf einen Backup-Ort, nach GitHub
    (privat, verschluesselt) oder per rclone - jeweils zurueckgelesen und
    verglichen. ``manual``: selbst abgelegt (Ausdruck, Datei, Person) - nur
    der Ort wird vermerkt. RIMPERIO speichert weder den Teil noch Token oder
    rclone-Konfiguration."""
    from .. import recoveryshares as rs
    try:
        sid = rs.share_id(data.share)
    except rs.ShareError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    try:
        st = await hostd.call("bao.status", timeout=20.0) or {}
    except hostd.HostdError as exc:
        raise HTTPException(status_code=503, detail=f"Host-Helfer: {exc}")
    rec = st.get("recovery") or {}
    if sid not in (rec.get("ids") or []):
        raise HTTPException(status_code=422, detail="Dieser Teil gehört nicht zum aktuellen Wiederherstellungsschlüssel.")
    server = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "rimperio").split(",")[0].strip()
    meta = {"server": server, "scheme": {"1": "1 Teil", "2of3": "2 von 3", "3of5": "3 von 5"}.get(rec.get("scheme"), rec.get("scheme") or ""),
            "threshold": int(rec.get("threshold") or 1), "index": data.index}
    try:
        if data.kind == "target":
            if not data.target_id:
                raise rs.ShareError("Backup-Ort fehlt.")
            place = await rs.to_target(db, data.target_id, data.share, sid, meta, data.passphrase)
        elif data.kind == "github":
            place = await rs.to_github(data.repo, data.token, data.share, sid, meta, data.passphrase)
        elif data.kind == "rclone":
            place = await rs.to_rclone(data.rclone_config, data.rclone_dest, data.share, sid, meta, data.passphrase)
        else:
            if not data.place.strip():
                raise rs.ShareError("Bitte angeben, wo der Teil liegt (etwa: Ausdruck im Tresor Büro).")
            place = "selbst: " + data.place.strip()
    except rs.ShareError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    try:
        res = await hostd.call("bao.recovery.mark", timeout=20.0, id=sid, place=place[:200]) or {}
    except hostd.HostdError as exc:
        raise HTTPException(status_code=409, detail=f"Abgelegt ({place}), aber nicht vermerkt: {exc}")
    journal.fire(category="security", event="openbao.recovery_placed", actor=user.username, level="info",
                 message=f"Teil {sid} des Wiederherstellungsschlüssels abgelegt: {place}")
    return {"id": sid, "place": place, "recovery": res}


@router.post("/openbao/db")
async def openbao_db(user: User = Depends(get_current_admin)) -> dict:
    """Datenbank auf kurzlebige Konten aus OpenBao umstellen.

    Der Host-Helfer startet dafuer einen eigenen Lauf (bao-setup): er richtet
    die Datenbank-Engine ein, startet Backend und Syslog neu und nimmt alles
    zurueck, wenn sich das neue Backend nicht anmeldet.
    """
    try:
        res = await hostd.call("bao.db", timeout=40.0) or {}
    except hostd.HostdError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    journal.fire(category="security", event="openbao.db", actor=user.username,
                 message="Umstellung der Datenbank auf kurzlebige Konten aus OpenBao gestartet.")
    return res


@router.get("/key")
async def key_status(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    """Woher kommt der Schluessel fuer lokale Geheimnisse - und ist alles lesbar?"""
    return {**secretbox.status(), "unreadable": await vault.unreadable(db)}


@router.post("/key/reencrypt")
async def key_reencrypt(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Schluessel wechseln: alles mit dem aktuellen (externen) Schluessel neu verschluesseln.

    Ablauf: neuen Schluessel als RIMPERIO_SECRET_KEY_FILE hinterlegen, Backend
    neu starten (der alte bleibt als Altschluessel lesbar), dann hier umschreiben
    und danach den Altschluessel entfernen.
    """
    secretbox.reset_cache()
    res = await vault.reencrypt_all(db)
    journal.fire(category="security", event="vault.reencrypted", actor=user.username,
                 message=f"Lokale Geheimnisse umgeschlüsselt: {res['rewrapped']} neu, {len(res['failed'])} unlesbar.")
    return res


@router.post("/key/retire-legacy")
async def key_retire_legacy(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_admin)) -> dict:
    """Alte secret.key aus dem Volume entfernen - nur wenn danach noch alles lesbar ist."""
    res = await vault.reencrypt_all(db)
    if res["failed"]:
        raise HTTPException(status_code=409, detail=f"{len(res['failed'])} Geheimnisse sind nicht lesbar – "
                                                    "Altschlüssel bleibt, bis das geklärt ist.")
    try:
        removed = secretbox.retire_legacy_file()
    except secretbox.SecretBoxError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    bad = await vault.unreadable(db)
    journal.fire(category="security", event="vault.legacy_key_removed", actor=user.username,
                 message="Alter Schlüssel (secret.key im Volume) entfernt." if removed else
                         "Kein alter Schlüssel im Volume vorhanden.")
    return {"removed": removed, "unreadable": bad, **secretbox.status()}


@router.get("/entries")
async def entries(db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> List[dict]:
    """Alle Zugaenge, die RIMPERIO kennt - mit Verwendung."""
    rows = (await db.execute(select(StoredSecret).order_by(StoredSecret.kind, StoredSecret.name))).scalars().all()
    used = await vault.usage(db)
    from .. import backupjobs
    default = await backupjobs.default_key(db, create=False)
    if default:
        used.setdefault(default, []).append("Standard-Backup-Schlüssel")
    return [{**vault.public_secret(r), "used_by": used.get(r.id, [])} for r in rows]


@router.get("/items")
async def items(q: str = Query("", max_length=200), db: AsyncSession = Depends(get_db),
                _: User = Depends(get_current_admin)) -> dict:
    """Anmelde-Eintraege in Vaultwarden zum Auswaehlen (ohne Passwort und TOTP)."""
    cfg = await vault.load_config(db)
    if not cfg.get("url"):
        raise HTTPException(status_code=422, detail="Vaultwarden ist nicht eingerichtet (Integrationen → Vaultwarden).")
    stats: dict = {}
    try:
        found = await vault.vault_list(cfg, q, stats=stats)
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    await vault._save_cfg_tokens(db, cfg)
    linked = await vault.ref_map(db)
    out = {"items": [{**i, "secret_id": linked.get(i["id"])} for i in found],
           "total": stats.get("total", len(found)), "unreadable": stats.get("unreadable", 0)}
    if out["unreadable"]:
        out["message"] = (f"{out['unreadable']} Einträge lassen sich mit diesem Vaultwarden-Konto nicht "
                          "entschlüsseln (z. B. Organisation ohne Zugriff) und fehlen in der Liste.")
    return out


@router.post("/entries", status_code=201)
async def create_entry(data: SecretIn, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    try:
        row = await vault.put(db, secret_id=None, kind=data.kind, name=data.name, username=data.username,
                              password=data.password or "", totp=data.totp or "", uri=data.uri, notes=data.notes)
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    return vault.public_secret(row)


@router.put("/entries/{secret_id}")
async def update_entry(secret_id: int, data: SecretIn, db: AsyncSession = Depends(get_db),
                       _: User = Depends(get_current_admin)) -> dict:
    if await db.get(StoredSecret, secret_id) is None:
        raise HTTPException(status_code=404, detail="Unbekannter Zugang.")
    try:
        row = await vault.put(db, secret_id=secret_id, kind=data.kind, name=data.name, username=data.username,
                              password=data.password or None, totp=data.totp, uri=data.uri, notes=data.notes)
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    return vault.public_secret(row)


@router.post("/entries/{secret_id}/check")
async def check_entry(secret_id: int, db: AsyncSession = Depends(get_db), _: User = Depends(get_current_admin)) -> dict:
    """Ist der Eintrag lesbar? (ohne Inhalt auszuliefern)"""
    try:
        data = await vault.get(db, secret_id)
    except vault.VaultError as exc:
        return {"ok": False, "message": str(exc)}
    return {"ok": True, "has_password": bool(data.get("password")), "has_totp": bool(data.get("totp")),
            "fields": sorted((data.get("fields") or {}).keys())}


# =============================================================================
# Zugang eines Systems: anzeigen, aendern, Vaultwarden-Eintrag zuordnen
# =============================================================================
SYSTEMS = {"fritzbox": (FritzDevice, "FRITZ!Box"), "nas": (NasDevice, "NAS"), "pve": (PveHost, "Proxmox"),
           "vmware": (VmwHost, "VMware")}


TESTED_AT = {"pve": "Proxmox", "vmware": "VMware"}


def _host_of(obj) -> str:
    """Adresse fuer den Vorschlag: NAS/FRITZ!Box haben host, Proxmox eine URL."""
    if getattr(obj, "host", None):
        return obj.host
    from urllib.parse import urlsplit
    url = getattr(obj, "url", "") or ""
    return (urlsplit(url if "://" in url else "https://" + url).hostname or "") if url else ""


def _legacy_login(kind: str, obj) -> dict:
    """Proxmox-Altbestand (vor dem Umzug in den Tresor): Zugang aus pve_hosts."""
    if kind != "pve" or not getattr(obj, "secret", ""):
        return {}
    return {"username": (obj.token_id if obj.auth_type == "token" else obj.username) or "",
            "password": obj.secret}


class SystemCredIn(BaseModel):
    cipher_id: str = Field(default="", max_length=64, description="Vorhandenen Vaultwarden-Eintrag zuordnen")
    username: Optional[str] = Field(default=None, max_length=255, description="None = unverändert")
    password: Optional[str] = Field(default=None, max_length=1024, description="None oder leer = unverändert")
    totp: Optional[str] = Field(default=None, max_length=1024,
                                description="TOTP-Schlüssel (Base32/otpauth://). None = unverändert, leer = entfernen")
    test: bool = Field(default=True, description="FRITZ!Box/Proxmox/VMware: Anmeldung vorher am System prüfen")


async def _system(db: AsyncSession, kind: str, system_id: int):
    if kind not in SYSTEMS:
        raise HTTPException(status_code=404, detail="Unbekannte Art von System.")
    model, label = SYSTEMS[kind]
    obj = await db.get(model, system_id)
    if obj is None:
        raise HTTPException(status_code=404, detail={"fritzbox": "Unbekannte FRITZ!Box.", "nas": "Unbekanntes NAS."}
                            .get(kind, f"Unbekannter {label}-Host."))
    return obj, f"{label} {obj.name}"


async def _describe(db: AsyncSession, secret_id: Optional[int]) -> dict:
    row = await db.get(StoredSecret, secret_id) if secret_id else None
    out = {"secret": vault.public_secret(row), "vault_active": await vault.is_active(db),
           "readable": False, "has_password": False, "has_totp": False, "username": "", "message": ""}
    if row is None:
        out["message"] = "Kein Zugang hinterlegt."
        return out
    try:
        data = await vault.get(db, row.id)
    except vault.VaultError as exc:
        out["message"] = str(exc)
        return out
    # Alles live aus dem Tresor - RIMPERIO selbst hat nur die Referenz.
    out.update(readable=True, has_password=bool(data.get("password")), has_totp=bool(data.get("totp")),
               username=data.get("username") or "", uri=data.get("uri") or "",
               entry_name=data.get("name") or row.name, read_at=datetime.utcnow().isoformat(timespec="seconds") + "Z")
    if data.get("totp"):
        try:
            vault.totp_for(data["totp"])
        except vault.VaultError as exc:
            out["message"] = str(exc)
    return out


@router.get("/systems/{kind}/{system_id}")
async def system_get(kind: str, system_id: int, db: AsyncSession = Depends(get_db),
                     _: User = Depends(get_current_admin)) -> dict:
    """Welcher Zugang ist hinterlegt? (ohne Passwort und TOTP-Schluessel)"""
    obj, _label = await _system(db, kind, system_id)
    out = await _describe(db, obj.secret_id)
    if not obj.secret_id and _legacy_login(kind, obj):
        out["message"] = ("Zugang liegt noch beim Host – RIMPERIO verschiebt ihn in den Tresor, "
                          "sobald der Tresor entsperrt ist (oder hier neu setzen).")
        out["legacy"] = True
    return out


@router.put("/systems/{kind}/{system_id}")
async def system_put(kind: str, system_id: int, data: SystemCredIn, db: AsyncSession = Depends(get_db),
                     user: User = Depends(get_current_admin)) -> dict:
    """Zugang aendern oder einen vorhandenen Vaultwarden-Eintrag zuordnen."""
    obj, label = await _system(db, kind, system_id)
    old_id = obj.secret_id
    old = await db.get(StoredSecret, old_id) if old_id else None
    try:
        # 1. Welche Zugangsdaten gelten danach?
        if data.cipher_id:
            cfg = await vault.load_config(db)
            if not cfg.get("url"):
                raise vault.VaultError("Vaultwarden ist nicht eingerichtet (Integrationen → Vaultwarden).")
            eff = await vault.vault_get(cfg, data.cipher_id.strip())
            await vault._save_cfg_tokens(db, cfg)
        else:
            if data.username is None and not data.password and data.totp is None:
                raise HTTPException(status_code=422, detail="Nichts zu ändern.")
            cur = _legacy_login(kind, obj)
            if old is not None:
                try:
                    cur = await vault.get(db, old.id)
                except vault.VaultError:
                    cur = {}
            eff = {"username": cur.get("username", "") if data.username is None else data.username.strip(),
                   "password": data.password or cur.get("password", ""),
                   "totp": cur.get("totp", "") if data.totp is None else data.totp.strip()}
        if eff.get("totp"):
            vault.totp_for(eff["totp"])
        if not eff.get("password"):
            raise vault.VaultError("Für diesen Zugang fehlt das Passwort.")
        # 2. Vorher an der Box pruefen - ein falsches Kennwort soll nichts kaputt machen.
        tested = False
        if kind == "fritzbox" and data.test:
            from .. import fritzprobe
            try:
                await fritzprobe.check_login(obj, eff.get("username", ""), eff["password"])
            except fritzprobe.FritzError as exc:
                raise HTTPException(status_code=422, detail=f"Anmeldung an der Box mit diesem Zugang "
                                                            f"fehlgeschlagen – nichts geändert. {exc}") from exc
            tested = True
        if kind == "pve" and data.test:
            from .. import pve
            user_eff = (eff.get("username") or "").strip()
            auth = pve._auth_of(user_eff, obj.auth_type)
            probe = PveHost(name=obj.name, url=obj.url, auth_type=auth, verify_tls=obj.verify_tls,
                            token_id=user_eff if auth == "token" else "",
                            username=user_eff if auth != "token" else "", secret=eff["password"])
            try:
                await pve.test(probe)
            except pve.PveError as exc:
                raise HTTPException(status_code=422, detail=f"Anmeldung an Proxmox mit diesem Zugang "
                                                            f"fehlgeschlagen – nichts geändert. {exc}") from exc
            tested = True
        if kind == "vmware" and data.test:
            from .. import hvvmw
            try:
                await hvvmw.probe(obj.url, verify=obj.verify_tls, via_agent=obj.via_agent_id,
                                  username=(eff.get("username") or "").strip(), password=eff["password"])
            except (hvvmw.VmwError, OSError) as exc:
                raise HTTPException(status_code=422, detail=f"Anmeldung an VMware mit diesem Zugang "
                                                            f"fehlgeschlagen – nichts geändert. {exc}") from exc
            tested = True
        # 3. Speichern
        if data.cipher_id:
            row = await vault.link(db, cipher_id=data.cipher_id, kind=kind, name=label)
        else:
            row = await vault.put(db, secret_id=old_id, kind=kind, name=label, username=eff["username"],
                                  password=data.password or None, totp=data.totp if data.totp is None else eff["totp"],
                                  uri=old.uri if old is not None else getattr(obj, "url", "") or "")
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    obj.secret_id = row.id
    if kind == "pve":
        # Kein Klartext mehr beim Host; Art und Benutzer folgen dem Eintrag.
        from .. import pve
        user_eff = (eff.get("username") or "").strip()
        obj.secret, obj.auth_type = "", pve._auth_of(user_eff, obj.auth_type)
        obj.token_id, obj.username = (user_eff, "") if obj.auth_type == "token" else ("", user_eff)
    if hasattr(obj, "last_error"):
        obj.last_error = None
    await db.commit()
    # Den bisherigen, von RIMPERIO angelegten Eintrag aufraeumen (Vaultwarden: Papierkorb).
    if old is not None and old.id != row.id and not old.linked:
        if not (await vault.usage(db)).get(old.id):
            await vault.remove(db, old.id)
    if kind == "fritzbox":
        from .. import fritzweb
        await fritzweb.close_for(obj.id)
    what = (f"Vaultwarden-Eintrag „{row.name}“ zugeordnet" if data.cipher_id else
            "Zugang geändert (" + ", ".join(w for w, on in (("Benutzer", data.username is not None),
                                                           ("Passwort", bool(data.password)),
                                                           ("TOTP", data.totp is not None)) if on) + ")")
    journal.fire(category="security", event=f"{kind}.credentials", actor=user.username,
                 message=f"{label}: {what}" + ((f" – Anmeldung an {TESTED_AT.get(kind, 'der Box')} geprüft.")
                                               if tested else "."))
    out = await _describe(db, row.id)
    out["tested"] = tested
    return out


@router.get("/systems/{kind}/{system_id}/suggest")
async def system_suggest(kind: str, system_id: int, db: AsyncSession = Depends(get_db),
                         _: User = Depends(get_current_admin)) -> dict:
    """Passende Vaultwarden-Eintraege fuer dieses System - der beste als Vorschlag zum Bestaetigen.

    Bewertet werden Adresse (Host des Systems), Name des Systems im Eintrag,
    der Geraetetyp und - bei der FRITZ!Box, deren Sicherung eine Bestaetigung
    verlangt - ein hinterlegtes TOTP. ``best`` ist nur gesetzt, wenn ein
    Eintrag klar vorne liegt; geaendert werden kann es immer (``items`` bzw.
    die freie Suche ``/items``).
    """
    obj, label = await _system(db, kind, system_id)
    cfg = await vault.load_config(db)
    if not cfg.get("url"):
        raise HTTPException(status_code=422, detail="Vaultwarden ist nicht eingerichtet (Integrationen → Vaultwarden).")
    try:
        found = await vault.vault_list(cfg)
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    await vault._save_cfg_tokens(db, cfg)
    row = await db.get(StoredSecret, obj.secret_id) if obj.secret_id else None
    current = ""
    if row is not None and row.backend == "vaultwarden":
        try:
            current = vault.ref(row)
        except vault.VaultError:
            current = ""
    words = {"fritzbox": ("fritz",), "pve": ("proxmox", "pve"),
             "vmware": ("vmware", "vcenter", "vsphere", "esxi")}.get(kind, ("nas", "synology", "dsm", "truenas"))
    ranked = vault.rank(found, [_host_of(obj)], [obj.name], words, want_totp=(kind == "fritzbox"))[:10]
    for i in ranked:
        i["current"] = i["id"] == current
    best = None
    if ranked and (len(ranked) == 1 or ranked[0]["score"] > ranked[1]["score"]):
        best = ranked[0]
    return {"system": label, "current": current, "best": best, "items": ranked}
