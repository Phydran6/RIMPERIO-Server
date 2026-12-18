# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.17.10.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: Anmeldung uebernimmt kein fremdes Geraet
#               ueber den Hostnamen (tokens.may_adopt, Log- und RMM-Anmeldung)
# ==============================================================================
"""Ohne Datenbank: python -m unittest discover -s tests (in server/backend)."""

import asyncio
import inspect
import unittest
from types import SimpleNamespace

from app import tokens
from app.routes import agents as agent_routes
from app.routes import rmm as rmm_routes


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


class _Db:
    """Liefert fuer die Abfrage der Schluessel-Absender feste Adressen."""

    def __init__(self, key_ips=()):
        self.key_ips = list(key_ips)
        self.queries = 0

    async def execute(self, _stmt):
        self.queries += 1
        return _Result(self.key_ips)


def _key(kind="enroll", tenant_id=None, agent_id=None):
    return SimpleNamespace(kind=kind, tenant_id=tenant_id, agent_id=agent_id, name="k")


def _device(id_=7, tenant_id=None, ip="10.0.0.5", public_ip=None):
    return SimpleNamespace(id=id_, tenant_id=tenant_id, ip_address=ip, public_ip=public_ip)


def adopt(key, device, ip, key_ips=()):
    return asyncio.run(tokens.may_adopt(_Db(key_ips), key, device, ip))


class MayAdopt(unittest.TestCase):
    def test_invitation_from_foreign_address_is_refused(self):
        ok, why = adopt(_key(), _device(), "203.0.113.9")
        self.assertFalse(ok)
        self.assertIn("anderen Adresse", why)

    def test_invitation_from_device_address(self):
        self.assertTrue(adopt(_key(), _device(ip="10.0.0.5"), "10.0.0.5")[0])

    def test_invitation_from_rmm_source_address(self):
        self.assertTrue(adopt(_key(), _device(ip="192.168.1.20", public_ip="198.51.100.7"),
                              "198.51.100.7")[0])

    def test_invitation_from_log_key_source_address(self):
        self.assertTrue(adopt(_key(), _device(ip="192.168.1.20"), "198.51.100.7",
                              key_ips=["198.51.100.7"])[0])

    def test_global_key_may_reinstall(self):
        self.assertTrue(adopt(_key(kind="global"), _device(), "203.0.113.9")[0])

    def test_invitation_bound_to_device(self):
        self.assertTrue(adopt(_key(agent_id=7), _device(id_=7), "203.0.113.9")[0])

    def test_invitation_bound_to_other_device(self):
        self.assertFalse(adopt(_key(agent_id=8), _device(id_=7), "203.0.113.9")[0])

    def test_other_tenant_is_refused_even_from_same_address(self):
        ok, why = adopt(_key(tenant_id=2), _device(tenant_id=3), "10.0.0.5")
        self.assertFalse(ok)
        self.assertIn("Mandanten", why)
        # Betreiber-Einladung und Geraet eines Mandanten
        self.assertFalse(adopt(_key(tenant_id=None), _device(tenant_id=3), "10.0.0.5")[0])

    def test_unknown_source_is_refused(self):
        self.assertFalse(adopt(_key(), _device(ip="unknown"), "unknown")[0])
        self.assertFalse(adopt(_key(), _device(ip=None), "")[0])


class RoutesUseTheRule(unittest.TestCase):
    def test_log_enroll_checks_and_binds_new_devices(self):
        src = inspect.getsource(agent_routes.enroll_agent)
        self.assertIn("tokens.may_adopt", src)
        self.assertIn("status_code=409", src)
        # Neues Geraet wird gleich angelegt, der Schluessel daran gebunden
        self.assertIn("agent_id=agent.id if agent else None", src)
        self.assertIn("db.add(agent)", src)
        self.assertIn("tenancy.UNASSIGNED", src)

    def test_rmm_enroll_checks_devices_without_agent(self):
        src = inspect.getsource(rmm_routes.enroll)
        self.assertIn("tokens.may_adopt", src)
        self.assertIn("tenancy.UNASSIGNED", src)
        self.assertIn("agent.public_ip", src)

    def test_bound_key_must_be_visible_device_of_same_tenant(self):
        src = inspect.getsource(agent_routes.create_agent_token)
        self.assertIn("data.agent_id is not None", src)
        self.assertIn("anderen Mandanten", src)


if __name__ == "__main__":
    unittest.main()
