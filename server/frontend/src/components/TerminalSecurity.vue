<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.20.16.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Konsole: Terminal-Konto, SSH-Härtung des Servers und
                   zweiter Faktor (TOTP) für sudo. Alles läuft über den Host-Helfer
                   (/api/shell/ssh, /api/shell/ssh/harden, /api/shell/totp/*).
     ============================================================================== -->

<template>
  <section class="card">
    <div class="card-header">
      <h2 class="card-title">Anmeldung und Absicherung</h2>
      <button class="btn btn-ghost btn-sm" :disabled="busy" @click="load">Aktualisieren</button>
    </div>
    <div class="card-body space-y-4">
      <p v-if="error" class="alert alert-danger">{{ error }}</p>
      <p v-if="message" class="alert alert-success">{{ message }}</p>

      <div v-if="info">
        <p class="text-sm">
          Das Terminal meldet sich per SSH als <strong>{{ info.user || '–' }}</strong> an – mit einem
          Zertifikat, das nur wenige Minuten gilt und nirgends gespeichert wird. root gibt es nur über
          <code>sudo</code> mit dem Passwort dieses Kontos<span v-if="info.totp.enabled"> und einem Code
          aus der Authenticator-App</span>.
        </p>
        <p v-if="info.password === 'locked'" class="hint mt-1">
          Das Konto hat kein gültiges Passwort (gesperrt) – sudo geht dann nicht. Auf dem Server:
          <code>sudo passwd {{ info.user }}</code>
        </p>
        <p class="hint mt-1">
          Anderes Konto: auf dem Server <code>sudo /usr/local/lib/rimperio/rimperio-hostd terminal-user &lt;konto&gt;</code>
        </p>
      </div>

      <!-- SSH-Härtung -->
      <div v-if="info && !info.sshd.error" class="sub">
        <h3 class="sub-title">SSH-Härtung des Servers</h3>
        <ul class="facts">
          <li>Anmeldung mit Passwort: <strong>{{ yesNo(info.sshd.password_authentication) }}</strong></li>
          <li>Anmeldung als root: <strong>{{ rootText(info.sshd.permit_root_login) }}</strong></li>
        </ul>
        <p class="hint">
          Gehärtet heißt: nur noch Schlüssel und Zertifikate, kein root-Login. Vorher und nachher meldet
          sich RIMPERIO mit einem neuen Zertifikat an; klappt das danach nicht, wird sofort
          zurückgenommen. Offene SSH-Sitzungen bleiben bestehen. Persönliche Konten brauchen dafür einen
          eigenen SSH-Schlüssel (am besten mit Passphrase).
        </p>
        <div class="flex gap-2 mt-2">
          <button v-if="!info.sshd.strict" class="btn btn-primary btn-sm" :disabled="busy" @click="harden('strict')">
            SSH härten
          </button>
          <button v-if="info.sshd.hardened" class="btn btn-secondary btn-sm" :disabled="busy" @click="harden('default')">
            Härtung zurücknehmen
          </button>
          <span v-if="info.sshd.strict && !info.sshd.hardened" class="badge badge-success">schon gehärtet</span>
        </div>
      </div>

      <!-- Zweiter Faktor für sudo -->
      <div v-if="info" class="sub">
        <h3 class="sub-title">Zweiter Faktor für sudo</h3>
        <template v-if="info.totp.enabled">
          <p class="text-sm"><span class="badge badge-success">Aktiv</span>
            sudo fragt nach dem Passwort und danach nach dem Code.</p>
          <div class="flex gap-2 mt-2 items-center">
            <input v-model="code" class="input input-sm code" inputmode="numeric" maxlength="6" placeholder="Code" />
            <button class="btn btn-secondary btn-sm" :disabled="busy || code.length !== 6" @click="totp('disable')">
              Abschalten
            </button>
          </div>
          <p class="hint mt-1">Abschalten geht nur mit einem gültigen Code – auch für RIMPERIO selbst.</p>
        </template>
        <template v-else-if="setup">
          <p class="text-sm">Den Code mit einer Authenticator-App scannen und den angezeigten Code eingeben.
            Erst dann fragt sudo danach.</p>
          <img :src="setup.qr" alt="QR-Code" class="qr" />
          <p class="hint">Schlüssel zum Abtippen: <code>{{ setup.secret }}</code></p>
          <div class="flex gap-2 mt-2 items-center">
            <input v-model="code" class="input input-sm code" inputmode="numeric" maxlength="6" placeholder="Code" />
            <button class="btn btn-primary btn-sm" :disabled="busy || code.length !== 6" @click="totp('confirm')">
              Bestätigen und einschalten
            </button>
            <button class="btn btn-ghost btn-sm" :disabled="busy" @click="setup = null">Abbrechen</button>
          </div>
        </template>
        <template v-else>
          <p class="text-sm">Aus. Mit zweitem Faktor reicht ein mitgelesenes Passwort nicht, um root zu werden.</p>
          <button class="btn btn-primary btn-sm mt-2" :disabled="busy" @click="totpSetup">
            Einrichten
          </button>
          <p v-if="!info.totp.module" class="hint mt-1">pam_oath wird dabei auf dem Server installiert.</p>
        </template>
      </div>
    </div>
  </section>
</template>

<script setup>
import { onMounted, ref } from 'vue'
import { useAuthStore } from '../stores/auth'

const emit = defineEmits(['changed'])
const auth = useAuthStore()
const info = ref(null)
const error = ref('')
const message = ref('')
const busy = ref(false)
const setup = ref(null)
const code = ref('')

function yesNo(v) { return v === 'no' ? 'aus' : (v ? 'an' : '–') }
function rootText(v) {
  return { no: 'aus', 'prohibit-password': 'nur mit Schlüssel', 'without-password': 'nur mit Schlüssel',
    yes: 'an (auch mit Passwort)', 'forced-commands-only': 'nur feste Befehle' }[v] || v || '–'
}

async function run(fn, done) {
  busy.value = true
  error.value = ''
  message.value = ''
  try {
    const result = await fn()
    if (result && result.user !== undefined && result.sshd) info.value = result
    if (done) message.value = done
    emit('changed')
    return result
  } catch (err) {
    error.value = err.message
    return null
  } finally {
    busy.value = false
  }
}

async function load() {
  await run(() => auth.api('/api/shell/ssh'))
}

async function harden(mode) {
  if (mode === 'strict' && !confirm('SSH härten? Danach keine Anmeldung mehr mit Passwort und keine als root.')) return
  const call = (confirmed) => auth.api('/api/shell/ssh/harden', { method: 'POST', body: { mode, confirm: confirmed } })
  busy.value = true
  error.value = ''
  message.value = ''
  try {
    let result
    try {
      result = await call(false)
    } catch (err) {
      if (mode === 'strict' && /confirm setzen/.test(err.message)
          && confirm(err.message.replace(/ - zum Bestätigen confirm setzen.*/, '') + '\n\nTrotzdem härten?')) {
        result = await call(true)
      } else {
        throw err
      }
    }
    info.value = result
    message.value = mode === 'strict' ? 'SSH ist gehärtet.' : 'Härtung zurückgenommen.'
    emit('changed')
  } catch (err) {
    error.value = err.message
  } finally {
    busy.value = false
  }
}

async function totpSetup() {
  const result = await run(() => auth.api('/api/shell/totp/setup', { method: 'POST' }))
  if (result) {
    setup.value = result
    code.value = ''
  }
}

async function totp(action) {
  const result = await run(() => auth.api(`/api/shell/totp/${action}`, { method: 'POST', body: { code: code.value } }),
    action === 'confirm' ? 'Zweiter Faktor für sudo ist aktiv.' : 'Zweiter Faktor für sudo ist aus.')
  if (result) {
    setup.value = null
    code.value = ''
  }
}

onMounted(load)
</script>

<style scoped>
.sub { border-top: 1px solid var(--color-border); padding-top: 0.75rem; }
.sub-title { font-size: 0.9rem; font-weight: 600; margin-bottom: 0.4rem; }
.facts { font-size: 0.85rem; margin: 0 0 0.4rem 1rem; list-style: disc; }
.qr { width: 180px; height: 180px; margin: 0.5rem 0; background: #fff; }
.code { width: 7rem; font-family: monospace; letter-spacing: 0.15em; }
</style>
