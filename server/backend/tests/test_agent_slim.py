# ==============================================================================
# Datei:        server/backend/tests/test_agent_slim.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.25.12.40.57
# Beschreibung: Listen ueber viele Geraete laden Inventur und Docker-Stand nicht
# ==============================================================================
import asyncio
import unittest

from sqlalchemy import select

from app.models import AGENT_NO_INVENTORY, AGENT_SLIM, Agent
from app.routes import rmm as rmm_routes


class Stop(Exception):
    pass


class Session:
    """Merkt sich die Abfragen auf agents; danach ist Schluss."""

    def __init__(self):
        self.sql = []

    async def execute(self, query, *args, **kw):
        sql = str(query)
        if "agents.hostname" in sql:
            self.sql.append(sql)
            raise Stop
        raise AssertionError("unerwartete Abfrage: " + sql[:80])


class AgentSlimTests(unittest.TestCase):
    def test_columns(self):
        slim, some = str(select(Agent).options(*AGENT_SLIM)), str(select(Agent).options(*AGENT_NO_INVENTORY))
        self.assertNotIn("inventory", slim)
        self.assertIn("agents.raid", slim)
        self.assertNotIn("agents.inventory", some)
        self.assertIn("agents.docker_inventory", some)

    def test_check_results(self):
        db = Session()
        with self.assertRaises(Stop):
            asyncio.run(rmm_routes.check_results_overview(uid=None, db=db, _=None))
        self.assertNotIn("inventory", db.sql[0])


if __name__ == "__main__":
    unittest.main()
