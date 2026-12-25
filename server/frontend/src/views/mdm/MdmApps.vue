<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.15.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Apps: App Store, eigene Apps, Lizenzen, Konfiguration, Zuweisung.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div><h1 class="page-title">Apps</h1><p class="page-subtitle">Apps aus App Store und Google Play und eigene Apps verteilen, vorkonfigurieren und wieder entfernen.</p></div>
      <div v-if="auth.isAdmin" class="rmm-actions"><button class="btn btn-primary btn-sm" @click="search = true"><AppIcon name="plus" :size="16" /> Aus dem App Store</button><button class="btn btn-primary btn-sm" @click="play = { link: '', name: '' }; problem = ''"><AppIcon name="plus" :size="16" /> Aus Google Play</button>
        <label class="btn btn-secondary btn-sm">{{ percent === null ? 'Eigene App (.ipa, .apk)' : `Lade hoch … ${percent} %` }}<input type="file" class="sr-only" accept=".ipa,.apk" :disabled="percent !== null" @change="upload($event)" /></label></div>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <div class="card"><div class="rmm-table-wrap"><table class="table">
      <thead><tr><th>App</th><th>System</th><th>Version</th><th>Gilt für</th><th>Auf den Geräten</th><th>Lizenzen</th></tr></thead>
      <tbody><tr v-for="a in rows" :key="a.id"><td><div class="ap-app"><span class="ap-tile" aria-hidden="true">{{ a.name.slice(0, 1) }}</span>
          <div><button class="ap-link" @click="show(a.id)">{{ a.name }}</button><div class="rmm-muted">{{ a.kind === 'store' ? a.publisher || a.identifier : 'eigene App' }}</div></div></div></td>
        <td>{{ SYSTEM[a.platform] }}</td><td>{{ a.version || '–' }}</td><td>{{ assignText(a.assignments) }}</td>
        <td><span v-for="(n, s) in a.state" :key="s" class="badge" :class="badge(STATE, s)[0]">{{ n }} {{ badge(STATE, s)[1] }}</span></td>
        <td>{{ a.licenses.total !== undefined ? `${a.licenses.available} von ${a.licenses.total} frei` : '–' }}</td></tr></tbody></table></div>
      <div v-if="loaded && !rows.length" class="empty-state"><p class="empty-state-title">Noch keine Apps im Katalog.</p><p class="rmm-muted">Ohne Lizenzen aus Apple Business fragt das Gerät bei Store-Apps nach dem Apple-Account der Person.</p></div></div>

    <div v-if="search" class="modal-backdrop" @click.self="search = false">
      <div class="modal max-w-2xl" role="dialog" aria-modal="true" aria-label="App Store durchsuchen">
        <div class="card-header"><h2 class="card-title">App Store durchsuchen</h2><button class="btn-icon" aria-label="Schließen" @click="search = false"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body space-y-3 text-sm overflow-y-auto">
          <form class="rmm-actions" @submit.prevent="find"><input v-model="q" class="input ap-q" placeholder="Name oder Link aus dem App Store" aria-label="App suchen" />
            <select v-model="country" class="select ap-land" aria-label="Land"><option value="de">Deutschland</option><option value="at">Österreich</option><option value="ch">Schweiz</option><option value="us">USA</option></select>
            <button class="btn btn-primary btn-sm" :disabled="busy || q.trim().length < 2">{{ busy ? 'Suche …' : 'Suchen' }}</button></form>
          <p v-if="problem" class="rmm-note is-error">{{ problem }}</p>
          <ul class="ap-hits"><li v-for="h in hits" :key="h.store_id"><span class="ap-tile" aria-hidden="true">{{ h.name.slice(0, 1) }}</span>
            <div><strong>{{ h.name }}</strong><div class="rmm-muted">{{ h.publisher }} · {{ h.free ? 'kostenlos' : h.price }} · ab {{ h.min_os }}</div></div>
            <button class="btn btn-secondary btn-sm" :disabled="busy || rows.some(r => r.identifier === h.identifier)" @click="take(h)">{{ rows.some(r => r.identifier === h.identifier) ? 'schon da' : 'Aufnehmen' }}</button></li></ul>
        </div>
      </div>
    </div>

    <div v-if="play" class="modal-backdrop" @click.self="play = null">
      <form class="modal max-w-lg" role="dialog" aria-modal="true" aria-label="App aus Google Play" @submit.prevent="takePlay">
        <div class="card-header"><h2 class="card-title">App aus Google Play</h2><button type="button" class="btn-icon" aria-label="Schließen" @click="play = null"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body space-y-3 text-sm">
          <label class="label" for="ap-link">Link oder Paketname *</label><input id="ap-link" v-model="play.link" class="input" required placeholder="https://play.google.com/store/apps/details?id=…" />
          <label class="label" for="ap-name">Name *</label><input id="ap-name" v-model="play.name" class="input" required maxlength="128" placeholder="Firefox" />
          <p class="rmm-muted">Das Gerät bittet die Person, die App einmal im Play Store zu installieren – still geht das nur bei eigenen Apps (.apk). Vorgaben und Sperren gelten auch für Play-Apps.</p>
          <p v-if="problem" class="rmm-note is-error">{{ problem }}</p>
          <button class="btn btn-primary btn-sm" :disabled="busy">Aufnehmen</button>
        </div>
      </form>
    </div>

    <div v-if="app" class="modal-backdrop" @click.self="app = null">
      <div class="modal max-w-3xl" role="dialog" aria-modal="true" :aria-label="app.name">
        <div class="card-header"><h2 class="card-title">{{ app.name }}</h2><button class="btn-icon" aria-label="Schließen" @click="app = null"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body space-y-3 text-sm overflow-y-auto">
          <p class="rmm-muted">{{ app.identifier }}<template v-if="app.version"> · Version {{ app.version }}</template><template v-if="app.file.min_os"> · ab {{ app.platform === 'android' ? 'Android' : 'iOS' }} {{ app.file.min_os }}</template><template v-if="app.file.size"> · {{ kb(app.file.size) }}</template><template v-if="app.file.expires"> · Signatur bis {{ day(app.file.expires) }}</template></p>
          <p v-for="w in app.file.warnings || []" :key="w" class="rmm-note is-warning">{{ w }}</p>
          <label v-if="app.kind === 'enterprise' && auth.isAdmin" class="btn btn-secondary btn-sm">{{ percent === null ? 'Neue Fassung hochladen' : `Lade hoch … ${percent} %` }}<input type="file" class="sr-only" :accept="app.platform === 'android' ? '.apk' : '.ipa'" :disabled="percent !== null" @change="upload($event, app.id)" /></label>
          <h3 class="label">Gilt für</h3>
          <MdmAssign v-model="app.assignments" kind="app" :object-id="app.id" @saved="load" />
          <h3 class="label">Verhalten</h3>
          <div class="ap-opts"><label v-for="o in OPTIONS.filter(x => !x.only || x.only === app.platform)" :key="o.key"><input v-model="app.options[o.key]" type="checkbox" :disabled="!auth.isAdmin" /> {{ o.label }}</label></div>
          <h3 class="label">Konfiguration</h3>
          <p class="rmm-muted">Viele Firmen-Apps lesen ihre Einstellungen von hier (Serveradresse, Anmeldename). Welche Schlüssel es gibt, sagt der Hersteller. Platzhalter wie <code v-pre>{{user.email}}</code> sind erlaubt.</p>
          <div v-for="(c, i) in config" :key="i" class="rmm-actions"><input v-model="c.key" class="input ap-key" placeholder="Schlüssel" aria-label="Schlüssel" :disabled="!auth.isAdmin" />
            <select v-model="c.type" class="select ap-land" aria-label="Art" :disabled="!auth.isAdmin" @change="c.value = c.type === 'boolean' ? true : ''"><option value="string">Text</option><option value="secret">geheim</option><option value="number">Zahl</option><option value="boolean">Ja/Nein</option><option value="json">JSON</option></select>
            <select v-if="c.type === 'boolean'" v-model="c.value" class="select ap-land" aria-label="Wert"><option :value="true">Ja</option><option :value="false">Nein</option></select>
            <template v-else-if="c.type === 'secret' && c.kept"><span class="badge badge-success">hinterlegt</span><button class="btn btn-ghost btn-sm" @click="c.kept = null">Ändern</button></template>
            <input v-else v-model="c.value" class="input ap-q" :type="c.type === 'secret' ? 'password' : 'text'" autocomplete="new-password" placeholder="Wert" aria-label="Wert" :disabled="!auth.isAdmin" />
            <button v-if="auth.isAdmin" class="btn-icon" aria-label="Zeile entfernen" @click="config.splice(i, 1)"><AppIcon name="close" :size="16" /></button></div>
          <button v-if="auth.isAdmin" class="btn btn-ghost btn-sm" @click="config.push({ key: '', type: 'string', value: '' })">Zeile hinzufügen</button>
          <p v-if="problem" class="rmm-note is-error">{{ problem }}</p>
          <div v-if="auth.isAdmin" class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy" @click="save">Verhalten und Konfiguration speichern</button>
            <button class="btn btn-ghost btn-sm" :disabled="busy" @click="remove">{{ sure ? 'Wirklich aus dem Katalog nehmen? Auf den Geräten bleibt sie.' : 'Aus dem Katalog nehmen' }}</button></div>
          <template v-if="app.devices.length"><h3 class="label">Auf den Geräten</h3>
            <div class="rmm-table-wrap"><table class="table"><tbody><tr v-for="x in app.devices" :key="x.id"><td><router-link :to="`/mdm/devices/${x.id}`">{{ x.name }}</router-link></td><td>{{ x.version }}</td><td><span class="badge" :class="badge(STATE, x.status)[0]">{{ badge(STATE, x.status)[1] }}</span> <span class="is-bad">{{ x.error }}</span></td></tr></tbody></table></div></template>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../../components/AppIcon.vue'
import MdmAssign from '../../components/mdm/MdmAssign.vue'
import { assignText, badge, day, kb, sendFile, STATE, SYSTEM } from '../../utils/mdm'

const OPTIONS = [
  { key: 'remove_on_unenroll', label: 'Beim Ende der Verwaltung entfernen' }, { key: 'no_backup', label: 'Daten der App nicht in iCloud sichern', only: 'apple' },
  { key: 'take_over', label: 'Schon vorhandene App übernehmen', only: 'apple' }, { key: 'auto_update', label: 'Von selbst aktualisieren', only: 'apple' },
]
const auth = useAuthStore()
const route = useRoute()
const rows = ref([])
const loaded = ref(false)
const search = ref(false)
const play = ref(null)
const q = ref('')
const country = ref('de')
const hits = ref([])
const app = ref(null)
const config = ref([])
const percent = ref(null)
const busy = ref(false)
const sure = ref(false)
const error = ref('')
const problem = ref('')
const notice = ref('')

async function load() {
  try { rows.value = await auth.api('/api/mdm/apps') } catch (e) { error.value = e.message } finally { loaded.value = true }
}
function set(a) {
  app.value = a; sure.value = false; problem.value = ''
  config.value = Object.entries(a.config || {}).map(([key, v]) => {
    if (v && typeof v === 'object' && '$secret' in v) return { key, type: 'secret', value: '', kept: v }
    if (typeof v === 'boolean') return { key, type: 'boolean', value: v }
    if (typeof v === 'number') return { key, type: 'number', value: String(v) }
    if (typeof v === 'string') return { key, type: 'string', value: v }
    return { key, type: 'json', value: JSON.stringify(v) }
  })
}
async function show(id) {
  try { set(await auth.api(`/api/mdm/apps/${id}`)) } catch (e) { error.value = e.message }
}
async function find() {
  busy.value = true; problem.value = ''
  try { hits.value = await auth.api(`/api/mdm/apps/search?q=${encodeURIComponent(q.value.trim())}&country=${country.value}`); if (!hits.value.length) problem.value = 'Nichts gefunden.' } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function take(h) {
  busy.value = true; problem.value = ''
  try { const a = await auth.api('/api/mdm/apps', { method: 'POST', body: { store_id: h.store_id, country: country.value, options: { remove_on_unenroll: true } } }); search.value = false; await load(); set(a) } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function takePlay() {
  busy.value = true; problem.value = ''
  try {
    const a = await auth.api('/api/mdm/apps', { method: 'POST', body: { platform: 'android', store_id: play.value.link.trim(), name: play.value.name.trim(), options: { remove_on_unenroll: true } } })
    play.value = null; await load(); set(a)
  } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function upload(event, id) {
  const file = event.target.files?.[0]
  event.target.value = ''
  if (!file) return
  percent.value = 0; error.value = ''; problem.value = ''
  try {
    const a = await sendFile(auth, `/api/mdm/apps/upload?filename=${encodeURIComponent(file.name)}${id ? `&app_id=${id}` : ''}`, file, p => { percent.value = p })
    notice.value = `${a.name} ${a.version} ist hochgeladen.`
    await load(); set(a)
  } catch (e) { if (id) problem.value = e.message; else error.value = e.message } finally { percent.value = null }
}
async function save() {
  busy.value = true; problem.value = ''
  try {
    const out = {}
    for (const c of config.value) {
      const key = c.key.trim()
      if (!key) continue
      if (c.type === 'secret') out[key] = c.kept || { $plain: c.value }
      else if (c.type === 'number') { if (c.value === '' || isNaN(Number(c.value))) throw new Error(`${key}: bitte eine Zahl eingeben.`); out[key] = Number(c.value) } else if (c.type === 'json') { try { out[key] = JSON.parse(c.value) } catch { throw new Error(`${key}: das ist kein gültiges JSON.`) } } else out[key] = c.value
    }
    set(await auth.api(`/api/mdm/apps/${app.value.id}`, { method: 'PUT', body: { config: out, options: app.value.options } }))
    app.value = null; notice.value = 'Gespeichert – die Geräte werden abgeglichen.'
    await load()
  } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function remove() {
  if (!sure.value) { sure.value = true; return }
  busy.value = true
  try { await auth.api(`/api/mdm/apps/${app.value.id}`, { method: 'DELETE' }); app.value = null; await load() } catch (e) { problem.value = e.message } finally { busy.value = false }
}
onMounted(() => { load(); if (route.query.open) show(route.query.open) })
</script>

<style scoped>
.ap-app { display: flex; gap: .6rem; align-items: center; }
.ap-tile { flex: none; width: 2.25rem; height: 2.25rem; border-radius: 8px; display: grid; place-items: center; font-weight: 700; background: var(--primary-soft); color: var(--color-primary); }
.ap-link { font-weight: 600; color: var(--color-primary); text-align: left; }
.ap-hits { list-style: none; margin: 0; padding: 0; }
.ap-hits li { display: flex; gap: .75rem; align-items: center; padding: .5rem 0; border-top: 1px solid var(--color-border); }
.ap-hits li > div { flex: 1; }
.ap-q { flex: 1 1 14rem; width: auto; }
.ap-key { width: 13rem; }
.ap-land { width: auto; }
.ap-opts { display: grid; gap: .35rem; }
</style>
