<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.06.40.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: gesicherte Bilder, Videos und andere Dateien eines Geraets ansehen, Geloeschtes aufs Geraet zurueckholen.
     ============================================================================== -->
<template>
  <section class="card">
    <div class="card-header"><h2 class="card-title">{{ data?.all ? 'Bilder und Dateien' : 'Bilder und Videos' }}</h2>
      <div v-if="data && (data.present || data.deleted)" class="rmm-actions" role="group" aria-label="Am Gerät gelöscht oder noch da?">
        <button class="btn btn-sm" :class="deleted ? 'btn-primary' : 'btn-secondary'" :aria-pressed="deleted" @click="show(true)">Am Gerät gelöscht ({{ data.deleted }})</button>
        <button class="btn btn-sm" :class="deleted ? 'btn-secondary' : 'btn-primary'" :aria-pressed="!deleted" @click="show(false)">Auf dem Gerät ({{ data.present }})</button></div></div>
    <div v-if="data" class="card-body text-sm space-y-3">
      <p v-if="data.problem" class="rmm-note is-warning">{{ data.problem }}</p>
      <p v-if="!data.active" class="rmm-note is-info">Bilder und Dateien werden nicht gesichert. Einschalten unter <router-link to="/mdm/setup">Einrichtung → Sicherungen</router-link>.</p>
      <p v-if="data.active || data.used" class="rmm-muted">Belegt {{ kb(data.used) }} von {{ data.quota_gb }} GB. Was am Gerät gelöscht wird, bleibt hier noch {{ data.days }} Tage.</p>
      <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
      <template v-if="data.present || data.deleted">
        <div class="rmm-actions"><select v-model="what" class="select mm-target" aria-label="Welche Dateien?" @change="pick"><option value="">Alles</option><option value="media">Bilder und Videos</option><option value="files">Andere Dateien</option></select>
          <input v-model="q" class="input mm-search" type="search" placeholder="Name oder Ordner suchen" aria-label="Name oder Ordner suchen" @input="search" />
          <template v-if="picked.size"><span>{{ picked.size }} ausgewählt</span>
            <select v-if="targets.length > 1" v-model="target" class="select mm-target" aria-label="Auf welches Gerät?"><option v-for="t in targets" :key="t.device_id" :value="t.device_id">{{ t.device_id === id ? 'auf dieses Gerät' : `auf ${t.name}` }}</option></select>
            <button class="btn btn-primary btn-sm" :disabled="busy" @click="restore">Aufs Gerät zurückholen</button>
            <button class="btn btn-ghost btn-sm" :disabled="busy" @click="remove">{{ sure ? 'Wirklich endgültig löschen?' : 'Vom Server löschen' }}</button></template></div>
        <ul class="mm-grid"><li v-for="m in data.rows" :key="m.id" class="mm-item" :class="{ 'is-on': picked.has(m.id) }">
          <label><input type="checkbox" :checked="picked.has(m.id)" @change="toggle(m.id)" />
            <img v-if="thumbs[m.id]" :src="thumbs[m.id]" alt="" /><span v-else class="mm-none">{{ KIND[m.kind] || 'Datei' }}</span>
            <strong :title="m.path">{{ m.name }}</strong>
            <span class="rmm-muted">{{ m.folder }} · {{ kb(m.size) }}</span>
            <span class="rmm-muted">{{ m.deleted_at ? `${m.replaced ? 'ersetzt' : 'gelöscht'} ${fmtAgo(m.deleted_at)}` : m.modified ? fmtTime(new Date(m.modified).toISOString()) : '' }}</span></label>
          <button class="btn btn-ghost btn-sm" @click="download(m)">Herunterladen</button></li></ul>
        <p v-if="!data.rows.length" class="rmm-muted">{{ q || what ? 'Nichts passt.' : deleted ? 'Nichts gelöscht.' : 'Noch nichts gesichert.' }}</p>
        <div v-if="data.total > SIZE" class="rmm-actions"><button class="btn btn-secondary btn-sm" :disabled="!page" @click="go(page - 1)">Zurück</button>
          <span>Seite {{ page + 1 }} von {{ Math.ceil(data.total / SIZE) }}</span><button class="btn btn-secondary btn-sm" :disabled="(page + 1) * SIZE >= data.total" @click="go(page + 1)">Weiter</button></div>
        <p v-if="!data.active"><button class="btn btn-ghost btn-sm" :disabled="busy" @click="clear">{{ sureAll ? 'Wirklich alle Bilder und Dateien dieses Geräts vom Server löschen?' : 'Alle Bilder und Dateien vom Server löschen' }}</button></p>
      </template>
    </div>
    <p v-else-if="error" class="rmm-note is-error">{{ error }}</p>
  </section>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtAgo, fmtTime } from '../../utils/rmm'
import { kb } from '../../utils/mdm'

const SIZE = 60
const KIND = { image: 'Bild ohne Vorschau', video: 'Video', audio: 'Ton' }
const props = defineProps({ id: { type: Number, required: true } })
const auth = useAuthStore()
const base = `/api/mdm/devices/${props.id}/media`
const data = ref(null)
const deleted = ref(true)
const page = ref(0)
const q = ref('')
const what = ref('')
const picked = ref(new Set())
const targets = ref([])
const target = ref(props.id)
const thumbs = ref({})
const busy = ref(false)
const sure = ref(false)
const sureAll = ref(false)
const error = ref('')
const notice = ref('')
let wait, round = 0

const fetchBlob = path => fetch(path, { headers: { Authorization: `Bearer ${auth.token}` } })
function forget() { Object.values(thumbs.value).forEach(URL.revokeObjectURL); thumbs.value = {} }
async function load() {
  const mine = ++round
  try {
    const found = await auth.api(`${base}?${new URLSearchParams({ deleted: deleted.value, what: what.value, q: q.value, limit: SIZE, offset: page.value * SIZE })}`)
    if (mine !== round) return
    data.value = found; error.value = ''; forget()
    // Wenige zugleich: Die Vorschau rechnet der Server aus dem Original.
    const todo = found.rows.filter(m => m.preview)
    await Promise.all([1, 2, 3, 4].map(async () => {
      for (let m = todo.shift(); m && mine === round; m = todo.shift()) {
        const res = await fetchBlob(`/api/mdm/media/${m.id}/thumb`).catch(() => null)
        if (res?.status === 200) { const url = URL.createObjectURL(await res.blob()); if (mine === round) thumbs.value[m.id] = url; else URL.revokeObjectURL(url) }
      }
    }))
  } catch (e) { if (mine === round) error.value = e.message }
}
function reset() { page.value = 0; picked.value = new Set(); sure.value = false }
function show(value) { deleted.value = value; reset(); load() }
function pick() { reset(); load() }
function search() { clearTimeout(wait); wait = setTimeout(() => { reset(); load() }, 300) }
function go(to) { page.value = to; load() }
function toggle(id) { const next = new Set(picked.value); if (!next.delete(id)) next.add(id); picked.value = next; sure.value = false }
async function act(work, text) {
  busy.value = true; error.value = ''; notice.value = ''
  try { await work(); notice.value = text; reset(); await load() } catch (e) { error.value = e.message } finally { busy.value = false }
}
const restore = () => act(() => auth.api(`${base}/restore`, { method: 'POST', body: { ids: [...picked.value], device_id: target.value } }), 'Das Gerät holt die Dateien jetzt. Das Ergebnis steht unter Verlauf.')
function remove() {
  if (!sure.value) { sure.value = true; return }
  act(() => auth.api(`${base}/delete`, { method: 'POST', body: { ids: [...picked.value] } }), 'Vom Server gelöscht.')
}
function clear() {
  if (!sureAll.value) { sureAll.value = true; return }
  sureAll.value = false
  act(() => auth.api(base, { method: 'DELETE' }), 'Alle Bilder und Dateien dieses Geräts sind vom Server gelöscht.')
}
async function download(m) {
  try {
    const res = await fetchBlob(`/api/mdm/media/${m.id}/file`)
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `HTTP ${res.status}`)
    const url = URL.createObjectURL(await res.blob())
    const a = document.createElement('a'); a.href = url; a.download = m.name; a.click()
    setTimeout(() => URL.revokeObjectURL(url), 5000)
  } catch (e) { error.value = e.message }
}
onMounted(async () => {
  load()
  try { targets.value = (await auth.api('/api/mdm/backups')).devices.filter(d => d.active && d.ready && d.enrolled) } catch { targets.value = [] }
})
onBeforeUnmount(() => { round++; clearTimeout(wait); forget() })
</script>

<style scoped>
.mm-search { width: 18rem; max-width: 100%; }
.mm-target { width: auto; }
.mm-grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fill, minmax(10rem, 1fr)); list-style: none; padding: 0; margin: 0; }
.mm-item { border: 1px solid var(--color-border); border-radius: 8px; padding: .5rem; min-width: 0; }
.mm-item.is-on { border-color: var(--color-primary); }
.mm-item label { display: grid; gap: .2rem; cursor: pointer; }
.mm-item strong, .mm-item span { overflow-wrap: anywhere; }
.mm-item img, .mm-none { width: 100%; height: 8rem; border-radius: 6px; }
.mm-item img { object-fit: cover; }
.mm-none { display: grid; place-items: center; color: var(--color-text-muted); border: 1px dashed var(--color-border); }
</style>
