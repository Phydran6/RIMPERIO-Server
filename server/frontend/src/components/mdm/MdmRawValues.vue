<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.19.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: alle uebrigen Werte, die Android und der Hersteller
                   in ihren Tabellen fuehren - ansehen und setzen.
     ============================================================================== -->
<template>
  <section class="card">
    <div class="card-header"><h2 class="card-title">Weitere Werte</h2><span v-if="data?.at" class="rmm-muted">Stand: {{ fmtAgo(data.at) }}</span></div>
    <div class="card-body text-sm space-y-3">
      <p class="rmm-muted">Alle Werte, die Android und der Hersteller intern führen. Nur ändern, was Sie kennen: Ein falscher Wert kann das Handy durcheinanderbringen.</p>
      <p v-if="error" class="rmm-note is-error" role="alert">{{ error }}</p>
      <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
      <form v-if="auth.isAdmin" class="rmm-actions" @submit.prevent="set">
        <select v-model="form.where" class="select mr-where" aria-label="Tabelle"><option>system</option><option>secure</option><option>global</option></select>
        <input v-model="form.name" class="input mr-name" placeholder="Name" aria-label="Name" autocomplete="off" maxlength="120" />
        <input v-model="form.value" class="input mr-name" placeholder="Wert" aria-label="Wert" autocomplete="off" />
        <label class="mr-hold"><input v-model="form.hold" type="checkbox" /> festhalten</label>
        <button class="btn btn-primary btn-sm" :disabled="busy || !form.name.trim()">Setzen</button>
      </form>
      <input v-model="q" class="input mr-name" type="search" placeholder="Name oder Wert suchen" aria-label="Name oder Wert suchen" />
    </div>
    <div class="rmm-table-wrap mr-table"><table class="table">
      <thead><tr><th>Name und Wert</th><th></th></tr></thead>
      <tbody><tr v-for="r in shown" :key="r.key"><td class="mr-value"><span class="rmm-code">{{ r.where }}/{{ r.name }}</span><div class="rmm-muted">{{ r.value === '' ? '(leer)' : r.value }}</div></td>
        <td><span v-if="r.locked" class="rmm-muted">gibt Android nicht frei</span><button v-else-if="auth.isAdmin" class="btn btn-ghost btn-sm" @click="edit(r)">Ändern</button></td></tr>
        <tr v-if="data && !shown.length"><td colspan="2" class="rmm-muted">Das Handy hat diese Werte noch nicht gemeldet, oder die Suche passt auf keinen.</td></tr></tbody></table></div>
    <p v-if="found.length > MAX" class="card-body rmm-muted">{{ found.length - MAX }} weitere – bitte genauer suchen.</p>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtAgo } from '../../utils/rmm'

const MAX = 200
const props = defineProps({ base: { type: String, required: true } })
const emit = defineEmits(['changed'])
const auth = useAuthStore()
const data = ref(null)
const q = ref('')
const form = reactive({ where: 'system', name: '', value: '', hold: false })
const busy = ref(false)
const error = ref('')
const notice = ref('')
const found = computed(() => (data.value?.rows || []).filter(r => `${r.where}/${r.name} ${r.value}`.toLowerCase().includes(q.value.trim().toLowerCase())))
const shown = computed(() => found.value.slice(0, MAX))

const edit = r => Object.assign(form, { where: r.where, name: r.name, value: r.value, hold: false })
async function set() {
  busy.value = true; notice.value = ''
  try {
    emit('changed', await auth.api(props.base, { method: 'PUT', body: { set: { [`raw:${form.where}/${form.name.trim()}`]: { value: form.value.trim(), hold: form.hold } } } }))
    notice.value = `${form.where}/${form.name.trim()} ist unterwegs. Ob es geklappt hat, steht ganz unten.`
    Object.assign(form, { name: '', value: '', hold: false }); error.value = ''
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(async () => { try { data.value = await auth.api(`${props.base}/raw`) } catch (e) { error.value = e.message } })
</script>

<style scoped>
.mr-where { width: auto; }
.mr-name { width: 16rem; max-width: 100%; }
.mr-hold { display: inline-flex; gap: .35rem; align-items: center; }
.mr-table { max-height: 28rem; overflow: auto; }
.mr-value { overflow-wrap: anywhere; }
</style>
