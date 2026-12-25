<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Hardware eines Rechners: Zustand (SMART, RAM-,
                   Treiber-, Plattenfehler, Abstürze) und alle Specs
     ============================================================================== -->
<template>
  <div>
    <p v-if="!data || (!data.specs && !data.health_at)" class="rmm-muted">
      Noch keine Hardware-Angaben. Der Agent schickt sie ab Version 0.27.0 mit.
    </p>
    <template v-else>
      <!-- Zustand -->
      <h3 class="hw-h">Zustand
        <span class="badge" :class="HEALTH_BADGE[summary.state] || 'badge-neutral'">{{ HEALTH_LABEL[summary.state] || 'unbekannt' }}</span>
        <span v-if="data.health_at" class="rmm-muted hw-small">Stand {{ fmtAgo(data.health_at) }}</span>
      </h3>
      <p v-for="(g, i) in gaps" :key="'g' + i" class="rmm-note is-info">{{ g }}</p>
      <p v-if="data.health_at && !data.events.length" class="rmm-muted">Keine Hardware-Fehler gefunden.</p>
      <table v-if="data.events.length" class="table">
        <thead><tr><th>Schwere</th><th>Bereich</th><th>Problem</th><th>Anzahl</th><th>Zuletzt</th></tr></thead>
        <tbody>
          <tr v-for="e in data.events" :key="e.key">
            <td><span class="badge" :class="e.severity === 'critical' ? 'badge-danger' : 'badge-warning'">
              {{ e.severity === 'critical' ? 'kritisch' : 'Warnung' }}</span></td>
            <td>{{ (data.kind_labels || {})[e.kind] || e.kind }}</td>
            <td><b>{{ e.title }}</b><div v-if="e.detail" class="rmm-muted hw-small">{{ e.detail }}</div></td>
            <td>{{ e.count || '' }}</td>
            <td>{{ e.last ? fmtAgo(e.last) : '' }}</td>
          </tr>
        </tbody>
      </table>

      <!-- Platten -->
      <h3 class="hw-h">Platten</h3>
      <p v-if="!disks.length" class="rmm-muted">Keine physischen Platten gemeldet.</p>
      <table v-else class="table">
        <thead><tr><th>Platte</th><th>Zustand</th><th>Modell</th><th>Seriennr.</th><th>Größe</th><th>Typ</th>
          <th>Temp.</th><th>Betrieb</th><th>Verschleiß</th><th>Hinweis</th></tr></thead>
        <tbody>
          <tr v-for="d in disks" :key="d.serial || d.name">
            <td>{{ d.name }}</td>
            <td><span class="badge" :class="DISK_BADGE[d.health] || 'badge-neutral'">{{ DISK_LABEL[d.health] || d.health }}</span></td>
            <td>{{ d.model || '–' }}</td>
            <td class="hw-mono">{{ d.serial || '–' }}</td>
            <td>{{ d.size_gb ? fmtGB(d.size_gb) : '–' }}</td>
            <td>{{ [d.media, d.bus].filter(Boolean).filter((v, i, a) => a.indexOf(v) === i).join(' / ') || '–' }}</td>
            <td>{{ d.temp_c != null ? Math.round(d.temp_c) + ' °C' : '–' }}</td>
            <td>{{ d.power_on_hours != null ? fmtHours(d.power_on_hours) : '–' }}</td>
            <td>{{ d.wear_percent != null ? d.wear_percent + ' %' : '–' }}</td>
            <td>{{ (d.notes || []).join(', ') }}</td>
          </tr>
        </tbody>
      </table>

      <!-- Specs -->
      <template v-if="s">
        <h3 class="hw-h">System <span v-if="data.specs_at" class="rmm-muted hw-small">Stand {{ fmtAgo(data.specs_at) }}</span></h3>
        <dl class="hw-grid">
          <template v-for="[k, v] in systemRows" :key="k"><dt>{{ k }}</dt><dd>{{ v }}</dd></template>
        </dl>

        <h3 class="hw-h">Prozessor</h3>
        <table class="table">
          <thead><tr><th>Sockel</th><th>Modell</th><th>Kerne</th><th>Threads</th><th>Max. Takt</th></tr></thead>
          <tbody>
            <tr v-for="(c, i) in s.cpus || []" :key="i">
              <td>{{ c.socket || i + 1 }}</td><td>{{ c.name }}</td><td>{{ c.cores || '–' }}</td>
              <td>{{ c.threads || '–' }}</td><td>{{ c.max_mhz ? c.max_mhz + ' MHz' : '–' }}</td>
            </tr>
          </tbody>
        </table>

        <h3 class="hw-h">Arbeitsspeicher
          <span class="rmm-muted hw-small">{{ fmtGB((s.memory_mb || 0) / 1024) }}
            <template v-if="s.memory_slots"> · {{ (s.memory || []).length }} von {{ s.memory_slots }} Steckplätzen belegt</template>
            <template v-if="s.memory_max_gb"> · max. {{ s.memory_max_gb }} GB</template></span>
        </h3>
        <p v-if="!(s.memory || []).length" class="rmm-muted">Einzelne Riegel nicht lesbar (Linux: braucht dmidecode über das Hilfsskript).</p>
        <table v-else class="table">
          <thead><tr><th>Steckplatz</th><th>Größe</th><th>Typ</th><th>Takt</th><th>Hersteller</th><th>Teilenummer</th><th>Seriennr.</th></tr></thead>
          <tbody>
            <tr v-for="(m, i) in s.memory" :key="i">
              <td>{{ m.slot }}</td><td>{{ fmtGB(m.size_mb / 1024) }}</td>
              <td>{{ [m.type, m.form_factor, m.ecc ? 'ECC' : ''].filter(Boolean).join(' ') || '–' }}</td>
              <td>{{ m.speed_mhz ? m.speed_mhz + ' MT/s' : '–' }}</td><td>{{ m.manufacturer || '–' }}</td>
              <td class="hw-mono">{{ m.part_number || '–' }}</td><td class="hw-mono">{{ m.serial || '–' }}</td>
            </tr>
          </tbody>
        </table>

        <template v-if="(s.gpus || []).length">
          <h3 class="hw-h">Grafik</h3>
          <table class="table">
            <thead><tr><th>Karte</th><th>Treiber</th><th>Treiberdatum</th><th>Speicher</th></tr></thead>
            <tbody>
              <tr v-for="(g, i) in s.gpus" :key="i">
                <td>{{ g.name }}</td><td>{{ g.driver_version || '–' }}</td>
                <td>{{ g.driver_date ? fmtDate(g.driver_date) : '–' }}</td><td>{{ g.memory_mb ? fmtGB(g.memory_mb / 1024) : '–' }}</td>
              </tr>
            </tbody>
          </table>
        </template>

        <template v-if="(s.nics || []).length">
          <h3 class="hw-h">Netzwerkkarten</h3>
          <table class="table">
            <thead><tr><th>Name</th><th>Status</th><th>Geschwindigkeit</th><th>MAC</th><th>IP</th><th>Karte / Treiber</th></tr></thead>
            <tbody>
              <tr v-for="(n, i) in s.nics" :key="i">
                <td>{{ n.name }}</td>
                <td><span class="badge" :class="n.up ? 'badge-success' : 'badge-neutral'">{{ n.up ? 'verbunden' : 'getrennt' }}</span></td>
                <td>{{ n.speed_mbps ? fmtSpeed(n.speed_mbps) : '–' }}</td>
                <td class="hw-mono">{{ n.mac || '–' }}</td><td>{{ (n.ips || []).join(', ') || '–' }}</td>
                <td>{{ [n.description, n.driver].filter(Boolean).join(' · ') || '–' }}</td>
              </tr>
            </tbody>
          </table>
        </template>

        <h3 class="hw-h">Betriebssystem und Sicherheit</h3>
        <dl class="hw-grid">
          <template v-for="[k, v] in osRows" :key="k"><dt>{{ k }}</dt><dd>{{ v }}</dd></template>
        </dl>
      </template>
    </template>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { fmtAgo } from '../utils/rmm'
import { serverDate } from '../utils/time'

const props = defineProps({ data: { type: Object, default: null } })

const HEALTH_BADGE = { ok: 'badge-success', warning: 'badge-warning', critical: 'badge-danger' }
const HEALTH_LABEL = { ok: 'in Ordnung', warning: 'Warnung', critical: 'kritisch' }
const DISK_BADGE = { ok: 'badge-success', warning: 'badge-warning', failed: 'badge-danger', unknown: 'badge-neutral' }
const DISK_LABEL = { ok: 'gesund', warning: 'Warnung', failed: 'Ausfall droht', unknown: 'ohne SMART' }

const s = computed(() => props.data?.specs || null)
const summary = computed(() => props.data?.summary || {})
const disks = computed(() => (props.data?.disks?.length ? props.data.disks : s.value?.disks) || [])
const gaps = computed(() => [...new Set([...(props.data?.gaps || []), ...(s.value?.gaps || [])])])

function fmtGB (gb) {
  if (!gb) return '–'
  return gb >= 1000 ? `${(gb / 1000).toFixed(gb >= 10000 ? 0 : 1)} TB` : `${Math.round(gb * 10) / 10} GB`
}
function fmtHours (h) {
  return h >= 24 * 365 ? `${(h / 24 / 365).toFixed(1)} Jahre` : `${Math.round(h / 24)} Tage`
}
function fmtSpeed (m) { return m >= 1000 ? `${m / 1000} Gbit/s` : `${m} Mbit/s` }
function fmtDate (v) {
  const d = serverDate(v)
  return isNaN(d) ? v : d.toLocaleDateString('de-DE')
}
function rows (list) { return list.filter(([, v]) => v !== '' && v != null) }

const systemRows = computed(() => {
  const x = s.value || {}
  const b = x.bios || {}
  const bb = x.board || {}
  return rows([
    ['Hersteller', x.manufacturer], ['Modell', x.model], ['Seriennummer', x.serial], ['SKU', x.sku],
    ['Bauform', x.chassis], ['Virtuell', x.virtual],
    ['BIOS', [b.vendor, b.version, b.date ? fmtDate(b.date) : ''].filter(Boolean).join(' · ')],
    ['Firmware-Modus', b.mode],
    ['Mainboard', [bb.manufacturer, bb.product, bb.version].filter(Boolean).join(' ')], ['Mainboard-S/N', bb.serial],
  ])
})

const osRows = computed(() => {
  const x = s.value || {}
  const o = x.os || {}
  const sec = x.security || {}
  return rows([
    ['System', [o.name, o.version].filter(Boolean).join(' ')], ['Build', o.build], ['Kernel', o.kernel],
    ['Architektur', o.arch], ['Installiert', o.install_date ? fmtDate(o.install_date) : ''],
    ['Letzter Start', o.last_boot ? fmtAgo(o.last_boot) : ''], ['Aktivierung', o.activation], ['Zeitzone', o.timezone],
    ['Domäne', x.domain], ['Angemeldet', (x.users || []).join(', ')],
    ['Virenschutz', (sec.antivirus || []).join(', ')], ['Firewall', sec.firewall], ['TPM', sec.tpm],
    ['Secure Boot', sec.secure_boot == null ? '' : (sec.secure_boot ? 'an' : 'aus')],
    ['Verschlüsselung', (sec.encryption || []).join(', ') || (o.name ? 'keine erkannt' : '')],
  ])
})
</script>

<style scoped>
.hw-h { display: flex; align-items: baseline; gap: .6rem; margin: 1.25rem 0 .5rem; font-size: 1.05rem; }
.hw-h:first-child { margin-top: 0; }
.hw-small { font-size: .85rem; font-weight: normal; }
.hw-mono { font-family: var(--font-mono, monospace); font-size: .85rem; }
.hw-grid { display: grid; grid-template-columns: max-content 1fr; gap: .3rem 1.25rem; margin: 0; }
.hw-grid dt { color: var(--text-muted, #888); }
.hw-grid dd { margin: 0; word-break: break-word; }
</style>
