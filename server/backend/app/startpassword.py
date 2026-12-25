# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.25.07.03.46
# Beschreibung: RIMPERIO - Startpasswort: admin/admin gilt nie
# ==============================================================================
"""Ersetzt das bekannte Startpasswort admin/admin.

Jede Neuinstallation hatte dasselbe Admin-Passwort - und dieses Konto darf eine
Root-Shell auf dem Host oeffnen. Zwischen Installation und erster Anmeldung
(oder fuer immer, wenn es niemand aendert) stand damit der Server jedem im Netz
offen.

Darum erzeugt install.sh ein Zufallspasswort (RIMPERIO_ADMIN_INITIAL_PASSWORD
in der .env, am Ende der Installation angezeigt). Hat das Konto `admin` noch
das Standardpasswort, wird es hier durch diesen Wert ersetzt; ein bereits
geaendertes Passwort bleibt unberuehrt. Fehlt das Startpasswort in der .env
(alte Installation, Handstart mit docker compose), erzeugt der Server selbst
eines und schreibt es ins Protokoll (docker logs). In beiden Faellen muss es
nach der ersten Anmeldung ersetzt werden (must_change_password) - die
Anmeldeseite zeigt bis dahin, WO das Startpasswort steht.

Zwei Wege fuehren hierher: der Start des Backends und - als zweite Sicherung -
jeder Anmeldeversuch mit dem Standardpasswort. Schlug der Tausch beim Start
fehl (Datenbank noch nicht bereit), holt ihn die Anmeldung nach und weist den
Versuch trotzdem ab.
"""

from __future__ import annotations

import logging
import os
import secrets

from sqlalchemy import select

from .auth import check_password, hash_password
from .models import User

logger = logging.getLogger("rimperio.startup")

ACCOUNT = "admin"
DEFAULT_PASSWORD = "admin"
MIN_LENGTH = 12


def initial_password() -> str:
    """Startpasswort aus der Installation; leer, wenn keines (oder ein zu kurzes) da ist."""
    value = os.getenv("RIMPERIO_ADMIN_INITIAL_PASSWORD", "").strip()
    return value if len(value) >= MIN_LENGTH else ""


async def replace_default(session) -> bool:
    """Tauscht das Standardpasswort bzw. verlangt den Tausch des Startpassworts.
    True, wenn sich am Konto etwas geaendert hat."""
    admin = (await session.execute(
        select(User).where(User.username == ACCOUNT))).scalar_one_or_none()
    if admin is None:
        return False
    initial = initial_password()
    if await check_password(DEFAULT_PASSWORD, admin.password_hash or ""):
        if initial:
            logger.warning("Standardpasswort des Kontos 'admin' durch "
                           "RIMPERIO_ADMIN_INITIAL_PASSWORD ersetzt.")
        else:
            initial = secrets.token_urlsafe(15)
            logger.critical("Startpasswort für 'admin' erzeugt: %s  (nach der ersten "
                            "Anmeldung muss es geändert werden)", initial)
        admin.password_hash = await hash_password(initial)
    elif not (initial and not admin.must_change_password
              and await check_password(initial, admin.password_hash or "")):
        return False
    else:
        # Laeuft noch mit dem Startpasswort aus der Installation: jetzt ersetzen lassen.
        logger.warning("Konto 'admin' nutzt noch das Startpasswort - Änderung wird verlangt.")
    admin.must_change_password = True
    await session.commit()
    return True
