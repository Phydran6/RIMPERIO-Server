<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.15.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Updates: iOS-Versionen mit Frist, Android-Updates mit Zeitfenster.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div><h1 class="page-title">Updates</h1><p class="page-subtitle">iPhone und iPad: bis zu einem Stichtag (ab iOS 17). Android: sofort, in einem Zeitfenster oder später – nur auf vollständig verwalteten Geräten. Welche Version ein Android-Gerät bekommt, bestimmt der Hersteller.</p></div>
      <div v-if="auth.isAdmin" class="rmm-actions"><button class="btn btn-primary btn-sm" @click="open(null, 'apple')"><AppIcon name="plus" :size="16" /> Plan für iPhone und iPad</button>
        <button class="btn btn-primary btn-sm" @click="open(null, 'android')"><AppIcon name="plus" :size="16" /> Plan für Android</button></div>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <MdmTemplates v-if="auth.isAdmin" kind="update" :mode="mode" :open="!!data && !data.plans.length" @used="used" />
    <template v-if="data">
      <div v-for="p in data.plans" :key="p.id" class="card mu-gap">
        <div class="card-header"><h2 class="card-title">{{ p.name }} <span class="badge badge-neutral">{{ SYSTEM[p.platform] }}</span> <span v-if="!p.enabled" class="badge badge-neutral">aus</span></h2><button v-if="auth.isAdmin" class="btn btn-ghost btn-sm" @click="open(p)">Bearbeiten</button></div>
        <div class="card-body text-sm space-y-3"><p>{{ p.platform === 'android' ? describeAndroid(p.config) : describe(p.config) }}</p>
          <p v-if="Object.keys(p.deadlines).length" class="rmm-muted">Stichtage: {{ Object.entries(p.deadlines).slice(0, 4).map(([v, t]) => `${v} am ${day(t)}`).join(', ') }}</p>
          <MdmAssign v-model="p.assignments" kind="update" :object-id="p.id" /></div>
      </div>
      <section class="card mu-gap"><div class="card-header"><h2 class="card-title">Geräte</h2><div class="rmm-actions"><span class="rmm-muted">Versionsliste von Apple: {{ data.catalog.at ? fmtAgo(data.catalog.at) : 'noch nicht geladen' }}</span>
        <button class="btn btn-ghost btn-sm" :disabled="busy" @click="load(true)">{{ busy ? 'Frage Apple …' : 'Neu laden' }}</button></div></div>
        <p v-if="data.catalog.error" class="rmm-note is-warning">Apple antwortet nicht: {{ data.catalog.error }}</p>
        <div class="rmm-table-wrap"><table class="table"><thead><tr><th>Gerät</th><th>Installiert</th><th>Neueste / Sicherheitsstand</th><th>Stand</th></tr></thead><tbody>
          <tr v-for="d in data.devices" :key="d.id"><td><router-link :to="`/mdm/devices/${d.id}`">{{ deviceName(d) }}</router-link><div class="rmm-muted">{{ d.model }}</div></td><td>{{ PLATFORM[d.platform] === 'Android' ? 'Android ' : '' }}{{ d.os_version }}</td><td>{{ d.platform === 'android' ? `Stand ${day(d.security_patch)}` : d.newest || '–' }}</td><td>{{ state(d) }}</td></tr>
          <tr v-if="!data.devices.length"><td colspan="4" class="rmm-muted">Noch kein verwaltetes Gerät.</td></tr></tbody></table></div></section>
    </template>

    <div v-if="edit" class="modal-backdrop" @click.self="edit = null">
      <form class="modal max-w-lg" role="dialog" aria-modal="true" aria-label="Update-Plan" @submit.prevent="save">
        <div class="card-header"><h2 class="card-title">{{ edit.id ? 'Update-Plan bearbeiten' : 'Update-Plan anlegen' }}</h2><button type="button" class="btn-icon" aria-label="Schließen" @click="edit = null"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body space-y-3 text-sm overflow-y-auto">
          <label class="label" for="up-name">Name *</label><input id="up-name" v-model="edit.name" class="input" maxlength="128" required />
          <template v-if="edit.platform === 'android'">
            <label class="label" for="up-type">Updates installieren</label><select id="up-type" v-model="edit.config.type" class="select"><option value="automatic">sofort, sobald sie da sind</option><option value="windowed">nur in einem Zeitfenster</option><option value="postpone">30 Tage zurückstellen</option></select>
            <div v-if="edit.config.type === 'windowed'" class="rmm-form"><label>Von<input v-model="edit.start" class="input" type="time" required /></label><label>Bis<input v-model="edit.end" class="input" type="time" required /></label></div>
            <h3 class="label">Sperrzeiten</h3><p class="rmm-muted">In dieser Zeit (jedes Jahr) installiert sich nichts – zum Beispiel im Weihnachtsgeschäft. Höchstens 90 Tage, dazwischen mindestens 60 Tage Abstand.</p>
            <div v-for="(f, i) in edit.config.freeze" :key="i" class="rmm-actions"><input v-model="f.start" class="input up-short" placeholder="MM-TT" pattern="\d\d-\d\d" aria-label="Sperrzeit von (Monat-Tag)" required /> bis <input v-model="f.end" class="input up-short" placeholder="MM-TT" pattern="\d\d-\d\d" aria-label="Sperrzeit bis (Monat-Tag)" required />
              <button type="button" class="btn-icon" aria-label="Sperrzeit entfernen" @click="edit.config.freeze.splice(i, 1)"><AppIcon name="close" :size="16" /></button></div>
            <button v-if="edit.config.freeze.length < 4" type="button" class="btn btn-ghost btn-sm" @click="edit.config.freeze.push({ start: '', end: '' })">Sperrzeit hinzufügen</button>
          </template>
          <template v-else><label class="label" for="up-mode">Ziel</label><select id="up-mode" v-model="edit.config.mode" class="select"><option value="latest">immer die neueste Version</option><option value="minor">neueste Version, aber keine neue Hauptversion</option><option value="version">eine bestimmte Version</option></select>
          <template v-if="edit.config.mode === 'version'"><label class="label" for="up-v">Version *</label>
            <input id="up-v" v-model="edit.config.version" class="input" list="up-list" placeholder="26.2" /><datalist id="up-list"><option v-for="v in versions" :key="v" :value="v" /></datalist>
            <label class="label" for="up-d">Stichtag (leer: Frist unten)</label><input id="up-d" v-model="edit.config.date" class="input" type="date" /></template>
          <div class="rmm-form"><label>Frist in Tagen<input v-model.number="edit.config.days" class="input" type="number" min="0" max="90" /></label><label>Uhrzeit am Stichtag (Ortszeit)<input v-model="edit.config.time" class="input" type="time" /></label></div>
          <label class="label" for="up-u">Seite mit Hinweisen (freiwillig)</label><input id="up-u" v-model="edit.config.url" class="input" placeholder="https://…" /></template>
          <p><label><input v-model="edit.enabled" type="checkbox" /> eingeschaltet</label></p>
          <p v-if="problem" class="rmm-note is-error">{{ problem }}</p>
          <div class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy">Speichern</button><button v-if="edit.id" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="remove">{{ sure ? 'Wirklich löschen?' : 'Löschen' }}</button></div>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../../components/AppIcon.vue'
import MdmAssign from '../../components/mdm/MdmAssign.vue'
import MdmTemplates from '../../components/mdm/MdmTemplates.vue'
import { fmtAgo } from '../../utils/rmm'
import { day, deviceName, PLATFORM, SYSTEM } from '../../utils/mdm'

const auth = useAuthStore()
const data = ref(null)
const mode = ref('company')
const edit = ref(null)
const busy = ref(false)
const sure = ref(false)
const error = ref('')
const notice = ref('')
const problem = ref('')
const versions = computed(() => [...new Set((data.value?.catalog.versions || []).map(v => v.version))].slice(0, 40))
function describe(c) {
  const goal = c.mode === 'version' ? `Version ${c.version}` : c.mode === 'minor' ? 'Neueste Version derselben Hauptversion' : 'Neueste Version'
  return `${goal}, spätestens ${c.date ? `am ${day(c.date)}` : c.days ? `${c.days} Tage nach Erscheinen` : 'am selben Tag'} um ${c.time} Uhr.`
}
const clock = m => `${String(Math.floor(m / 60)).padStart(2, '0')}:${String(m % 60).padStart(2, '0')}`
const minutes = t => { const [h, m] = (t || '0:0').split(':').map(Number); return h * 60 + m }
function describeAndroid(c) {
  const what = c.type === 'windowed' ? `Zwischen ${clock(c.start)} und ${clock(c.end)} Uhr.` : c.type === 'postpone' ? '30 Tage zurückgestellt, danach wie üblich.' : 'Sofort, sobald ein Update da ist.'
  return what + (c.freeze?.length ? ` Sperrzeit: ${c.freeze.map(f => `${f.start.split('-').reverse().join('.')}. bis ${f.end.split('-').reverse().join('.')}.`).join(', ')}` : '')
}
function state(d) {
  if (d.platform === 'android') return d.channel === 'owner' ? 'Zeitpunkt laut Plan' : 'Entscheidet die Person'
  const u = d.update
  if (u.failure) return `Fehlgeschlagen: ${u.failure}`
  if (u.target) return `${u.pending ? 'Wird geladen' : 'Muss'} auf ${u.target.version} bis ${day(u.target.date)}`
  if (!d.enforceable) return 'Lässt sich hier nicht vorschreiben'
  return d.newest && d.newest !== d.os_version ? 'Update vorhanden, kein Plan' : 'Aktuell'
}
async function load(refresh = false) {
  busy.value = refresh
  try {
    const [u, org] = await Promise.all([auth.api(`/api/mdm/updates${refresh ? '?refresh=true' : ''}`), auth.api('/api/mdm/org')])
    data.value = u; mode.value = org.settings.mode
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
function used(text) { notice.value = text; load() }
function open(p, platform) {
  sure.value = false; problem.value = ''
  platform = p?.platform || platform
  const c = p?.config || {}
  if (platform === 'android') {
    edit.value = { id: p?.id, platform, name: p?.name || '', enabled: p?.enabled ?? true, start: clock(c.start ?? 1320), end: clock(c.end ?? 240),
      config: { type: c.type || 'windowed', freeze: (c.freeze || []).map(f => ({ ...f })) } }
    return
  }
  edit.value = { id: p?.id, platform, name: p?.name || '', enabled: p?.enabled ?? true, config: { mode: 'latest', days: 7, time: '20:00', version: '', date: '', url: '', ...(p?.config || {}) } }
}
async function save() {
  const { id, start, end, ...body } = edit.value
  if (body.config.type === 'windowed') body.config = { ...body.config, start: minutes(start), end: minutes(end) }
  busy.value = true; problem.value = ''
  try { await auth.api(id ? `/api/mdm/updates/${id}` : '/api/mdm/updates', { method: id ? 'PUT' : 'POST', body }); edit.value = null; await load(); if (!id) notice.value = 'Angelegt – jetzt noch zuweisen.' } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function remove() {
  if (!sure.value) { sure.value = true; return }
  busy.value = true
  try { await auth.api(`/api/mdm/updates/${edit.value.id}`, { method: 'DELETE' }); edit.value = null; await load() } catch (e) { problem.value = e.message } finally { busy.value = false }
}
onMounted(() => load())
</script>

<style scoped>
.mu-gap { margin-bottom: 1rem; }
.up-short { width: 6rem; }
</style>
