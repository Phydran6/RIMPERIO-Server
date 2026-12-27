<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Geraete -> NAS & Spezialsysteme -> Raspberry Pi & Co.

     Ein Raspberry Pi ist ein Linux-Rechner: er bekommt den normalen Agent
     (arm64, armv7 oder armv6 - der Installer waehlt selbst) und damit Shell,
     Updates, Checks und Rechner-Sicherungen. Hier steht je Board eine Karte:
     Auslastung, Stand des Patchmanagements und was nur Einplatinenrechner
     haben - SoC-Temperatur und Drosselung (Unterspannung!). Darunter Pis, die
     nur Logs schicken oder gar keinen Agent haben, mit dem Weg zum Nachruesten.
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Raspberry Pi & Spezialsysteme</h1>
        <p class="page-subtitle">
          Einplatinenrechner (Raspberry Pi, andere ARM-Boards) mit RIMPERIO-Agent: Updates, Checks, Konsole und
          <router-link to="/backups/jobs">Sicherungen</router-link> wie bei jedem Rechner, dazu Temperatur und Drosselung.
          Sie stehen auch unter <router-link to="/rmm">Rechner</router-link> und im
          <router-link to="/rmm/patches">Patch-Center</router-link>.
        </p>
      </div>
      <button class="btn btn-secondary btn-sm" :disabled="busy" @click="load"><AppIcon name="refresh" :size="15" /> Neu laden</button>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <div class="sp-kpis">
      <div v-for="k in kpis" :key="k.label" class="stat-card" :class="{ 'is-alert': k.alert }">
        <span class="stat-label">{{ k.label }}</span><span class="stat-value">{{ k.value }}</span>
      </div>
    </div>

    <!-- Ohne Fernwartung: zuerst, denn hier passiert ohne Zutun nichts -->
    <section v-if="missing.length" class="card">
      <div class="card-header"><h2 class="card-title">Ohne Fernwartung <span class="rmm-muted">{{ missing.length }}</span></h2>
        <router-link to="/discovery" class="btn btn-ghost btn-sm">Netzwerksuche</router-link></div>
      <p class="card-body rmm-muted">Auf diesen Pis fehlt der RIMPERIO-Agent – deshalb gibt es für sie keine Updates, Checks und Konsole.
        „Nur Logs“ heißt: Der frühere Log-Agent oder Syslog liefert schon, mehr aber nicht. Beim Nachrüsten bleiben Gerät und Logs erhalten.</p>
      <div class="rmm-table-wrap">
        <table class="table">
          <thead><tr><th>Name</th><th>IP</th><th>Erkannt</th><th>Stand</th><th></th></tr></thead>
          <tbody>
            <tr v-for="d in missing" :key="d.key">
              <td><strong>{{ d.hostname || '–' }}</strong><div class="rmm-muted rmm-code">{{ d.mac }}</div></td>
              <td class="rmm-code">{{ d.ip || '–' }}</td>
              <td>{{ d.os_guess || 'Raspberry Pi' }}</td>
              <td><span v-if="d.logs" class="badge badge-warning" :title="`Letzte Logzeile: ${fmtAgo(d.last_seen)}`">Nur Logs</span>
                <span v-else class="badge badge-neutral">Kein Agent</span></td>
              <td class="sp-right">
                <router-link v-if="d.ssh && auth.isAdmin" class="btn btn-primary btn-sm"
                             :to="{ path: '/discovery', query: { ip: d.ip, onboard: 1 } }">{{ d.logs ? 'Per SSH nachrüsten' : 'Per SSH einbinden' }}</router-link>
                <router-link v-else-if="auth.isAdmin" class="btn btn-secondary btn-sm" to="/rmm">Befehl anzeigen</router-link>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <section v-if="!data.agents.length" class="card">
      <p class="card-body rmm-muted">{{ loaded ? 'Noch kein Einplatinenrechner mit RIMPERIO-Agent.' : 'Wird geladen …' }}</p>
    </section>

    <div class="sp-grid">
      <article v-for="a in data.agents" :key="a.agent_uid" class="card sp-board">
        <div class="card-header">
          <div class="sp-title">
            <h2 class="card-title"><span class="rmm-dot" :class="a.online ? 'is-online' : 'is-offline'" />
              <router-link :to="agentLink(a)">{{ a.hostname }}</router-link></h2>
            <div class="rmm-muted">{{ a.model || 'Einplatinenrechner' }}</div>
          </div>
          <span class="rmm-muted">{{ a.online ? 'online' : fmtAgo(a.last_seen) }}</span>
        </div>
        <div class="card-body sp-body">
          <div class="rmm-muted">{{ [a.os, a.arch, a.ip].filter(Boolean).join(' · ') }}<template v-if="a.agent_version"> · Agent {{ a.agent_version }}</template></div>

          <dl class="sp-metrics">
            <div><dt>CPU</dt><dd :class="loadClass(a.cpu)">{{ fmtPct(a.cpu) }}</dd></div>
            <div><dt>RAM</dt><dd :class="loadClass(a.mem)">{{ fmtPct(a.mem) }}</dd></div>
            <div><dt>Speicher</dt><dd :class="loadClass(a.disk)">{{ fmtPct(a.disk) }}</dd></div>
            <div><dt>SoC</dt><dd :class="a.temp_c >= 80 ? 'is-bad' : a.temp_c >= 70 ? 'is-warn' : ''">{{ a.temp_c != null ? a.temp_c + ' °C' : '–' }}</dd></div>
          </dl>

          <div class="sp-line"><span class="rmm-muted">Drosselung</span>
            <span>
              <span v-if="!a.throttled" class="rmm-muted">nicht gemeldet</span>
              <span v-else-if="!(a.throttled_text || []).length" class="badge badge-success">nein</span>
              <template v-else><span v-for="t in a.throttled_text" :key="t" class="badge" :class="t.includes('jetzt') ? 'badge-danger' : 'badge-warning'">{{ t }}</span></template>
            </span></div>

          <div class="sp-line"><span class="rmm-muted">Updates</span>
            <span>
              <span v-if="a.patches.running" class="badge badge-primary">werden installiert</span>
              <span v-if="a.patches.needs_approval" class="badge badge-warning">{{ a.patches.needs_approval }} brauchen Freigabe</span>
              <span v-if="a.patches.planned" class="badge badge-primary">{{ a.patches.planned }} eingeplant</span>
              <span v-if="a.patches.failed" class="badge badge-danger">{{ a.patches.failed }} fehlgeschlagen</span>
              <span v-if="a.patches.reboot_pending" class="badge badge-warning">Neustart ausstehend</span>
              <span v-if="!a.patches.scanned_at" class="rmm-muted">noch nicht gesucht</span>
              <span v-else-if="!a.open_patches && !a.patches.failed && !a.patches.running" class="badge badge-success">nichts offen</span>
            </span></div>
          <div class="sp-line"><span class="rmm-muted">Letzte Suche</span>
            <span>{{ a.patches.scanned_at ? fmtAgo(a.patches.scanned_at) : '–' }}<template v-if="a.patches.policy"> · Richtlinie „{{ a.patches.policy }}“</template></span></div>

          <p v-if="a.patches.systems_unconfirmed" class="rmm-note is-warning sp-hint">Installiert wird erst, wenn die Systemliste bestätigt ist:
            <router-link class="sp-link" :to="{ path: '/rmm/patches', query: { tab: 'systems' } }">Systeme prüfen</router-link></p>
          <p v-for="h in a.hints" :key="h" class="rmm-note is-info sp-hint">{{ h }}</p>

          <div class="sp-actions">
            <router-link class="btn btn-primary btn-sm" :to="agentLink(a, 'patches')">Updates</router-link>
            <button v-if="auth.isAdmin" class="btn btn-secondary btn-sm" :disabled="!a.online || busyUid === a.agent_uid" @click="scan(a)">Updates suchen</button>
            <router-link class="btn btn-secondary btn-sm" :to="agentLink(a, 'console')">Konsole</router-link>
            <router-link class="btn btn-ghost btn-sm" :to="agentLink(a, 'checks')">Checks</router-link>
            <router-link class="btn btn-ghost btn-sm" :to="{ path: '/backups/jobs', query: { new: 'files', agent: a.agent_uid } }">Sichern</router-link>
            <template v-if="auth.isAdmin">
              <button class="btn btn-ghost btn-sm" :disabled="!a.online || busyUid === a.agent_uid" @click="piCheck(a)">Zustand prüfen</button>
              <button class="btn btn-ghost btn-sm" :disabled="!a.online || busyUid === a.agent_uid" @click="reboot(a)">Neustart</button>
            </template>
          </div>
        </div>
      </article>
    </div>

    <div v-if="report" class="modal-backdrop" @click.self="report = null">
      <div class="modal max-w-2xl">
        <div class="card-header"><h2 class="card-title">Zustand: {{ report.host }}</h2>
          <button class="btn-icon" aria-label="Schließen" @click="report = null"><AppIcon name="close" :size="18" /></button></div>
        <div class="card-body">
          <p v-if="report.waiting" class="rmm-muted">Der Pi prüft … (bis zu einer Minute)</p>
          <pre v-else class="sp-pre">{{ report.text }}</pre>
        </div>
      </div>
    </div>

    <section class="card">
      <div class="card-header"><h2 class="card-title">Agent von Hand installieren</h2></div>
      <div class="card-body space-y-2 text-sm">
        <p>Wie bei jedem Linux-Rechner: Den fertigen Befehl gibt es unter <router-link to="/rmm">Rechner → Agent hinzufügen</router-link>.
          Der Installer erkennt 64 und 32 Bit selbst, bis zum Pi Zero.</p>
        <p class="rmm-muted">„Unterspannung“ heißt fast immer: Netzteil zu schwach oder Kabel zu dünn – Ursache Nummer eins für kaputte SD-Karten.</p>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import { fmtAgo, fmtPct, loadClass } from '../utils/rmm'

const auth = useAuthStore()
const data = ref({ agents: [], log_only: [], discovered: [] })
const loaded = ref(false)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const busyUid = ref('')
const report = ref(null)

const missing = computed(() => [
  ...data.value.log_only.map(d => ({ ...d, key: `a${d.id}`, logs: true })),
  ...data.value.discovered.map(d => ({ ...d, key: `d${d.id}`, logs: false })),
])
const kpis = computed(() => {
  const a = data.value.agents
  const sum = f => a.reduce((n, x) => n + f(x), 0)
  const failed = sum(x => x.patches.failed)
  return [
    { label: 'Online', value: `${a.filter(x => x.online).length} / ${a.length}` },
    { label: 'Offene Updates', value: sum(x => x.open_patches) },
    { label: 'Fehlgeschlagen', value: failed, alert: failed > 0 },
    { label: 'Neustart ausstehend', value: a.filter(x => x.patches.reboot_pending).length },
    { label: 'Ohne Fernwartung', value: missing.value.length, alert: missing.value.length > 0 },
  ]
})
const agentLink = (a, tab) => ({ path: `/rmm/agents/${a.agent_uid}`, query: tab ? { tab } : {} })

async function waitFor(uid, id) {
  for (let i = 0; i < 40; i++) {
    await new Promise(r => setTimeout(r, 2500))
    const list = await auth.api(`/api/rmm/agents/${uid}/commands?limit=20`)
    const c = list.find(x => x.id === id)
    if (c && !['pending', 'running'].includes(c.status)) return c
  }
  return null
}
async function scan(a) {
  busyUid.value = a.agent_uid
  notice.value = ''
  try {
    await auth.api(`/api/patching/agents/${a.agent_uid}/scan`, { method: 'POST' })
    notice.value = `${a.hostname}: Update-Suche gestartet. Das Ergebnis steht in ein paar Minuten hier.`
    error.value = ''
    await load()
  } catch (e) { error.value = e.message } finally { busyUid.value = '' }
}
async function piCheck(a) {
  busyUid.value = a.agent_uid
  report.value = { host: a.hostname, waiting: true, text: '' }
  try {
    const cmd = await auth.api(`/api/rmm/agents/${a.agent_uid}/pi-check`, { method: 'POST' })
    const done = await waitFor(a.agent_uid, cmd.id)
    report.value = { host: a.hostname, waiting: false,
      text: done ? ((done.stdout || '') + (done.stderr ? '\n' + done.stderr : '')).trim() || '(keine Ausgabe)' : 'Keine Antwort vom Pi – ist er online?' }
  } catch (e) { report.value = { host: a.hostname, waiting: false, text: 'Fehler: ' + e.message } } finally { busyUid.value = '' }
}
async function reboot(a) {
  if (!confirm(`${a.hostname} in einer Minute neu starten?`)) return
  busyUid.value = a.agent_uid
  try {
    await auth.api(`/api/rmm/agents/${a.agent_uid}/reboot?delay=1`, { method: 'POST' })
    error.value = ''
    notice.value = `${a.hostname}: Neustart in einer Minute geplant.`
  } catch (e) { error.value = e.message } finally { busyUid.value = '' }
}

async function load() {
  busy.value = true
  try {
    data.value = await auth.api('/api/nas/special')
    loaded.value = true
    error.value = ''
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
onMounted(load)
</script>

<style scoped>
.is-bad { color: var(--color-danger); font-weight: 600; }
.is-warn { color: var(--color-warning); }
.card { margin-bottom: 1rem; }
.sp-kpis { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fill, minmax(10rem, 1fr)); margin-bottom: 1rem; }
.stat-card.is-alert .stat-value { color: var(--color-warning); }
.sp-grid { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fill, minmax(min(24rem, 100%), 1fr)); margin-bottom: 1rem; }
.sp-board { margin-bottom: 0; }
.sp-title { min-width: 0; }
.sp-title .rmm-dot { margin-right: .5rem; }
.sp-link { color: var(--color-primary); text-decoration: underline; }
.sp-body { display: flex; flex-direction: column; gap: .75rem; font-size: .875rem; }
.sp-metrics { display: grid; grid-template-columns: repeat(4, 1fr); gap: .5rem; }
.sp-metrics dt { font-size: .75rem; color: var(--color-text-muted); }
.sp-metrics dd { font-size: 1.05rem; font-variant-numeric: tabular-nums; }
.sp-line { display: flex; justify-content: space-between; gap: 1rem; }
.sp-line > span:last-child { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: .25rem; text-align: right; }
.sp-hint { margin: 0; }
.sp-actions { display: flex; flex-wrap: wrap; gap: .3rem; }
.sp-right { text-align: right; }
.sp-pre { white-space: pre-wrap; font-size: .8rem; max-height: 60vh; overflow: auto; background: var(--color-surface-2, rgba(0,0,0,.05)); padding: .75rem; border-radius: .5rem; }
</style>
