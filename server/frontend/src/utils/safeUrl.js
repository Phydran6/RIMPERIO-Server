// Changelog: docs/changelog/frontend.md
//
// Links, deren Ziel nicht aus dieser Oberflaeche selbst stammt (Hinweise aus
// fremden Feeds, KI-Quellen, Adressen von Geraeten, Suchtreffer), duerfen nur
// auf http(s) bzw. mailto zeigen. Vue filtert `javascript:` in :href nicht -
// ein praeparierter Feed-Eintrag wuerde sonst beim Klick Skript im Kontext
// dieser Seite ausfuehren (die CSP faengt das zusaetzlich ab, aber darauf
// allein soll sich niemand verlassen).
const ALLOWED = new Set(['http:', 'https:', 'mailto:'])

export function safeUrl(value) {
  if (value === null || value === undefined) return undefined
  const raw = String(value).trim()
  if (!raw) return undefined
  try {
    const url = new URL(raw, window.location.origin)
    return ALLOWED.has(url.protocol) ? url.href : undefined
  } catch {
    return undefined
  }
}

export default {
  install(app) {
    app.config.globalProperties.$safeUrl = safeUrl
  },
}
