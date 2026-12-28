<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.28.21.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Agent installieren, wenn nur LogM laeuft: Die
                   Rechner-Seite (dort steht der Befehl sonst) gehoert zum RMM.
     ============================================================================== -->
<template>
  <div class="card mb-4">
    <div class="card-header"><p class="card-title">Logs von Rechnern sammeln</p></div>
    <div class="card-body space-y-3">
      <p class="text-sm" style="color: var(--color-text-secondary)">
        Der Agent schickt die Logs von Windows und Linux. Switches, Firewalls und anderes ohne Agent:
        Syslog an <code>{{ host }}</code>, Port 514 (UDP oder TCP).
      </p>
      <button v-if="!token" class="btn btn-primary btn-sm" :disabled="busy" @click="invite">
        {{ busy ? 'Erzeuge …' : 'Installationsbefehl erzeugen' }}
      </button>
      <template v-else>
        <p class="hint">Die Einladung darin gilt {{ DAYS }} Tage für {{ USES }} Rechner und ist nur jetzt lesbar.</p>
        <div v-for="c in commands" :key="c.id">
          <div class="flex items-center gap-2 mb-1">
            <span class="label mb-0">{{ c.title }}</span>
            <button class="btn btn-ghost btn-sm" @click="copy(c)">{{ copied === c.id ? 'Kopiert' : 'Kopieren' }}</button>
          </div>
          <pre class="install-cmd">{{ c.text }}</pre>
        </div>
      </template>
      <p v-if="error" class="text-sm" style="color: var(--color-danger)">{{ error }}</p>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import { useAuthStore } from '../stores/auth'

const emit = defineEmits(['created'])
const auth = useAuthStore()
const DAYS = 7
const USES = 25
const server = window.location.origin
const host = window.location.hostname
const raw = 'https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/agent/installer'

const token = ref('')
const busy = ref(false)
const error = ref('')
const copied = ref('')

const commands = computed(() => [
  { id: 'windows', title: 'Windows (PowerShell als Administrator)',
    text: `& ([scriptblock]::Create((irm ${raw}/windows/install-agent.ps1))) \`\n  -Server ${server} -Secret ${token.value} -Site Standard` },
  { id: 'linux', title: 'Linux',
    text: `curl -sSL ${raw}/linux/install-agent.sh | sudo bash -s -- \\\n  --server ${server} --secret ${token.value} --site Standard --user rimperio` },
])

async function invite() {
  busy.value = true
  error.value = ''
  try {
    const stamp = new Date().toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' })
    const data = await auth.api('/api/agent-tokens', { method: 'POST', body: {
      name: 'Rechner hinzufügen ' + stamp, kind: 'enroll', expires_in_hours: DAYS * 24, max_uses: USES } })
    token.value = data.token
    emit('created')
  } catch (e) {
    error.value = e.message
  } finally {
    busy.value = false
  }
}

async function copy(c) {
  try {
    await navigator.clipboard.writeText(c.text)
    copied.value = c.id
    setTimeout(() => { copied.value = '' }, 2000)
  } catch {
    error.value = 'Kopieren ging nicht – bitte den Text markieren.'
  }
}
</script>

<style scoped>
.install-cmd {
  padding: 0.75rem; border-radius: 0.5rem; border: 1px solid var(--color-border);
  background: var(--color-bg-tertiary, transparent); color: var(--color-text-primary);
  font-size: 0.75rem; white-space: pre-wrap; word-break: break-all;
}
</style>
