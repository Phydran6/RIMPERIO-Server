# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.27.14.41.52
# Beschreibung: RIMPERIO - Tests mit Datenbank: Gäste (Einladung, Rechte je Mandant, Trennung)
# ==============================================================================
"""Aufruf wie in base.py beschrieben."""

import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

import pyotp
from sqlalchemy import select, text

from base import MdmCase

MAIL = "max@kunde.example"
PASSWORD = "Sommerregen-2026"


class Guests(MdmCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app import tenancy
        from app.models import Agent, Notification, Tenant
        tenancy._set_enabled(True)
        self.addCleanup(tenancy._set_enabled, False)
        async with self.session() as db:
            other = Tenant(name="Zweiter", slug="zweiter", is_active=True)
            db.add(other)
            await db.flush()
            self.other_id = other.id
            for name, tid in (("eins", self.tenant_id), ("zwei", self.other_id), ("intern", None)):
                db.add(Agent(hostname=name, ip_address="192.0.2.1", tenant_id=tid))
                db.add(Notification(category="rmm", title=name, tenant_id=tid, data={}))
            await db.commit()
        self.sent = []

        async def send(config, recipients, subject, body):
            self.sent.append((recipients, subject, body))
            return {"sent": True}
        # Das Branding liegt sonst unter /app/data - das gibt es nur im Container.
        data = tempfile.TemporaryDirectory()
        self.addCleanup(data.cleanup)
        for patcher in (mock.patch("app.mail.send", send),
                        mock.patch("app.branding.ASSETS_DIR", f"{data.name}/assets"),
                        mock.patch("app.branding.BRANDING_CONFIG_PATH", f"{data.name}/branding_config.json")):
            patcher.start()
            self.addCleanup(patcher.stop)

    async def call(self, method, path, body=None, *, user="chef", status=200, tenant=None, form=None):
        headers = {"Authorization": f"Bearer {self.tokens[user]}"} if user else {}
        if tenant is not None:
            headers["X-Rimperio-Tenant"] = str(tenant)
        r = await self.http.request(method, path, json=body, data=form, headers=headers)
        self.assertEqual(r.status_code, status, f"{method} {path}: {r.text[:500]}")
        return r.json() if r.content else None

    async def invite(self, access, email=MAIL, **kw):
        return await self.call("POST", "/api/guests", {"email": email, "access": access}, status=201, **kw)

    def link_token(self):
        return self.sent[-1][2].split("/invite#")[1].split()[0]

    async def join(self, access, email=MAIL):
        """Einladen, annehmen, anmelden, Zweitfaktor einrichten."""
        guest = (await self.invite(access, email))["guest"]
        await self.call("POST", "/api/auth/invite/accept", {"token": self.link_token(), "password": PASSWORD}, user=None)
        login = await self.call("POST", "/api/auth/login", form={"username": email, "password": PASSWORD}, user=None)
        self.tokens[email] = login["access_token"]
        secret = (await self.call("POST", "/api/auth/mfa/setup", {}, user=email))["secret"]
        await self.call("POST", "/api/auth/mfa/verify", {"code": pyotp.TOTP(secret).now()}, user=email)
        return guest

    async def hosts(self, user=MAIL, **kw):
        return sorted(a["hostname"] for a in (await self.call("GET", "/api/agents", user=user, **kw))["items"])

    async def test_invitation(self):
        out = await self.invite([{"tenant_id": self.tenant_id, "role": "user"}], "Max@Kunde.example ")
        self.assertTrue(out["mail_sent"])
        self.assertNotIn("link", out)
        recipients, subject, body = self.sent[-1]
        self.assertEqual(recipients, [MAIL])
        self.assertIn("Kunde", body)
        token = self.link_token()
        async with self.session() as db:
            self.assertNotIn(token, str((await db.execute(text("select * from guest_invites"))).all()))
        # Ohne angenommene Einladung kein Zugang.
        await self.call("POST", "/api/auth/login", form={"username": MAIL, "password": PASSWORD}, user=None, status=401)
        self.assertEqual((await self.call("POST", "/api/auth/invite/check", {"token": token}, user=None))["email"], MAIL)
        await self.call("POST", "/api/auth/invite/accept", {"token": token, "password": "kurz"}, user=None, status=422)
        await self.call("POST", "/api/auth/invite/accept", {"token": token, "password": PASSWORD}, user=None)
        await self.call("POST", "/api/auth/invite/accept", {"token": token, "password": PASSWORD}, user=None, status=410)
        login = await self.call("POST", "/api/auth/login", form={"username": " MAX@kunde.example", "password": PASSWORD}, user=None)
        self.tokens[MAIL] = login["access_token"]
        # Erst der Zweitfaktor, dann alles andere.
        r = await self.http.get("/api/agents", headers={"Authorization": f"Bearer {self.tokens[MAIL]}"})
        self.assertEqual((r.status_code, r.headers.get("x-mfa-setup-required")), (403, "1"))
        me = await self.call("GET", "/api/auth/me", user=MAIL)
        self.assertEqual((me["is_guest"], me["mfa_enabled"], me["tenant_id"]), (True, False, self.tenant_id))

    async def test_expired_and_renewed(self):
        guest = (await self.invite([{"role": "user"}]))["guest"]
        first = self.link_token()
        async with self.session() as db:
            await db.execute(text("update guest_invites set expires_at = :t"), {"t": datetime.utcnow() - timedelta(minutes=1)})
            await db.commit()
        await self.call("POST", "/api/auth/invite/accept", {"token": first, "password": PASSWORD}, user=None, status=410)
        self.assertEqual((await self.call("GET", "/api/guests"))["items"][0]["invite"], "expired")
        await self.call("POST", f"/api/guests/{guest['id']}/invite", {})
        second = self.link_token()
        await self.call("POST", "/api/auth/invite/check", {"token": first}, user=None, status=410)
        await self.call("POST", "/api/auth/invite/accept", {"token": second, "password": PASSWORD}, user=None)

    async def test_mail_failure_returns_link(self):
        with mock.patch("app.mail.send", side_effect=RuntimeError("kein Server")):
            out = await self.invite([{"role": "user"}])
        self.assertFalse(out["mail_sent"])
        self.assertIn("/invite#", out["link"])

    async def test_roles_per_tenant(self):
        await self.join([{"tenant_id": self.tenant_id, "role": "user"}, {"tenant_id": self.other_id, "role": "admin"}])
        self.assertEqual(await self.hosts(tenant=self.tenant_id), ["eins"])
        self.assertEqual(await self.hosts(tenant=self.other_id), ["zwei"])
        self.assertEqual(await self.hosts(), ["eins"])
        for tid, role in ((self.tenant_id, "user"), (self.other_id, "admin")):
            self.assertEqual((await self.call("GET", "/api/auth/me", user=MAIL, tenant=tid))["role"], role)
        await self.call("GET", "/api/agent-tokens", user=MAIL, tenant=self.tenant_id, status=403)
        await self.call("GET", "/api/agent-tokens", user=MAIL, tenant=self.other_id)
        context = await self.call("GET", "/api/tenants/context", user=MAIL, tenant=self.other_id)
        self.assertEqual((context["is_provider"], context["tenant"]["id"], [t["name"] for t in context["tenants"]]),
                         (False, self.other_id, ["Kunde", "Zweiter"]))
        # Die Rolle der Anfrage landet nie im Konto.
        async with self.session() as db:
            row = (await db.execute(text("select role, tenant_id from users where username = :n"), {"n": MAIL})).one()
        self.assertEqual(tuple(row), ("user", None))

    async def test_foreign_tenant_is_closed(self):
        await self.join([{"tenant_id": self.tenant_id, "role": "admin"}])
        for header in (self.other_id, 0, "all", "alle"):
            self.assertEqual(await self.hosts(tenant=header), ["eins"])
            # Schreiben mit einem fremden Mandanten trifft nicht den eigenen.
            await self.call("POST", "/api/auth/ticket", {"purpose": "console"}, user=MAIL, tenant=header, status=403)
        for path in ("/api/guests", "/api/tenants", "/api/sso/config", "/api/mail/config", "/api/settings"):
            await self.call("GET", path, user=MAIL, status=403)

    async def test_all_tenants(self):
        from app.models import Tenant
        await self.join([{"role": "user"}, {"tenant_id": self.other_id, "role": "admin"}])
        async with self.session() as db:
            new = Tenant(name="Neu", slug="neu", is_active=True)
            db.add(new)
            await db.commit()
        context = await self.call("GET", "/api/tenants/context", user=MAIL)
        self.assertEqual([t["name"] for t in context["tenants"]], ["Kunde", "Neu", "Zweiter"])
        self.assertEqual((await self.call("GET", "/api/auth/me", user=MAIL, tenant=new.id))["role"], "user")
        self.assertEqual((await self.call("GET", "/api/auth/me", user=MAIL, tenant=self.other_id))["role"], "admin")
        # "Alle Mandanten" heißt nicht: der Bestand des Betreibers.
        self.assertNotIn("intern", await self.hosts(tenant=0))
        await self.call("GET", "/api/guests", user=MAIL, status=403)

    async def test_without_multitenancy(self):
        from app import tenancy
        tenancy._set_enabled(False)
        await self.join([{"role": "admin"}])
        self.assertEqual(await self.hosts(), ["intern"])
        await self.call("GET", "/api/guests", user=MAIL, status=403)
        await self.call("GET", "/api/settings", user=MAIL, status=403)
        await self.call("POST", "/api/agent-tokens", {"name": "x", "kind": "enroll"}, user=MAIL, status=201)
        await self.call("POST", "/api/guests", {"email": "b@c.example", "access": [{"tenant_id": self.tenant_id}]}, status=400)

    async def test_no_user_management(self):
        await self.join([{"tenant_id": self.tenant_id, "role": "admin"}])
        self.assertEqual([u["username"] for u in await self.call("GET", "/api/users", user=MAIL)], [MAIL])
        await self.call("POST", "/api/users", {"username": "neu", "password": "Geheim-1234", "role": "admin"}, user=MAIL, status=403)
        kunde = next(u for u in await self.call("GET", "/api/users") if u["username"] == "kunde")
        me = next(u for u in await self.call("GET", "/api/users") if u["username"] == MAIL)
        await self.call("PUT", f"/api/users/{kunde['id']}", {"password": "Geheim-1234"}, user=MAIL, status=403)
        await self.call("DELETE", f"/api/users/{kunde['id']}", user=MAIL, status=403)
        # Auch der Betreiber macht aus einem Gast kein Betreiber-Konto.
        await self.call("PUT", f"/api/users/{me['id']}", {"role": "admin"}, status=400)
        # Kunden-Admins sehen und verwalten keine Gäste.
        self.assertEqual([u["username"] for u in await self.call("GET", "/api/users", user="kunde")], ["kunde"])
        await self.call("GET", "/api/guests", user="kunde", status=403)
        await self.call("POST", "/api/guests", {"email": "b@c.example", "access": [{"role": "admin"}]}, user="kunde", status=403)

    async def test_own_account_works_in_every_tenant(self):
        await self.join([{"tenant_id": self.other_id, "role": "user"}])
        self.assertEqual((await self.call("GET", "/api/auth/mfa/status", user=MAIL))["backup_codes_remaining"], 10)
        await self.call("POST", "/api/auth/app-token", user=MAIL)
        await self.call("GET", "/api/auth/passkey/credentials", user=MAIL)
        out = await self.call("POST", "/api/auth/change-password",
                              {"current_password": PASSWORD, "new_password": "Winterregen-2027"}, user=MAIL)
        self.tokens[MAIL] = out["access_token"]
        self.assertEqual(await self.hosts(), ["zwei"])
        # Der Weg der Oberfläche (Einstellungen → Passwort); mehr als das Passwort geht nicht.
        me = (await self.call("GET", "/api/auth/me", user=MAIL))["id"]
        for extra in ({"role": "admin"}, {"email": "neu@kunde.example"}, {"tenant_id": 0}, {"is_active": True}):
            await self.call("PUT", f"/api/users/{me}", extra, user=MAIL, status=403)
        await self.call("PUT", f"/api/users/{me}", {"current_password": "Winterregen-2027", "password": PASSWORD}, user=MAIL)
        await self.call("POST", "/api/auth/login", form={"username": MAIL, "password": PASSWORD}, user=None)

    async def test_revoke(self):
        guest = await self.join([{"tenant_id": self.tenant_id, "role": "admin"}])
        path = f"/api/guests/{guest['id']}"
        await self.call("PUT", path, {"access": [{"tenant_id": self.other_id, "role": "user"}]})
        self.assertEqual(await self.hosts(), ["zwei"])
        async with self.session() as db:
            await db.execute(text("update tenants set is_active = false where id = :i"), {"i": self.other_id})
            await db.commit()
        await self.call("GET", "/api/agents", user=MAIL, status=403)
        async with self.session() as db:
            await db.execute(text("update tenants set is_active = true"))
            await db.commit()
        # Mandant gelöscht: das Recht verschwindet mit, es wird nicht zu "alle".
        await self.call("DELETE", f"/api/tenants/{self.other_id}")
        await self.call("GET", "/api/agents", user=MAIL, status=403)
        self.assertEqual((await self.call("GET", "/api/guests"))["items"][0]["access"], [])
        await self.call("PUT", path, {"access": [{"role": "user"}], "is_active": False})
        await self.call("GET", "/api/agents", user=MAIL, status=401)
        await self.call("DELETE", path, status=204)
        self.assertEqual((await self.call("GET", "/api/guests"))["items"], [])

    async def test_new_link_keeps_second_factor(self):
        guest = await self.join([{"role": "user"}])
        await self.call("POST", f"/api/guests/{guest['id']}/invite", {})
        await self.call("POST", "/api/auth/invite/accept", {"token": self.link_token(), "password": "Winterregen-2027"}, user=None)
        await self.call("GET", "/api/agents", user=MAIL, status=401)       # alte Sitzung gilt nicht mehr
        login = await self.call("POST", "/api/auth/login", form={"username": MAIL, "password": "Winterregen-2027"}, user=None)
        self.assertTrue(login["mfa_required"])

    async def test_no_single_sign_on(self):
        """Auch als Gastkonto im eigenen Entra: kein Weg über Microsoft."""
        from app import sso
        from app.models import User
        await self.invite([{"role": "admin"}])
        config = dict(sso.DEFAULT_CONFIG, enabled=True)
        async with self.session() as db:
            with self.assertRaisesRegex(PermissionError, "Gastkonten"):
                await sso.upsert_user(db, config, {"preferred_username": MAIL, "email": MAIL})
            self.assertEqual(len((await db.execute(select(User).where(User.username == MAIL))).all()), 1)

    async def test_console_ticket(self):
        from app import auth, tenancy
        await self.join([{"tenant_id": self.tenant_id, "role": "user"}, {"tenant_id": self.other_id, "role": "admin"}])
        await self.call("POST", "/api/auth/ticket", {"purpose": "console"}, user=MAIL, tenant=self.tenant_id, status=403)
        await self.call("POST", "/api/auth/ticket", {"purpose": "shell"}, user=MAIL, tenant=self.other_id, status=403)
        ticket = (await self.call("POST", "/api/auth/ticket", {"purpose": "console"}, user=MAIL, tenant=self.other_id))["ticket"]
        user = await auth.admin_from_token(ticket, purpose="console")
        self.assertEqual((user.tenant_id, tenancy.current(), tenancy.forced()), (self.other_id, self.other_id, True))
        tenancy.set_scope(None)
        self.assertIsNone(await auth.admin_from_token(self.tokens[MAIL]))

    async def test_app(self):
        await self.join([{"tenant_id": self.tenant_id, "role": "admin"}])
        boot = await self.call("GET", "/api/app/bootstrap", user=MAIL)
        self.assertEqual((boot["tenancy"]["is_provider"], len(boot["tenancy"]["tenants"])), (False, 1))
        key = (await self.call("POST", "/api/app/devices/register", {"name": "Handy"}, user=MAIL, status=201))["device_key"]
        r = await self.http.get("/api/app/push", headers={"X-Device-Key": key})
        self.assertEqual([n["title"] for n in r.json()["items"]], ["eins"])

    async def test_bad_input(self):
        for email in ("ohne-at", "a@b", "a b@c.example", "a@c.example, b@c.example", "a@c.example\nBcc: x@y.example", "x" * 60 + "@c.example"):
            await self.call("POST", "/api/guests", {"email": email, "access": [{"role": "user"}]}, status=422)
        await self.call("POST", "/api/guests", {"email": MAIL, "access": []}, status=422)
        await self.call("POST", "/api/guests", {"email": MAIL, "access": [{"tenant_id": 999}]}, status=400)
        await self.invite([{"role": "user"}])
        await self.call("POST", "/api/guests", {"email": MAIL, "access": [{"role": "user"}]}, status=409)


if __name__ == "__main__":
    unittest.main()
