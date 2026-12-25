<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Regeln (Compliance): Anforderungen und was bei einem Verstoss passiert.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div><h1 class="page-title">Regeln</h1><p class="page-subtitle">Was ein Gerät erfüllen muss – und was passiert, wenn nicht. RIMPERIO prüft bei jeder Meldung des Geräts und mindestens stündlich.</p></div>
      <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" @click="open()"><AppIcon name="plus" :size="16" /> Regel anlegen</button>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <MdmTemplates v-if="auth.isAdmin" kind="compliance" :mode="mode" :open="loaded && !rows.length" @used="used" />
    <div v-for="r in rows" :key="r.id" class="card mr-gap">
      <div class="card-header"><h2 class="card-title">{{ r.name }} <span v-if="!r.enabled" class="badge badge-neutral">aus</span></h2>
        <button v-if="auth.isAdmin" class="btn btn-ghost btn-sm" @click="open(r)">Bearbeiten</button></div>
      <div class="card-body text-sm space-y-3">
        <p v-if="r.description" class="rmm-muted">{{ r.description }}</p>
        <ul class="mr-list"><li v-for="(v, k) in r.rules" :key="k">{{ meta.rules[k]?.label.replace('…', v) }}<template v-if="meta.rules[k]?.type === 'version'"> {{ v }}</template><template v-if="meta.rules[k]?.type === 'apps'">: {{ v.map(a => a.name || a.identifier).join(', ') }}</template></li></ul>
        <p v-if="r.actions.length"><strong>Bei Verstoß:</strong> {{ r.actions.map(a => `${meta.actions[a.do]?.label} ${when(a.after_hours)}`).join(', ') }}</p>
        <MdmAssign v-model="r.assignments" kind="compliance" :object-id="r.id" />
      </div>
    </div>
    <div v-if="loaded && !rows.length" class="card"><div class="empty-state"><p class="empty-state-title">Noch keine Regel.</p></div></div>

    <div v-if="edit" class="modal-backdrop" @click.self="edit = null">
      <form class="modal max-w-2xl" role="dialog" aria-modal="true" aria-label="Regel" @submit.prevent="save">
        <div class="card-header"><h2 class="card-title">{{ edit.id ? 'Regel bearbeiten' : 'Regel anlegen' }}</h2><button type="button" class="btn-icon" aria-label="Schließen" @click="edit = null"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body space-y-3 text-sm overflow-y-auto">
          <div class="rmm-form"><label>Name *<input v-model="edit.name" class="input" maxlength="128" required /></label><label>Beschreibung<input v-model="edit.description" class="input" /></label></div>
          <h3 class="label">Das Gerät muss</h3>
          <div v-for="(r, k) in rules" :key="k" class="mr-rule">
            <label v-if="r.type === 'bool'"><input v-model="edit.rules[k]" type="checkbox" /> {{ r.label }}</label>
            <label v-else-if="r.type === 'apps'" class="mr-wide">{{ r.label }}<textarea v-model="edit.rules[k]" class="input" rows="2" placeholder="Eine Bundle-ID je Zeile, z. B. com.microsoft.Office.Outlook" /></label>
            <label v-else>{{ r.label.replace('…', '') }} <input v-model="edit.rules[k]" class="input mr-num" :type="r.type === 'int' ? 'number' : 'text'" :min="r.min" :max="r.max" :placeholder="r.type === 'version' ? 'z. B. 26.0' : `${r.min}–${r.max}`" /></label>
          </div>
          <h3 class="label">Wenn nicht</h3>
          <div v-for="(a, i) in edit.actions" :key="i" class="rmm-actions">
            <select v-model="a.do" class="select mr-auto" aria-label="Maßnahme"><option v-for="(m, k) in actions" :key="k" :value="k">{{ m.label }}</option></select>
            <select v-model.number="a.after_hours" class="select mr-auto" aria-label="Wann"><option v-for="h in hoursFor(a.after_hours)" :key="h" :value="h">{{ when(h) }}</option></select>
            <button type="button" class="btn-icon" aria-label="Maßnahme entfernen" @click="edit.actions.splice(i, 1)"><AppIcon name="close" :size="16" /></button>
            <span class="rmm-muted">{{ meta.actions[a.do]?.hint }}</span></div>
          <button type="button" class="btn btn-secondary btn-sm" @click="edit.actions.push({ do: 'alert', after_hours: 0 })">Maßnahme hinzufügen</button>
          <p><label><input v-model="edit.enabled" type="checkbox" /> eingeschaltet</label></p>
          <p v-if="problem" class="rmm-note is-error">{{ problem }}</p>
          <div class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy">Speichern</button>
            <button v-if="edit.id" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="remove">{{ sure ? 'Wirklich löschen?' : 'Löschen' }}</button></div>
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
import { ANDROID } from '../../utils/mdm'

const auth = useAuthStore()
const rows = ref([])
const meta = ref({ rules: {}, actions: {} })
const mode = ref('company')
const loaded = ref(false)
const edit = ref(null)
const busy = ref(false)
const sure = ref(false)
const error = ref('')
const notice = ref('')
const problem = ref('')
const HOURS = [0, 1, 4, 24, 72, 168, 336, 720]
const rules = computed(() => Object.fromEntries(Object.entries(meta.value.rules).filter(([, r]) => ANDROID || r.platform !== 'android')))
const actions = computed(() => Object.fromEntries(Object.entries(meta.value.actions).filter(([k]) => ANDROID || k !== 'message')))
const when = h => (!h ? 'sofort' : h < 24 ? `nach ${h} Stunde${h > 1 ? 'n' : ''}` : `nach ${Math.round(h / 24)} Tag${h >= 48 ? 'en' : ''}`)
const hoursFor = h => (HOURS.includes(h) ? HOURS : [...HOURS, h].sort((a, b) => a - b))

async function load() {
  try {
    const [c, org] = await Promise.all([auth.api('/api/mdm/compliance'), auth.api('/api/mdm/org')])
    meta.value = { rules: c.rules, actions: c.actions }; rows.value = c.policies; mode.value = org.settings.mode
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}
function used(text) { notice.value = text; load() }
function open(r) {
  sure.value = false; problem.value = ''
  const values = { ...(r?.rules || {}) }
  for (const [k, v] of Object.entries(values)) if (Array.isArray(v)) values[k] = v.map(a => a.identifier).join('\n')
  edit.value = { id: r?.id, name: r?.name || '', description: r?.description || '', platform: r?.platform || 'any', enabled: r?.enabled ?? true, rules: values,
    known: Object.values(r?.rules || {}).filter(Array.isArray).flat(), actions: JSON.parse(JSON.stringify(r?.actions || [{ do: 'alert', after_hours: 0 }])) }
}
async function save() {
  const { id, known, ...body } = edit.value
  busy.value = true; problem.value = ''
  const values = { ...body.rules }
  for (const k of Object.keys(values)) {
    if (meta.value.rules[k]?.type === 'apps') values[k] = String(values[k] || '').split('\n').map(x => x.trim()).filter(Boolean).map(identifier => ({ identifier, name: known.find(a => a.identifier === identifier)?.name || '' }))
  }
  try {
    await auth.api(id ? `/api/mdm/compliance/${id}` : '/api/mdm/compliance', { method: id ? 'PUT' : 'POST', body: { ...body, rules: values } })
    edit.value = null; await load()
    if (!id) notice.value = 'Angelegt – jetzt noch zuweisen.'
  } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function remove() {
  if (!sure.value) { sure.value = true; return }
  busy.value = true
  try { await auth.api(`/api/mdm/compliance/${edit.value.id}`, { method: 'DELETE' }); edit.value = null; await load() } catch (e) { problem.value = e.message } finally { busy.value = false }
}
onMounted(load)
</script>

<style scoped>
.mr-gap { margin-bottom: 1rem; }
.mr-list { list-style: disc; padding-left: 1.2rem; margin: 0; }
.mr-rule { padding: .25rem 0; }
.mr-wide { display: block; }
.mr-num { width: 8rem; display: inline-block; }
.mr-auto { width: auto; }
</style>
