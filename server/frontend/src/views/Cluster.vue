<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Cluster: beide Knoten, Cluster-IP, Abgleich.

     Die Seite zeigt, was der Hostdienst rimperio-cluster meldet (state.json).
     Sie kommt immer vom Leader (Caddy leitet die API dorthin) - "Dieser Knoten"
     ist also der aktive. Schalten kann man hier nur den Abgleich: automatisch
     oder von Hand, und "jetzt abgleichen". Alles, was die Datenbank bewegt
     (Umschalten, Neuaufbau), bleibt bewusst auf der Kommandozeile
     (rimperio-cluster switchover / rejoin) - ein Klick zu viel darf den
     Cluster nicht kippen.
     ============================================================================== -->

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2 class="page-title">Cluster</h2>
        <p class="page-subtitle">
          Zwei Knoten, eine Cluster-IP — die Lastverteilung entscheidet, wer antwortet.
        </p>
      </div>
      <button class="btn btn-secondary btn-sm" :disabled="loading" @click="load">
        <AppIcon name="refresh" :size="16" />
        Neu laden
      </button>
    </div>

    <div v-if="error" class="card mb-4" style="border-color: var(--color-danger)">
      <div class="card-body text-sm" style="color: var(--color-danger)">{{ error }}</div>
    </div>

    <!-- Kein Cluster -->
    <div v-if="data && !data.enabled" class="card mb-4">
      <div class="card-header"><p class="card-title">Dieser Server läuft allein</p></div>
      <div class="card-body text-sm space-y-2" style="color: var(--color-text-secondary)">
        <p>
          Mit einer zweiten VM wird daraus ein Cluster: eine gemeinsame Cluster-IP,
          eine Lastverteilung davor, die Datenbank wird live gespiegelt, Einstellungen
          und Zertifikate werden per SSH abgeglichen. Fällt ein Knoten aus, übernimmt
          der andere — mit genau einer Meldung.
        </p>
        <p>
          Eingerichtet wird auf dem Server selbst:
          <code>sudo bash server/setup.sh</code> → <strong>Cluster einrichten</strong>
          (oder direkt <code>sudo bash server/cluster/rimperio-cluster.sh setup</code>).
          Zu Beginn müssen beide VMs im selben Netz liegen.
        </p>
      </div>
    </div>

    <template v-if="data && data.enabled">
      <!-- Ueberblick -->
      <div class="card mb-4" :style="{ borderColor: overallColor }">
        <div class="card-body">
          <div class="flex flex-wrap items-baseline justify-between gap-3">
            <span class="text-xl font-bold" :style="{ color: overallColor }">{{ overallText }}</span>
            <span class="text-sm" style="color: var(--color-text-secondary)">
              {{ modeLabel }} · Cluster-IP <strong>{{ st.vip || '–' }}</strong>
              <template v-if="st.vip_prefix">/{{ st.vip_prefix }}</template>
              · {{ st.nic_layout === 'split' ? 'eigene Netzwerkkarte für den Abgleich' : 'eine Netzwerkkarte' }}
            </span>
          </div>
          <p v-if="stale" class="text-sm mt-2" style="color: var(--color-warning)">
            Der Hostdienst hat sich seit {{ Math.round(data.state_age) }} s nicht gemeldet
            — läuft <code>rimperio-cluster.service</code>?
          </p>
        </div>
      </div>

      <!-- Die beiden Knoten -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-4 mb-4">
        <div v-for="node in nodes" :key="node.key" class="card">
          <div class="card-header flex items-center justify-between">
            <p class="card-title">{{ node.name || '–' }} <span class="hint">({{ node.title }})</span></p>
            <span class="badge" :class="node.roleClass">{{ node.roleText }}</span>
          </div>
          <div class="card-body text-sm">
            <dl class="kv">
              <dt>Eigene Adresse</dt>
              <dd>
                <a v-if="node.lan_ip" :href="`https://${node.lan_ip}`" class="link" target="_blank" rel="noopener">{{ node.lan_ip }}</a>
                <span v-else>–</span>
              </dd>
              <dt>Cluster-IP</dt>
              <dd>{{ node.vrrp === 'MASTER' ? 'liegt hier' : node.vrrp === 'FAULT' ? 'gestört (Prüfung schlägt fehl)' : 'liegt beim Partner' }}</dd>
              <dt>Datenbank</dt>
              <dd>
                {{ pgLabel(node.pg_role) }}
                <template v-if="node.pg_role === 'standby'"> · {{ node.streaming ? 'folgt live' : 'empfängt gerade nicht' }}</template>
              </dd>
              <dt>Version</dt>
              <dd>{{ node.version || '–' }}</dd>
              <template v-if="node.key === 'peer'">
                <dt>Verbindung</dt>
                <dd :style="{ color: node.reachable ? 'var(--color-success)' : 'var(--color-danger)' }">
                  {{ node.reachable ? 'per SSH erreichbar' : (node.ping ? 'antwortet nur auf Ping' : 'nicht erreichbar') }}
                  <span v-if="!node.reachable && node.last_seen" class="hint"> · zuletzt {{ ago(node.last_seen) }}</span>
                </dd>
                <dt>Adresse für den Abgleich</dt>
                <dd>{{ node.address || '–' }}</dd>
              </template>
              <template v-else>
                <dt>Gateway</dt>
                <dd>{{ node.gateway_ok ? 'erreichbar' : 'nicht erreichbar' }}</dd>
              </template>
            </dl>
          </div>
        </div>
      </div>

      <!-- Abgleich -->
      <div class="card mb-4">
        <div class="card-header"><p class="card-title">Abgleich der Einstellungen</p></div>
        <div class="card-body text-sm">
          <p class="mb-3" style="color: var(--color-text-secondary)">
            Die Datenbank wird immer live gespiegelt. Hier geht es um alles, was in Dateien
            liegt: gemeinsame Werte der <code>.env</code>, Schlüssel, Zertifikate, Branding.
            Abgeglichen wird ausschließlich über SSH (Schlüssel, kein Passwort, fest
            hinterlegter Host-Schlüssel).
          </p>
          <div class="flex flex-wrap items-center gap-3 mb-3">
            <div class="segmented">
              <button :class="{ active: st.sync?.mode === 'auto' }" :disabled="busy" @click="setMode('auto')">Automatisch</button>
              <button :class="{ active: st.sync?.mode === 'manual' }" :disabled="busy" @click="setMode('manual')">Von Hand</button>
            </div>
            <button class="btn btn-primary btn-sm" :disabled="busy || !st.peer?.reachable" @click="syncNow">
              <AppIcon name="refresh" :size="14" />
              Jetzt abgleichen
            </button>
          </div>
          <p style="color: var(--color-text-secondary)">
            <template v-if="st.sync?.mode === 'auto'">
              Änderungen werden erkannt und sofort übertragen (spätestens alle 5 Minuten).
            </template>
            <template v-else>
              Von Hand: Änderungen bleiben liegen, bis „Jetzt abgleichen" gedrückt wird.
              <strong v-if="st.sync?.pending > 0"> {{ st.sync.pending }} Datei(en) warten.</strong>
            </template>
            <span class="hint"> Zuletzt: {{ st.sync?.last_sync ? ago(st.sync.last_sync) : 'noch nie' }}</span>
          </p>
          <p v-if="st.sync?.last_error" class="mt-2" style="color: var(--color-danger)">{{ st.sync.last_error }}</p>
          <p v-if="notice" class="mt-2" style="color: var(--color-success)">{{ notice }}</p>
        </div>
      </div>

      <!-- Letzte Uebernahme -->
      <div v-if="st.takeover" class="card mb-4">
        <div class="card-header"><p class="card-title">Letzte Übernahme</p></div>
        <div class="card-body text-sm" style="color: var(--color-text-secondary)">
          {{ formatTime(st.takeover.at) }}: <strong>{{ st.takeover.node }}</strong> hat von
          {{ st.takeover.from || 'dem Partner' }} übernommen — {{ st.takeover.reason }}.
          <span class="hint">Dafür ging genau eine Meldung raus.</span>
        </div>
      </div>

      <!-- Ereignisse -->
      <div class="card mb-4">
        <div class="card-header"><p class="card-title">Ereignisse dieses Knotens</p></div>
        <div class="card-body">
          <ul v-if="events.length" class="text-sm space-y-1">
            <li v-for="(event, index) in events" :key="index" style="color: var(--color-text-secondary)">
              <span class="hint">{{ formatTime(event.at) }}</span> · {{ event.message }}
            </li>
          </ul>
          <p v-else class="hint">Noch nichts passiert.</p>
        </div>
      </div>

      <p class="hint">
        Umschalten und Neuaufbau bewusst nur auf dem Server:
        <code>rimperio-cluster status</code>, <code>switchover</code>, <code>rejoin</code>.
      </p>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'

const auth = useAuthStore()

const data = ref(null)
const loading = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
let timer = null

const st = computed(() => data.value?.state || {})
const stale = computed(() => data.value?.state_age == null || data.value.state_age > 30)
const events = computed(() => [...(st.value.events || [])].reverse().slice(0, 30))

const modeLabel = computed(() => st.value.mode === 'active-active' ? 'Active-Active' : 'Active-Passive')

const overallState = computed(() => {
  const node = st.value.node || {}
  const peer = st.value.peer || {}
  if (stale.value || !node.name) return 'unknown'
  if (!peer.configured) return 'single'
  if (!peer.reachable) return 'degraded'
  const standby = node.pg_role === 'standby' ? node : peer
  if (standby.pg_role === 'standby' && !standby.streaming) return 'degraded'
  if (node.pg_role !== 'primary' && peer.pg_role !== 'primary') return 'down'
  return 'ok'
})
const overallText = computed(() => ({
  ok: 'Beide Knoten arbeiten zusammen',
  degraded: 'Läuft — aber ohne Ausfallsicherheit',
  down: 'Kein Primary — der Cluster entscheidet gerade',
  single: 'Wartet auf den zweiten Knoten',
  unknown: 'Zustand unbekannt',
})[overallState.value])
const overallColor = computed(() => ({
  ok: 'var(--color-success)', degraded: 'var(--color-warning)', down: 'var(--color-danger)',
  single: 'var(--color-warning)', unknown: 'var(--color-text-muted)',
})[overallState.value])

const nodes = computed(() => {
  const node = st.value.node || {}
  const peer = st.value.peer || {}
  return [
    { key: 'node', title: 'dieser Knoten', ...node, ...role(node.pg_role) },
    { key: 'peer', title: 'Partner', ...peer, ...role(peer.reachable ? peer.pg_role : 'unknown') },
  ]
})

function role(pg) {
  if (pg === 'primary') return { roleText: 'Aktiv (Leader)', roleClass: 'badge-success' }
  if (pg === 'standby') return { roleText: 'Bereit (Standby)', roleClass: 'badge-primary' }
  if (pg === 'fenced' || pg === 'rebuild') return { roleText: 'Abgeschottet', roleClass: 'badge-warning' }
  if (pg === 'down') return { roleText: 'Datenbank aus', roleClass: 'badge-danger' }
  return { roleText: 'Unbekannt', roleClass: 'badge-neutral' }
}

function pgLabel(pg) {
  return ({ primary: 'Primary', standby: 'Standby', fenced: 'abgeschottet (wartet auf Freigabe)',
            rebuild: 'wird neu aufgebaut', down: 'läuft nicht' })[pg] || 'unbekannt'
}

function formatTime(seconds) {
  if (!seconds) return '–'
  return new Date(seconds * 1000).toLocaleString('de-DE')
}

function ago(seconds) {
  const diff = Math.max(0, Math.round(Date.now() / 1000 - seconds))
  if (diff < 90) return `vor ${diff} s`
  if (diff < 5400) return `vor ${Math.round(diff / 60)} min`
  if (diff < 172800) return `vor ${Math.round(diff / 3600)} h`
  return `vor ${Math.round(diff / 86400)} Tagen`
}

async function load() {
  loading.value = true
  error.value = ''
  try {
    data.value = await auth.api('/api/cluster/status')
  } catch (e) {
    error.value = e.message
  } finally {
    loading.value = false
  }
}

async function setMode(mode) {
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await auth.api('/api/cluster/sync-mode', { method: 'PUT', body: { mode } })
    notice.value = mode === 'auto' ? 'Abgleich steht auf automatisch (auf beiden Knoten).'
                                   : 'Abgleich steht auf „von Hand" (auf beiden Knoten).'
    setTimeout(load, 3000)
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function syncNow() {
  busy.value = true
  error.value = ''
  notice.value = ''
  try {
    await auth.api('/api/cluster/sync', { method: 'POST' })
    notice.value = 'Abgleich angestoßen — das dauert ein paar Sekunden.'
    setTimeout(load, 5000)
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  load()
  timer = setInterval(load, 10000)
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<style scoped>
.kv {
  display: grid;
  grid-template-columns: max-content 1fr;
  gap: 0.35rem 1rem;
}

.kv dt {
  color: var(--color-text-muted);
}

.kv dd {
  color: var(--color-text-primary);
  margin: 0;
}

.segmented {
  display: inline-flex;
  border: 1px solid var(--color-border);
  border-radius: 0.5rem;
  overflow: hidden;
}

.segmented button {
  padding: 0.35rem 0.9rem;
  font-size: 0.85rem;
  color: var(--color-text-secondary);
  background: transparent;
}

.segmented button.active {
  background-color: var(--color-primary);
  color: #fff;
}
</style>
