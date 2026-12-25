# ==============================================================================
# Datei:        server/backend/tests/test_backup_dump.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.25.11.54.25
# Beschreibung: Server-Sicherung: jede Tabelle in einer Abfrage mit Cursor
#               (mit OFFSET fehlten Zeilen, wenn nebenbei geloescht wurde) und
#               keine halbe Datei in der Liste, wenn das Schreiben abbricht.
# ==============================================================================
import asyncio
import gzip
import io
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from app import backup


class Result:
    def __init__(self, rows):
        self.rows = rows

    async def partitions(self, size):
        for i in range(0, len(self.rows), size):
            yield self.rows[i:i + size]


class Session:
    def __init__(self, rows):
        self.rows, self.queries = rows, []

    async def stream(self, query):
        self.queries.append(str(query))
        return Result(self.rows)


class DumpTests(unittest.TestCase):
    def test_one_query_all_rows(self):
        rows = [(i, datetime(2026, 1, 1), "Zeile ä") for i in range(1, 12)]
        session, packed = Session(rows), io.BytesIO()

        async def columns(_session, _table):
            return [("id", "integer"), ("at", "timestamp"), ("message", "text")]

        with mock.patch.object(backup, "_table_columns", columns), mock.patch.object(backup, "CHUNK", 4), \
                gzip.GzipFile(fileobj=packed, mode="wb") as sink:
            self.assertEqual(asyncio.run(backup._dump_table(session, "logs", sink)), 11)
        self.assertEqual(len(session.queries), 1)
        self.assertNotIn("OFFSET", session.queries[0])
        lines = [json.loads(x) for x in gzip.decompress(packed.getvalue()).splitlines()]
        self.assertEqual([x["id"] for x in lines], list(range(1, 12)))
        self.assertEqual(lines[0], {"id": 1, "at": "2026-01-01T00:00:00", "message": "Zeile ä"})

    def test_no_half_backup_in_list(self):
        async def dump(_session, _table, _sink):
            return 0

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(backup, "BACKUP_DIR", Path(tmp)), \
                mock.patch.object(backup, "_dump_table", dump), \
                mock.patch.object(backup.Path, "replace", side_effect=OSError("Platte voll")):
            with self.assertRaises(OSError):
                asyncio.run(backup.create_backup(None, scopes=["logs"], passphrase="x" * 16))
            self.assertEqual(list(Path(tmp).iterdir()), [])
            self.assertEqual(backup.list_backups(), [])


if __name__ == "__main__":
    unittest.main()
