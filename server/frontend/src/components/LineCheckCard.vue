<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.27.18.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Provider-Check einer Leitung: Status, letzte Messung
                   gegen die Erwartung (Modem bzw. Vertrag), Verlauf Download und
                   Upload, letzte Messungen, Jetzt messen und Einstellungen.
                   Steht auf der FRITZ!Box-Seite, beim SNMP-Geraet
                   (Digitalisierungsbox) und unter Geraete -> Provider-Check.
     ============================================================================== -->
<template>
  <div class="lc">
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <div v-if="!c && gone && !error" class="rmm-note">
      <p>Der Provider-Check für dieses Modem wurde entfernt.</p>
      <div v-if="auth.isAdmin" class="rmm-actions">
        <button class="btn btn-secondary btn-sm" :disabled="saving" @click="restore">Wieder anlegen</button>
      </div>
    </div>
    <p v-else-if="!c && loaded && !error" class="rmm-muted">Noch kein Provider-Check – RIMPERIO legt ihn in der nächsten Minute von selbst an.</p>

    <template v-if="c">
      <section class="card">
        <div class="card-header">
          <h2 class="card-title">
            {{ title || 'Provider-Check' }}
            <span class="badge" :class="STATUS[c.status]?.[0] || 'badge-neutral'">{{ STATUS[c.status]?.[1] || c.status }}</span>
            <span v-if="!c.enabled" class="badge badge-neutral">aus</span>
          </h2>
          <div v-if="auth.isAdmin" class="rmm-actions">
            <button class="btn btn-secondary btn-sm" :disabled="running || !c.enabled" @click="runNow">
              <AppIcon name="refresh" :size="15" /> {{ running ? 'Misst … (ca. 30 s)' : 'Jetzt messen' }}</button>
            <button class="btn btn-ghost btn-sm" @click="openEdit">Einstellungen</button>
          </div>
        </div>
        <div class="card-body text-sm space-y-3">
          <p v-if="c.text" class="rmm-note lc-pre" :class="c.status === 'fault' ? 'is-error' : ''">{{ c.text }}</p>
          <p v-if="c.hint" class="rmm-note">{{ c.hint }}</p>
          <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

          <dl class="lc-facts">
            <div><dt>Download</dt><dd>
              <strong :class="lowDown ? 'is-bad' : ''">{{ mb(last.down_mbps) }}</strong>
              <div class="rmm-muted">erwartet {{ mb(last.expected_down_mbps) }}{{ pct(last.down_mbps, last.expected_down_mbps) }}</div></dd></div>
            <div><dt>Upload</dt><dd>
              <strong :class="lowUp ? 'is-bad' : ''">{{ mb(last.up_mbps) }}</strong>
              <div class="rmm-muted">erwartet {{ mb(last.expected_up_mbps) }}{{ pct(last.up_mbps, last.expected_up_mbps) }}</div></dd></div>
            <div><dt>Ping</dt><dd>{{ last.ping_ms != null ? fmtNum(last.ping_ms) + ' ms' : '–' }}
              <div class="rmm-muted">{{ last.jitter_ms != null ? 'Schwankung ' + fmtNum(last.jitter_ms) + ' ms' : 'nur aufgezeichnet' }}</div></dd></div>
            <div><dt>Leitung laut Modem</dt><dd>{{ mb(last.sync_down_mbps) }} ↓ · {{ mb(last.sync_up_mbps) }} ↑
              <div class="rmm-muted">{{ basisLabel }}</div></dd></div>
            <div><dt>Median 24 h</dt><dd>{{ mb(c.median?.down_mbps) }} ↓ · {{ mb(c.median?.up_mbps) }} ↑
              <div class="rmm-muted">{{ c.median?.count || 0 }} Messungen</div></dd></div>
            <div><dt>Gemessen</dt><dd>{{ fmtAgo(c.last_run_at) }}
              <div class="rmm-muted">nächste {{ c.next_run_at ? fmtTime(c.next_run_at) : '–' }} · alle {{ c.interval_min }} min</div></dd></div>
            <div><dt>Misst</dt><dd>
              <template v-if="c.agent"><span class="rmm-dot" :class="c.agent.ready ? 'is-online' : 'is-offline'" /> {{ c.agent.hostname }}
                <div class="rmm-muted">{{ !c.agent.live ? 'nicht verbunden' : (c.agent.capable ? 'bereit' : 'Agent zu alt (ab 0.23.0)') }}</div></template>
              <span v-else class="rmm-muted">kein Agent</span></dd></div>
            <div><dt>Meldet</dt><dd>unter {{ c.threshold_pct }} % länger als {{ fmtNum(c.window_hours) }} h
              <div class="rmm-muted">{{ c.booked_down_mbps || c.booked_up_mbps ? `Vertrag ${mb(c.booked_down_mbps)} / ${mb(c.booked_up_mbps)}` : 'Erwartung: Leitung laut Modem' }}</div></dd></div>
          </dl>
          <p v-if="lastDetail.local_limit_mbps" class="rmm-muted">Der messende Rechner hängt
            {{ /802\.11|wlan/i.test(lastDetail.local_interface || '') ? 'am WLAN' : 'an einem Port' }} mit höchstens etwa
            {{ mb(lastDetail.local_limit_mbps) }} – die Erwartung ist darauf gedeckelt. Für genauere Werte einen Agent per Kabel wählen.</p>
          <p v-if="lastDetail.wan_down_mbps != null" class="rmm-muted">Zähler der Box während des Tests:
            {{ mb(lastDetail.wan_down_mbps) }} ↓ · {{ mb(lastDetail.wan_up_mbps) }} ↑ (Agent allein {{ mb(lastDetail.agent_down_mbps) }} ↓ ·
            {{ mb(lastDetail.agent_up_mbps) }} ↑) – das Höhere zählt.</p>
        </div>
      </section>

      <div class="lc-grid">
        <section class="card">
          <div class="card-header"><h2 class="card-title">Download <span class="rmm-muted">· 7 Tage</span></h2></div>
          <div class="card-body"><MetricChart :points="series('down_mbps')" unit="bit/s" label="Download" /></div>
        </section>
        <section class="card">
          <div class="card-header"><h2 class="card-title">Upload <span class="rmm-muted">· 7 Tage</span></h2></div>
          <div class="card-body"><MetricChart :points="series('up_mbps')" unit="bit/s" label="Upload" /></div>
        </section>
      </div>

      <section class="card">
        <div class="card-header"><h2 class="card-title">Letzte Messungen</h2></div>
        <div class="rmm-table-wrap">
          <table class="table">
            <thead><tr><th>Zeit</th><th>Ergebnis</th><th>Download</th><th>Upload</th><th>Ping</th><th>Erwartet</th></tr></thead>
            <tbody>
              <tr v-if="!recent.length"><td colspan="6" class="rmm-muted">Noch keine Messung.</td></tr>
              <tr v-for="s in recent" :key="s.id">
                <td>{{ fmtTime(s.ts) }}</td>
                <td><span class="badge" :class="VERDICT[s.verdict]?.[0] || 'badge-neutral'">{{ VERDICT[s.verdict]?.[1] || s.verdict }}</span>
                  <div v-if="s.error" class="rmm-muted lc-err">{{ s.error }}</div></td>
                <td>{{ mb(s.down_mbps) }}</td>
                <td>{{ mb(s.up_mbps) }}</td>
                <td>{{ s.ping_ms != null ? fmtNum(s.ping_ms) + ' ms' : '–' }}</td>
                <td class="rmm-muted">{{ mb(s.expected_down_mbps) }} / {{ mb(s.expected_up_mbps) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <!-- Einstellungen ------------------------------------------------------- -->
    <div v-if="edit" class="modal-backdrop" @click.self="edit = null">
      <div class="modal max-w-2xl">
        <div class="card-header">
          <h2 class="card-title">Provider-Check einstellen</h2>
          <button class="btn-icon" aria-label="Schließen" @click="edit = null"><AppIcon name="close" :size="18" /></button>
        </div>
        <div class="card-body text-sm space-y-3">
          <p class="rmm-muted">Alle {{ edit.interval_min }} Minuten misst ein Agent im Netz des Modems Download und Upload.
            Eine Störung meldet RIMPERIO erst, wenn die Leitung länger als {{ fmtNum(edit.window_hours) }} h unter
            {{ edit.threshold_pct }} % der Erwartung liegt (mindestens {{ Math.round(rules.bad_share * 100) }} % der Messungen
            in dieser Zeit). Zwei gute Messungen hintereinander beenden sie. Latenz wird nur aufgezeichnet.</p>
          <div class="rmm-form">
            <label>Name<input v-model="edit.name" class="input" /></label>
            <label class="pol-check"><input v-model="edit.enabled" type="checkbox" /> Check eingeschaltet</label>
            <label>Vertrag Download (Mbit/s)<input v-model.number="edit.booked_down_mbps" type="number" min="0" step="any" class="input" placeholder="leer = laut Modem" /></label>
            <label>Vertrag Upload (Mbit/s)<input v-model.number="edit.booked_up_mbps" type="number" min="0" step="any" class="input" placeholder="leer = laut Modem" /></label>
            <label>Schwelle (% der Erwartung)<input v-model.number="edit.threshold_pct" type="number" min="5" max="100" class="input" /></label>
            <label>Melden nach (Stunden)<input v-model.number="edit.window_hours" type="number" min="0.5" max="72" step="0.5" class="input" /></label>
            <label>Messen alle (Minuten)<input v-model.number="edit.interval_min" type="number" min="10" max="1440" class="input" /></label>
            <label>Messdauer je Richtung (s)<input v-model.number="edit.test_seconds" type="number" min="3" max="30" class="input" /></label>
            <label class="is-wide">Misst
              <select v-model="edit.agent_id" class="select">
                <option :value="0">Automatisch ({{ c.source === 'fritzbox' ? 'Sonde der FRITZ!Box' : (c.source === 'snmp' ? 'Agent, der das SNMP-Gerät abfragt' : 'gewählter Agent') }})</option>
                <option v-for="a in agents" :key="a.id" :value="a.id">{{ a.hostname }} · {{ a.site }}{{ !a.live ? ' · nicht verbunden' : (a.capable ? '' : ' · zu alt') }}</option>
              </select></label>
            <label v-if="canAssign" class="is-wide">Mandant
              <select v-model="edit.tenant_id" class="select">
                <option :value="0">Betreiber (ohne Mandant)</option>
                <option v-for="tn in tenantStore.tenants" :key="tn.id" :value="tn.id">{{ tn.name }}</option>
              </select>
              <span v-if="c.device" class="rmm-muted">{{ c.device.kind === 'fritzbox' ? 'Die FRITZ!Box' : 'Das SNMP-Gerät' }} „{{ c.device.name }}“ wandert mit.</span></label>
            <label class="is-wide">Speedtest-Dienst<input v-model="edit.test_url" class="input" :placeholder="rules.default_url" />
              <span class="rmm-muted">Leer = {{ rules.default_url }}. Ein eigener Dienst braucht dieselbe Schnittstelle (<span class="rmm-code">/__down?bytes=</span>, <span class="rmm-code">/__up</span>).</span></label>
          </div>
          <p class="rmm-muted">Jede Messung lädt je Richtung {{ edit.test_seconds }} s lang, so viel die Leitung hergibt – bei 250 Mbit/s etwa
            {{ Math.round(250 / 8 * edit.test_seconds) }} MB. Bei Volumentarifen (LTE) Intervall verlängern oder den Check abschalten.</p>
          <p v-if="edit.error" class="rmm-note is-error">{{ edit.error }}</p>
          <div class="rmm-actions">
            <button class="btn btn-primary btn-sm" :disabled="saving" @click="save">{{ saving ? 'Speichere …' : 'Speichern' }}</button>
            <button class="btn btn-danger btn-sm" :disabled="saving" @click="remove">Check entfernen</button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import { useTenantStore } from '../stores/tenantStore'
import AppIcon from './AppIcon.vue'
import MetricChart from './MetricChart.vue'
import { fmtAgo, fmtTime } from '../utils/rmm'
import { every } from '../utils/poll'

const props = defineProps({
  checkId: { type: [Number, String], default: null },
  fritzId: { type: [Number, String], default: null },
  snmpDeviceId: { type: [Number, String], default: null },
  title: { type: String, default: '' },
})
const emit = defineEmits(['removed', 'loaded'])
const auth = useAuthStore()
const tenantStore = useTenantStore()
const router = useRouter()
// Zuordnen darf nur der Betreiber (POST /api/tenants/assign)
const canAssign = computed(() => auth.isAdmin && tenantStore.enabled && tenantStore.isProvider)
const gone = ref(null)                                    // entfernter Check dieses Modems
const c = ref(null)
const loaded = ref(false)
const error = ref('')
const notice = ref('')
const running = ref(false)
const saving = ref(false)
const edit = ref(null)
const agents = ref([])
let timer = null

const STATUS = {
  ok: ['badge-success', 'in Ordnung'], degraded: ['badge-warning', 'zu langsam – beobachtet'],
  fault: ['badge-danger', 'Provider-Störung'], unknown: ['badge-neutral', 'ungeprüft'], error: ['badge-neutral', 'misst nicht'],
}
const VERDICT = {
  ok: ['badge-success', 'gut'], bad: ['badge-warning', 'zu langsam'], error: ['badge-danger', 'Fehler'],
  skipped: ['badge-neutral', 'übersprungen'], unknown: ['badge-neutral', 'ohne Sollwert'],
}
const last = computed(() => c.value?.last || {})
const lastDetail = computed(() => last.value.detail || {})
const rules = computed(() => c.value?.rules || { bad_share: 0.75, default_url: 'https://speed.cloudflare.com' })
const recent = computed(() => [...(c.value?.samples || [])].reverse().slice(0, 12))
const lowDown = computed(() => isLow(last.value.down_mbps, last.value.expected_down_mbps))
const lowUp = computed(() => isLow(last.value.up_mbps, last.value.expected_up_mbps))
const basisLabel = computed(() => {
  const b = lastDetail.value.basis || ''
  const acc = lastDetail.value.access ? `${lastDetail.value.access} · ` : ''
  if (b.startsWith('contract')) return acc + 'Erwartung laut Vertrag'
  if (b.startsWith('modem')) return acc + 'Erwartung laut Modem'
  return acc + 'keine Erwartung bekannt'
})

function isLow(v, e) { return e && v != null && v < e * (c.value?.threshold_pct || 50) / 100 }
function fmtNum(v) { return Number(v).toLocaleString('de-DE', { maximumFractionDigits: 1 }) }
function mb(v) { return v == null ? '–' : `${Number(v).toLocaleString('de-DE', { maximumFractionDigits: v >= 100 ? 0 : 1 })} Mbit/s` }
function pct(v, e) { return v != null && e ? ` · ${Math.round(v / e * 100)} %` : '' }
function series(key) {
  return (c.value?.samples || []).filter(s => s[key] != null && ['ok', 'bad'].includes(s.verdict))
    .map(s => ({ ts: s.ts, value: s[key] * 1e6 }))
}

async function resolveId() {
  if (props.checkId) return props.checkId
  const q = props.fritzId ? `fritz_id=${props.fritzId}` : `snmp_device_id=${props.snmpDeviceId}`
  const list = await auth.api(`/api/linechecks?${q}`)
  gone.value = list.length ? null : (await auth.api(`/api/linechecks?${q}&removed=true`))[0] || null
  return list[0]?.id || null
}
async function load() {
  try {
    const id = await resolveId()
    c.value = id ? await auth.api(`/api/linechecks/${id}?hours=168`) : null
    error.value = ''
    emit('loaded', c.value)
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}
async function runNow() {
  running.value = true; notice.value = ''; error.value = ''
  try {
    const r = await auth.api(`/api/linechecks/${c.value.id}/run`, { method: 'POST' })
    if (r.ok) notice.value = `Gemessen: ${mb(r.sample?.down_mbps)} ↓ · ${mb(r.sample?.up_mbps)} ↑`
    else error.value = r.error || r.sample?.error || 'Messung nicht möglich.'
    await load()
  } catch (e) { error.value = e.message } finally { running.value = false }
}
async function openEdit() {
  const x = c.value
  edit.value = { name: x.name, enabled: x.enabled, booked_down_mbps: x.booked_down_mbps, booked_up_mbps: x.booked_up_mbps,
    threshold_pct: x.threshold_pct, window_hours: x.window_hours, interval_min: x.interval_min, test_seconds: x.test_seconds,
    test_url: x.test_url, agent_id: x.agent_id || 0, tenant_id: x.tenant_id || 0, error: '' }
  try { agents.value = await auth.api('/api/linechecks/agents') } catch (e) { edit.value.error = e.message }
}
async function save() {
  const e = edit.value
  e.error = ''; saving.value = true
  const num = v => (v === '' || v == null ? null : Number(v))
  try {
    await auth.api(`/api/linechecks/${c.value.id}`, { method: 'PUT', body: {
      name: e.name, enabled: e.enabled, booked_down_mbps: num(e.booked_down_mbps), booked_up_mbps: num(e.booked_up_mbps),
      threshold_pct: e.threshold_pct, window_hours: e.window_hours, interval_min: e.interval_min,
      test_seconds: e.test_seconds, test_url: (e.test_url || '').trim(), agent_id: e.agent_id || null } })
    const moved = canAssign.value && e.tenant_id !== (c.value.tenant_id || 0)
    if (moved) await auth.api('/api/tenants/assign', { method: 'POST', body: { tenant_id: e.tenant_id, items: { line_checks: [c.value.id] } } })
    edit.value = null
    // Ansicht auf einen Mandanten eingeschraenkt: Der Check ist hier jetzt nicht mehr zu sehen.
    if (moved && tenantStore.scope) { router.push('/devices/linechecks'); return }
    notice.value = 'Gespeichert.'
    await load()
  } catch (err) { e.error = err.message } finally { saving.value = false }
}
async function remove() {
  if (!window.confirm(`Provider-Check „${c.value.name}“ samt Messungen entfernen?`)) return
  saving.value = true
  try {
    await auth.api(`/api/linechecks/${c.value.id}`, { method: 'DELETE' })
    edit.value = null; notice.value = ''
    if (!props.checkId) await load()
    emit('removed')
  } catch (e) { edit.value.error = e.message } finally { saving.value = false }
}
async function restore() {
  saving.value = true
  try { await auth.api(`/api/linechecks/${gone.value.id}/restore`, { method: 'POST' }); await load() } catch (e) { error.value = e.message } finally { saving.value = false }
}

watch(() => [props.checkId, props.fritzId, props.snmpDeviceId], load)
onMounted(() => { load(); timer = every(async () => { if (!running.value) await load() }, 60000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.lc { display: flex; flex-direction: column; gap: .75rem; }
.lc-facts { display: grid; grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr)); gap: .6rem 1rem; margin: 0; }
.lc-facts dt { color: var(--color-text-muted); font-size: .72rem; text-transform: uppercase; letter-spacing: .03em; }
.lc-facts dd { margin: 0; overflow-wrap: anywhere; }
.lc-facts .is-bad { color: var(--color-danger); }
.lc-grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(min(100%, 24rem), 1fr)); }
.lc-pre { white-space: pre-line; }
.lc-err { font-size: .75rem; max-width: 28rem; }
.pol-check { flex-direction: row !important; align-items: center; gap: .5rem !important; display: flex; }
.card-title { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
</style>
