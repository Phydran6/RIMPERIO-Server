<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.07.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - FRITZ!Box: alle Funktionen, die die Box ueber TR-064
                   anbietet - aus ihrer eigenen Beschreibung, mit Formular
     ============================================================================== -->
<template>
  <div class="fz-stack">
    <p class="rmm-note">Alles, was die Box über TR-064 anbietet – so, wie sie es selbst beschreibt (je nach Modell und FRITZ!OS
      mehrere hundert Funktionen). <strong>Lesen</strong> ändert nichts; alles andere fragt vorher nach und steht im Systemtagebuch.
      Für Einstellungen ohne TR-064: <button class="btn btn-secondary btn-sm" @click="$emit('open-web')">Oberfläche der Box öffnen</button></p>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <div class="fz-cols">
      <section class="card fz-nav">
        <div class="card-header fz-head">
          <input v-model="q" class="input" placeholder="Dienst oder Funktion suchen …" />
          <button class="btn btn-ghost btn-sm" :disabled="busy" title="Beschreibung neu von der Box holen" @click="load(true)"><AppIcon name="refresh" :size="15" /></button>
        </div>
        <div class="card-body fz-tree">
          <p v-if="busy && !services.length" class="rmm-muted">Lade die Beschreibung der Box …</p>
          <label class="pol-check"><input v-model="onlyRead" type="checkbox" /> nur lesende Funktionen</label>
          <details v-for="s in filtered" :key="s.service" :open="!!q">
            <summary><strong>{{ s.name }}</strong><span class="rmm-muted"> :{{ s.version }} · {{ s.actions.length }}</span></summary>
            <p v-if="s.error" class="rmm-muted">{{ s.error }}</p>
            <button v-for="a in s.actions" :key="a.name" class="fz-act" :class="{ 'is-active': sel && sel.service === s.service && sel.action.name === a.name }"
                    @click="pick(s, a)">
              <span class="fz-dot" :class="a.readonly ? 'is-read' : 'is-write'" />{{ a.name }}
            </button>
          </details>
        </div>
      </section>

      <section class="card fz-main">
        <div v-if="!sel" class="card-body rmm-muted">Links eine Funktion wählen.</div>
        <template v-else>
          <div class="card-header">
            <h2 class="card-title">{{ sel.name }} · {{ sel.action.name }}
              <span class="badge" :class="sel.action.readonly ? 'badge-neutral' : 'badge-warning'">{{ sel.action.readonly ? 'liest' : 'ändert' }}</span></h2>
          </div>
          <div class="card-body text-sm">
            <p class="rmm-muted rmm-code">{{ sel.service }}</p>
            <div v-if="sel.action.in.length" class="rmm-form">
              <label v-for="arg in sel.action.in" :key="arg.name">{{ arg.name }} <span class="rmm-muted">({{ arg.type }})</span>
                <select v-if="arg.allowed.length" v-model="args[arg.name]" class="select">
                  <option v-for="v in arg.allowed" :key="v" :value="v">{{ v }}</option>
                </select>
                <select v-else-if="arg.type === 'boolean'" v-model="args[arg.name]" class="select">
                  <option value="1">1 (ja)</option><option value="0">0 (nein)</option>
                </select>
                <input v-else v-model="args[arg.name]" class="input" :type="/^(ui|i)\d$/.test(arg.type) ? 'number' : 'text'" autocomplete="off" />
              </label>
            </div>
            <p v-else class="rmm-muted">Keine Angaben nötig.</p>
            <div class="rmm-actions" style="margin-top:.75rem">
              <button class="btn btn-sm" :class="sel.action.readonly ? 'btn-primary' : 'btn-danger'" :disabled="busy" @click="run">
                {{ busy ? 'Läuft …' : (sel.action.readonly ? 'Lesen' : 'Ausführen') }}</button>
            </div>
            <p v-if="runError" class="rmm-note is-error">{{ runError }}</p>
            <div v-if="result" class="fz-result">
              <h3 class="fz-h3">Antwort der Box</h3>
              <p v-if="!Object.keys(result).length" class="rmm-muted">Ausgeführt – keine Rückgabewerte.</p>
              <dl v-else class="fz-kv">
                <template v-for="(v, k) in result" :key="k">
                  <dt>{{ k }}</dt>
                  <dd><pre v-if="String(v).length > 80 || String(v).includes('\n')" class="rmm-pre">{{ v }}</pre><span v-else class="rmm-code">{{ v }}</span></dd>
                </template>
              </dl>
            </div>
          </div>
        </template>
      </section>
    </div>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'

const props = defineProps({ box: { type: Object, required: true } })
defineEmits(['open-web'])
const auth = useAuthStore()
const services = ref([])
const q = ref('')
const onlyRead = ref(false)
const busy = ref(false)
const error = ref('')
const sel = ref(null)
const args = ref({})
const result = ref(null)
const runError = ref('')

const filtered = computed(() => {
  const needle = q.value.trim().toLowerCase()
  return services.value.map(s => {
    let actions = onlyRead.value ? s.actions.filter(a => a.readonly) : s.actions
    if (needle && !s.name.toLowerCase().includes(needle)) actions = actions.filter(a => a.name.toLowerCase().includes(needle))
    return { ...s, actions }
  }).filter(s => s.actions.length || (!needle && s.error))
})

async function load(fresh = false) {
  busy.value = true; error.value = ''
  try { services.value = await auth.api(`/api/fritzbox/${props.box.id}/tr064${fresh ? '?fresh=true' : ''}`) } catch (e) { error.value = e.message } finally { busy.value = false }
}
function pick(s, a) {
  sel.value = { service: s.service, name: s.name, action: a }
  args.value = Object.fromEntries(a.in.map(x => [x.name, x.allowed.length ? (x.default || x.allowed[0]) : (x.default || '')]))
  result.value = null; runError.value = ''
}
async function run() {
  const s = sel.value
  if (!s.action.readonly && !window.confirm(`${s.name} · ${s.action.name} auf „${props.box.name}“ ausführen? Das ändert etwas an der Box.`)) return
  busy.value = true; runError.value = ''; result.value = null
  try {
    const r = await auth.api(`/api/fritzbox/${props.box.id}/tr064`, { method: 'POST',
      body: { service: s.service, action: s.action.name, args: args.value, confirm: !s.action.readonly } })
    result.value = r.result
  } catch (e) { runError.value = e.message } finally { busy.value = false }
}
onMounted(() => load())
</script>

<style scoped>
.fz-stack { display: flex; flex-direction: column; gap: .75rem; }
.fz-head { display: flex; gap: .5rem; align-items: center; }
.fz-cols { display: grid; grid-template-columns: minmax(16rem, 22rem) 1fr; gap: .75rem; align-items: start; }
@media (max-width: 860px) { .fz-cols { grid-template-columns: 1fr; } }
.fz-tree { max-height: 70vh; overflow: auto; font-size: .85rem; display: flex; flex-direction: column; gap: .25rem; }
.fz-tree summary { cursor: pointer; padding: .2rem 0; }
.fz-act { display: flex; align-items: center; gap: .4rem; width: 100%; text-align: left; background: none; border: 0; padding: .2rem .4rem;
  border-radius: var(--radius-sm); cursor: pointer; color: inherit; font-family: ui-monospace, Consolas, monospace; font-size: .78rem; }
.fz-act:hover, .fz-act.is-active { background: var(--color-surface); }
.fz-act.is-active { color: var(--color-primary); }
.fz-dot { width: .45rem; height: .45rem; border-radius: 50%; flex: none; }
.fz-dot.is-read { background: var(--color-text-muted); }
.fz-dot.is-write { background: var(--color-warning); }
.fz-h3 { font-size: .85rem; font-weight: 600; margin: 1rem 0 .4rem; }
.fz-kv { display: grid; grid-template-columns: minmax(10rem, max-content) 1fr; gap: .3rem 1rem; margin: 0; }
.fz-kv dt { color: var(--color-text-muted); font-family: ui-monospace, Consolas, monospace; font-size: .78rem; }
.fz-kv dd { margin: 0; overflow-wrap: anywhere; }
.pol-check { display: flex; align-items: center; gap: .5rem; font-size: .8rem; margin-bottom: .25rem; }
</style>
