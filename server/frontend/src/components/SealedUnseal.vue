<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.23.10.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Entsperr-Seite auf der Anmeldung: Ist OpenBao
                   versiegelt und RIMPERIO kann deshalb nicht starten, nimmt
                   der Zwischenserver (/api/sealed) die Teile des
                   Wiederherstellungsschluessels an - ohne Anmeldung, die
                   Teile sind der Ausweis (Stufe 5b)
     ============================================================================== -->
<template>
  <div v-if="state.sealed" class="sealed-box" role="region" aria-label="OpenBao entsperren">
    <h2>OpenBao ist versiegelt</h2>
    <p>RIMPERIO startet, sobald der Tresor offen ist. Der Server konnte ihn nicht allein öffnen (etwa TPM getauscht oder
      Firmware geändert). Bitte {{ state.threshold }} Teil(e) des Wiederherstellungsschlüssels eingeben – Leerzeichen
      und Bindestriche sind egal.</p>
    <p v-if="!state.configured" class="sealed-warn">Für diesen Server ist kein Wiederherstellungsschlüssel vermerkt. An
      der Konsole: <code>sudo rimperio-hostd bao-unseal</code></p>
    <form @submit.prevent="unseal">
      <div v-for="(_, i) in keys" :key="i" class="sealed-field">
        <label :for="`sealed-k${i}`">Teil {{ i + 1 }}</label>
        <input :id="`sealed-k${i}`" v-model="keys[i]" type="password" autocomplete="off" spellcheck="false" class="input" />
      </div>
      <button type="submit" class="btn btn-primary" :disabled="busy || keys.some(k => !k.trim())">Entsperren</button>
    </form>
    <p v-if="error" class="sealed-warn" role="alert">{{ error }}</p>
    <p v-if="notice" class="sealed-ok">{{ notice }}</p>
    <p class="sealed-hint">Ohne Oberfläche geht es an der Konsole des Servers: <code>sudo rimperio-hostd bao-unseal</code></p>
  </div>
</template>

<script setup>
import { onMounted, onUnmounted, ref } from 'vue'

const emit = defineEmits(['sealed'])
const state = ref({ sealed: false, threshold: 1, configured: true })
const keys = ref([''])
const busy = ref(false)
const error = ref('')
const notice = ref('')
let timer = null

async function check() {
  try {
    const r = await fetch('/api/sealed')
    if (!r.ok) { state.value = { sealed: false }; emit('sealed', false); return }
    const s = await r.json()
    state.value = s
    if (s.sealed && keys.value.length !== s.threshold) keys.value = Array.from({ length: s.threshold || 1 }, () => '')
    emit('sealed', !!s.sealed)
  } catch { /* Server startet gerade */ }
}
async function unseal() {
  busy.value = true; error.value = ''; notice.value = ''
  try {
    const r = await fetch('/api/sealed/unseal', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ keys: keys.value }) })
    const body = await r.json().catch(() => ({}))
    if (!r.ok) throw new Error(body.detail || `Fehler ${r.status}`)
    keys.value = keys.value.map(() => '')
    notice.value = body.detail || 'Entsperrt.'
    waitForStart()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
function waitForStart() {
  clearInterval(timer)
  timer = setInterval(async () => {
    try {
      const r = await fetch('/api/health')
      if (r.ok) { clearInterval(timer); location.reload() }
    } catch { /* weiter warten */ }
  }, 3000)
}
onMounted(check)
onUnmounted(() => clearInterval(timer))
</script>

<style scoped>
.sealed-box { border: 1px solid var(--color-warning, #b45309); border-radius: 10px; padding: 16px; margin-bottom: 16px; }
.sealed-box h2 { font-size: 1.1rem; margin: 0 0 8px; }
.sealed-field { display: flex; flex-direction: column; gap: 4px; margin: 10px 0; }
.sealed-warn { color: var(--color-danger, #b91c1c); margin-top: 8px; }
.sealed-ok { color: var(--color-success, #15803d); margin-top: 8px; }
.sealed-hint { font-size: .85rem; opacity: .8; margin-top: 10px; }
</style>
