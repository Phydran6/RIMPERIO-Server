<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.15.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Richtlinie bearbeiten: Bausteine aus dem Katalog, Zuweisung, Stand je Geraet.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div><p class="rmm-muted"><router-link to="/mdm/policies">Richtlinien</router-link> /</p>
        <h1 class="page-title">{{ form.name || 'Neue Richtlinie' }}</h1>
        <p class="page-subtitle">Für {{ SYSTEM[form.platform] }}{{ id ? ` · Stand ${form.version}` : '' }}{{ id && dirty ? ' · nicht gespeichert' : '' }}</p></div>
      <div v-if="auth.isAdmin" class="rmm-actions">
        <button class="btn btn-primary btn-sm" :disabled="busy || (!dirty && !!id)" @click="save">{{ busy ? 'Speichere …' : 'Speichern' }}</button>
        <template v-if="id"><button class="btn btn-secondary btn-sm" :disabled="busy || dirty" @click="copy">Kopieren</button>
          <button class="btn btn-ghost btn-sm" :disabled="busy" @click="remove">{{ sure ? 'Wirklich löschen?' : 'Löschen' }}</button></template>
      </div>
    </div>
    <p v-if="sure" class="rmm-note is-warning">Alles, was diese Richtlinie eingestellt hat, verschwindet von den Geräten – auch WLAN-Zugänge und Mailkonten. Zum Löschen noch einmal klicken.</p>
    <div v-if="error" class="rmm-note is-error" role="alert"><div v-for="(line, i) in error.split('\n')" :key="i">{{ line }}</div></div>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <template v-if="ready">
      <section class="card pe-gap"><div class="card-body rmm-form">
        <label>Name *<input v-model="form.name" class="input" maxlength="128" :disabled="!auth.isAdmin" /></label>
        <label>Beschreibung<input v-model="form.description" class="input" :disabled="!auth.isAdmin" /></label>
        <label class="pe-check"><span><input v-model="form.enabled" type="checkbox" :disabled="!auth.isAdmin" /> eingeschaltet</span></label>
        <label class="pe-check"><span><input v-model="form.options.quarantine_keep" type="checkbox" :disabled="!auth.isAdmin" /> bleibt bei einem Verstoß gegen Regeln bestehen</span></label>
      </div></section>

      <section class="card pe-gap">
        <div class="card-header"><h2 class="card-title">Bausteine</h2>
          <button v-if="auth.isAdmin" class="btn btn-primary btn-sm" @click="picker = true"><AppIcon name="plus" :size="16" /> Baustein hinzufügen</button></div>
        <div v-if="!form.content.length" class="empty-state"><p class="empty-state-title">Noch leer.</p><p class="rmm-muted">Ein Baustein ist zum Beispiel ein WLAN, die Code-Vorgabe oder die Einschränkungen. Gesucht werden kann auch nach einem einzelnen Schalter wie „Kamera“.</p></div>
        <details v-for="s in form.content" :key="s.id" class="pe-part" :open="open === s.id" @toggle="toggle(s, $event)">
          <summary><strong>{{ s.name || items[s.type]?.title || s.type }}</strong><span v-if="s.name" class="rmm-muted">{{ items[s.type]?.title }}</span>
            <span class="rmm-muted">{{ filled(s) }}</span></summary>
          <div class="pe-body">
            <p class="rmm-muted">{{ items[s.type]?.text }}</p>
            <div class="rmm-form"><label v-if="items[s.type]?.multi">Eigener Name des Bausteins<input v-model="s.name" class="input" maxlength="128" :disabled="!auth.isAdmin" placeholder="z. B. WLAN Lager" /></label></div>
            <PartScope v-if="open === s.id && items[s.type]?.keys" :id="s.id">
              <MdmFields :key="s.id + find" :fields="items[s.type].keys" :values="s.values" :sections="refs" :skip="skip" :find="find" :disabled="!auth.isAdmin" />
            </PartScope>
            <button v-if="auth.isAdmin" class="btn btn-ghost btn-sm" @click="drop(s)"><AppIcon name="trash" :size="16" /> Baustein entfernen</button>
          </div>
        </details>
        <details v-if="Object.keys(variables).length" class="card-body"><summary class="rmm-muted">Platzhalter – je Gerät verschieden</summary>
          <p class="rmm-muted">In Textfeldern ersetzt RIMPERIO diese Angaben für jedes Gerät:</p>
          <ul class="pe-vars"><li v-for="(l, v) in variables" :key="v"><code class="rmm-code">{{ brace(v) }}</code> {{ l }}</li></ul></details>
      </section>

      <section v-if="id" class="card pe-gap"><div class="card-header"><h2 class="card-title">Gilt für</h2></div>
        <div class="card-body"><MdmAssign v-model="assignments" kind="profile" :object-id="id" @saved="later" /></div></section>
      <p v-else class="rmm-muted pe-gap">Zuweisen lässt sich die Richtlinie nach dem ersten Speichern.</p>

      <section v-if="devices.length" class="card"><div class="card-header"><h2 class="card-title">Stand auf den Geräten</h2></div>
        <div class="rmm-table-wrap"><table class="table"><thead><tr><th>Gerät</th><th>Stand</th><th>Hinweise</th></tr></thead><tbody>
          <tr v-for="x in devices" :key="x.id"><td><router-link :to="`/mdm/devices/${x.id}`">{{ x.name }}</router-link></td><td><span class="badge" :class="badge(STATE, x.status)[0]">{{ badge(STATE, x.status)[1] }}</span></td>
            <td><span class="is-bad">{{ x.error }}</span> <span class="rmm-muted">{{ [...new Set(x.skipped)].join('; ') }}</span></td></tr></tbody></table></div></section>
    </template>

    <div v-if="picker" class="modal-backdrop" @click.self="picker = false">
      <div class="modal max-w-3xl" role="dialog" aria-modal="true" aria-label="Baustein hinzufügen" @keydown.esc="picker = false">
        <div class="card-header"><h2 class="card-title">Baustein hinzufügen</h2><button class="btn-icon" aria-label="Schließen" @click="picker = false"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body space-y-3 text-sm overflow-y-auto">
          <input ref="searchBox" v-model="q" class="input" type="search" :placeholder="`Was soll eingestellt werden? z. B. WLAN, Kamera, ${form.platform === 'android' ? 'Kiosk' : 'AirDrop'}, VPN`" aria-label="Suchen" />
          <ul v-if="q.trim().length > 1" class="pe-pick"><li v-for="h in hits" :key="h.type + h.path.join('.')"><button type="button" @click="add(h.type, h.path)"><strong>{{ h.label }}</strong> <span v-if="h.path.length" class="rmm-muted">in {{ h.title }}</span><span class="rmm-muted pe-text">{{ h.text }}</span></button></li>
            <li v-if="!hits.length" class="rmm-muted">Nichts gefunden.</li></ul>
          <template v-else>
            <section v-for="[key, title] in catalogGroups" :key="key"><h3 class="label">{{ title }}</h3>
              <ul class="pe-pick"><li v-for="i in summary.filter(x => x.group === key)" :key="i.type"><button type="button" :disabled="!i.multi && form.content.some(c => c.type === i.type)" @click="add(i.type)"><strong>{{ i.title }}</strong>
                <span v-if="i.dep" class="badge badge-warning">veraltet</span><span v-if="i.s" class="badge badge-neutral">{{ form.platform === 'android' ? 'nur vollständig verwaltet' : 'nur betreut' }}</span><span class="rmm-muted pe-text">{{ i.text }}</span></button></li></ul></section>
          </template>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, defineComponent, nextTick, onBeforeUnmount, onMounted, provide, reactive, ref, watch } from 'vue'
import { onBeforeRouteLeave, useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../../components/AppIcon.vue'
import MdmAssign from '../../components/mdm/MdmAssign.vue'
import MdmFields from '../../components/mdm/MdmFields.vue'
import { badge, newId, prune, STATE, SYSTEM } from '../../utils/mdm'

// Sagt den Feldern, in welchem Baustein sie stehen - ein Baustein verweist nie auf sich selbst.
const PartScope = defineComponent({
  props: { id: { type: String, required: true } },
  setup(props, { slots }) { provide('mdmSection', computed(() => props.id)); return () => slots.default?.() },
})
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const id = ref(null)
const form = reactive({ name: '', description: '', platform: 'apple', priority: 100, enabled: true, options: {}, content: [], version: null })
provide('mdmPlatform', computed(() => form.platform))
const items = reactive({})
const summary = ref([])
const catalogGroups = ref([])
const variables = ref({})
const skip = ref([])
const assignments = ref([])
const devices = ref([])
const ready = ref(false)
const open = ref('')
const find = ref('')
const picker = ref(false)
const searchBox = ref(null)
const q = ref('')
const hits = ref([])
const busy = ref(false)
const sure = ref(false)
const error = ref('')
const notice = ref('')
const saved = ref('')
let delay = null
let again = null

const snapshot = () => JSON.stringify(prune({ name: form.name, description: form.description, enabled: form.enabled, options: form.options, priority: form.priority,
  content: form.content.map(c => ({ id: c.id, type: c.type, name: c.name, values: c.values })) }))
const dirty = computed(() => ready.value && snapshot() !== saved.value)
const refs = computed(() => form.content.map(c => ({ id: c.id, type: c.type, title: c.name || items[c.type]?.title || c.type })))
const brace = v => `{{${v}}}`
const filled = s => { const n = Object.keys(prune(s.values || {})).length; return n === 1 ? 'eine Einstellung' : `${n} Einstellungen` }

async function item(type) {
  if (!items[type]) items[type] = await auth.api(`/api/mdm/catalog/item?type=${encodeURIComponent(type)}`)
  return items[type]
}
async function apply(p) {
  Object.assign(form, { name: p.name, description: p.description, enabled: p.enabled, options: { ...p.options }, priority: p.priority, version: p.version, platform: p.platform,
    content: p.content.map(c => ({ ...c, name: c.name || '', values: JSON.parse(JSON.stringify(c.values || {})) })) })
  assignments.value = p.assignments; devices.value = p.devices; id.value = p.id
  await Promise.all([...new Set(form.content.map(c => c.type))].map(item))
  saved.value = snapshot()
}
async function load() {
  ready.value = false; error.value = ''; id.value = null
  try {
    const fresh = route.params.id === 'new'
    const found = fresh ? null : await auth.api(`/api/mdm/profiles/${route.params.id}`)
    const t = fresh && route.query.template && (await auth.api('/api/mdm/templates')).find(x => x.key === route.query.template)
    const platform = found?.platform || t?.platform || (route.query.platform === 'android' ? 'android' : 'apple')
    if (!summary.value.length || form.platform !== platform) {
      const c = await auth.api(`/api/mdm/catalog?platform=${platform}`)
      summary.value = c.items; catalogGroups.value = c.groups.filter(([k]) => c.items.some(i => i.group === k)); variables.value = c.variables; skip.value = c.skip
    }
    if (found) await apply(found)
    else {
      Object.assign(form, { name: '', description: '', platform, enabled: true, options: {}, content: [], version: null, priority: 100 })
      assignments.value = []; devices.value = []
      saved.value = snapshot()
      if (t) {
        const content = t.content.map(c => ({ id: newId(), type: c.type, name: c.name || '', values: JSON.parse(JSON.stringify(c.values)) }))
        // Verweise zwischen Bausteinen der Vorlage auf die neuen Kennungen umstellen.
        t.content.forEach((c, i) => { if (c.id) content.forEach(x => Object.keys(x.values).forEach(k => { if (x.values[k] === c.id) x.values[k] = content[i].id })) })
        await Promise.all(content.map(c => item(c.type)))
        // Vorlage "WLAN mit Zertifikat": das WLAN zeigt gleich auf den Zertifikats-Baustein daneben.
        const cert = content.find(c => c.type === 'rimperio.device-cert')
        const wifi = content.find(c => ['com.apple.wifi.managed', 'android.wifi'].includes(c.type))
        if (cert && wifi) wifi.values.PayloadCertificateUUID = cert.id
        Object.assign(form, { name: t.name, description: t.text, content })
        open.value = (wifi || content[content.length - 1])?.id || ''
        notice.value = `Noch einzutragen: ${t.needs}.`
      }
    }
    ready.value = true
  } catch (e) { error.value = e.message }
}
function toggle(s, event) {
  if (event.target.open) { if (open.value !== s.id) find.value = ''; open.value = s.id } else if (open.value === s.id) open.value = ''
}
async function add(type, path = []) {
  try {
    const spec = await item(type)
    let part = form.content.find(c => c.type === type)
    if (!part || spec.multi) {
      form.content.push({ id: newId(), type, name: '', values: {} })
      part = form.content[form.content.length - 1]
    }
    picker.value = false; q.value = ''
    find.value = path[0] ? spec.keys.find(k => k.k === path[0])?.l || path[0] : ''
    open.value = part.id
  } catch (e) { error.value = e.message; picker.value = false }
}
function drop(s) { form.content = form.content.filter(c => c !== s) }
async function save() {
  busy.value = true; error.value = ''; notice.value = ''
  const body = { name: form.name.trim(), description: form.description, platform: form.platform, priority: form.priority, enabled: form.enabled, options: form.options,
    version: id.value ? form.version : null, content: form.content.map(c => ({ id: c.id, type: c.type, name: c.name, values: prune(c.values) })) }
  try {
    if (!body.name) throw new Error('Bitte einen Namen eingeben.')
    const fresh = !id.value
    await apply(await auth.api(fresh ? '/api/mdm/profiles' : `/api/mdm/profiles/${id.value}`, { method: fresh ? 'POST' : 'PUT', body }))
    notice.value = fresh ? 'Gespeichert. Jetzt unten zuweisen, für welche Geräte sie gilt.' : 'Gespeichert – die Geräte werden abgeglichen.'
    if (fresh) router.replace(`/mdm/policies/${id.value}`)
    else later()
  } catch (e) { error.value = e.message; window.scrollTo({ top: 0, behavior: 'smooth' }) } finally { busy.value = false }
}
function later() {
  clearTimeout(again)
  again = setTimeout(async () => { try { devices.value = (await auth.api(`/api/mdm/profiles/${id.value}`)).devices } catch { /* beim naechsten Oeffnen */ } }, 4000)
}
async function copy() {
  try { router.push(`/mdm/policies/${(await auth.api(`/api/mdm/profiles/${id.value}/copy`, { method: 'POST' })).id}`) } catch (e) { error.value = e.message }
}
async function remove() {
  if (!sure.value) { sure.value = true; return }
  busy.value = true
  try { await auth.api(`/api/mdm/profiles/${id.value}`, { method: 'DELETE' }); saved.value = snapshot(); router.push('/mdm/policies') } catch (e) { error.value = e.message } finally { busy.value = false }
}
watch(q, v => {
  clearTimeout(delay)
  if (v.trim().length < 2) { hits.value = []; return }
  delay = setTimeout(async () => { try { hits.value = await auth.api(`/api/mdm/catalog/search?platform=${form.platform}&q=${encodeURIComponent(v.trim())}`) } catch (e) { error.value = e.message } }, 200)
})
watch(picker, async v => { if (v) { await nextTick(); searchBox.value?.focus() } })
watch(() => route.params.id, v => { if (route.name === 'MdmPolicy' && String(id.value) !== String(v)) { sure.value = false; notice.value = ''; load() } })
onBeforeRouteLeave(() => !dirty.value || window.confirm('Änderungen an der Richtlinie verwerfen?'))
const guard = e => { if (dirty.value) { e.preventDefault(); e.returnValue = '' } }
onMounted(() => { load(); window.addEventListener('beforeunload', guard) })
onBeforeUnmount(() => { window.removeEventListener('beforeunload', guard); clearTimeout(delay); clearTimeout(again) })
</script>

<style scoped>
.pe-gap { margin-bottom: 1rem; }
.pe-check { justify-content: flex-end; }
.pe-part { border-top: 1px solid var(--color-border); }
.pe-part summary { cursor: pointer; padding: .8rem 1.25rem; display: flex; flex-wrap: wrap; gap: .25rem .75rem; align-items: baseline; }
.pe-part summary > :last-child { margin-left: auto; }
.pe-body { padding: 0 1.25rem 1.25rem; }
.pe-vars { font-size: .8125rem; display: grid; grid-template-columns: repeat(auto-fill, minmax(18rem, 1fr)); gap: .25rem; margin-top: .5rem; }
.pe-pick { list-style: none; margin: 0 0 .5rem; padding: 0; }
.pe-pick button { width: 100%; text-align: left; padding: .5rem .6rem; border-radius: var(--radius-sm); }
.pe-pick button:hover:not(:disabled), .pe-pick button:focus-visible { background: var(--primary-soft); }
.pe-pick button:disabled { opacity: .5; }
.pe-text { display: block; }
</style>
