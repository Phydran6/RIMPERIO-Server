# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.18.00.00
# Beschreibung: RIMPERIO - Familie: Kindersicherung für Handys, Tablets, PCs und Geräte an der FRITZ!Box
# ==============================================================================
"""
============  ==================================================================
``plan``      Regeln → Plan → „darf es jetzt?“ (reine Rechnung)
``policies``  Regeln → Einstellungen für iPhone, iPad und Android (Richtlinien)
``engine``    Plan an die Geräte geben, Minuten zählen, Wünsche des Kindes
``page``      Seite des Kindes: wie viel Zeit ist noch, „Mehr Zeit?“
============  ==================================================================

Wer setzt was durch?

- **Android** und **PCs** bekommen den ganzen Plan und handeln selbst, auch ohne Netz.
- **iPhone und iPad** können keinen Plan ausführen. Der Server tauscht zum
  Zeitpunkt die Richtlinie aus. Apple meldet einem MDM keine Nutzungszeit -
  Minuten zählen dort also nicht.
- **FRITZ!Box**: Der Server sperrt dem Gerät das Internet (Konsole, Fernseher).

Eltern brauchen keine Admin-Rechte: Es zählt, ob sie beim Kind eingetragen sind.
"""
from __future__ import annotations

import logging

logger = logging.getLogger("rimperio.family")


async def ensure_schema() -> None:
    from ..database import Base, engine as db_engine
    from ..models import FAMILY_TABLES
    try:
        async with db_engine.begin() as conn:
            await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=FAMILY_TABLES))
    except Exception as exc:                                        # defensiv
        logger.error("Familien-Schema nicht angelegt: %s", exc)
