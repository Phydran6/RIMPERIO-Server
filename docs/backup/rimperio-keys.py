#!/usr/bin/env python3
# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - zeigt die Schluessel, die man zum Wiederherstellen
#               braucht: Backup-Schluessel (Server und Auftraege) und die
#               Kennwoerter der FRITZ!Box-Sicherungen. Laeuft im Backend-Container.
# ==============================================================================
"""
Schluessel zum Offline-Ablegen ausgeben - auch ohne Vaultwarden, denn die
Oberflaeche zeigt sie nicht an. Auf dem Server, im Ordner der Installation:

    sudo docker compose exec -T -u 10020:10020 backend python - < docs/backup/rimperio-keys.py

Die Ausgabe ist geheim: nicht in Tickets, Chats oder Protokolle kopieren.
Liest nur, aendert nichts. Anleitung: docs/backup/restore.md
"""

import asyncio
import sys

from sqlalchemy import select

from app import vault
from app.database import async_session
from app.models import StoredSecret


async def main() -> int:
    bad = 0
    async with async_session() as db:
        rows = (await db.execute(select(StoredSecret).where(StoredSecret.kind.in_(("backup_key", "fritzbox_export")))
                                 .order_by(StoredSecret.id))).scalars().all()
        for row in rows:
            try:
                password = (await vault.get(db, row.id)).get("password") or ""
            except vault.VaultError as exc:
                password, note = "", str(exc)
            else:
                note = "leer"
            if password:
                print(f"RIMPERIO · {row.name}: {password}")
            else:
                bad += 1
                print(f"RIMPERIO · {row.name}: NICHT LESBAR ({note})", file=sys.stderr)
    if not rows:
        print("Noch kein Backup-Schlüssel angelegt - er entsteht mit der ersten Sicherung.", file=sys.stderr)
    return 1 if bad or not rows else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
