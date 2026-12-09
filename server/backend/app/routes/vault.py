# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.08.23.45.00
# Beschreibung: RIMPERIO - API Zugangsdaten / Vaultwarden (Integrationen):
#               Tresor anbinden, Eintraege durchsuchen und den Zugang eines
#               Systems (FRITZ!Box, NAS) jederzeit aendern oder zuordnen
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
FRITZ!Box prueft RIMPERIO die Anmeldung vorher an der Box.
"""

from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .. import journal, vault
from ..auth import get_current_admin
from ..database import get_db
from ..models import FritzDevice, NasDevice, StoredSecret, User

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
    try:
        found = await vault.vault_list(cfg, q)
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    await vault._save_cfg_tokens(db, cfg)
    linked = {r.external_id: r.id for r in (await db.execute(
        select(StoredSecret).where(StoredSecret.backend == "vaultwarden"))).scalars()}
    return {"items": [{**i, "secret_id": linked.get(i["id"])} for i in found]}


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
SYSTEMS = {"fritzbox": (FritzDevice, "FRITZ!Box"), "nas": (NasDevice, "NAS")}


class SystemCredIn(BaseModel):
    cipher_id: str = Field(default="", max_length=64, description="Vorhandenen Vaultwarden-Eintrag zuordnen")
    username: Optional[str] = Field(default=None, max_length=255, description="None = unverändert")
    password: Optional[str] = Field(default=None, max_length=1024, description="None oder leer = unverändert")
    totp: Optional[str] = Field(default=None, max_length=1024,
                                description="TOTP-Schlüssel (Base32/otpauth://). None = unverändert, leer = entfernen")
    test: bool = Field(default=True, description="FRITZ!Box: Anmeldung vorher an der Box prüfen")


async def _system(db: AsyncSession, kind: str, system_id: int):
    if kind not in SYSTEMS:
        raise HTTPException(status_code=404, detail="Unbekannte Art von System.")
    model, label = SYSTEMS[kind]
    obj = await db.get(model, system_id)
    if obj is None:
        raise HTTPException(status_code=404, detail=f"Unbekannte {label}." if kind == "fritzbox" else f"Unbekanntes {label}.")
    return obj, f"{label} {obj.name}"


async def _describe(db: AsyncSession, secret_id: Optional[int]) -> dict:
    row = await db.get(StoredSecret, secret_id) if secret_id else None
    out = {"secret": vault.public_secret(row), "vault_active": await vault.is_active(db),
           "readable": False, "has_password": False, "has_totp": False, "username": "", "message": ""}
    if row is None:
        out["message"] = "Kein Zugang hinterlegt."
        return out
    try:
        data = await vault.get(db, row.id, fresh=True)
    except vault.VaultError as exc:
        out["message"] = str(exc)
        return out
    out.update(readable=True, has_password=bool(data.get("password")), has_totp=bool(data.get("totp")),
               username=data.get("username") or "")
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
    return await _describe(db, obj.secret_id)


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
            eff = await vault.vault_get(cfg, data.cipher_id.strip(), fresh=True)
            await vault._save_cfg_tokens(db, cfg)
        else:
            if data.username is None and not data.password and data.totp is None:
                raise HTTPException(status_code=422, detail="Nichts zu ändern.")
            cur = {}
            if old is not None:
                try:
                    cur = await vault.get(db, old.id, fresh=True)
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
        # 3. Speichern
        if data.cipher_id:
            row = await vault.link(db, cipher_id=data.cipher_id, kind=kind, name=label)
        else:
            row = await vault.put(db, secret_id=old_id, kind=kind, name=label, username=eff["username"],
                                  password=data.password or None, totp=data.totp if data.totp is None else eff["totp"],
                                  uri=old.uri if old is not None else "")
    except vault.VaultError as exc:
        raise _vault_error(exc) from exc
    obj.secret_id = row.id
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
                 message=f"{label}: {what}" + (" – Anmeldung an der Box geprüft." if tested else "."))
    out = await _describe(db, row.id)
    out["tested"] = tested
    return out
