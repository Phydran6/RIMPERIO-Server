<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: Wer bekommt es? Zuweisung von Richtlinie,
                   App, Regel oder Update-Plan an alle, Gruppen oder einzelne Geraete.
     ============================================================================== -->
<template>
  <div class="space-y-3">
    <ul v-if="rows.length" class="ma-list">
      <li v-for="(a, i) in rows" :key="`${a.target}-${a.target_id}-${i}`">
        <span class="badge" :class="a.mode === 'exclude' ? 'badge-danger' : 'badge-primary'">{{ a.mode === 'exclude' ? 'ohne' : 'für' }}</span>
        <strong>{{ a.name }}</strong>
        <select v-if="kind === 'app' && a.mode !== 'exclude'" v-model="a.intent" class="select ma-intent" :disabled="!auth.isAdmin" :aria-label="`Art für ${a.name}`">
          <option value="required">Pflicht – installiert sich von selbst</option>
          <option value="available">freiwillig – die Person entscheidet</option>
          <option value="remove">entfernen</option>
        </select>
        <button v-if="auth.isAdmin" type="button" class="btn-icon" :aria-label="`${a.name} entfernen`" @click="rows.splice(i, 1)"><AppIcon name="close" :size="16" /></button>
      </li>
    </ul>
    <p v-else class="rmm-muted">Noch niemandem zugewiesen – es passiert auf keinem Gerät etwas.</p>
    <div v-if="auth.isAdmin" class="rmm-actions">
      <select v-model="pick" class="select ma-pick" aria-label="Ziel hinzufügen" @change="add">
        <option value="">Ziel hinzufügen …</option>
        <option v-if="!rows.some(r => r.target === 'all')" value="all">Alle Geräte</option>
        <optgroup v-if="groups.length" label="Gruppen"><option v-for="g in groups" :key="g.id" :value="`group:${g.id}`">{{ g.name }} ({{ g.members }})</option></optgroup>
        <optgroup v-if="devices.length" label="Einzelne Geräte"><option v-for="d in devices" :key="d.id" :value="`device:${d.id}`">{{ d.name || d.serial || `Gerät ${d.id}` }}{{ d.user_name ? ` · ${d.user_name}` : '' }}</option></optgroup>
      </select>
      <label class="rmm-muted"><input v-model="exclude" type="checkbox" /> als Ausnahme</label>
      <button v-if="saveable" type="button" class="btn btn-primary btn-sm" :disabled="busy || !dirty" @click="save">Zuweisung speichern</button>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
  </div>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'

const props = defineProps({
  kind: { type: String, required: true }, objectId: { type: [Number, null], default: null },
  modelValue: { type: Array, default: () => [] },
  saveable: { type: Boolean, default: true },   // false = die umgebende Seite speichert mit
})
const emit = defineEmits(['update:modelValue', 'saved'])
const auth = useAuthStore()
const copy = v => JSON.parse(JSON.stringify(v || []))
const rows = ref(copy(props.modelValue))
const groups = ref([])
const devices = ref([])
const pick = ref('')
const exclude = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')

const plain = list => JSON.stringify(list.map(({ target, target_id, mode, intent }) => ({ target, target_id: target_id ?? null, mode, intent })))
const dirty = computed(() => plain(rows.value) !== plain(props.modelValue))
watch(() => props.modelValue, v => { if (plain(v) !== plain(rows.value)) rows.value = copy(v) })
watch(rows, v => { if (!props.saveable) emit('update:modelValue', copy(v)) }, { deep: true })

onMounted(async () => {
  if (!auth.isAdmin) return
  try { [groups.value, devices.value] = await Promise.all([auth.api('/api/mdm/groups'), auth.api('/api/mdm/devices?status=enrolled')]) } catch (e) { error.value = e.message }
})
function add() {
  const [target, id] = pick.value.split(':')
  pick.value = ''
  if (!target) return
  const target_id = id ? Number(id) : null
  if (rows.value.some(r => r.target === target && (r.target_id ?? null) === target_id)) return
  const name = target === 'all' ? 'Alle Geräte' : target === 'group' ? groups.value.find(g => g.id === target_id)?.name : devices.value.find(d => d.id === target_id)?.name
  rows.value.push({ target, target_id, mode: exclude.value && target !== 'all' ? 'exclude' : 'include', intent: 'required', name: name || `Nr. ${target_id}` })
}
async function save() {
  busy.value = true; error.value = ''; notice.value = ''
  try {
    const out = await auth.api(`/api/mdm/assignments/${props.kind}/${props.objectId}`, { method: 'PUT', body: JSON.parse(plain(rows.value)) })
    emit('update:modelValue', out.assignments)
    emit('saved', out.assignments)
    notice.value = out.devices ? `Gespeichert – ${out.devices === 1 ? 'ein Gerät wird' : out.devices + ' Geräte werden'} abgeglichen.` : 'Gespeichert.'
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
defineExpose({ rows })
</script>

<style scoped>
.ma-list { list-style: none; margin: 0; padding: 0; }
.ma-list li { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; padding: .35rem 0; border-top: 1px solid var(--color-border); }
.ma-list li:first-child { border-top: 0; }
.ma-list .btn-icon { margin-left: auto; }
.ma-intent, .ma-pick { width: auto; max-width: 22rem; }
</style>
