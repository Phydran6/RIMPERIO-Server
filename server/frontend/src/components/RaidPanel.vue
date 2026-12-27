<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - RAID-Zustand eines Rechners: Verbünde mit Platten,
                   Wiederaufbau, verschwundene Verbünde, Controller ohne Werkzeug;
                   Verbund von der Überwachung ausnehmen
     ============================================================================== -->
<template>
  <div>
    <p v-if="!data || !data.collected_at" class="rmm-muted">
      Noch kein RAID-Bericht. Der Agent schickt ihn ab Version 0.25.0 mit.
    </p>
    <template v-else>
      <p v-if="error" class="rmm-note is-error">{{ error }}</p>
      <p class="rmm-muted rp-meta">
        Stand {{ fmtAgo(data.collected_at) }} ·
        geprüft: {{ (data.sources || []).map(s => labels[s] || s).join(', ') || 'nichts' }}
      </p>

      <p v-for="g in data.unmonitored" :key="g.controller" class="rmm-note is-error">
        <b>Nicht überwacht:</b> {{ g.controller }} – {{ g.hint }}
      </p>
      <p v-for="(e, i) in data.errors" :key="'e' + i" class="rmm-note is-info">{{ e }}</p>
      <p v-for="m in data.missing" :key="m.key" class="rmm-note is-error">
        <b>Nicht mehr gefunden:</b> {{ m.name }} ({{ labels[m.source] || m.source }}) – war vorher da.
      </p>

      <p v-if="!data.arrays.length && !data.unmonitored.length && !data.missing.length" class="rmm-muted">
        Kein RAID-Verbund auf diesem Rechner gefunden.
      </p>

      <div v-for="a in data.arrays" :key="a.source + a.name" class="rp-array" :class="a.ignored ? 'is-ignored' : `is-${a.state}`">
        <div class="rp-head">
          <span class="badge" :class="RAID_BADGE[a.state] || 'badge-neutral'">{{ RAID_LABEL[a.state] || a.state }}</span>
          <b>{{ a.name }}</b>
          <span v-if="a.level" class="rmm-muted">{{ a.level }}</span>
          <span v-if="a.size" class="rmm-muted">· {{ a.size }}</span>
          <span class="rmm-muted">· {{ a.controller || labels[a.source] || a.source }}</span>
          <span v-if="a.raw" class="rmm-muted" title="Zustand im Wortlaut des Werkzeugs">· {{ a.raw }}</span>
          <span v-if="a.ignored" class="badge badge-neutral">nicht überwacht</span>
          <button v-if="auth.isAdmin && uid && a.key" class="btn btn-secondary btn-sm rp-watch" :disabled="busy" @click="toggle(a)">
            {{ a.ignored ? 'Wieder überwachen' : 'Nicht überwachen' }}
          </button>
        </div>
        <div v-if="typeof a.progress === 'number'" class="rp-progress" :title="`${a.progress.toFixed(1)} %`">
          <div class="rmm-bar"><span :style="{ width: a.progress + '%' }"></span></div>
          <span class="rmm-muted">{{ a.state === 'rebuilding' ? 'Wiederaufbau' : 'Prüflauf' }} {{ a.progress.toFixed(1) }} %</span>
        </div>
        <p v-if="a.note" class="rp-note">{{ a.note }}</p>
        <table v-if="a.members && a.members.length" class="table rp-members">
          <thead><tr><th>Platte</th><th>Zustand</th><th>Modell / Seriennr.</th><th>Größe</th><th>Hinweis</th></tr></thead>
          <tbody>
            <tr v-for="(m, i) in a.members" :key="i">
              <td>{{ m.name }}</td>
              <td><span class="badge" :class="MEMBER_BADGE[m.state] || 'badge-neutral'">{{ MEMBER_LABEL[m.state] || m.state }}</span>
                <span v-if="m.raw && m.raw !== m.state" class="rmm-muted"> {{ m.raw }}</span></td>
              <td>{{ [m.model, m.serial].filter(Boolean).join(' · ') || '–' }}</td>
              <td>{{ m.size || '–' }}</td>
              <td>{{ m.note || '' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </template>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useAuthStore } from '../stores/auth'
import { fmtAgo, RAID_BADGE, RAID_LABEL } from '../utils/rmm'

const props = defineProps({ data: { type: Object, default: null }, uid: { type: String, default: '' } })
const emit = defineEmits(['changed'])
const auth = useAuthStore()
const busy = ref(false)
const error = ref('')

async function toggle(a) {
  if (!a.ignored && !confirm(`Verbund „${a.name}“ nicht mehr überwachen? Fällt dort eine Platte aus, kommt kein Alarm.`)) return
  busy.value = true
  error.value = ''
  try {
    await auth.api(`/api/rmm/agents/${props.uid}/raid/ignored`, { method: 'PUT', body: { key: a.key, ignored: !a.ignored } })
    emit('changed')
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
const labels = computed(() => props.data?.source_labels || {})

const MEMBER_BADGE = { ok: 'badge-success', failed: 'badge-danger', missing: 'badge-danger', rebuilding: 'badge-warning', spare: 'badge-primary', unknown: 'badge-neutral' }
const MEMBER_LABEL = { ok: 'ok', failed: 'defekt', missing: 'fehlt', rebuilding: 'wird aufgebaut', spare: 'Ersatz', unknown: 'unbekannt' }
</script>

<style scoped>
.rp-meta { margin-bottom: .75rem; }
.rp-array { border: 1px solid var(--border-color, rgba(127,127,127,.25)); border-radius: .5rem; padding: .75rem; margin-bottom: .75rem; }
.rp-array.is-failed, .rp-array.is-degraded { border-color: var(--color-danger); }
.rp-array.is-rebuilding { border-color: var(--color-warning, #f59e0b); }
.rp-array.is-ignored { opacity: .7; }
.rp-watch { margin-left: auto; }
.rp-head { display: flex; flex-wrap: wrap; gap: .5rem; align-items: baseline; }
.rp-progress { display: flex; align-items: center; gap: .75rem; margin-top: .5rem; }
.rp-progress .rmm-bar { flex: 1; max-width: 24rem; }
.rp-note { margin: .5rem 0 0; font-size: .9rem; }
.rp-members { margin-top: .5rem; }
</style>
