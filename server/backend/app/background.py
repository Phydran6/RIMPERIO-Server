# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.21.23.30.00
# Beschreibung: RIMPERIO - Hintergrundaufgaben starten, ohne sie zu verlieren
# ==============================================================================
"""asyncio haelt laufende Aufgaben nur schwach fest: ohne eigene Referenz darf
der Garbage Collector sie mitten im Lauf einsammeln - ein Upgrade oder eine
Loeschung bliebe dann fuer immer auf "laeuft" stehen. `spawn` haelt sie fest,
bis sie fertig sind.
"""

import asyncio
from typing import Coroutine

_tasks: set = set()


def spawn(coro: Coroutine) -> asyncio.Task:
    """Startet eine Aufgabe nebenher. Ohne laufende Schleife: RuntimeError."""
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return task
