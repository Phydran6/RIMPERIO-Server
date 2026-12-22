<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.22.18.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - OpenBao: Entsperren beim Start (TPM), letzter
                   Versuch, Wiederherstellungsschluessel (1, 2 von 3, 3 von 5)
                   erzeugen und einmal anzeigen (Text, Datei, Ausdruck, QR),
                   Entsperren mit dem Wiederherstellungsschluessel (Stufe 5a)
     ============================================================================== -->
<template>
  <div class="obr">
    <dl class="vs-facts">
      <dt>Entsperren beim Start</dt><dd>{{ storeText }}<span v-if="seal.store_error" class="obr-warn"> – {{ seal.store_error }}</span></dd>
      <dt>Letztes Entsperren</dt><dd>{{ lastText }}</dd>
      <dt>Wiederherstellung</dt><dd :class="{ 'obr-warn': !rec.configured }">{{ recText }}</dd>
    </dl>

    <div v-if="sealed" class="obr-box">
      <h3>OpenBao entsperren</h3>
      <p class="rmm-muted">Der Host konnte OpenBao nicht allein öffnen. Bitte {{ need }} Teil(e) des
        Wiederherstellungsschlüssels eingeben – Leerzeichen und Bindestriche sind egal. Danach bindet der Host die Teile
        neu an seinen TPM, der nächste Start entsperrt wieder allein.</p>
      <div v-for="(_, i) in unsealKeys" :key="i" class="obr-field">
        <label :for="`obr-k${i}`">Teil {{ i + 1 }}</label>
        <input :id="`obr-k${i}`" v-model="unsealKeys[i]" type="password" autocomplete="off" spellcheck="false" class="form-input" />
      </div>
      <div class="rmm-actions">
        <button class="btn btn-primary btn-sm" :disabled="busy || unsealKeys.some(k => !k.trim())" @click="unseal">Entsperren</button>
      </div>
    </div>

    <div v-if="!sealed && !shares.length" class="rmm-actions">
      <button v-if="!creating" class="btn btn-secondary btn-sm" :disabled="busy || isFollower" @click="creating = true"
              :title="isFollower ? 'Im Cluster erzeugt ihn der Knoten, auf dem OpenBao führt' : ''">
        {{ rec.configured ? 'Neuen Wiederherstellungsschlüssel erzeugen' : 'Wiederherstellungsschlüssel erzeugen' }}</button>
    </div>

    <div v-if="creating && !shares.length" class="obr-box">
      <h3>Wiederherstellungsschlüssel erzeugen</h3>
      <p class="rmm-muted">Er entsperrt nur OpenBao – kein SSH, kein root auf dem Server. Jeden Teil an einem anderen Ort
        ablegen (anderes Gebäude, andere Person, Cloud). Die Teile werden genau einmal angezeigt.
        <strong v-if="rec.configured">Der bisherige Wiederherstellungsschlüssel gilt danach nicht mehr.</strong></p>
      <div class="obr-schemes">
        <label v-for="s in schemes" :key="s.id" class="obr-scheme">
          <input v-model="scheme" type="radio" :value="s.id" /> <strong>{{ s.label }}</strong> – {{ s.hint }}
        </label>
      </div>
      <p class="rmm-muted">„2 von 2“ gibt es bewusst nicht: ein verlorener Teil sperrte für immer aus.</p>
      <div class="obr-field">
        <label for="obr-mfa">Dein Zweitfaktor-Code</label>
        <input id="obr-mfa" v-model="mfa" inputmode="numeric" autocomplete="one-time-code" class="form-input" />
      </div>
      <div class="rmm-actions">
        <button class="btn btn-primary btn-sm" :disabled="busy || !mfa.trim()" @click="create">Erzeugen</button>
        <button class="btn btn-secondary btn-sm" :disabled="busy" @click="creating = false">Abbrechen</button>
      </div>
    </div>

    <div v-if="shares.length" class="obr-box">
      <h3>Dein Wiederherstellungsschlüssel – {{ schemeLabel(result.scheme) }}</h3>
      <p class="rmm-note is-error">Nur jetzt sichtbar. Jeden Teil an einem anderen Ort ablegen; je {{ result.threshold }}
        davon entsperren OpenBao.</p>
      <p v-if="result.warning" class="rmm-note is-error">{{ result.warning }}</p>
      <div v-for="(s, i) in shares" :key="i" class="obr-share">
        <div class="obr-share-text">
          <div class="obr-share-head">Teil {{ i + 1 }} von {{ shares.length }} · Kennung {{ result.ids[i] }}</div>
          <code>{{ group(s) }}</code>
          <div class="rmm-actions">
            <button class="btn btn-secondary btn-sm" @click="copy(s)">Kopieren</button>
            <button class="btn btn-secondary btn-sm" @click="download(i)">Als Datei</button>
            <button class="btn btn-secondary btn-sm" @click="print(i)">Drucken</button>
          </div>
        </div>
        <img v-if="result.qr?.[i]" :src="result.qr[i]" :alt="`QR-Code Teil ${i + 1}`" class="obr-qr" />
      </div>
      <label class="obr-scheme"><input v-model="stored" type="checkbox" /> Ich habe alle Teile an getrennten Orten abgelegt.</label>
      <div class="rmm-actions">
        <button class="btn btn-primary btn-sm" :disabled="!stored" @click="done">Fertig – Teile ausblenden</button>
      </div>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'
import { useAuthStore } from '../stores/auth'

const props = defineProps({ bao: { type: Object, default: () => ({}) } })
const emit = defineEmits(['changed'])
const auth = useAuthStore()

const schemes = [
  { id: '2of3', label: '2 von 3', hint: 'Standard: drei Teile, zwei genügen' },
  { id: '3of5', label: '3 von 5', hint: 'fünf Teile, drei genügen' },
  { id: '1', label: '1 Teil', hint: 'ein Schlüssel – einfach, aber ein Ort' },
]
const scheme = ref('2of3')
const mfa = ref('')
const creating = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const result = ref({})
const shares = computed(() => result.value.shares || [])
const stored = ref(false)

const host = computed(() => props.bao.host || {})
const seal = computed(() => host.value.seal || {})
const rec = computed(() => host.value.recovery || { configured: false })
const sealed = computed(() => props.bao.sealed === true || host.value.sealed === true)
const isFollower = computed(() => (host.value.cluster || {}).role === 'follower')
const need = computed(() => rec.value.threshold || 1)
const unsealKeys = ref([''])
watch(need, n => { unsealKeys.value = Array.from({ length: n }, (_, i) => unsealKeys.value[i] || '') }, { immediate: true })

function schemeLabel(id) { return (schemes.find(s => s.id === id) || {}).label || id }
const storeText = computed(() => {
  const s = seal.value
  if (s.store === 'tpm2') return `mit dem TPM (systemd-creds)${s.pcrs ? `, gebunden an PCR ${s.pcrs}` : ''}`
  if (s.store === 'host') return 'mit dem Host-Schlüssel (systemd-creds, kein TPM gefunden)'
  if (s.store === 'file') return 'Schlüssel lesbar in einer Datei (nur root) – ohne systemd-creds'
  return '–'
})
const lastText = computed(() => {
  const u = seal.value.last_unseal
  if (!u) return 'noch keines festgehalten'
  const when = u.at ? new Date(u.at).toLocaleString('de-DE') : ''
  const how = u.method === 'recovery' ? 'mit dem Wiederherstellungsschlüssel' : 'durch den Host'
  return u.ok ? `${when} ${how}` : `${when} fehlgeschlagen (${how}): ${u.error || ''}`
})
const recText = computed(() => {
  const r = rec.value
  if (!r.configured) return 'noch keiner – fällt der TPM aus (Mainboard getauscht, Firmware geändert), wären die Geheimnisse ohne ihn verloren'
  const when = r.created ? new Date(r.created).toLocaleDateString('de-DE') : ''
  return `${schemeLabel(r.scheme)}, erzeugt ${when}, Kennungen ${(r.ids || []).join(', ')}`
})

function group(s) { return s.replace(/(.{4})/g, '$1 ').trim() }
async function copy(s) {
  try { await navigator.clipboard.writeText(s); notice.value = 'Kopiert.' } catch { error.value = 'Kopieren nicht möglich – bitte markieren.' }
}
function shareText(i) {
  return `RIMPERIO – Wiederherstellungsschlüssel für OpenBao\n` +
    `Server: ${location.host}\nModell: ${schemeLabel(result.value.scheme)} (je ${result.value.threshold} Teile entsperren)\n` +
    `Teil ${i + 1} von ${shares.value.length}, Kennung ${result.value.ids[i]}, erzeugt ${result.value.created}\n\n` +
    `${group(shares.value[i])}\n\n` +
    `Entsperren: Oberfläche (Einstellungen → Zugangsdaten → OpenBao) oder an der Konsole: sudo rimperio-hostd bao-unseal\n` +
    `Entsperrt nur OpenBao – kein SSH, kein root.\n`
}
function download(i) {
  const blob = new Blob([shareText(i)], { type: 'text/plain' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `rimperio-openbao-teil-${i + 1}-${result.value.ids[i]}.txt`
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 1000)
}
function print(i) {
  const w = window.open('', '_blank', 'noopener=no,width=700,height=800')
  if (!w) { error.value = 'Druckfenster blockiert.'; return }
  const esc = t => t.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]))
  w.document.write(`<pre style="font:14px monospace;white-space:pre-wrap">${esc(shareText(i))}</pre>` +
    (result.value.qr?.[i] ? `<img src="${result.value.qr[i]}" style="width:220px">` : ''))
  w.document.close()
  w.focus()
  w.print()
}

async function create() {
  busy.value = true; error.value = ''; notice.value = ''
  try {
    result.value = await auth.api('/api/vault/openbao/recovery', { method: 'POST', body: { scheme: scheme.value, mfa_code: mfa.value.trim() } })
    mfa.value = ''; stored.value = false
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
function done() {
  result.value = {}; creating.value = false
  notice.value = 'Wiederherstellungsschlüssel ist eingerichtet.'
  emit('changed')
}
async function unseal() {
  busy.value = true; error.value = ''; notice.value = ''
  try {
    const r = await auth.api('/api/vault/openbao/unseal', { method: 'POST', body: { keys: unsealKeys.value } })
    unsealKeys.value = unsealKeys.value.map(() => '')
    notice.value = r.rebound ? 'Entsperrt – die Teile sind neu an den TPM gebunden.' : 'Entsperrt.'
    emit('changed')
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
</script>

<style scoped>
.obr-box { border: 1px solid var(--border-color, #ddd); border-radius: 8px; padding: 12px; margin: 12px 0; }
.obr-box h3 { margin: 0 0 8px; font-size: 1rem; }
.obr-field { display: flex; flex-direction: column; gap: 4px; margin: 8px 0; max-width: 520px; }
.obr-schemes { display: flex; flex-direction: column; gap: 6px; margin: 8px 0; }
.obr-scheme { display: flex; gap: 6px; align-items: baseline; margin: 6px 0; }
.obr-share { display: flex; gap: 16px; align-items: center; justify-content: space-between; border-top: 1px solid var(--border-color, #eee); padding: 10px 0; }
.obr-share-head { font-weight: 600; margin-bottom: 4px; }
.obr-share code { font-size: 1rem; letter-spacing: .05em; word-break: break-all; }
.obr-qr { width: 120px; height: 120px; image-rendering: pixelated; background: #fff; }
.obr-warn { color: var(--color-warning, #b45309); }
</style>
