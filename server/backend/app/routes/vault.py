# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - API Zugangsdaten / Vaultwarden (Integrationen)
# ==============================================================================
"""
`/api/vault/…` - nur Administratoren. Geheimnisse (Master-Passwort,
client_secret, Passwoerter der Eintraege) werden nie ausgeliefert.
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import journal, secretbox, vault
from ..auth import clear_mfa_failures, get_current_admin, is_user_mfa_locked, register_mfa_failure
from ..limiter import limiter
from ..database import get_db
from ..models import BackupJob, BackupTarget, NasDevice, StoredSecret, User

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
    counts = {"local": 0, "vaultwarden": 0}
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
    from datetime import datetime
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
    used: dict = {}
    for n in (await db.execute(select(NasDevice))).scalars():
        if n.secret_id:
            used.setdefault(n.secret_id, []).append(f"NAS {n.name}")
    for t in (await db.execute(select(BackupTarget))).scalars():
        if t.secret_id:
            used.setdefault(t.secret_id, []).append(f"Ort {t.name}")
    for j in (await db.execute(select(BackupJob))).scalars():
        if j.key_secret_id:
            used.setdefault(j.key_secret_id, []).append(f"Auftrag {j.name}")
    from .. import backupjobs
    default = await backupjobs.default_key(db, create=False)
    if default:
        used.setdefault(default, []).append("Standard-Backup-Schlüssel")
    return [{**vault.public_secret(r), "used_by": used.get(r.id, [])} for r in rows]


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
