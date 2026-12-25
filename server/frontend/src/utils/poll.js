// ==============================================================================
// Datei:        server/frontend/src/utils/poll.js
// Projekt:      RIMPERIO
// Autor:        Phydran6
// Version:      2026.12.25.12.18.29
// Beschreibung: Regelmäßig nachladen - nur, solange die Seite zu sehen ist
// ==============================================================================

// So lange gilt ein Abruf als laufend; danach darf der nächste trotzdem starten.
const STUCK_MS = 60000

/**
 * Ruft `load` alle `ms` Millisekunden auf und gibt die Funktion zum Beenden zurück.
 *
 * Im Hintergrund (anderer Tab, minimiert) ruht der Abruf; beim Zurückkommen
 * wird sofort nachgeladen, wenn inzwischen einer fällig war. Dauert ein Abruf
 * länger als der Takt, startet kein zweiter daneben.
 */
export function every(load, ms) {
  let last = Date.now()
  let runningSince = 0

  async function tick() {
    if (document.hidden || (runningSince && Date.now() - runningSince < STUCK_MS)) return
    const started = last = runningSince = Date.now()
    try { await load() } catch { /* zeigt die Seite selbst an */ } finally {
      if (runningSince === started) runningSince = 0
    }
  }
  const onVisible = () => { if (!document.hidden && Date.now() - last >= ms) tick() }

  const timer = setInterval(tick, ms)
  document.addEventListener('visibilitychange', onVisible)
  return () => {
    clearInterval(timer)
    document.removeEventListener('visibilitychange', onVisible)
  }
}
