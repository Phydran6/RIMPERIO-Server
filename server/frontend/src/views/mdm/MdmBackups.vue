<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.27.18.30.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> App-Sicherungen: je Geraet, was gesichert ist und was fehlt (nur Family).
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header"><div><h1 class="page-title">App-Sicherungen</h1>
      <p class="page-subtitle">Apps der Android-Geräte samt Rechten und Dateien. Ist etwas kaputt oder versehentlich gelöscht, kommt es von hier zurück – oder die Person holt es sich selbst in „RIMPERIO Verwaltung“.</p></div></div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <template v-if="data">
      <p v-if="data.mode !== 'home'" class="rmm-note is-info">App-Sicherungen gibt es nur im Family-Betrieb. Umstellen unter <router-link to="/mdm/setup">Einrichtung</router-link>.</p>
      <section class="card ba-gap"><div class="rmm-table-wrap"><table class="table">
        <thead><tr><th>Gerät</th><th>Gesichert</th><th>Letzter Lauf</th><th></th></tr></thead>
        <tbody><tr v-for="d in data.devices" :key="d.device_id">
          <td><router-link :to="{ path: `/mdm/devices/${d.device_id}`, query: { tab: 'backups' } }"><strong>{{ d.name }}</strong></router-link> <span v-if="d.child" class="badge badge-primary">Kindersicherung</span>
            <div class="rmm-muted">{{ d.user_name }}</div><div v-if="d.problem" class="is-warn">{{ d.problem }}</div></td>
          <td>{{ d.apps === 1 ? 'eine App' : `${d.apps} Apps` }}<div v-if="d.backups" class="rmm-muted">{{ kb(d.used) }}</div></td>
          <td>{{ d.last.at ? fmtAgo(d.last.at) : 'noch nie' }}<div v-if="d.last.failed?.length" class="is-warn">{{ d.last.failed.length }} nicht gesichert</div><div v-if="d.last.error" class="is-warn">{{ d.last.error }}</div></td>
          <td class="ba-right"><button v-if="d.active && d.ready && d.enrolled" class="btn btn-secondary btn-sm" :disabled="busy" @click="run(d)">Jetzt sichern</button></td></tr>
          <tr v-if="!data.devices.length"><td colspan="4" class="rmm-muted">Noch kein Android-Gerät. <router-link to="/mdm/enroll">Gerät hinzufügen</router-link></td></tr></tbody></table></div></section>
      <section class="card"><div class="card-header"><h2 class="card-title">Was wird gesichert – und was nicht?</h2></div>
        <ul class="card-body ba-facts text-sm">
          <li><strong>Die App selbst</strong> in genau der installierten Fassung. Sie lässt sich auch dann zurückspielen, wenn es sie im Play Store nicht mehr gibt.</li>
          <li><strong>Ihre Rechte</strong>, also was die Person erlaubt und verboten hat.</li>
          <li><strong>Dateien, die die App ablegt</strong> – etwa die eigene Sicherung von WhatsApp. Dafür einmal am Gerät den Dateizugriff einschalten. Weitere Ordner stehen unter <router-link to="/mdm/setup">Einrichtung → App-Sicherungen</router-link>.</li>
          <li><strong>Bilder und Videos</strong>, wenn unter <router-link to="/mdm/setup">Einrichtung → App-Sicherungen</router-link> eingeschaltet. Gelöschtes holt man beim Gerät unter <em>Sicherungen</em> zurück.</li>
          <li><strong>An weitere Orte</strong> (NAS, HiDrive, S3 …) geht das ganze Gerät mit einem <router-link to="/backups/jobs?new=mdm_device">Backup-Auftrag</router-link>.</li>
          <li><strong>Nicht dabei: das Innenleben einer App</strong>, zum Beispiel Anmeldungen und Spielstände. Android gibt es an keine Verwaltung heraus. Dafür schaltet RIMPERIO die Google-Sicherung des Geräts frei; einschalten muss die Person sie selbst.</li>
          <li><strong>iPhone und iPad:</strong> Apple erlaubt einer Verwaltung keine App- und keine Bildersicherung. Dort hilft nur die iCloud-Sicherung.</li></ul></section>
    </template>
  </div>
</template>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtAgo } from '../../utils/rmm'
import { kb } from '../../utils/mdm'
import { every } from '../../utils/poll'

const auth = useAuthStore()
const data = ref(null)
const error = ref('')
const notice = ref('')
const busy = ref(false)
let timer
async function load() {
  try { data.value = await auth.api('/api/mdm/backups'); error.value = '' } catch (e) { error.value = e.message }
}
async function run(d) {
  busy.value = true; notice.value = ''; error.value = ''
  try { await auth.api(`/api/mdm/devices/${d.device_id}/backups/run`, { method: 'POST' }); notice.value = `${d.name} sichert jetzt. Hochgeladen wird nur im WLAN.` } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(() => { load(); timer = every(load, 15000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.ba-gap { margin-bottom: 1rem; }
.ba-right { text-align: right; }
.ba-facts { display: grid; gap: .6rem; padding-left: 2.25rem; list-style: disc; }
</style>
