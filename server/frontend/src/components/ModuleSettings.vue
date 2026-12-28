<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Einstellungen -> Module: RMM, MDM und LogM einzeln
                   ein- und ausschalten (Backend: app/modules.py)
     ============================================================================== -->
<template>
  <section class="card">
    <div class="card-header"><span class="card-title">Module</span></div>
    <div class="card-body space-y-4">
      <p class="text-sm" style="color: var(--color-text-muted)">
        Was soll RIMPERIO auf diesem Server tun? Eines, zwei oder alle – jederzeit änderbar.
        Ausgeschaltete Module verschwinden aus dem Menü, ihre Aufgaben ruhen. Gelöscht wird nichts.
      </p>

      <label v-for="m in MODULES" :key="m.key" class="module-row">
        <input v-model="chosen" type="checkbox" :value="m.key" :disabled="saving">
        <span>
          <span class="module-name">{{ m.name }}</span>
          <span class="module-text">{{ m.text }}</span>
        </span>
      </label>

      <ul v-if="warnings.length" class="module-warn">
        <li v-for="w in warnings" :key="w">{{ w }}</li>
      </ul>

      <div class="flex items-center gap-3 flex-wrap">
        <button class="btn btn-primary btn-sm" :disabled="saving || !changed || !chosen.length" @click="save">
          {{ saving ? 'Speichere …' : 'Übernehmen' }}
        </button>
        <span v-if="!chosen.length" class="text-sm" style="color: var(--color-warning)">Mindestens ein Modul muss laufen.</span>
        <span v-else-if="message" class="text-sm" :style="{ color: failed ? 'var(--color-danger)' : 'var(--color-success)' }">{{ message }}</span>
      </div>

      <p v-if="containers?.running" class="text-sm" style="color: var(--color-text-muted)">
        Syslog-Empfänger und Fernzugriff werden angepasst …
      </p>
      <p v-else-if="containers?.error" class="text-sm" style="color: var(--color-warning)">
        Die Container ließen sich nicht anpassen: {{ containers.error }}
      </p>
      <p v-else-if="containers && !containers.host_access" class="text-sm" style="color: var(--color-text-muted)">
        Ohne Host-Helfer laufen die Container für Syslog und Fernzugriff nach einer Änderung weiter wie bisher. Umstellen auf dem Server:
        <code>sudo bash install.sh update --modules {{ enabledText }}</code>
      </p>
    </div>
  </section>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { useModuleStore } from '../stores/moduleStore'

const store = useModuleStore()

const MODULES = [
  { key: 'rmm', name: 'RMM – Rechner und Netz', text: 'Agents, Alarme, Checks, Updates, Fernzugriff, SNMP, Proxmox, NAS, FRITZ!Box.' },
  { key: 'mdm', name: 'MDM – Handys und Tablets', text: 'Android, iPhone und iPad verwalten, Kindersicherung.' },
  { key: 'logs', name: 'LogM – Logmanagement', text: 'Syslog-Empfang (Port 514), Logs der Rechner, Regeln, Aufbewahrung, Webhooks.' },
]
const OFF = {
  rmm: 'RMM aus: keine Alarme, Checks und Updates mehr für Rechner und Netzwerkgeräte. Agents bleiben angemeldet. Die Kindersicherung für Konsolen (FRITZ!Box) braucht RMM.',
  mdm: 'MDM aus: Handys und PCs behalten ihre letzten Regeln, auch die der Kindersicherung. Wer sie aufheben will, tut das vor dem Ausschalten.',
  logs: 'LogM aus: es werden keine Logs mehr angenommen. Vorhandene bleiben bis zum Ende der Aufbewahrung; Syslog-Meldungen gehen in der Zwischenzeit verloren.',
}

const chosen = ref([...store.enabled])
const saving = ref(false)
const message = ref('')
const failed = ref(false)
let timer = null

const containers = computed(() => store.containers)
const enabledText = computed(() => store.enabled.join(','))
const changed = computed(() => MODULES.some(m => chosen.value.includes(m.key) !== store.enabled.includes(m.key)))
const warnings = computed(() => MODULES
  .filter(m => store.enabled.includes(m.key) && !chosen.value.includes(m.key)).map(m => OFF[m.key]))

// Solange die Container umgestellt werden, alle zwei Sekunden nachsehen.
async function follow() {
  clearTimeout(timer)
  await store.load()
  if (store.containers?.running) timer = setTimeout(follow, 2000)
}

async function save() {
  saving.value = true
  message.value = ''
  failed.value = false
  try {
    await store.save(chosen.value)
    chosen.value = [...store.enabled]
    message.value = 'Übernommen.'
    timer = setTimeout(follow, 500)
  } catch (e) {
    failed.value = true
    message.value = e.message
  } finally {
    saving.value = false
  }
}

onMounted(async () => {
  await follow()
  chosen.value = [...store.enabled]
})
onBeforeUnmount(() => clearTimeout(timer))
</script>

<style scoped>
.module-row { display: flex; gap: 0.75rem; align-items: flex-start; cursor: pointer; }
.module-row input { margin-top: 0.25rem; }
.module-name { display: block; font-weight: 600; color: var(--color-text-primary); }
.module-text { display: block; font-size: 0.875rem; color: var(--color-text-muted); }
.module-warn { list-style: disc; padding-left: 1.25rem; font-size: 0.875rem; color: var(--color-warning); }
</style>
