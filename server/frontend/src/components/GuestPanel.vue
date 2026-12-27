<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Gäste per Mail einladen, Rechte je Mandant oder für
                   alle, sperren, neuer Link (nur Betreiber-Admins)
     ============================================================================== -->
<template>
  <section class="mt-8">
    <div class="flex flex-wrap justify-between items-center gap-3 mb-3">
      <div>
        <h2 class="text-xl font-bold" style="color: var(--color-text-primary)">Gäste</h2>
        <p class="text-sm" style="color: var(--color-text-muted)">
          Leute von außen, per Mail eingeladen. Sie sehen nur die Mandanten, die du ihnen gibst, und nie den Server selbst.
        </p>
      </div>
      <button class="btn btn-primary" @click="openInvite">+ Gast einladen</button>
    </div>

    <div v-if="notice" class="rmm-note" :class="notice.kind" role="status">
      {{ notice.text }}
      <template v-if="notice.link">
        <code class="rmm-pre" style="display: block">{{ notice.link }}</code>
        <button class="btn btn-secondary btn-sm mt-2" @click="copy(notice.link)">{{ copied ? 'Kopiert!' : 'Link kopieren' }}</button>
      </template>
    </div>

    <div class="card">
      <div v-if="!guests.length" class="card-body text-sm" style="color: var(--color-text-muted)">
        {{ loading ? 'Lade…' : 'Noch keine Gäste.' }}
      </div>
      <div v-else class="rmm-table-wrap">
        <table class="table">
          <thead><tr><th>E-Mail</th><th>Rechte</th><th>Status</th><th>Aktionen</th></tr></thead>
          <tbody>
            <tr v-for="g in guests" :key="g.id">
              <td>{{ g.email }}<div v-if="g.invited_by" class="rmm-muted">eingeladen von {{ g.invited_by }}</div></td>
              <td>
                <span v-if="!g.access.length" class="badge badge-warning">kein Zugriff</span>
                <div v-for="a in g.access" :key="a.tenant_id ?? 'all'">{{ areaName(a.tenant_id) }}: {{ roleName(a.role) }}</div>
              </td>
              <td><span class="badge" :class="state(g).css">{{ state(g).text }}</span></td>
              <td class="rmm-actions">
                <button class="btn btn-ghost btn-sm" @click="openEdit(g)">Rechte</button>
                <button v-if="g.is_active" class="btn btn-ghost btn-sm" :disabled="busy"
                        title="Auch bei vergessenem Passwort: Der Gast legt über den Link ein neues fest" @click="renew(g)">
                  Neuer Link
                </button>
                <button v-if="g.mfa_enabled" class="btn btn-ghost btn-sm" :disabled="busy" @click="resetMfa(g)">MFA-Reset</button>
                <button class="btn btn-ghost btn-sm" :disabled="busy" @click="toggle(g)">{{ g.is_active ? 'Sperren' : 'Entsperren' }}</button>
                <button class="btn btn-ghost btn-sm" style="color: var(--color-danger)" :disabled="busy" @click="remove(g)">Löschen</button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-if="form" class="modal-backdrop" @click.self="form = null">
      <form class="modal" style="max-width: 34rem" role="dialog" aria-modal="true" aria-labelledby="guest-title" @submit.prevent="save">
        <div class="card-header">
          <p id="guest-title" class="card-title">{{ form.id ? `Rechte von ${form.email}` : 'Gast einladen' }}</p>
        </div>
        <div class="card-body space-y-4" style="overflow-y: auto">
          <div v-if="!form.id">
            <label class="label" for="guest-mail">E-Mail-Adresse</label>
            <input id="guest-mail" v-model="form.email" class="input" type="email" maxlength="50" required autofocus>
            <p class="hint">
              Der Gast bekommt einen Link (7 Tage gültig), legt ein Passwort fest und richtet einen Zweitfaktor ein.
              Die Anmeldung über Microsoft 365 gibt es für Gäste nicht, auch wenn die Adresse zu einem eigenen 365 gehört.
            </p>
            <p v-if="!mailReady" class="rmm-note is-warning mt-2">
              Der Mailversand ist nicht eingerichtet. Du bekommst den Link nach dem Einladen angezeigt und gibst ihn selbst weiter.
            </p>
          </div>

          <fieldset>
            <legend class="label">Zugriff</legend>
            <div class="guest-row">
              <label for="guest-all">{{ tenantStore.enabled ? 'Alle Mandanten, auch künftige' : 'Diese Instanz' }}</label>
              <select id="guest-all" v-model="form.all" class="input">
                <option value="">kein Zugriff</option>
                <option value="user">Benutzer</option>
                <option value="admin">Admin</option>
              </select>
            </div>
            <template v-if="tenantStore.enabled">
              <div v-for="tn in tenantStore.tenants" :key="tn.id" class="guest-row">
                <label :for="`guest-t${tn.id}`">{{ tn.name }}</label>
                <select :id="`guest-t${tn.id}`" v-model="form.tenants[tn.id]" class="input">
                  <option value="">{{ form.all ? `wie „Alle Mandanten“ (${roleName(form.all)})` : 'kein Zugriff' }}</option>
                  <option value="user">Benutzer</option>
                  <option value="admin">Admin</option>
                </select>
              </div>
            </template>
            <p class="hint">
              Admins ändern Geräte, Updates und Richtlinien des Mandanten. Server-Einstellungen, Benutzer und
              {{ tenantStore.enabled ? 'der Bestand des Betreibers' : 'Mandanten' }} bleiben Gästen immer verschlossen.
            </p>
          </fieldset>
          <p v-if="formError" class="rmm-note is-error" role="alert">{{ formError }}</p>
          <div class="flex justify-end gap-2">
            <button type="button" class="btn btn-secondary" @click="form = null">Abbrechen</button>
            <button class="btn btn-primary" :disabled="busy || !access.length">
              {{ busy ? 'Moment…' : form.id ? 'Speichern' : 'Einladen' }}
            </button>
          </div>
        </div>
      </form>
    </div>
  </section>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useAuthStore } from '../stores/auth'
import { useTenantStore } from '../stores/tenantStore'

const auth = useAuthStore()
const tenantStore = useTenantStore()

const guests = ref([])
const mailReady = ref(true)
const loading = ref(true)
const busy = ref(false)
const notice = ref(null)
const copied = ref(false)
const form = ref(null)            // { id, email, all, tenants: { id: Rolle } }
const formError = ref('')

const access = computed(() => {
  if (!form.value) return []
  const out = form.value.all ? [{ tenant_id: null, role: form.value.all }] : []
  if (!tenantStore.enabled) return out
  for (const [id, role] of Object.entries(form.value.tenants)) if (role) out.push({ tenant_id: Number(id), role })
  return out
})

function roleName(role) { return role === 'admin' ? 'Admin' : 'Benutzer' }
function areaName(id) {
  if (id === null) return tenantStore.enabled ? 'Alle Mandanten' : 'Diese Instanz'
  return tenantStore.tenants.find(tn => tn.id === id)?.name || `Mandant #${id}`
}
function state(g) {
  if (!g.is_active) return { text: 'gesperrt', css: 'badge-danger' }
  if (g.invite === 'expired') return { text: 'Link abgelaufen', css: 'badge-warning' }
  if (g.invite === 'open') return { text: 'Link offen', css: 'badge-primary' }
  return g.mfa_enabled ? { text: 'aktiv', css: 'badge-success' } : { text: 'Zweitfaktor fehlt', css: 'badge-warning' }
}

async function load() {
  try {
    const data = await auth.api('/api/guests')
    guests.value = data.items
    mailReady.value = data.mail_ready
  } catch (e) {
    notice.value = { kind: 'is-error', text: e.message }
  } finally {
    loading.value = false
  }
}
onMounted(load)

/** Auswahl je Mandant; '' = kein eigenes Recht. */
function roles(entries) {
  return { ...Object.fromEntries(tenantStore.tenants.map(tn => [tn.id, ''])), ...Object.fromEntries(entries) }
}

function openInvite() {
  formError.value = ''
  const scoped = Number(tenantStore.scope)
  form.value = { id: null, email: '', all: '', tenants: roles(scoped > 0 ? [[scoped, 'user']] : []) }
}
function openEdit(g) {
  formError.value = ''
  form.value = {
    id: g.id, email: g.email,
    all: g.access.find(a => a.tenant_id === null)?.role || '',
    tenants: roles(g.access.filter(a => a.tenant_id !== null).map(a => [a.tenant_id, a.role])),
  }
}

function report(result, email) {
  copied.value = false
  notice.value = result.mail_sent
    ? { kind: 'is-ok', text: `Der Link ist an ${email} unterwegs.` }
    : { kind: 'is-warning', link: result.link,
        text: `Die Mail ging nicht raus (${result.mail_error.replace(/\.$/, '')}). Der Zugang steht trotzdem – gib diesen Link selbst weiter:` }
}

async function save() {
  busy.value = true
  formError.value = ''
  try {
    if (form.value.id) {
      await auth.api(`/api/guests/${form.value.id}`, { method: 'PUT', body: { access: access.value } })
      notice.value = null
    } else {
      const result = await auth.api('/api/guests', { method: 'POST', body: { email: form.value.email, access: access.value } })
      report(result, result.guest.email)
    }
    form.value = null
    await load()
  } catch (e) {
    formError.value = e.message
  } finally {
    busy.value = false
  }
}

async function run(action) {
  busy.value = true
  notice.value = null
  try {
    await action()
    await load()
  } catch (e) {
    notice.value = { kind: 'is-error', text: e.message }
  } finally {
    busy.value = false
  }
}
function renew(g) {
  if (!confirm(`Neuen Link an ${g.email} schicken? Ein früherer Link gilt dann nicht mehr.`)) return
  run(async () => report(await auth.api(`/api/guests/${g.id}/invite`, { method: 'POST', body: {} }), g.email))
}
function toggle(g) {
  run(() => auth.api(`/api/guests/${g.id}`, { method: 'PUT', body: { is_active: !g.is_active } }))
}
function resetMfa(g) {
  if (!confirm(`Zweitfaktor von ${g.email} zurücksetzen? Bei der nächsten Anmeldung ist ein neuer fällig.`)) return
  run(() => auth.api(`/api/users/${g.id}/mfa/reset`, { method: 'POST', body: {} }))
}
function remove(g) {
  if (!confirm(`Gast ${g.email} löschen? Der Zugang endet sofort.`)) return
  run(() => auth.api(`/api/guests/${g.id}`, { method: 'DELETE' }))
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = true
  } catch {
    // Ohne Zwischenablage (http) lässt sich der Link von Hand markieren.
  }
}
</script>

<style scoped>
.guest-row { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 14rem); gap: .75rem; align-items: center; padding: .35rem 0; font-size: .875rem; color: var(--color-text-primary); }
.guest-row label { overflow-wrap: anywhere; }
</style>
