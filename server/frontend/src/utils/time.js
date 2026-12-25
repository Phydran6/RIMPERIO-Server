// ==============================================================================
// Datei:        server/frontend/src/utils/time.js
// Projekt:      RIMPERIO
// Autor:        Phydran6
// Version:      2026.12.25.11.29.05
// Beschreibung: Zeitangaben des Servers lesen
// ==============================================================================

// Datum mit Uhrzeit, aber ohne Zeitzone ("2026-12-25T07:08:23.155943")
const WITHOUT_ZONE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/

/**
 * Zeitangabe des Servers als Date.
 *
 * Der Server speichert UTC und schickt die Zeitzone nicht überall mit. Der
 * Browser hält solche Angaben für Ortszeit und zeigt sie 1-2 Stunden zu früh.
 * Nicht für Eingabefelder verwenden: die sind wirklich Ortszeit.
 */
export function serverDate(value) {
  if (typeof value === 'string' && WITHOUT_ZONE.test(value)) return new Date(value.replace(' ', 'T') + 'Z')
  return new Date(value)
}
