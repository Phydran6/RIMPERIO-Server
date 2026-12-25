<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Updates: iOS-Versionen mit Frist durchsetzen.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div><h1 class="page-title">Updates</h1><p class="page-subtitle">iOS und iPadOS bis zu einem Stichtag aktualisieren. Das Gerät erinnert von selbst und installiert am Stichtag. Geht ab iOS 17, nicht auf privaten Geräten.</p></div>
      <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" @click="open()"><AppIcon name="plus" :size="16" /> Update-Plan anlegen</button>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <MdmTemplates v-if="auth.isAdmin" kind="update" :mode="mode" :open="!!data && !data.plans.length" @used="used" />
    <template v-if="data">
      <div v-for="p in data.plans" :key="p.id" class="card mu-gap">
        <div class="card-header"><h2 class="card-title">{{ p.name }} <span v-if="!p.enabled" class="badge badge-neutral">aus</span></h2><button v-if="auth.isAdmin" class="btn btn-ghost btn-sm" @click="open(p)">Bearbeiten</button></div>
        <div class="card-body text-sm space-y-3"><p>{{ describe(p.config) }}</p>
          <p v-if="Object.keys(p.deadlines).length" class="rmm-muted">Stichtage: {{ Object.entries(p.deadlines).slice(0, 4).map(([v, t]) => `${v} am ${day(t)}`).join(', ') }}</p>
          <MdmAssign v-model="p.assignments" kind="update" :object-id="p.id" /></div>
      </div>
      <section class="card mu-gap"><div class="card-header"><h2 class="card-title">Geräte</h2><div class="rmm-actions"><span class="rmm-muted">Versionsliste von Apple: {{ data.catalog.at ? fmtAgo(data.catalog.at) : 'noch nicht geladen' }}</span>
        <button class="btn btn-ghost btn-sm" :disabled="busy" @click="load(true)">{{ busy ? 'Frage Apple …' : 'Neu laden' }}</button></div></div>
        <p v-if="data.catalog.error" class="rmm-note is-warning">Apple antwortet nicht: {{ data.catalog.error }}</p>
        <div class="rmm-table-wrap"><table class="table"><thead><tr><th>Gerät</th><th>Installiert</th><th>Neueste</th><th>Stand</th></tr></thead><tbody>
          <tr v-for="d in data.devices" :key="d.id"><td><router-link :to="`/mdm/devices/${d.id}`">{{ deviceName(d) }}</router-link><div class="rmm-muted">{{ d.model }}</div></td><td>{{ d.os_version }}</td><td>{{ d.newest || '–' }}</td><td>{{ state(d) }}</td></tr>
          <tr v-if="!data.devices.length"><td colspan="4" class="rmm-muted">Noch kein verwaltetes Gerät.</td></tr></tbody></table></div></section>
    </template>

    <div v-if="edit" class="modal-backdrop" @click.self="edit = null">
      <form class="modal max-w-lg" role="dialog" aria-modal="true" aria-label="Update-Plan" @submit.prevent="save">
        <div class="card-header"><h2 class="card-title">{{ edit.id ? 'Update-Plan bearbeiten' : 'Update-Plan anlegen' }}</h2><button type="button" class="btn-icon" aria-label="Schließen" @click="edit = null"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body space-y-3 text-sm overflow-y-auto">
          <label class="label" for="up-name">Name *</label><input id="up-name" v-model="edit.name" class="input" maxlength="128" required />
          <label class="label" for="up-mode">Ziel</label><select id="up-mode" v-model="edit.config.mode" class="select"><option value="latest">immer die neueste Version</option><option value="minor">neueste Version, aber keine neue Hauptversion</option><option value="version">eine bestimmte Version</option></select>
          <template v-if="edit.config.mode === 'version'"><label class="label" for="up-v">Version *</label>
            <input id="up-v" v-model="edit.config.version" class="input" list="up-list" placeholder="26.2" /><datalist id="up-list"><option v-for="v in versions" :key="v" :value="v" /></datalist>
            <label class="label" for="up-d">Stichtag (leer: Frist unten)</label><input id="up-d" v-model="edit.config.date" class="input" type="date" /></template>
          <div class="rmm-form"><label>Frist in Tagen<input v-model.number="edit.config.days" class="input" type="number" min="0" max="90" /></label><label>Uhrzeit am Stichtag (Ortszeit)<input v-model="edit.config.time" class="input" type="time" /></label></div>
          <label class="label" for="up-u">Seite mit Hinweisen (freiwillig)</label><input id="up-u" v-model="edit.config.url" class="input" placeholder="https://…" />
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
import { day, deviceName } from '../../utils/mdm'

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
function state(d) {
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
function open(p) {
  sure.value = false; problem.value = ''
  edit.value = { id: p?.id, name: p?.name || '', enabled: p?.enabled ?? true, config: { mode: 'latest', days: 7, time: '20:00', version: '', date: '', url: '', ...(p?.config || {}) } }
}
async function save() {
  const { id, ...body } = edit.value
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

<style scoped>.mu-gap { margin-bottom: 1rem; }</style>
