<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - SSH-Härtung eines Linux-Rechners über den Agent
                   (ab 0.55): Stand von sshd, härten (nur Schlüssel, root aus
                   bzw. nur mit Schlüssel, SSH-CA aus OpenBao), in einer zweiten
                   Sitzung prüfen und bestätigen - sonst Rückfall auf dem Rechner
     ============================================================================== -->
<template>
  <div>
    <h3 class="sh-h">SSH-Härtung
      <span v-if="job" class="badge" :class="BADGE[job.status] || 'badge-neutral'">{{ job.label }}</span>
    </h3>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="!st" class="rmm-muted">Lade …</p>
    <p v-else-if="!st.supported" class="rmm-muted">{{ st.reason }}</p>
    <template v-else>
      <p v-if="r.rimperio_server === 'yes'" class="rmm-note is-info">
        Das ist der RIMPERIO-Server selbst – SSH härtet dort der Host-Helfer (Einstellungen → Terminal).
      </p>
      <p v-else-if="r.include === 'no'" class="rmm-note is-error">
        <code>/etc/ssh/sshd_config</code> bindet <code>sshd_config.d</code> nicht ein – RIMPERIO kann hier nichts einstellen.
      </p>

      <!-- Wartet auf Bestätigung -->
      <div v-if="job?.status === 'testing'" class="rmm-note is-warning sh-test">
        <p><b>Jetzt prüfen:</b> in einer <b>zweiten</b> Sitzung per Schlüssel anmelden (die offene nicht schließen).
          Klappt das, bestätigen. Sonst nimmt der Rechner die Änderung um <b>{{ fmtClock(job.rollback_at) }}</b> selbst
          zurück – auch wenn RIMPERIO ihn nicht mehr erreicht.</p>
        <div v-if="auth.isAdmin" class="sh-actions">
          <button class="btn btn-primary btn-sm" :disabled="busy" @click="act('confirm')">Anmeldung klappt – bestätigen</button>
          <button class="btn btn-danger btn-sm" :disabled="busy" @click="act('revert')">Sofort zurücknehmen</button>
        </div>
      </div>
      <p v-else-if="job?.status === 'need_confirm'" class="rmm-note is-warning">{{ job.error }}</p>
      <p v-else-if="job?.status === 'failed'" class="rmm-note is-error">{{ job.error }}</p>
      <p v-else-if="job?.status === 'rolled_back'" class="rmm-note is-warning">
        Ohne Bestätigung zurückgenommen – der Rechner läuft wieder mit den Einstellungen von vorher.
      </p>

      <p v-if="!st.report" class="rmm-muted">Noch kein Stand – „Stand abfragen“ fragt sshd auf dem Rechner.</p>
      <table v-else class="table sh-table">
        <tbody>
          <tr><th>Anmeldung mit Passwort</th><td><span class="badge" :class="r.password_authentication === 'no' ? 'badge-success' : 'badge-warning'">
            {{ r.password_authentication === 'no' ? 'aus' : 'an' }}</span>
            <span v-if="r.kbd_interactive && r.kbd_interactive !== 'no'" class="rmm-muted sh-small"> (Tastatur-interaktiv an)</span></td></tr>
          <tr><th>root</th><td><span class="badge" :class="ROOT_BADGE[r.permit_root_login] || 'badge-warning'">
            {{ ROOT_LABEL[r.permit_root_login] || r.permit_root_login || '?' }}</span></td></tr>
          <tr><th>Konten mit Schlüssel</th><td>{{ r.key_accounts || 'keine' }}<span v-if="r.root_keys === 'yes'"> · root</span></td></tr>
          <tr><th>SSH-CA aus OpenBao</th><td>
            <span v-if="st.ca_trusted" class="badge badge-success">vertraut</span>
            <span v-else-if="r.ca && r.ca !== 'none'" class="badge badge-warning">andere CA</span>
            <span v-else class="badge badge-neutral">nein</span></td></tr>
          <tr><th>RIMPERIO-Einstellungen</th><td>{{ LEVEL[r.hardened] || 'keine' }}</td></tr>
          <tr><th>Stand</th><td class="rmm-muted">{{ fmtAgo(st.report_at) }}</td></tr>
        </tbody>
      </table>

      <form v-if="auth.isAdmin && r.rimperio_server !== 'yes'" class="sh-form" @submit.prevent="apply">
        <label>Stufe
          <select v-model="level" class="input">
            <option v-for="l in st.levels" :key="l.value" :value="l.value">{{ l.label }}</option>
          </select>
        </label>
        <label class="sh-check" :title="st.openbao_ca ? st.openbao_ca : 'Keine SSH-CA in OpenBao'">
          <input v-model="useCa" type="checkbox" :disabled="!st.openbao_ca"> SSH-CA aus OpenBao vertrauen
        </label>
        <label v-if="job?.status === 'need_confirm' || force" class="sh-check">
          <input v-model="force" type="checkbox"> trotzdem (kein Konto hat einen Schlüssel)
        </label>
        <div class="sh-actions">
          <button type="button" class="btn btn-secondary btn-sm" :disabled="busy || running" @click="act('status')">
            <AppIcon name="refresh" :size="16" /> Stand abfragen</button>
          <button type="submit" class="btn btn-primary btn-sm" :disabled="busy || running || job?.status === 'testing'">Härten</button>
          <button v-if="r.hardened && r.hardened !== 'none'" type="button" class="btn btn-ghost btn-sm"
                  :disabled="busy || running" @click="act('revert')">Zurücknehmen</button>
        </div>
        <p class="rmm-muted sh-small">
          Schreibt <code>/etc/ssh/sshd_config.d/09-rimperio-agent.conf</code>, prüft mit <code>sshd -t</code>, lädt sshd neu und
          fragt ihn danach, was er anbietet. Klappt etwas nicht, ist sofort der alte Stand zurück; sonst läuft ein Rückfall
          ({{ st.rollback_minutes }} Minuten), bis du bestätigst.
        </p>
      </form>
    </template>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useAuthStore } from '../stores/auth'
import AppIcon from './AppIcon.vue'
import { fmtAgo } from '../utils/rmm'
import { serverDate } from '../utils/time'

const props = defineProps({ uid: { type: String, required: true }, hostname: { type: String, default: '' } })
const auth = useAuthStore()
const st = ref(null)
const error = ref('')
const busy = ref(false)
const level = ref('strict')
const useCa = ref(false)
const force = ref(false)
let timer = null
let stopped = false

const BADGE = { queued: 'badge-primary', running: 'badge-primary', done: 'badge-success', testing: 'badge-warning',
  hardened: 'badge-success', need_confirm: 'badge-warning', rolled_back: 'badge-warning', reverted: 'badge-neutral',
  failed: 'badge-danger' }
const ROOT_LABEL = { no: 'gesperrt', 'without-password': 'nur mit Schlüssel', 'prohibit-password': 'nur mit Schlüssel',
  'forced-commands-only': 'nur feste Befehle', yes: 'erlaubt (auch Passwort)' }
const ROOT_BADGE = { no: 'badge-success', 'without-password': 'badge-success', 'prohibit-password': 'badge-success',
  'forced-commands-only': 'badge-success', yes: 'badge-danger' }
const LEVEL = { strict: 'nur Schlüssel, root gesperrt', keys: 'nur Schlüssel, root nur mit Schlüssel', none: 'keine' }

const job = computed(() => st.value?.job || null)
const r = computed(() => st.value?.report || {})
const running = computed(() => ['queued', 'running'].includes(job.value?.status))

function fmtClock (v) {
  const d = serverDate(v)
  return isNaN(d) ? '?' : d.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' })
}

async function load () {
  try {
    st.value = await auth.api(`/api/rmm/agents/${encodeURIComponent(props.uid)}/ssh-harden`)
    if (st.value.openbao_ca && !st.value.report) useCa.value = true
    error.value = ''
  } catch (e) { error.value = e.message }
}

function schedule () {
  if (stopped) return
  clearTimeout(timer)
  const fast = running.value || job.value?.status === 'testing'
  timer = setTimeout(async () => { await load(); schedule() }, fast ? 3000 : 20000)
}

async function act (op, extra = {}) {
  busy.value = true; error.value = ''
  try {
    st.value = await auth.api(`/api/rmm/agents/${encodeURIComponent(props.uid)}/ssh-harden`,
      { method: 'POST', body: { op, ...extra } })
    schedule()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}

function apply () {
  const name = props.hostname || 'diesem Rechner'
  if (!confirm(`SSH auf ${name} härten (${LEVEL[level.value]})?\n\nPasswort-Anmeldung wird abgeschaltet. ` +
    'Halte eine Sitzung offen und prüfe danach in einer zweiten, ob die Anmeldung per Schlüssel klappt.')) return
  act('apply', { level: level.value, use_ca: useCa.value, force: force.value })
}

onMounted(async () => { await load(); schedule() })
onUnmounted(() => { stopped = true; clearTimeout(timer) })
</script>

<style scoped>
.sh-h { display: flex; align-items: baseline; gap: .6rem; margin: 1.5rem 0 .5rem; font-size: 1.05rem; }
.sh-table th { width: 14rem; font-weight: 600; }
.sh-small { font-size: .85rem; }
.sh-form { display: flex; flex-wrap: wrap; gap: .75rem 1.25rem; align-items: flex-end; margin-top: .75rem; }
.sh-form label { display: flex; flex-direction: column; gap: .25rem; font-size: .9rem; }
.sh-form .sh-check { flex-direction: row; align-items: center; gap: .4rem; }
.sh-actions { display: flex; flex-wrap: wrap; gap: .5rem; }
.sh-test p { margin: 0 0 .5rem; }
</style>
