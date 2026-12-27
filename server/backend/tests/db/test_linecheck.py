# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.27.18.00.00
# Beschreibung: RIMPERIO - Provider-Check: entfernen, wieder anlegen, Mandant zuordnen
# ==============================================================================
from unittest import mock

from base import MdmCase


class LineCheckCase(MdmCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from app import linecheck
        from app.models import Agent, FritzDevice, SnmpDevice
        async with self.session() as db:
            log = Agent(hostname="Box", ip_address="192.168.178.1", device_type="fritzbox")
            db.add(log)
            await db.flush()
            fritz = FritzDevice(name="Box", host="192.168.178.1", log_agent_id=log.id)
            snmp = SnmpDevice(name="Digi", host="10.0.0.1", templates=["dsl"])
            db.add_all([fritz, snmp])
            await db.commit()
            self.log_id, self.fritz_id, self.snmp_id = log.id, fritz.id, snmp.id
            await linecheck.sync_defaults(db)

    async def call(self, method, path, body=None, *, user="chef", status=200):
        r = await self.http.request(method, path, json=body, headers={"Authorization": f"Bearer {self.tokens[user]}"})
        self.assertEqual(r.status_code, status, r.text[:500])
        return r.json()

    async def checks(self, user="chef", query=""):
        return {c["name"]: c for c in await self.call("GET", f"/api/linechecks{query}", user=user)}

    async def tenant_of(self, model, row_id):
        async with self.session() as db:
            return (await db.get(model, row_id)).tenant_id

    async def test_removed_default_check_stays_away(self):
        from app import linecheck
        from app.models import LineSample, Notification
        box = (await self.checks())["Box"]
        async with self.session() as db:
            db.add(LineSample(check_id=box["id"], verdict="ok"))
            note = Notification(category="fritzbox", title="x", data={"linecheck_id": box["id"]})
            db.add(note)
            await db.commit()
        await self.call("PUT", f"/api/linechecks/{box['id']}", {"booked_down_mbps": 100})
        await self.call("DELETE", f"/api/linechecks/{box['id']}", user="gast", status=403)
        await self.call("DELETE", f"/api/linechecks/{box['id']}")
        async with self.session() as db:
            self.assertEqual(await linecheck.sync_defaults(db), 0)
            self.assertIsNotNone((await db.get(Notification, note.id)).resolved_at)
        self.assertEqual(set(await self.checks()), {"Digi"})
        self.assertEqual((await self.call("GET", "/api/linechecks/summary"))["total"], 1)
        await self.call("GET", f"/api/linechecks/{box['id']}", status=404)
        self.assertEqual(set(await self.checks(query=f"?fritz_id={self.fritz_id}&removed=true")), {"Box"})
        back = await self.call("POST", f"/api/linechecks/{box['id']}/restore")
        self.assertEqual((back["enabled"], back["booked_down_mbps"]), (True, 100))
        self.assertEqual((await self.call("GET", f"/api/linechecks/{box['id']}"))["samples"], [])

    async def test_removed_while_measuring(self):
        from app import linecheck, relay
        from app.models import Agent, LineCheck
        for with_modem in (True, False):
            for fails in (True, False):
                async with self.session() as db:
                    agent = Agent(hostname=f"pc{with_modem}{fails}", agent_uid=f"u{with_modem}{fails}")
                    db.add(agent)
                    await db.flush()
                    c = LineCheck(name="L", agent_id=agent.id, booked_down_mbps=100,
                                  fritz_id=self.fritz_id if with_modem else None)
                    db.add(c)
                    await db.commit()

                    async def measure(*_):
                        await self.call("DELETE", f"/api/linechecks/{c.id}")
                        if fails:
                            raise relay.RelayError("weg")
                        return {"line": {}, "down": {"down_bps": 1e6}, "up": {}, "counters": {}}
                    with mock.patch.object(linecheck, "measure", measure):
                        self.assertEqual((await linecheck.run(db, c))["error"], linecheck.REMOVED_TEXT)

    async def test_assign_moves_check_and_modem(self):
        from app.models import Agent, FritzDevice, SnmpDevice
        found = await self.checks()
        self.assertEqual(await self.checks("kunde"), {})
        listed = await self.call("GET", "/api/tenants/assignable")
        self.assertEqual((len(listed["line_checks"]), len(listed["fritz_devices"])), (2, 1))
        body = {"tenant_id": self.tenant_id, "items": {"line_checks": [found["Box"]["id"]]}}
        await self.call("POST", "/api/tenants/assign", body, user="kunde", status=403)
        await self.call("POST", "/api/tenants/assign", body)
        self.assertEqual(set(await self.checks("kunde")), {"Box"})
        self.assertEqual((await self.checks())["Box"]["tenant_id"], self.tenant_id)
        self.assertEqual(await self.tenant_of(FritzDevice, self.fritz_id), self.tenant_id)
        self.assertEqual(await self.tenant_of(Agent, self.log_id), self.tenant_id)
        self.assertIsNone(await self.tenant_of(SnmpDevice, self.snmp_id))
        await self.call("POST", "/api/tenants/assign",
                        {"tenant_id": self.tenant_id, "items": {"snmp_devices": [self.snmp_id]}})
        self.assertEqual(set(await self.checks("kunde")), {"Box", "Digi"})
        await self.call("POST", "/api/tenants/assign", {"tenant_id": 0, "items": {"fritz_devices": [self.fritz_id]}})
        self.assertEqual(set(await self.checks("kunde")), {"Digi"})

    async def test_column_is_added(self):
        from sqlalchemy import text
        from app import linecheck
        from app.database import engine
        async with engine.begin() as conn:
            await conn.execute(text("ALTER TABLE line_checks DROP COLUMN removed"))
        await linecheck.ensure_schema()
        self.assertEqual(set(await self.checks()), {"Box", "Digi"})
