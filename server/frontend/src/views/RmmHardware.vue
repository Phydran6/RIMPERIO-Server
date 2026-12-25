<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Hardware-Übersicht: Asset-Liste aller Rechner
                   (Hersteller, Modell, Seriennummer, CPU, RAM, Platten, BIOS,
                   Sicherheit) mit Zustand, Suche und CSV-Export
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Hardware</h1>
        <p class="page-subtitle">
          Alle Rechner mit Agent: Specs aus der Inventur (alle 30 Minuten) und der Hardware-Zustand (alle 15 Minuten):
          SMART der Platten, Speicherfehler, Treiberprobleme, Bluescreens. Probleme kommen als quittierbare Alarme.
        </p>
      </div>
      <div class="hwl-actions">
        <input v-model="q" class="input" type="search" placeholder="Suchen (Name, Modell, Seriennr. …)" />
        <label class="rmm-muted"><input v-model="onlyProblems" type="checkbox" /> nur Probleme</label>
        <button class="btn btn-secondary btn-sm" :disabled="!shown.length" @click="exportCsv">
          <AppIcon name="download" :size="16" /> CSV
        </button>
      </div>
    </div>

    <p v-if="error" class="rmm-note is-error">{{ error }}</p>

    <div class="hwl-tiles mb-4">
      <div class="card hwl-tile"><div class="card-body"><dt>Rechner</dt><dd>{{ rows.length }}</dd></div></div>
      <div class="card hwl-tile"><div class="card-body"><dt>in Ordnung</dt><dd class="is-ok">{{ count('ok') }}</dd></div></div>
      <div class="card hwl-tile"><div class="card-body"><dt>Warnung</dt><dd :class="count('warning') ? 'is-warn' : ''">{{ count('warning') }}</dd></div></div>
      <div class="card hwl-tile"><div class="card-body"><dt>kritisch</dt><dd :class="count('critical') ? 'is-bad' : ''">{{ count('critical') }}</dd></div></div>
      <div class="card hwl-tile"><div class="card-body"><dt>ohne Angaben</dt><dd>{{ rows.filter(r => !r.has_specs).length }}</dd></div></div>
    </div>

    <div class="card">
      <div class="card-body hwl-scroll">
        <p v-if="loaded && !shown.length" class="rmm-muted">Keine Rechner gefunden.</p>
        <table v-else class="table">
          <thead>
            <tr>
              <th v-for="c in COLUMNS" :key="c.key" class="hwl-sort" @click="sortBy(c.key)">
                {{ c.label }}<span v-if="sort.key === c.key">{{ sort.dir > 0 ? ' ▲' : ' ▼' }}</span>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="r in shown" :key="r.agent_uid">
              <td>
                <router-link :to="`/rmm/agents/${r.agent_uid}?tab=hardware`"><b>{{ r.hostname }}</b></router-link>
                <div class="rmm-muted hwl-small">{{ r.site }}</div>
              </td>
              <td><span class="badge" :class="HEALTH_BADGE[r.health] || 'badge-neutral'">{{ HEALTH_LABEL[r.health] || '–' }}</span></td>
              <td>{{ r.manufacturer || '–' }}<div class="hwl-small">{{ r.model }}<template v-if="r.virtual"> · {{ r.virtual }}</template></div></td>
              <td class="hwl-mono">{{ r.serial || '–' }}</td>
              <td>{{ r.cpu || '–' }}<div v-if="r.cores" class="rmm-muted hwl-small">{{ r.cores }} Kerne</div></td>
              <td>{{ r.memory_gb != null ? r.memory_gb + ' GB' : '–' }}
                <div v-if="r.memory_slots" class="rmm-muted hwl-small">{{ r.memory_modules }}/{{ r.memory_slots }} Steckplätze</div></td>
              <td class="hwl-small">{{ r.disks || '–' }}</td>
              <td>{{ r.os || '–' }}<div class="rmm-muted hwl-small">{{ r.os_build }}</div></td>
              <td class="hwl-small">{{ r.bios || '–' }}</td>
              <td class="hwl-small">
                <span v-if="r.tpm">TPM {{ r.tpm }}</span>
                <span v-if="r.secure_boot != null"> · Secure Boot {{ r.secure_boot ? 'an' : 'aus' }}</span>
                <div v-if="r.encryption" class="rmm-muted">{{ r.encryption }}</div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import AppIcon from '../components/AppIcon.vue'
import { useAuthStore } from '../stores/auth'
import { every } from '../utils/poll'

const auth = useAuthStore()
const rows = ref([])
const q = ref('')
const onlyProblems = ref(false)
const loaded = ref(false)
const error = ref('')
const sort = reactive({ key: 'health', dir: -1 })
let timer = null

const HEALTH_BADGE = { ok: 'badge-success', warning: 'badge-warning', critical: 'badge-danger' }
const HEALTH_LABEL = { ok: 'ok', warning: 'Warnung', critical: 'kritisch' }
const HEALTH_RANK = { critical: 3, warning: 2, ok: 1 }
const COLUMNS = [
  { key: 'hostname', label: 'Rechner' }, { key: 'health', label: 'Zustand' }, { key: 'manufacturer', label: 'Hersteller / Modell' },
  { key: 'serial', label: 'Seriennr.' }, { key: 'cpu', label: 'CPU' }, { key: 'memory_gb', label: 'RAM' },
  { key: 'disks', label: 'Platten' }, { key: 'os', label: 'Betriebssystem' }, { key: 'bios', label: 'BIOS' },
  { key: 'tpm', label: 'Sicherheit' },
]
const CSV = [
  ['hostname', 'Rechner'], ['site', 'Standort'], ['health', 'Zustand'], ['manufacturer', 'Hersteller'], ['model', 'Modell'],
  ['serial', 'Seriennummer'], ['chassis', 'Bauform'], ['virtual', 'Virtuell'], ['cpu', 'CPU'], ['cores', 'Kerne'],
  ['memory_gb', 'RAM (GB)'], ['memory_modules', 'RAM-Riegel'], ['memory_slots', 'Steckplätze'], ['disks', 'Platten'],
  ['os', 'Betriebssystem'], ['os_build', 'Build'], ['bios', 'BIOS'], ['domain', 'Domäne'], ['users', 'Angemeldet'],
  ['tpm', 'TPM'], ['secure_boot', 'Secure Boot'], ['encryption', 'Verschlüsselung'], ['antivirus', 'Virenschutz'],
  ['specs_at', 'Stand'],
]

const count = state => rows.value.filter(r => r.health === state).length

const shown = computed(() => {
  const needle = q.value.trim().toLowerCase()
  const list = rows.value.filter(r => (!onlyProblems.value || ['warning', 'critical'].includes(r.health))
    && (!needle || [r.hostname, r.site, r.manufacturer, r.model, r.serial, r.cpu, r.os, r.users, r.domain]
      .some(v => String(v || '').toLowerCase().includes(needle))))
  const val = r => (sort.key === 'health' ? HEALTH_RANK[r.health] || 0 : r[sort.key])
  return list.sort((a, b) => {
    const x = val(a); const y = val(b)
    const c = typeof x === 'number' || typeof y === 'number' ? (x || 0) - (y || 0) : String(x || '').localeCompare(String(y || ''), 'de')
    return c * sort.dir || a.hostname.localeCompare(b.hostname)
  })
})

function sortBy (key) {
  if (sort.key === key) sort.dir = -sort.dir
  else Object.assign(sort, { key, dir: 1 })
}

function exportCsv () {
  const esc = v => {
    const s = v == null ? '' : (typeof v === 'boolean' ? (v ? 'ja' : 'nein') : String(v))
    return /[";\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  const lines = [CSV.map(c => c[1]).join(';'), ...shown.value.map(r => CSV.map(c => esc(r[c[0]])).join(';'))]
  const blob = new Blob(['﻿' + lines.join('\r\n')], { type: 'text/csv;charset=utf-8' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `rimperio-hardware-${new Date().toISOString().slice(0, 10)}.csv`
  a.click()
  URL.revokeObjectURL(a.href)
}

async function load () {
  try {
    rows.value = await auth.api('/api/rmm/specs')
    error.value = ''
  } catch (e) { error.value = e.message } finally { loaded.value = true }
}

onMounted(() => { load(); timer = every(load, 120000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.hwl-actions { display: flex; flex-wrap: wrap; gap: .75rem; align-items: center; }
.hwl-actions .input { min-width: 16rem; }
.hwl-tiles { display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: .75rem; }
.hwl-tile dt { font-size: .8rem; opacity: .7; }
.hwl-tile dd { font-size: 1.6rem; font-weight: 700; margin: 0; }
.hwl-tile dd.is-ok { color: var(--color-success, #16a34a); }
.hwl-tile dd.is-warn { color: var(--color-warning, #f59e0b); }
.hwl-tile dd.is-bad { color: var(--color-danger); }
.hwl-scroll { overflow-x: auto; }
.hwl-sort { cursor: pointer; white-space: nowrap; user-select: none; }
.hwl-small { font-size: .85rem; }
.hwl-mono { font-family: var(--font-mono, monospace); font-size: .85rem; }
</style>
