<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.06.40.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Uebersicht: Einrichtung, Zustand, Probleme, Verlauf.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Mobilgeräte</h1>
        <p class="page-subtitle">{{ home ? 'Family: Handys und Tablets der ganzen Familie verwalten, Apps sichern und Kinder schützen.' : 'iPhones, iPads und Android-Geräte verwalten: Richtlinien, Apps, Updates, Regeln und Fernbefehle.' }}</p>
      </div>
      <router-link v-if="auth.isAdmin && ready" class="btn btn-primary btn-sm" to="/mdm/enroll"><AppIcon name="plus" :size="16" /> Gerät hinzufügen</router-link>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <template v-if="data">
      <section v-if="openSteps.length" class="card mb-4">
        <div class="card-header"><h2 class="card-title">Einrichtung</h2><span class="rmm-muted">{{ doneSteps }} von {{ data.steps.length }} erledigt</span></div>
        <ol class="mo-steps">
          <li v-for="(s, i) in data.steps" :key="s.key" :class="{ 'is-done': s.done, 'is-next': s === next }">
            <span class="mo-num" aria-hidden="true"><AppIcon v-if="s.done" name="check" :size="16" /><template v-else>{{ i + 1 }}</template></span>
            <div><strong>{{ s.title }}</strong><span v-if="s.optional" class="rmm-muted"> · freiwillig</span>
              <span v-if="s.done" class="sr-only"> (erledigt)</span>
              <div v-if="!s.done" class="rmm-muted">{{ s.text }}</div></div>
            <router-link v-if="!s.done && auth.isAdmin" class="btn btn-sm" :class="s === next ? 'btn-primary' : 'btn-ghost'" :to="s.link">{{ s === next ? 'Jetzt erledigen' : 'Öffnen' }}</router-link>
          </li>
        </ol>
      </section>

      <p v-if="data.push && data.push.days_left < 30" class="rmm-note" :class="data.push.days_left < 7 ? 'is-error' : 'is-warning'">
        Das Push-Zertifikat von Apple {{ data.push.days_left < 0 ? 'ist abgelaufen' : `läuft in ${data.push.days_left} Tagen ab` }}. Danach erreicht RIMPERIO kein iPhone mehr.
        <router-link to="/mdm/setup">Verlängern</router-link></p>
      <p v-if="data.approvals" class="rmm-note is-warning">{{ data.approvals === 1 ? 'Ein Befehl wartet' : `${data.approvals} Befehle warten` }} auf eine Freigabe. <router-link to="/mdm/approvals">Entscheiden</router-link></p>

      <template v-if="data.devices.total || data.devices.pending">
        <div class="mo-stats">
          <router-link class="stat-card" to="/mdm/devices"><div><div class="stat-label">Verwaltete Geräte</div><div class="stat-value">{{ data.devices.total }}</div><div class="rmm-muted">{{ platforms }}</div></div></router-link>
          <router-link class="stat-card" :to="{ path: '/mdm/devices', query: { compliance: 'violation' } }"><div><div class="stat-label">Verstöße gegen Regeln</div><div class="stat-value" :class="{ 'is-bad': violations }">{{ violations }}</div><div class="rmm-muted">{{ data.devices.compliance.ok || 0 }} in Ordnung</div></div></router-link>
          <router-link class="stat-card" to="/mdm/updates"><div><div class="stat-label">Update steht aus</div><div class="stat-value">{{ data.devices.outdated }}</div><div class="rmm-muted">laut Update-Plan</div></div></router-link>
          <router-link class="stat-card" to="/mdm/devices"><div><div class="stat-label">In 24 Stunden gesehen</div><div class="stat-value">{{ data.devices.online }}</div><div class="rmm-muted">{{ data.devices.lost ? `${data.devices.lost} im Verloren-Modus` : 'keins verloren gemeldet' }}</div></div></router-link>
        </div>

        <div v-if="home" class="mo-areas">
          <section class="card"><div class="card-body"><h2 class="card-title">Familiengeräte</h2>
            <p class="rmm-muted">{{ count(data.devices.total - data.devices.children) }} ganz verwaltet: Apps, WLAN, Updates, Hilfe bei Verlust. Android-Handys sichern sich auf diesen Server.</p>
            <div class="rmm-actions"><router-link class="btn btn-secondary btn-sm" :to="{ path: '/mdm/devices', query: { area: 'family' } }">Geräte</router-link><router-link v-if="auth.isAdmin" class="btn btn-secondary btn-sm" to="/mdm/backups">Sicherungen</router-link></div></div></section>
          <section class="card"><div class="card-body"><h2 class="card-title">Kindersicherung</h2>
            <p class="rmm-muted">{{ count(data.devices.children) }} mit Zeiten, Pausen und App-Regeln der Eltern. Auch PC und Konsole lassen sich verbinden.</p>
            <div class="rmm-actions"><router-link class="btn btn-secondary btn-sm" to="/family">Kinder</router-link><router-link class="btn btn-secondary btn-sm" :to="{ path: '/mdm/devices', query: { area: 'child' } }">Geräte</router-link></div></div></section>
        </div>

        <div v-if="data.problems.profiles || data.problems.apps || data.problems.push" class="rmm-note is-warning">
          <strong>Hier hakt es:</strong>&nbsp;
          <span v-if="data.problems.profiles"> {{ data.problems.profiles }}-mal ließ sich eine Richtlinie nicht umsetzen (<router-link to="/mdm/policies">ansehen</router-link>).</span>
          <span v-if="data.problems.apps"> {{ data.problems.apps }}-mal ließ sich eine App nicht installieren (<router-link to="/mdm/apps">ansehen</router-link>).</span>
          <span v-if="data.problems.push"> {{ data.problems.push }} Geräte lassen sich nicht wecken (<router-link to="/mdm/devices">ansehen</router-link>).</span>
        </div>

        <div class="mo-cols">
          <section class="card">
            <div class="card-header"><h2 class="card-title">Betriebssysteme</h2></div>
            <ul class="card-body mo-bars">
              <li v-for="(n, v) in data.devices.os" :key="v"><span>{{ v }}</span><div class="rmm-bar"><span :style="{ width: (n / data.devices.total * 100) + '%' }" /></div><span>{{ n }}</span></li>
            </ul>
          </section>
          <section class="card">
            <div class="card-header"><h2 class="card-title">Zuletzt passiert</h2></div>
            <ul class="card-body mo-events">
              <li v-for="e in data.events" :key="e.id"><span class="rmm-muted">{{ fmtAgo(e.at) }}</span>
                <span><router-link :to="`/mdm/devices/${e.device_id}`">{{ e.device }}</router-link> – {{ e.message }}</span></li>
              <li v-if="!data.events.length" class="rmm-muted">Noch nichts.</li>
            </ul>
          </section>
        </div>
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../../components/AppIcon.vue'
import { fmtAgo } from '../../utils/rmm'
import { PLATFORM } from '../../utils/mdm'
import { every } from '../../utils/poll'

const auth = useAuthStore()
const data = ref(null)
const error = ref('')
let timer = null
const home = computed(() => data.value?.org.settings.mode === 'home')
const count = n => (n === 1 ? 'Ein Gerät,' : `${n || 'Keine'} Geräte,`)
const openSteps = computed(() => (data.value?.steps || []).filter(s => !s.done && !s.optional))
const doneSteps = computed(() => data.value.steps.filter(s => s.done).length)
const next = computed(() => data.value.steps.find(s => !s.done && !s.optional))
const ready = computed(() => data.value && !data.value.steps.some(s => s.key === 'address' && !s.done))
const violations = computed(() => (data.value.devices.compliance.violation || 0) + (data.value.devices.compliance.grace || 0))
const platforms = computed(() => Object.entries(data.value.devices.platform).map(([k, n]) => `${n} ${PLATFORM[k] || k}`).join(', '))

async function load() {
  try { data.value = await auth.api('/api/mdm/overview'); error.value = '' } catch (e) { error.value = e.message }
}
onMounted(() => { load(); timer = every(load, 30000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.mb-4 { margin-bottom: 1rem; }
.mo-steps { list-style: none; margin: 0; padding: .25rem 1.25rem 1rem; }
.mo-steps li { display: flex; gap: .75rem; align-items: center; padding: .6rem 0; border-top: 1px solid var(--color-border); }
.mo-steps li:first-child { border-top: 0; }
.mo-steps li > div { flex: 1; }
.mo-steps li.is-done { color: var(--color-text-muted); }
.mo-num { flex: none; width: 1.75rem; height: 1.75rem; border-radius: 9999px; display: grid; place-items: center; font-size: .8125rem; border: 1px solid var(--color-border); }
.is-next .mo-num { border-color: var(--color-primary); color: var(--color-primary); font-weight: 700; }
.is-done .mo-num { background: var(--success-soft); color: var(--color-success); border-color: transparent; }
.mo-stats { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(13rem, 1fr)); margin-bottom: 1rem; }
.mo-stats a { text-decoration: none; color: inherit; }
.mo-areas { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(18rem, 1fr)); margin-bottom: 1rem; }
.mo-areas .rmm-actions { margin-top: .75rem; }
.mo-cols { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(20rem, 1fr)); }
.mo-bars, .mo-events { list-style: none; margin: 0; font-size: .875rem; }
.mo-bars li { display: grid; grid-template-columns: 7rem 1fr 2.5rem; gap: .75rem; align-items: center; padding: .25rem 0; }
.mo-bars li > :last-child { text-align: right; }
.mo-events li { display: grid; grid-template-columns: 7rem 1fr; gap: .5rem; padding: .3rem 0; }
</style>
