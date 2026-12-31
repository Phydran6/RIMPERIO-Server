<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.31.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Sicherungen: je Handy, was gesichert ist und was noch fehlt; alles auf einmal einschalten (nur Family).
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header"><div><h1 class="page-title">Sicherungen</h1>
      <p class="page-subtitle">Alles, was Android von einem Handy herausgibt: Apps, Bilder und Dateien, Kontakte, Kalender, Anrufliste, Einstellungen. Ist etwas gelöscht, kaputt oder das Handy neu, kommt es von hier zurück.</p></div></div>
    <LiveStrip area="phone" auto />
    <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <template v-if="data">
      <p v-if="data.mode !== 'home'" class="rmm-note is-info">Sicherungen der Handys gibt es nur im Family-Betrieb. Umstellen unter <router-link to="/mdm/setup">Einrichtung</router-link>.</p>
      <section v-else-if="gaps.length" class="card ba-gap"><div class="card-header"><h2 class="card-title">{{ settings.app_backup ? 'Es lässt sich noch mehr sichern' : 'Sicherungen sind ausgeschaltet' }}</h2></div>
        <div class="card-body text-sm space-y-3"><p>{{ settings.app_backup ? `Noch nicht dabei: ${gaps.join(', ')}.` : 'Es wird gerade nichts gesichert.' }}</p>
          <p class="rmm-muted">„Alles sichern“ gilt für alle Android-Handys der Familie. Auf jedem Handy fragt „MDM RIMPERIO“ zuerst, was davon erlaubt ist. Ohne dieses Ja bleibt es aus.</p>
          <p class="rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy" @click="all">Alles sichern</button><router-link class="btn btn-secondary btn-sm" to="/mdm/setup">Selbst auswählen</router-link></p></div></section>
      <p v-if="data.mode === 'home' && place" class="rmm-note" :class="data.place.error ? 'is-error' : 'is-info'">{{ place }}</p>
      <section class="card ba-gap"><div class="rmm-table-wrap"><table class="table">
        <thead><tr><th>Handy</th><th>Gesichert</th><th>Letzter Lauf</th><th></th></tr></thead>
        <tbody><tr v-for="d in data.devices" :key="d.device_id">
          <td><router-link :to="{ path: `/mdm/devices/${d.device_id}`, query: { tab: 'backups' } }"><strong>{{ d.name }}</strong></router-link> <span v-if="d.child" class="badge badge-primary">Kindersicherung</span><span v-if="!d.enrolled" class="badge badge-neutral">nicht mehr verbunden</span>
            <div class="rmm-muted">{{ d.user_name }}</div>
            <div v-for="line in open(d)" :key="line" class="is-warn">{{ line }}</div>
            <div v-if="d.transfer" class="rmm-muted">Hierher wird gerade der Stand von „{{ d.transfer.payload.name }}“ übertragen.</div></td>
          <td>{{ saved(d) || 'noch nichts' }}<div v-if="d.used" class="rmm-muted">{{ kb(d.used) }}</div></td>
          <td>{{ d.last.at ? fmtAgo(d.last.at) : 'noch nie' }}<div v-if="d.last.failed?.length" class="is-warn">{{ d.last.failed.length === 1 ? 'eine App' : `${d.last.failed.length} Apps` }} nicht vollständig</div></td>
          <td class="ba-right"><button v-if="d.active && d.ready && d.enrolled" class="btn btn-secondary btn-sm" :disabled="busy" @click="run(d)">Jetzt sichern</button></td></tr>
          <tr v-if="!data.devices.length"><td colspan="4" class="rmm-muted">Noch kein Android-Gerät. <router-link to="/mdm/enroll">Gerät hinzufügen</router-link></td></tr></tbody></table></div></section>
      <section class="card"><div class="card-header"><h2 class="card-title">Was wird gesichert – und was nicht?</h2></div>
        <ul class="card-body ba-facts text-sm">
          <li><strong>Apps</strong> in genau der installierten Fassung, mit ihren Rechten. Sie lassen sich auch dann zurückspielen, wenn es sie im Play Store nicht mehr gibt.</li>
          <li><strong>Dateien, die eine App ablegt</strong> – etwa die eigene Sicherung von WhatsApp. Meldet man sich auf dem neuen Handy mit derselben Nummer an, bietet WhatsApp sie an.</li>
          <li><strong>Bilder, Videos und alle übrigen Dateien.</strong> Was am Handy gelöscht wird, bleibt hier noch eine Zeit lang und lässt sich beim Gerät unter <em>Sicherungen</em> zurückholen.</li>
          <li><strong>Kontakte, Kalender, Anrufliste, Hintergrundbild und Einstellungen.</strong> Der Inhalt liegt verschlüsselt; auch Administratoren sehen nur, wie viel es ist.</li>
          <li><strong>SMS sind vorerst nicht dabei.</strong> Google kann Apps sperren, die SMS lesen dürfen und nicht aus dem Play Store kommen. Schon gesicherte SMS bleiben auf dem Server.</li>
          <li><strong>Neues Handy:</strong> Alles zusammen geht beim Gerät unter <em>Sicherungen → Auf ein anderes Handy übertragen</em>.</li>
          <li><strong>Zu wenig Platz auf dem Server?</strong> Unter <router-link to="/mdm/setup">Einrichtung → Sicherungen</router-link> einen <em>Ablageort</em> in der Cloud oder auf dem NAS wählen. Dann liegt nichts mehr dauerhaft hier.</li>
          <li><strong>Als zweite Kopie</strong> an weitere Orte (NAS, HiDrive, S3 …) kommt das ganze Handy mit einem <router-link to="/backups/jobs?new=mdm_device">Backup-Auftrag</router-link>.</li>
          <li><strong>Nicht dabei: das Innenleben einer App</strong>, zum Beispiel Chats, Anmeldungen und Spielstände. Android gibt es keiner anderen App heraus. Auch WLAN-Kennwörter, Wecker und die Anordnung auf dem Startbildschirm bleiben außen vor.</li>
          <li><strong>iPhone und iPad:</strong> Apple erlaubt einer Verwaltung keine solche Sicherung. Dort hilft nur die iCloud-Sicherung.</li></ul></section>
    </template>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import LiveStrip from '../../components/LiveStrip.vue'
import { useAuthStore } from '../../stores/auth'
import { fmtAgo } from '../../utils/rmm'
import { backupConsent, backupGaps, everything, kb } from '../../utils/mdm'
import { every } from '../../utils/poll'

const auth = useAuthStore()
const data = ref(null)
const settings = ref({})
const error = ref('')
const notice = ref('')
const busy = ref(false)
let timer
const gaps = computed(() => backupGaps(settings.value, data.value.kinds))
/** Liegt das Gesicherte woanders als auf dem Server? Dann: wo, wie viel, was noch wartet. */
const place = computed(() => {
  const p = data.value.place
  if (!p || (!p.id && !p.away)) return ''
  const files = n => number(n, 'eine Datei', 'Dateien')
  if (!p.id) return `Neues bleibt auf diesem Server. An einem Ort außerhalb liegen noch ${files(p.away)} (${kb(p.away_size)}).`
  return [`Ablageort: ${p.name || 'fehlt'}${p.away ? `, dort liegen ${files(p.away)} (${kb(p.away_size)})` : ''}.`,
    p.waiting && `Auf dem Weg dorthin: ${files(p.waiting)} (${kb(p.waiting_size)}).`,
    p.error && `Gerade geht es nicht weiter: ${p.error} Bis dahin bleibt alles auf diesem Server; RIMPERIO versucht es alle fünf Minuten wieder.`].filter(Boolean).join(' ')
})
const number = (n, one, many) => (n === 1 ? one : n ? `${n.toLocaleString('de')} ${many}` : '')
const saved = d => [number(d.apps, 'eine App', 'Apps'), number(d.media.present, 'eine Datei', 'Dateien'), ...d.data.map(k => (k.key === 'wallpaper' && k.text ? k.label : k.text))].filter(Boolean).join(', ')
/** Was offen ist. Was die Person am Handy selbst ausgeschaltet hat, zählt nicht. */
function open(d) {
  if (!d.active || !d.enrolled) return settings.value.app_backup && d.enrolled && d.problem ? [d.problem] : []
  const ask = backupConsent(d)
  return [ask.length && `Am Handy noch nicht erlaubt: ${ask.join(', ')}. Dort in „MDM RIMPERIO“ unter „Sicherung“ auf „Ansehen und entscheiden“ tippen.`,
    d.problem, d.last.error, d.media.active && !['grant', 'off', 'part'].includes(d.media.state) && d.media.problem,
    ...d.data.filter(k => k.state === 'error').map(k => `${k.label}: ${k.error}`)].filter(Boolean)
}
async function load() {
  try {
    const [found, org] = await Promise.all([auth.api('/api/mdm/backups'), auth.api('/api/mdm/org')])
    settings.value = org.settings; data.value = found; error.value = ''
  } catch (e) { error.value = e.message }
}
async function act(work, text) {
  busy.value = true; notice.value = ''; error.value = ''
  let failed = ''
  try { await work(); notice.value = text } catch (e) { failed = e.message } finally { busy.value = false }
  await load()
  if (failed) error.value = failed
}
const run = d => act(() => auth.api(`/api/mdm/devices/${d.device_id}/backups/run`, { method: 'POST' }), `${d.name} sichert jetzt. Hochgeladen wird nur im WLAN.`)
const all = () => act(() => auth.api('/api/mdm/org', { method: 'PUT', body: { settings: everything(data.value.kinds) } }), 'Eingeschaltet. Auf den Handys erscheint gleich eine Nachfrage.')
onMounted(() => { load(); timer = every(load, 15000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.ba-gap { margin-bottom: 1rem; }
.ba-right { text-align: right; }
.ba-facts { display: grid; gap: .6rem; padding-left: 2.25rem; list-style: disc; }
</style>
