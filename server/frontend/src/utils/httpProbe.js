// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Version:     2026.11.30.23.00.00
// Changelog:   docs/changelog/frontend.md
// Beschreibung: RIMPERIO - Anfrage aus dem Browser abschicken und roh anzeigen
//
// Fuer "Ausfuehren" auf der Seite Dienste & Endpunkte und in der API-Referenz.
// Anders als auth.api(): wirft nicht bei 4xx/5xx und meldet nicht ab - man will
// hier ja gerade sehen, was der Server antwortet (auch 401, 404, 503).
// ==============================================================================

import { tenantHeaders } from '../stores/auth'

const MAX_BODY = 20000

/**
 * @param {object} req  { method, path, auth: 'none'|'user'|'admin', body, headers }
 * @param {string|null} token  Sitzungs-Token (nur wenn req.auth nicht 'none')
 * @returns {Promise<{ok, status, statusText, ms, contentType, body, truncated, error}>}
 */
export async function sendRequest(req, token) {
  const method = (req.method || 'GET').toUpperCase()
  const headers = { Accept: 'application/json', ...(req.headers || {}) }
  if (req.auth && req.auth !== 'none' && token) {
    Object.assign(headers, tenantHeaders())
    headers.Authorization = `Bearer ${token}`
  }
  let body
  if (req.body !== undefined && req.body !== null && req.body !== '' && method !== 'GET') {
    body = typeof req.body === 'string' ? req.body : JSON.stringify(req.body)
    headers['Content-Type'] = headers['Content-Type'] || 'application/json'
  }

  const started = performance.now()
  try {
    const res = await fetch(req.path, { method, headers, body, cache: 'no-store' })
    const ms = Math.round(performance.now() - started)
    const contentType = res.headers.get('content-type') || ''
    let text = await res.text()
    if (contentType.includes('json')) {
      try { text = JSON.stringify(JSON.parse(text), null, 2) } catch { /* roh lassen */ }
    }
    const truncated = text.length > MAX_BODY
    return {
      ok: res.ok, status: res.status, statusText: res.statusText, ms, contentType,
      body: truncated ? text.slice(0, MAX_BODY) : text, truncated, error: '',
    }
  } catch (err) {
    return {
      ok: false, status: 0, statusText: '', ms: Math.round(performance.now() - started),
      contentType: '', body: '', truncated: false,
      error: err?.message || 'Netzwerkfehler',
    }
  }
}

/** In die Zwischenablage - mit Rueckfall fuer http:// (kein Secure Context). */
export async function copyText(value) {
  try {
    await navigator.clipboard.writeText(value)
    return true
  } catch {
    try {
      const area = document.createElement('textarea')
      area.value = value
      area.setAttribute('readonly', '')
      area.style.position = 'fixed'
      area.style.opacity = '0'
      document.body.appendChild(area)
      area.select()
      const ok = document.execCommand('copy')
      document.body.removeChild(area)
      return ok
    } catch {
      return false
    }
  }
}

export const METHOD_COLORS = {
  GET: 'var(--color-success)',
  POST: 'var(--color-primary)',
  PUT: 'var(--color-warning)',
  PATCH: 'var(--color-warning)',
  DELETE: 'var(--color-danger)',
}
