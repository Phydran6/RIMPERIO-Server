# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.21.23.10.00
# Beschreibung: RIMPERIO - Async SQLAlchemy Database. Mit RIMPERIO_DB_SOURCE=
#               openbao meldet sich jede neue Verbindung mit dem kurzlebigen
#               Konto aus OpenBao an und wechselt in die Besitzerrolle
#               (app/dbcreds.py).
# ==============================================================================

from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import declarative_base
from . import dbcreds
from .config import settings

engine = create_async_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_size=10,
    max_overflow=20,
    pool_timeout=30,
    pool_recycle=1800,
)


if dbcreds.active():
    @event.listens_for(engine.sync_engine, "do_connect")
    def _bao_login(dialect, conn_rec, cargs, cparams):
        creds = dbcreds.credentials()
        if creds is None:
            raise RuntimeError("Datenbank-Konto aus OpenBao fehlt noch (Backend startet)")
        cparams["user"], cparams["password"] = creds

    @event.listens_for(engine.sync_engine, "connect")
    def _owner_role(dbapi_conn, conn_rec):
        # Tabellen gehoeren weiter der Besitzerrolle - auch neu angelegte.
        role = dbcreds.owner().replace('"', '')
        dbapi_conn.run_async(lambda c: c.execute(f'SET ROLE "{role}"'))


async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
Base = declarative_base()

async def get_db():
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()
