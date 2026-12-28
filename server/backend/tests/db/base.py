# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.20.22.00
# Beschreibung: RIMPERIO - Grundlage der Tests gegen eine echte Datenbank
# ==============================================================================
"""
Diese Tests brauchen ein leeres PostgreSQL; die Tabellen entstehen aus den Modellen.

    RIMPERIO_TEST_DATABASE_URL=postgresql://rimperio:x@127.0.0.1:5432/rimperio_test \\
        python -m unittest discover -s tests/db -v

Ohne die Variable werden sie übersprungen. Der Name der Datenbank muss auf
``_test`` enden - damit nie versehentlich eine echte geleert wird.
"""
import os
import tempfile
import unittest
from unittest import mock

URL = os.getenv("RIMPERIO_TEST_DATABASE_URL", "")
READY = bool(URL) and URL.split("?")[0].endswith("_test")
if READY:
    os.environ["DATABASE_URL"] = URL
    os.environ.setdefault("JWT_SECRET", "nur-fuer-tests-0123456789abcdef0123456789")
    os.environ.setdefault("RIMPERIO_DATA_DIR", tempfile.mkdtemp(prefix="rimperio-test-"))

import httpx  # noqa: E402

import sim  # noqa: E402

BASE = "https://mdm.example.com"
_created = False


@unittest.skipUnless(READY, "RIMPERIO_TEST_DATABASE_URL (…_test) nicht gesetzt")
class MdmCase(unittest.IsolatedAsyncioTestCase):
    """Server mit Betreiber-Admin, zweitem Admin, Mandant und Push-Zertifikat."""

    async def asyncSetUp(self):
        from sqlalchemy import text
        from app import agentwake, auth, main, tenancy
        from app.database import Base, async_session, engine
        from app.mdm import apns, engine as mdm_engine
        from app.models import Tenant, User
        global _created
        self.fetch_addon = mock.AsyncMock()                     # kein Test fragt nebenher bei GitHub an
        patched = mock.patch.object(mdm_engine, "fetch_addon", self.fetch_addon)
        patched.start()
        self.addCleanup(patched.stop)
        await engine.dispose()
        async with engine.begin() as conn:
            if not _created:
                await conn.execute(text("DROP SCHEMA public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))
                await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
                await conn.run_sync(Base.metadata.create_all)
            else:
                names = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
                await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
        if not _created:
            await tenancy.ensure_schema(engine)
        _created = True
        # Jeder Test hat eine eigene Ereignisschleife, und die Nummern der Geräte fangen wieder bei 1 an.
        for left in (agentwake._events, agentwake._last_wait, agentwake._round):
            left.clear()
        self.session, tenancy_state = async_session, tenancy
        main.app.state.limiter.enabled = False
        async with async_session() as db:
            tenant = Tenant(name="Kunde", slug="kunde", is_active=True)
            db.add(tenant)
            await db.flush()
            self.tenant_id = tenant.id
            people = {"chef": (None, "admin"), "zweite": (None, "admin"), "gast": (None, "viewer"),
                      "kunde": (tenant.id, "admin")}
            self.tokens = {}
            for user_name, (tenant_id, role) in people.items():
                user = User(username=user_name, password_hash="x", role=role, is_active=True, tenant_id=tenant_id)
                db.add(user)
                await db.flush()
                self.tokens[user_name] = auth.issue_access_token(user)
            await db.commit()
        tenancy_state.set_scope(None)
        self.folder = tempfile.TemporaryDirectory()
        self.apple = sim.SimApns(self.folder.name)
        apns.URL = await self.apple.start()
        os.environ["RIMPERIO_APNS_CA"] = self.apple.ca_path
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url=BASE)

    async def asyncTearDown(self):
        from app.database import engine
        from app.mdm import apns, engine as mdm_engine, links, pki
        await self.settle()
        await self.http.aclose()
        await apns.close()
        await self.apple.stop()
        links.forget()
        pki._cache.clear()
        mdm_engine._queue.clear()
        await engine.dispose()
        self.folder.cleanup()

    async def settle(self):
        """Warten, bis der Abgleich im Hintergrund fertig ist."""
        from app.mdm import engine
        while engine._worker is not None and not engine._worker.done():
            await engine._worker

    async def api(self, method, path, body=None, *, user="chef", status=200, raw=None, tenant=None, params=None):
        headers = {"Authorization": f"Bearer {self.tokens[user]}"}
        if tenant is not None:
            headers["X-Rimperio-Tenant"] = str(tenant)
        response = await self.http.request(method, f"/api/mdm{path}", json=body, content=raw, headers=headers, params=params)
        self.assertEqual(response.status_code, status, f"{method} {path}: {response.text[:800]}")
        await self.settle()
        return response.json() if "json" in response.headers.get("content-type", "") else response.content

    async def ready(self, **settings):
        """Adresse und Push-Zertifikat einrichten - wie der Assistent."""
        import base64
        await self.api("PUT", "/org", {"name": "Beispiel GmbH", "server_url": BASE, "settings": {"mode": "company", **settings}})
        request = await self.api("POST", "/push/request", {"apple_id": "push@example.com"})
        csr = (await self.api("GET", f"/push/{request['id']}/request")).decode()
        out = await self.api("POST", "/push", {"file": base64.b64encode(self.apple.push_pem(csr).encode()).decode()})
        self.assertTrue(out["checked"], out)

    async def phone(self, *, invite=None, user="chef", tenant=None, **more):
        """Ein iPhone über eine Einladung registrieren: (Gerät, Nummer in RIMPERIO)."""
        out = await self.api("POST", "/enrollments", {"max_uses": 1, **(invite or {})}, user=user, tenant=tenant)
        page = await self.http.get(out["url"], headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X)"})
        self.assertEqual(page.status_code, 200, page.text)
        raw = await self.http.get(out["url"] + "/profile")
        self.assertEqual(raw.headers["content-type"], "application/x-apple-aspen-config", raw.text[:500])
        phone = sim.SimPhone(self.http, **more)
        await phone.enroll(raw.content)
        await phone.poll()
        found = [d for d in await self.api("GET", "/devices", user=user, tenant=tenant) if d["serial"] == phone.serial]
        self.assertEqual(len(found), 1)
        return phone, found[0]["id"]
