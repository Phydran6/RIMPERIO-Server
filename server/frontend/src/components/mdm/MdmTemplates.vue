<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.29.15
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete: fertige Vorlagen fuer Firma und Zuhause.
                   Vorlagen, denen noch etwas fehlt (WLAN-Name ...), oeffnen den Editor.
     ============================================================================== -->
<template>
  <details v-if="shown.length" class="card mt" :open="shownOpen" @toggle="shownOpen = $event.target.open">
    <summary class="card-header"><h2 class="card-title">Vorlagen</h2><span class="rmm-muted">{{ mode === 'home' ? 'für Family' : 'für Enterprise' }}</span></summary>
    <div class="card-body">
      <ul class="mt-list">
        <li v-for="t in shown" :key="t.key">
          <div><strong>{{ t.name }}</strong> <span v-if="t.recommended" class="badge badge-primary">empfohlen</span> <span v-if="t.platform !== 'any'" class="badge badge-neutral">{{ SYSTEM[t.platform] }}</span><p class="rmm-muted">{{ t.text }}</p><p v-if="t.needs" class="rmm-muted">Noch einzutragen: {{ t.needs }}.</p></div>
          <router-link v-if="t.needs" class="btn btn-secondary btn-sm" :to="{ path: '/mdm/policies/new', query: { template: t.key } }">Ausfüllen</router-link>
          <template v-else>
            <button class="btn btn-secondary btn-sm" :disabled="busy" @click="use(t, false)">Anlegen</button>
            <button v-if="kind !== 'groups'" class="btn btn-ghost btn-sm" :disabled="busy" @click="use(t, true)">Anlegen für alle Geräte</button>
          </template>
        </li>
      </ul>
      <p v-if="error" class="rmm-note is-error">{{ error }}</p>
      <label class="rmm-muted"><input v-model="all" type="checkbox" /> auch Vorlagen für {{ mode === 'home' ? 'Enterprise' : 'Family' }} zeigen</label>
    </div>
  </details>
</template>

<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { SYSTEM } from '../../utils/mdm'

const props = defineProps({ kind: { type: String, required: true }, mode: { type: String, default: 'company' }, open: Boolean })
const emit = defineEmits(['used'])
const auth = useAuthStore()
const list = ref([])
// Klappt von selbst auf, solange noch nichts da ist - und nach dem Anlegen nicht wieder zu.
const shownOpen = ref(props.open)
watch(() => props.open, v => { if (v) shownOpen.value = true })
const all = ref(false)
const busy = ref(false)
const error = ref('')
const shown = computed(() => list.value.filter(t => t.kind === props.kind && (all.value || t.mode === (props.mode || 'company'))))
async function use(t, assign) {
  busy.value = true; error.value = ''
  try {
    await auth.api(`/api/mdm/templates/${t.key}`, { method: 'POST', body: { assign_all: assign } })
    emit('used', `„${t.name}“ ist angelegt${assign ? ' und gilt für alle Geräte' : t.kind === 'groups' ? '' : ' – jetzt noch zuweisen'}.`)
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(async () => { try { list.value = await auth.api('/api/mdm/templates') } catch (e) { error.value = e.message } })
</script>

<style scoped>
.mt { margin-bottom: 1rem; }
.mt summary { cursor: pointer; }
.mt-list { list-style: none; margin: 0 0 .75rem; padding: 0; font-size: .875rem; }
.mt-list li { display: flex; flex-wrap: wrap; gap: .5rem; align-items: center; padding: .6rem 0; border-top: 1px solid var(--color-border); }
.mt-list li:first-child { border-top: 0; }
.mt-list li > div { flex: 1 1 18rem; }
.mt-list p { margin: .15rem 0 0; }
</style>
