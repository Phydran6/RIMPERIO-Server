<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.29.15
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Familie: ein Kind - Heute, Regeln, Geraete, Verlauf
     ============================================================================== -->
<template>
  <div class="page">
    <router-link to="/family" class="rmm-muted">← Kindersicherung</router-link>
    <p v-if="error" class="rmm-note is-error" role="alert">{{ error }}</p><p v-if="notice" class="rmm-note is-ok" role="status">{{ notice }}</p>
    <template v-if="c">
      <div class="page-header fk-head"><div class="fk-title"><span class="fk-face" :style="{ background: colorOf(c) }" aria-hidden="true">{{ c.name.charAt(0).toUpperCase() }}</span>
        <div><h1 class="page-title">{{ c.name }}</h1><p class="page-subtitle"><span class="badge" :class="now[0]">{{ now[1] }}</span> {{ now[2] }}</p></div></div>
        <button v-if="auth.isAdmin" type="button" class="btn btn-secondary btn-sm" @click="editing = true">Bearbeiten</button></div>
      <div class="rmm-tabs" role="tablist"><button v-for="(l, k) in TABS" :key="k" type="button" role="tab" :aria-selected="tab === k" :class="{ 'is-active': tab === k }" @click="go(k)">{{ l }}</button></div>

      <template v-if="tab === 'heute'">
        <FamilyRequests ref="wishes" :child="c.id" @done="load" />
        <section class="card fk-gap"><div class="card-body space-y-3">
          <div class="fk-big"><strong>{{ fmtMinutes(c.used) }}</strong><span class="rmm-muted">{{ c.limit === null ? 'heute benutzt, ohne Höchstzeit' : `von ${fmtMinutes(c.limit)} heute` }}</span></div>
          <div v-if="c.limit" class="rmm-bar"><span :class="{ 'is-bad': c.used >= c.limit }" :style="{ width: Math.min(100, c.used / c.limit * 100) + '%' }" /></div>
          <FamilyActions :child="c.id" :now="c.now" full @done="take" @error="error = $event" />
          <p v-if="!c.devices.length" class="rmm-note is-warning">Noch kein Gerät verbunden – das alles wirkt noch nirgends.</p>
          <form class="rmm-actions text-sm" @submit.prevent="holiday(until)"><label for="fk-holiday">Ferien (jeder Tag wie Samstag) bis</label><input id="fk-holiday" v-model="until" type="date" class="input fk-date" />
            <button class="btn btn-secondary btn-sm" :disabled="busy || !until || until === c.holiday_until">Übernehmen</button><button v-if="c.holiday_until" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="holiday('')">Ferien beenden</button></form>
        </div></section>
        <FamilyUsage :child="c.id" />
        <section v-if="c.ask_url" class="card"><div class="card-header"><h2 class="card-title">Seite für {{ c.name }}</h2></div><div class="card-body text-sm space-y-2">
          <p>Hier sieht {{ c.name }} ohne Anmeldung, was gerade gilt, und kann um mehr Zeit bitten. Auf verwalteten iPhones und iPads liegt die Seite als „Mehr Zeit“ auf dem Home-Bildschirm, auf Android steckt sie in der App „RIMPERIO Verwaltung“. Für PC oder Konsole den Link als Lesezeichen speichern.</p>
          <div class="rmm-actions"><input :value="c.ask_url" class="input fk-url" readonly aria-label="Adresse der Seite" @focus="$event.target.select()" /><a class="btn btn-secondary btn-sm" :href="safeUrl(c.ask_url)" target="_blank" rel="noopener noreferrer">Öffnen</a></div></div></section>
        <p v-else class="rmm-muted">Damit {{ c.name }} um mehr Zeit bitten kann, braucht RIMPERIO eine Adresse, die die Geräte erreichen. <router-link v-if="auth.isAdmin" to="/mdm/setup">Adresse eintragen</router-link></p>
      </template>
      <FamilyRules v-else-if="tab === 'regeln'" ref="rules" :child="c" @saved="saved" />
      <FamilyDevices v-else-if="tab === 'geraete'" :child="c" @changed="take" />
      <section v-else class="card"><ul class="fk-log"><li v-for="e in events" :key="e.id"><span>{{ e.text }}<span v-if="WISH[e.status]" class="badge" :class="WISH[e.status][0]">{{ WISH[e.status][1] }}</span>
        <span v-if="e.data.note" class="rmm-muted"> „{{ e.data.note }}“</span>
        <button v-if="e.kind === 'app' && e.status === 'denied'" type="button" class="btn btn-ghost btn-sm" :disabled="busy" @click="allow(e)">Doch erlauben</button></span><span class="rmm-muted">{{ [e.actor, fmtTime(e.created_at)].filter(Boolean).join(' · ') }}</span></li></ul>
        <p v-if="!events.length" class="card-body rmm-muted">Noch nichts passiert.</p></section>
    </template>
    <FamilyChildDialog v-if="editing" :child="c" @close="editing = false" @saved="saved" @removed="router.push('/family')" />
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { useAuthStore } from '../../stores/auth'
import FamilyActions from '../../components/family/FamilyActions.vue'
import FamilyChildDialog from '../../components/family/FamilyChildDialog.vue'
import FamilyDevices from '../../components/family/FamilyDevices.vue'
import FamilyRequests from '../../components/family/FamilyRequests.vue'
import FamilyRules from '../../components/family/FamilyRules.vue'
import FamilyUsage from '../../components/family/FamilyUsage.vue'
import { colorOf, fmtMinutes, nowText } from '../../utils/family'
import { fmtTime } from '../../utils/rmm'
import { safeUrl } from '../../utils/safeUrl'
import { every } from '../../utils/poll'

const TABS = { heute: 'Heute', regeln: 'Regeln', geraete: 'Geräte', verlauf: 'Verlauf' }
const WISH = { open: ['badge-warning', 'offen'], approved: ['badge-success', 'erlaubt'], denied: ['badge-neutral', 'abgelehnt'], expired: ['badge-neutral', 'verfallen'] }
const auth = useAuthStore()
const route = useRoute()
const router = useRouter()
const c = ref(null)
const events = ref([])
const rules = ref(null)
const wishes = ref(null)
const until = ref('')
const editing = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
let timer, hide
const tab = computed(() => TABS[route.params.tab] ? route.params.tab : 'heute')
const now = computed(() => nowText(c.value.now))
const go = k => router.push(`/family/${route.params.id}${k === 'heute' ? '' : '/' + k}`)

function take(child) { c.value = child; until.value = child.holiday_until; error.value = '' }
function saved(child) { take(child); editing.value = false; notice.value = 'Gespeichert. Die Geräte bekommen es gleich.'; clearTimeout(hide); hide = setTimeout(() => { notice.value = '' }, 5000) }
async function load() {
  const id = route.params.id
  try { const child = await auth.api(`/api/family/children/${id}`); if (id === route.params.id) take(child) } catch (e) { error.value = e.message }
}
async function holiday(date) {
  busy.value = true
  try { take(await auth.api(`/api/family/children/${c.value.id}/action`, { method: 'POST', body: { do: 'holiday', until: date } })) } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function history() { try { events.value = await auth.api(`/api/family/children/${route.params.id}/events`) } catch (e) { error.value = e.message } }
async function allow(e) {
  busy.value = true
  try { await auth.api(`/api/family/requests/${e.id}`, { method: 'POST', body: { approve: true } }); await history() } catch (x) { error.value = x.message } finally { busy.value = false }
}
// Ungespeicherte Regeln nicht still verlieren.
const guard = () => !rules.value?.dirty || window.confirm('Die geänderten Regeln sind noch nicht gespeichert. Trotzdem weiter?')
onBeforeRouteLeave(guard)
onBeforeRouteUpdate(guard)
watch(() => route.params.id, id => { if (id) { c.value = null; load() } })
watch(tab, t => { if (t === 'verlauf') history() }, { immediate: true })
onMounted(() => { load(); timer = every(() => tab.value === 'heute' && !until.value === !c.value?.holiday_until && Promise.all([load(), wishes.value?.load()]), 30000) })
onBeforeUnmount(() => { timer?.(); clearTimeout(hide) })
</script>

<style scoped>
.fk-head { margin-top: .5rem; }
.fk-title { display: flex; align-items: center; gap: .9rem; }
.fk-face { width: 3.25rem; height: 3.25rem; flex: none; border-radius: 9999px; color: #fff; font-weight: 600; font-size: 1.3rem; display: grid; place-items: center; }
.fk-gap { margin-bottom: 1rem; }
.fk-big { display: flex; align-items: baseline; flex-wrap: wrap; gap: .5rem; }
.fk-big strong { font-size: 1.75rem; }
.fk-date { width: auto; }
.fk-url { flex: 1 1 14rem; width: auto; }
.fk-log li { display: flex; flex-wrap: wrap; justify-content: space-between; gap: .25rem 1rem; padding: .6rem 1rem; border-top: 1px solid var(--color-border); font-size: .875rem; }
.fk-log li:first-child { border-top: 0; }
.fk-log .badge { margin-left: .5rem; }
</style>
