<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Alarmliste mit Quittieren (einzeln, mehrere, Notiz),
                   Zurücknehmen und Schließen. Für die Alarmseite und je Rechner.
     ============================================================================== -->
<template>
  <div>
    <div class="al-toolbar">
      <div class="al-states">
        <button v-for="s in STATES" :key="s.key" class="btn btn-sm"
                :class="state === s.key ? 'btn-primary' : 'btn-secondary'" @click="setState(s.key)">
          {{ s.label }}
        </button>
      </div>
      <select v-model="category" class="input al-cat" @change="load">
        <option value="">Alle Arten</option>
        <option v-for="(label, key) in CATEGORY_LABEL" :key="key" :value="key">{{ label }}</option>
      </select>
      <div class="al-bulk">
        <input v-model="note" class="input" maxlength="512" placeholder="Notiz zum Quittieren (optional)" />
        <button class="btn btn-secondary btn-sm" :disabled="!selected.length || busy" @click="ackSelected">
          Ausgewählte quittieren ({{ selected.length }})
        </button>
        <button class="btn btn-secondary btn-sm" :disabled="!unackedCount || busy" @click="ackAll">
          Alle offenen quittieren
        </button>
      </div>
    </div>

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <div class="rmm-table-wrap">
      <table class="table">
        <thead>
          <tr>
            <th class="al-check"><input type="checkbox" :checked="allSelected" @change="toggleAll" /></th>
            <th>Schwere</th>
            <th v-if="!agentUid">System</th>
            <th>Art</th>
            <th>Meldung</th>
            <th>Seit</th>
            <th>Status</th>
            <th></th>
          </tr>
        </thead>
        <tbody>
          <tr v-if="!alerts.length">
            <td :colspan="agentUid ? 7 : 8" class="rmm-muted">{{ emptyText }}</td>
          </tr>
          <tr v-for="a in alerts" :key="a.id" :class="{ 'al-done': !a.active }">
            <td class="al-check"><input v-model="selected" type="checkbox" :value="a.id" :disabled="a.acknowledged" /></td>
            <td><span class="badge" :class="STATUS_BADGE[a.severity]">{{ STATUS_LABEL[a.severity] || a.severity }}</span></td>
            <td v-if="!agentUid">
              <router-link v-if="a.agent_uid" :to="`/rmm/agents/${a.agent_uid}`">{{ a.hostname || '–' }}</router-link>
              <router-link v-else-if="a.detail && a.detail.link" :to="a.detail.link">{{ a.hostname || '–' }}</router-link>
              <span v-else>{{ a.hostname || '–' }}</span>
            </td>
            <td><span class="badge badge-neutral">{{ CATEGORY_LABEL[a.category] || a.category }}</span></td>
            <td class="al-msg">
              {{ a.message }}
              <div v-if="a.ack_note" class="rmm-muted">Notiz: {{ a.ack_note }}</div>
            </td>
            <td :title="fmtTime(a.created_at)">
              {{ fmtAgo(a.created_at) }}
              <div v-if="a.updated_at && a.updated_at !== a.created_at" class="rmm-muted" :title="fmtTime(a.updated_at)">geändert {{ fmtAgo(a.updated_at) }}</div>
            </td>
            <td class="al-status">
              <span v-if="a.active" class="badge" :class="a.acknowledged ? 'badge-primary' : 'badge-danger'">
                {{ a.acknowledged ? 'quittiert' : 'offen' }}
              </span>
              <span v-else class="badge badge-success">erledigt</span>
              <div v-if="a.acknowledged" class="rmm-muted" :title="fmtTime(a.acknowledged_at)">
                von {{ a.acknowledged_by }} · {{ fmtAgo(a.acknowledged_at) }}
              </div>
              <div v-if="!a.active" class="rmm-muted">
                {{ a.resolved_by ? `geschlossen von ${a.resolved_by}` : 'von selbst behoben' }} · {{ fmtTime(a.resolved_at) }}
              </div>
              <div v-if="!a.active && !a.acknowledged && a.severity === 'critical'" class="al-hint">
                War kritisch – bitte quittieren
              </div>
            </td>
            <td class="al-actions">
              <button v-if="!a.acknowledged" class="btn btn-primary btn-sm" :disabled="busy" @click="ack(a)">Quittieren</button>
              <button v-else-if="a.active" class="btn btn-secondary btn-sm" :disabled="busy" title="Quittung zurücknehmen" @click="unack(a)">Zurücknehmen</button>
              <button v-if="a.active && auth.isAdmin" class="btn btn-secondary btn-sm" :disabled="busy"
                      :title="closeTitle(a)" @click="close(a)">Schließen</button>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'
import { fmtAgo, fmtTime, STATUS_BADGE, STATUS_LABEL } from '../utils/rmm'
import { every } from '../utils/poll'

const props = defineProps({
  agentUid: { type: String, default: '' },
  initialState: { type: String, default: 'open' },
})
const emit = defineEmits(['changed'])

const auth = useAuthStore()
const STATES = [
  { key: 'open', label: 'Offen' },
  { key: 'unacknowledged', label: 'Nicht quittiert' },
  { key: 'acknowledged', label: 'Quittiert' },
  { key: 'resolved', label: 'Erledigt' },
  { key: 'all', label: 'Alle' },
]
const CATEGORY_LABEL = {
  raid: 'RAID', hypervisor: 'Hypervisor', offline: 'Offline', threshold: 'Schwelle', check: 'Check',
  snmp: 'SNMP', hardware: 'Hardware', security: 'Sicherheit', other: 'Sonstiges',
}

const state = ref(props.initialState)
const category = ref('')
const alerts = ref([])
const selected = ref([])
const note = ref('')
const busy = ref(false)
const error = ref('')
let timer = null

const unackedCount = computed(() => alerts.value.filter(a => !a.acknowledged).length)
const selectable = computed(() => alerts.value.filter(a => !a.acknowledged).map(a => a.id))
const allSelected = computed(() => selectable.value.length > 0 && selected.value.length === selectable.value.length)
const emptyText = computed(() => ({
  open: 'Nichts offen – alles in Ordnung oder quittiert.',
  unacknowledged: 'Alles quittiert.',
  acknowledged: 'Keine quittierten, noch aktiven Alarme.',
  resolved: 'Keine erledigten Alarme.',
}[state.value] || 'Keine Alarme.'))

function closeTitle(a) {
  if (a.kind?.startsWith('raid:') && a.message.includes('nicht mehr gefunden')) {
    return 'Schließen: Der Verbund wird vergessen (gewollt entfernt).'
  }
  return 'Schließen: Der Zustand gilt als erledigt.'
}

async function load() {
  try {
    const q = new URLSearchParams({ state: state.value, limit: '500' })
    if (props.agentUid) q.set('agent_uid', props.agentUid)
    if (category.value) q.set('category', category.value)
    alerts.value = await auth.api(`/api/rmm/alerts?${q}`)
    selected.value = selected.value.filter(id => selectable.value.includes(id))
    error.value = ''
  } catch (e) { error.value = e.message }
}

function setState(s) { state.value = s; selected.value = []; load() }

function toggleAll() {
  selected.value = allSelected.value ? [] : [...selectable.value]
}

async function run(fn) {
  busy.value = true
  try { await fn(); await load(); emit('changed') } catch (e) { error.value = e.message } finally { busy.value = false }
}

const ack = a => run(() => auth.api(`/api/rmm/alerts/${a.id}/ack`, { method: 'POST', body: { note: note.value || null } }))
const unack = a => run(() => auth.api(`/api/rmm/alerts/${a.id}/unack`, { method: 'POST' }))
const close = a => run(() => auth.api(`/api/rmm/alerts/${a.id}/resolve`, { method: 'POST' }))
const ackSelected = () => run(async () => {
  await auth.api('/api/rmm/alerts/ack', { method: 'POST', body: { ids: selected.value, note: note.value || null } })
  selected.value = []
})
const ackAll = () => run(() => auth.api('/api/rmm/alerts/ack', {
  method: 'POST', body: { all_open: true, agent_uid: props.agentUid || null, note: note.value || null },
}))

watch(() => props.agentUid, load)
onMounted(() => { load(); timer = every(load, 30000) })
onBeforeUnmount(() => timer?.())
defineExpose({ load })
</script>

<style scoped>
.al-toolbar { display: flex; flex-wrap: wrap; gap: .75rem; align-items: center; margin-bottom: .75rem; }
.al-states { display: flex; flex-wrap: wrap; gap: .25rem; }
.al-cat { width: auto; min-width: 10rem; }
.al-bulk { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; margin-left: auto; }
.al-bulk .input { min-width: 16rem; }
.al-check { width: 2rem; }
.al-msg { max-width: 38rem; }
.al-status { white-space: nowrap; }
.al-actions { white-space: nowrap; display: flex; gap: .25rem; }
.al-done { opacity: .65; }
.al-hint { color: var(--color-danger, #dc2626); font-size: .8rem; font-weight: 600; }
</style>
