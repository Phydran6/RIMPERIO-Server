// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Version:     2026.12.25.21.00.00
// Changelog:   docs/changelog/frontend.md
// Beschreibung: RIMPERIO - gemeinsame Helfer der Seiten unter "Familie"
// ==============================================================================

export const COLORS = { blue: '#2563eb', green: '#15803d', orange: '#c2410c', pink: '#be185d', purple: '#7c3aed', teal: '#0f766e' }
export const COLOR_LABEL = { blue: 'Blau', green: 'Grün', orange: 'Orange', pink: 'Pink', purple: 'Lila', teal: 'Türkis' }
export const DAYS = [['mon', 'Montag'], ['tue', 'Dienstag'], ['wed', 'Mittwoch'], ['thu', 'Donnerstag'], ['fri', 'Freitag'], ['sat', 'Samstag'], ['sun', 'Sonntag']]
export const KIND_ICON = { mdm: 'mobile', pc: 'agents', fritz: 'router' }

export const colorOf = child => COLORS[child.color] || COLORS.blue

/** 95 → "1 Std. 35 Min." */
export function fmtMinutes(n) {
  const h = Math.floor(n / 60), m = n % 60
  if (!h) return `${m} Min.`
  return m ? `${h} Std. ${m} Min.` : `${h} Std.`
}

/** Zeitpunkt (Unix-Sekunden) in Worten: "18:30 Uhr", "morgen, 07:00 Uhr". */
export function fmtUntil(stamp) {
  const at = new Date(stamp * 1000), tomorrow = new Date()
  tomorrow.setDate(tomorrow.getDate() + 1)
  const time = at.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' }) + ' Uhr'
  if (at.toDateString() === new Date().toDateString()) return time
  if (at.toDateString() === tomorrow.toDateString()) return `morgen, ${time}`
  return `${at.toLocaleDateString('de-DE', { weekday: 'long' })}, ${time}`
}

/** Was gilt gerade? [Klasse des Abzeichens, kurzer Text, Erklärung] */
export function nowText(now) {
  const until = now.until ? fmtUntil(now.until) : ''
  if (now.mode === 'blocked') {
    const what = { pause: 'Pause', time: 'Keine Gerätezeit', limit: 'Zeit aufgebraucht' }[now.reason] || 'Gesperrt'
    return ['badge-danger', what, until ? `Weiter geht es: ${until}` : now.reason === 'pause' ? 'bis jemand weitermachen lässt' : '']
  }
  if (now.mode === 'learning') return ['badge-primary', 'Lernzeit', `nur Lern-Apps, bis ${until}`]
  if (now.reason === 'free') return ['badge-success', 'Freigegeben', `ohne Regeln für die Zeit, bis ${until}`]
  return ['badge-success', 'Gerätezeit', until ? `bis ${until}` : '']
}

export const isPaused = now => now.reason === 'pause' || now.reason === 'free' || now.mode === 'learning'
