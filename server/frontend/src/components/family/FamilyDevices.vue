<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.22.30.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Familie: Geraete eines Kindes verbinden und loesen
     ============================================================================== -->
<template>
  <section class="card">
    <div class="card-header"><h2 class="card-title">Geräte</h2><button v-if="auth.isAdmin" type="button" class="btn btn-primary btn-sm" @click="open"><AppIcon name="plus" :size="16" /> Gerät verbinden</button></div>
    <ul class="fd-list"><li v-for="d in child.devices" :key="d.id">
      <AppIcon :name="KIND_ICON[d.kind]" :size="20" />
      <div class="fd-text"><strong>{{ d.label || d.name }}</strong> <span v-if="d.label" class="rmm-muted">{{ d.name }}</span>
        <div class="rmm-muted">{{ KIND[d.kind] }}<template v-if="d.kind !== 'fritz' && d.platform !== 'ios' && d.platform !== 'ipados'"> · heute {{ fmtMinutes(d.minutes) }}</template><template v-if="d.blocked"> · Internet gesperrt</template><template v-if="d.seen_at"> · gesehen {{ fmtAgo(d.seen_at) }}</template></div>
        <div v-if="d.hint" class="rmm-muted">{{ d.hint }}</div><div v-if="d.problem" class="is-warn">{{ d.problem }}</div></div>
      <button v-if="auth.isAdmin" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="remove(d)">{{ sure === d.id ? 'Wirklich lösen? Die Regeln gelten dann nicht mehr.' : 'Lösen' }}</button>
    </li></ul>
    <div v-if="!child.devices.length" class="empty-state"><p class="empty-state-title">Noch kein Gerät.</p><p class="rmm-muted">Ohne Gerät wirken die Regeln nirgends. {{ auth.isAdmin ? 'Verbindet das Handy, den PC oder über die FRITZ!Box auch Konsole und Fernseher.' : 'Ein Admin kann Handy, PC oder Konsole verbinden.' }}</p></div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <div v-if="adding" class="modal-backdrop" @click.self="adding = false"><form class="modal max-w-2xl" role="dialog" aria-modal="true" aria-label="Gerät verbinden" @submit.prevent="add">
      <div class="card-header"><h2 class="card-title">Gerät verbinden</h2><button type="button" class="btn-icon" aria-label="Schließen" @click="adding = false"><AppIcon name="close" :size="18" /></button></div>
      <div v-if="options" class="card-body space-y-3 text-sm overflow-y-auto">
        <div class="rmm-tabs" role="tablist"><button v-for="(l, k) in KIND" :key="k" type="button" role="tab" :aria-selected="form.kind === k" :class="{ 'is-active': form.kind === k }" @click="choose(k)">{{ l }}</button></div>
        <template v-if="form.kind === 'mdm'">
          <div v-if="options.mdm.length" class="rmm-form"><label class="is-wide">Handy oder Tablet<select v-model="form.id" class="select" required><option v-for="d in options.mdm" :key="d.id" :value="d.id">{{ d.name }}{{ d.person ? ` (${d.person})` : '' }}{{ d.full ? '' : ' – nur eingeschränkt' }}</option></select></label></div>
          <p v-if="picked && !picked.full" class="rmm-note is-warning">Dieses Gerät ist nicht vollständig verwaltet. Zeiten und Pause wirken darauf nicht. Dafür muss es neu eingerichtet werden – beim iPhone über den Apple Configurator, bei Android über den QR-Code beim ersten Start.</p>
          <p class="rmm-muted">Fehlt das Gerät? Dann zuerst <router-link to="/mdm/enroll">registrieren</router-link> – dabei gleich dieses Kind auswählen.</p></template>
        <template v-else-if="form.kind === 'pc'">
          <div v-if="options.pc.length" class="rmm-form"><label>PC<select v-model="form.id" class="select" required @change="form.user = ''"><option v-for="d in options.pc" :key="d.id" :value="d.id">{{ d.name }}</option></select></label>
            <label>Benutzerkonto des Kindes<input v-model="form.user" class="input" list="fd-users" required maxlength="200" /><datalist id="fd-users"><option v-for="u in picked?.users || []" :key="u" :value="u" /></datalist></label></div>
          <p v-if="picked && !picked.ready" class="rmm-note is-warning">Der Agent auf diesem PC ist noch zu alt. Verbinden geht schon – die Regeln wirken nach dem Update auf 0.67.0.</p>
          <p class="rmm-muted">Das Kind braucht ein eigenes Konto ohne Administratorrechte, sonst kann es den Agent abschalten. Fehlt der PC? <router-link to="/devices">Agent installieren</router-link></p></template>
        <template v-else>
          <div v-if="options.fritz.length" class="rmm-form"><label class="is-wide">Gerät im Heimnetz<select v-model="form.mac" class="select" required @change="form.id = picked.id"><option v-for="d in options.fritz" :key="d.id + d.mac" :value="d.mac">{{ d.name }} · {{ d.box }}{{ d.active ? '' : ' (gerade aus)' }}</option></select></label></div>
          <p class="rmm-muted">Außerhalb der Gerätezeit sperrt die FRITZ!Box diesem Gerät das Internet. Gut für Konsole, Fernseher und alles, was RIMPERIO sonst nicht erreicht. Es wirkt nur zu Hause. Fehlt die Box? <router-link to="/devices/fritzbox">FRITZ!Box anbinden</router-link></p></template>
        <template v-if="options[form.kind].length"><div class="rmm-form"><label class="is-wide">Eigener Name (freiwillig)<input v-model="form.label" class="input" maxlength="200" placeholder="z. B. Playstation" /></label></div>
          <p v-if="problem" class="rmm-note is-error">{{ problem }}</p><button class="btn btn-primary btn-sm" :disabled="busy">Verbinden</button></template>
        <p v-else class="rmm-note is-info">Hier gibt es gerade nichts zu verbinden.</p>
      </div>
      <p v-else class="card-body rmm-muted">{{ problem || 'Wird geladen …' }}</p>
    </form></div>
  </section>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'
import { fmtAgo } from '../../utils/rmm'
import { fmtMinutes, KIND_ICON } from '../../utils/family'

const props = defineProps({ child: { type: Object, required: true } })
const emit = defineEmits(['changed'])
const auth = useAuthStore()
const KIND = { mdm: 'Handy oder Tablet', pc: 'PC', fritz: 'Über die FRITZ!Box' }
const options = ref(null)
const adding = ref(false)
const form = reactive({ kind: 'mdm', id: null, user: '', mac: '', label: '' })
const busy = ref(false)
const sure = ref(0)
const error = ref('')
const problem = ref('')
const picked = computed(() => options.value?.[form.kind].find(d => form.kind === 'fritz' ? d.mac === form.mac : d.id === form.id))

function choose(kind) {
  const first = options.value[kind][0]
  Object.assign(form, { kind, id: first?.id || null, mac: first?.mac || '', user: '', label: '' })
  problem.value = ''
}
async function open() {
  adding.value = true; options.value = null; problem.value = ''
  try { options.value = await auth.api('/api/family/options'); choose(['mdm', 'pc', 'fritz'].find(k => options.value[k].length) || 'mdm') } catch (e) { problem.value = e.message }
}
async function add() {
  busy.value = true; problem.value = ''
  try { emit('changed', await auth.api(`/api/family/children/${props.child.id}/devices`, { method: 'POST', body: form })); adding.value = false } catch (e) { problem.value = e.message } finally { busy.value = false }
}
async function remove(d) {
  if (sure.value !== d.id) { sure.value = d.id; return }
  busy.value = true; error.value = ''
  try { emit('changed', await auth.api(`/api/family/children/${props.child.id}/devices/${d.id}`, { method: 'DELETE' })) } catch (e) { error.value = e.message } finally { busy.value = false; sure.value = 0 }
}
</script>

<style scoped>
.fd-list li { display: flex; align-items: flex-start; gap: .75rem; padding: .75rem 1rem; border-top: 1px solid var(--color-border); }
.fd-list li:first-child { border-top: 0; }
.fd-text { flex: 1; min-width: 0; font-size: .875rem; }
</style>
