<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Familie: Bildschirmzeit je Tag und je App
     ============================================================================== -->
<template>
  <div class="fs-cols">
    <section class="card"><div class="card-header"><h2 class="card-title">Bildschirmzeit, letzte 14 Tage</h2><span v-if="average" class="rmm-muted">im Schnitt {{ fmtMinutes(average) }} am Tag</span></div>
      <div class="card-body">
        <p v-if="!max" class="rmm-muted">Noch keine Zeiten. Android-Geräte und PCs melden sie, iPhones nicht.</p>
        <div v-else class="fs-plot">
          <div class="fs-grid" aria-hidden="true"><span v-for="g in grid" :key="g" :style="{ bottom: g / top * 100 + '%' }"><em>{{ g / 60 }} Std.</em></span></div>
          <ol class="fs-bars"><li v-for="d in data.days" :key="d.day" tabindex="0" :aria-label="`${long(d.day)}: ${fmtMinutes(d.minutes)}`">
            <span class="fs-hit"><i :style="{ height: d.minutes / top * 100 + '%' }" /></span><b aria-hidden="true">{{ short(d.day) }}</b>
            <span class="fs-tip" aria-hidden="true"><strong>{{ fmtMinutes(d.minutes) }}</strong>{{ long(d.day) }}</span></li></ol>
        </div>
      </div></section>
    <section class="card"><div class="card-header"><h2 class="card-title">Meistgenutzte Apps</h2></div>
      <ul v-if="data?.apps.length" class="card-body fs-apps"><li v-for="a in data.apps" :key="a.id"><span :title="a.id">{{ a.name }}</span><div class="rmm-bar"><span :style="{ width: a.minutes / data.apps[0].minutes * 100 + '%' }" /></div><span>{{ fmtMinutes(a.minutes) }}</span></li></ul>
      <p v-else class="card-body rmm-muted">Noch keine Angaben.</p></section>
  </div>
  <p v-if="error" class="rmm-note is-error">{{ error }}</p>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { fmtMinutes } from '../../utils/family'

const props = defineProps({ child: { type: Number, required: true } })
const auth = useAuthStore()
const data = ref(null)
const error = ref('')
const max = computed(() => Math.max(0, ...(data.value?.days || []).map(d => d.minutes)))
const step = computed(() => [60, 120, 180, 240, 360].find(s => max.value <= s * 4) || 480)
const top = computed(() => Math.max(1, Math.ceil(max.value / step.value)) * step.value)
const grid = computed(() => Array.from({ length: top.value / step.value }, (_, i) => (i + 1) * step.value))
const average = computed(() => { const used = (data.value?.days || []).filter(d => d.minutes); return used.length ? Math.round(used.reduce((n, d) => n + d.minutes, 0) / used.length) : 0 })
const date = day => new Date(day + 'T12:00:00')
const short = day => date(day).toLocaleDateString('de-DE', { weekday: 'short' })
const long = day => date(day).toLocaleDateString('de-DE', { weekday: 'long', day: 'numeric', month: 'long' })
onMounted(async () => { try { data.value = await auth.api(`/api/family/children/${props.child}/usage`) } catch (e) { error.value = e.message } })
</script>

<style scoped>
.fs-cols { display: grid; gap: 1rem; grid-template-columns: repeat(auto-fit, minmax(min(100%, 22rem), 1fr)); margin-bottom: 1rem; }
.fs-plot { position: relative; height: 12rem; padding-left: 3.25rem; padding-top: .75rem; }
.fs-grid { position: absolute; left: 0; right: 0; top: .75rem; bottom: 1.5rem; border-bottom: 1px solid var(--color-border); }
.fs-grid span { position: absolute; left: 3.25rem; right: 0; border-top: 1px solid var(--color-border); opacity: .7; }
.fs-grid em { position: absolute; right: calc(100% + .4rem); top: -.6rem; font-style: normal; font-size: .7rem; color: var(--color-text-muted); white-space: nowrap; }
.fs-bars { position: relative; display: flex; gap: 2px; height: 100%; }
.fs-bars li { position: relative; flex: 1; min-width: 0; display: flex; flex-direction: column; align-items: center; outline: none; }
.fs-hit { flex: 1; width: 100%; display: flex; align-items: flex-end; justify-content: center; }
.fs-hit i { display: block; width: 70%; max-width: 1.5rem; background: var(--color-primary); border-radius: 4px 4px 0 0; }
.fs-bars b { height: 1.5rem; line-height: 1.75rem; font-weight: 400; font-size: .7rem; color: var(--color-text-muted); }
.fs-tip { display: none; position: absolute; z-index: 1; bottom: calc(100% - 1rem); left: 50%; transform: translateX(-50%); padding: .25rem .5rem; border: 1px solid var(--color-border); border-radius: var(--radius-sm); background: var(--color-surface-elevated); color: var(--color-text-primary); font-size: .75rem; white-space: nowrap; text-align: center; pointer-events: none; }
.fs-tip strong { display: block; }
.fs-bars li:nth-child(-n+3) .fs-tip { left: 0; transform: none; }
.fs-bars li:nth-last-child(-n+3) .fs-tip { left: auto; right: 0; transform: none; }
.fs-bars li:hover .fs-tip, .fs-bars li:focus-visible .fs-tip { display: block; }
.fs-bars li:hover i, .fs-bars li:focus-visible i { background: var(--primary-hover); }
.fs-apps li { display: grid; grid-template-columns: minmax(0, 10rem) 1fr auto; gap: .75rem; align-items: center; padding: .25rem 0; font-size: .8125rem; }
.fs-apps li > span:first-child { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
</style>
