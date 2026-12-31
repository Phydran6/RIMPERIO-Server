<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.31.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Einem Vorgang live zusehen: Schritt, Fortschritt, Tempo und Protokoll.
                   Lädt nach, solange er läuft; rollt mit, bis man selbst nach oben blättert. Ist der
                   Server kurz weg (Update), bleibt alles stehen und es geht danach weiter.
     ============================================================================== -->
<template>
  <div class="live-log">
    <p v-if="gone" class="rmm-muted">Dieser Vorgang ist nicht mehr da. Fertige Vorgänge bleiben etwa eine Stunde stehen.</p>
    <template v-else>
      <template v-if="run">
        <div class="live-step" role="status">
          <span>{{ run.step || (run.open ? 'läuft' : '') }}</span>
          <span class="rmm-muted">{{ liveFacts(run) }}</span>
        </div>
        <div v-if="run.open && run.percent != null" class="rmm-bar" :title="run.percent + ' %'"><span :style="{ width: run.percent + '%' }"></span></div>
        <div v-if="run.open && run.item" class="live-item rmm-muted">
          <span class="live-item-name">{{ run.item.name }}</span>
          <span>{{ liveSize(run.item.done) }}<template v-if="run.item.size"> von {{ liveSize(run.item.size) }}</template></span>
        </div>
      </template>
      <div class="live-box-wrap">
        <div ref="box" class="live-box" :class="{ 'is-tall': tall }" tabindex="0" aria-label="Protokoll" @scroll="onScroll">
          <p v-if="!lines.length" class="rmm-muted">{{ run ? (run.open ? 'Noch keine Meldungen …' : 'Kein Protokoll.') : 'wird geladen …' }}</p>
          <div v-for="(l, i) in lines" :key="l.n ?? i" class="live-line" :class="'is-' + l.level"><time v-if="l.at">{{ clock(l.at) }}</time><span>{{ l.text }}</span></div>
        </div>
        <button v-if="!stick" type="button" class="btn btn-primary btn-sm live-down" @click="down">↓ Neueste</button>
      </div>
      <p v-if="lost" class="rmm-muted">Verbindung unterbrochen. Es geht von selbst weiter …</p>
    </template>
  </div>
</template>

<script setup>
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'
import { every } from '../utils/poll'
import { liveFacts, liveSize, mergeLines } from '../utils/live'
import { serverDate } from '../utils/time'

const props = defineProps({ id: { type: String, required: true }, tall: Boolean })
const emit = defineEmits(['run', 'gone'])
const auth = useAuthStore()

const run = ref(null)
const lines = ref([])
const gone = ref(false)
const lost = ref(false)
const stick = ref(true)
const box = ref(null)
let after = 0
let mark = ''
let skip = 0

const clock = at => serverDate(at)?.toLocaleTimeString('de-DE') || ''

async function load() {
  // Fertig: nur noch ab und zu nachsehen, ob es weitergeht (das Handy macht nach einer Pause weiter).
  if (gone.value || (run.value && !run.value.open && skip++ % 8)) return
  const id = props.id
  try {
    const found = await auth.api(`/api/live/${encodeURIComponent(id)}?after=${after}&mark=${mark}`)
    if (id !== props.id) return
    lost.value = false
    run.value = found.run
    after = found.after; mark = found.mark
    const next = mergeLines(lines.value, found)
    if (next !== lines.value) { lines.value = next; if (stick.value) { await nextTick(); down() } }
    emit('run', found.run)
  } catch (e) {
    if (id !== props.id) return
    if (e.status === 404) { gone.value = true; emit('gone', id) } else lost.value = true
  }
}
function down() {
  stick.value = true
  if (box.value) box.value.scrollTop = box.value.scrollHeight
}
function onScroll() {
  const b = box.value
  if (b) stick.value = b.scrollHeight - b.scrollTop - b.clientHeight < 40
}
watch(() => props.id, () => {
  run.value = null; lines.value = []; gone.value = lost.value = false; stick.value = true; after = 0; mark = ''; skip = 0
  load()
}, { immediate: true })
onBeforeUnmount(every(load, 1500))
</script>

<style scoped>
.live-log { display: grid; gap: .5rem; min-width: 0; }
.live-step { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .25rem 1rem; font-size: .875rem; overflow-wrap: anywhere; }
.live-item { display: flex; justify-content: space-between; gap: 1rem; font-size: .78rem; }
.live-item-name { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.live-box-wrap { position: relative; min-width: 0; }
.live-box { background: var(--color-bg); border: 1px solid var(--color-border); border-radius: var(--radius-sm); padding: .6rem .75rem; height: 16rem; overflow: auto;
  font-family: ui-monospace, Consolas, monospace; font-size: .78rem; line-height: 1.5; }
.live-box.is-tall { height: min(65vh, 44rem); }
.live-line { display: flex; gap: .75rem; white-space: pre-wrap; overflow-wrap: anywhere; }
.live-line time { color: var(--color-text-muted); flex: none; }
.live-line.is-success { color: var(--color-success); }
.live-line.is-warning { color: var(--color-warning); }
.live-line.is-error { color: var(--color-danger); }
.live-line.is-output { color: var(--color-text-secondary); }
.live-down { position: absolute; right: 1rem; bottom: .75rem; }
</style>
