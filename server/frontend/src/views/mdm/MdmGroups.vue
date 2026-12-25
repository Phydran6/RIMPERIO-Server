<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Gruppen: von Hand oder nach Regel gefuellt.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div><h1 class="page-title">Gruppen</h1><p class="page-subtitle">Richtlinien, Apps und Regeln gehen an Gruppen. Eine Gruppe mit Regel füllt sich selbst – zum Beispiel „alle iPads“.</p></div>
      <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" @click="open()"><AppIcon name="plus" :size="16" /> Gruppe anlegen</button>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <div class="card">
      <div class="rmm-table-wrap"><table class="table">
        <thead><tr><th>Name</th><th>Füllt sich</th><th>Geräte</th><th></th></tr></thead>
        <tbody><tr v-for="g in rows" :key="g.id">
          <td><strong>{{ g.name }}</strong><div class="rmm-muted">{{ g.description }}</div></td>
          <td>{{ g.kind === 'dynamic' ? describe(g.rule) : 'von Hand' }}</td>
          <td><router-link :to="{ path: '/mdm/devices', query: { group: g.id } }">{{ g.members }}</router-link></td>
          <td class="mg-right"><button v-if="auth.isAdmin" class="btn btn-ghost btn-sm" @click="open(g)">Bearbeiten</button></td>
        </tr></tbody>
      </table></div>
      <div v-if="loaded && !rows.length" class="empty-state"><p class="empty-state-title">Noch keine Gruppen.</p><p class="rmm-muted">Für ein paar Geräte reicht auch „Alle Geräte“.</p></div>
    </div>

    <div v-if="edit" class="modal-backdrop" @click.self="edit = null">
      <form class="modal max-w-2xl" role="dialog" aria-modal="true" aria-label="Gruppe" @submit.prevent="save">
        <div class="card-header"><h2 class="card-title">{{ edit.id ? 'Gruppe bearbeiten' : 'Gruppe anlegen' }}</h2><button type="button" class="btn-icon" aria-label="Schließen" @click="edit = null"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body space-y-3 text-sm overflow-y-auto">
          <div class="rmm-form">
            <label>Name<input v-model="edit.name" class="input" maxlength="128" required /></label>
            <label>Beschreibung<input v-model="edit.description" class="input" /></label>
          </div>
          <fieldset class="rmm-actions"><legend class="sr-only">Wie füllt sich die Gruppe?</legend>
            <label><input v-model="edit.kind" type="radio" value="static" /> Geräte von Hand wählen</label>
            <label><input v-model="edit.kind" type="radio" value="dynamic" /> nach Regel, von selbst</label></fieldset>
          <template v-if="edit.kind === 'dynamic'">
            <p>Ein Gerät gehört dazu, wenn
              <select v-model="edit.rule.match" class="select mg-inline" aria-label="Verknüpfung"><option value="all">alle</option><option value="any">mindestens eine</option></select> dieser Bedingungen zutrifft:</p>
            <div v-for="(r, i) in edit.rule.rules" :key="i" class="rmm-actions">
              <select v-model="r.field" class="select mg-inline" aria-label="Merkmal" @change="reset(r)"><option v-for="(f, k) in meta.fields" :key="k" :value="k">{{ f.label }}</option></select>
              <select v-if="kindOf(r) !== 'bool'" v-model="r.op" class="select mg-inline" aria-label="Vergleich"><option v-for="o in opsFor(r)" :key="o" :value="o">{{ meta.ops[o] }}</option></select>
              <select v-if="kindOf(r) === 'choice'" v-model="r.value" class="select mg-inline" aria-label="Wert"><option v-for="(l, v) in meta.fields[r.field].values" :key="v" :value="v">{{ l }}</option></select>
              <select v-else-if="kindOf(r) === 'bool'" v-model="r.value" class="select mg-inline" aria-label="Wert"><option :value="true">ja</option><option :value="false">nein</option></select>
              <input v-else v-model="r.value" class="input mg-inline" aria-label="Wert" :placeholder="kindOf(r) === 'version' ? '26.0' : ''" />
              <button type="button" class="btn-icon" aria-label="Bedingung entfernen" @click="edit.rule.rules.splice(i, 1)"><AppIcon name="close" :size="16" /></button>
            </div>
            <button type="button" class="btn btn-secondary btn-sm" @click="edit.rule.rules.push({ field: 'platform', op: 'eq', value: 'ios' })">Bedingung hinzufügen</button>
          </template>
          <div v-else class="mg-devices">
            <label v-for="d in devices" :key="d.id"><input v-model="edit.device_ids" type="checkbox" :value="d.id" /> {{ deviceName(d) }} <span class="rmm-muted">{{ d.user_name }}</span></label>
            <p v-if="!devices.length" class="rmm-muted">Noch keine Geräte – die Gruppe lässt sich schon anlegen und in einer Einladung verwenden.</p>
          </div>
          <p v-if="problem" class="rmm-note is-error">{{ problem }}</p>
          <div class="rmm-actions">
            <button class="btn btn-primary btn-sm" :disabled="busy">Speichern</button>
            <button v-if="edit.id" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="remove">{{ sure ? 'Wirklich löschen? Ihre Geräte verlieren, was über die Gruppe kam.' : 'Löschen' }}</button>
          </div>
        </div>
      </form>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../../components/AppIcon.vue'
import { deviceName } from '../../utils/mdm'

const auth = useAuthStore()
const rows = ref([])
const devices = ref([])
const meta = ref({ fields: {}, ops: {} })
const loaded = ref(false)
const edit = ref(null)
const busy = ref(false)
const sure = ref(false)
const error = ref('')
const problem = ref('')

const kindOf = r => meta.value.fields[r.field]?.type
const opsFor = r => ({ choice: ['eq', 'ne'], version: ['ge', 'lt', 'eq', 'ne'] }[kindOf(r)] || ['contains', 'not_contains', 'eq', 'ne', 'starts'])
function reset(r) {
  r.op = kindOf(r) === 'bool' ? 'eq' : opsFor(r)[0]
  r.value = kindOf(r) === 'choice' ? Object.keys(meta.value.fields[r.field].values)[0] : kindOf(r) === 'bool' ? true : ''
}
function describe(rule) {
  const parts = (rule.rules || []).map(r => {
    const f = meta.value.fields[r.field]
    if (!f) return ''
    if (f.type === 'bool') return `${f.label}: ${r.value ? 'ja' : 'nein'}`
    return `${f.label} ${meta.value.ops[r.op]} ${f.values?.[r.value] || r.value}`
  })
  return parts.join(rule.match === 'any' ? ' oder ' : ' und ')
}
async function load() {
  try {
    [rows.value, meta.value] = await Promise.all([auth.api('/api/mdm/groups'), auth.api('/api/mdm/groups/fields')])
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}
async function open(g) {
  problem.value = ''; sure.value = false
  try {
    devices.value = await auth.api('/api/mdm/devices?status=enrolled')
    const full = g ? await auth.api(`/api/mdm/groups/${g.id}`) : null
    edit.value = {
      id: full?.id, name: full?.name || '', description: full?.description || '', kind: full?.kind || 'static',
      rule: { match: full?.rule?.match || 'all', rules: JSON.parse(JSON.stringify(full?.rule?.rules || [{ field: 'platform', op: 'eq', value: 'ios' }])) },
      device_ids: (full?.devices || []).map(d => d.id),
    }
  } catch (e) { error.value = e.message }
}
async function save() {
  const { id, ...body } = edit.value
  busy.value = true; problem.value = ''
  try {
    await auth.api(id ? `/api/mdm/groups/${id}` : '/api/mdm/groups', { method: id ? 'PUT' : 'POST', body })
    edit.value = null
    await load()
  } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function remove() {
  if (!sure.value) { sure.value = true; return }
  busy.value = true; problem.value = ''
  try { await auth.api(`/api/mdm/groups/${edit.value.id}`, { method: 'DELETE' }); edit.value = null; await load() } catch (e) { problem.value = e.message } finally { busy.value = false }
}
onMounted(load)
</script>

<style scoped>
.mg-inline { width: auto; display: inline-block; }
.mg-right { text-align: right; }
.mg-devices { display: grid; grid-template-columns: repeat(auto-fill, minmax(15rem, 1fr)); gap: .35rem; max-height: 18rem; overflow-y: auto; }
</style>
