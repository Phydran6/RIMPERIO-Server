<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.25.09.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Mobilgeraete -> Einrichtung: Push-Zertifikat von Apple.

     Apple verlangt, dass ein Anbieter die Anfrage gegenzeichnet. Drei Wege:
     eigene Anbieter-Zulassung, ein Signaturdienst, oder ein fertiges Zertifikat.
     ============================================================================== -->
<template>
  <section class="card mp">
    <div class="card-header"><h2 class="card-title">Push-Zertifikat von Apple</h2>
      <span v-if="s?.active" class="badge" :class="s.active.days_left < 0 ? 'badge-danger' : s.active.days_left < 30 ? 'badge-warning' : 'badge-success'">{{ s.active.days_left < 0 ? 'abgelaufen' : `gültig bis ${day(s.active.not_after)}` }}</span></div>
    <div v-if="s" class="card-body text-sm space-y-3">
      <p class="rmm-muted">Damit weckt RIMPERIO die Geräte. Es ist kostenlos und gilt ein Jahr. Beim Verlängern immer <strong>denselben Apple-Account</strong> benutzen – sonst müssen alle Geräte neu registriert werden.</p>
      <template v-if="s.active">
        <dl class="rmm-grid"><div><dt>Apple-Account</dt><dd>{{ s.active.apple_id || 'nicht notiert' }}</dd></div><div><dt>Thema</dt><dd class="rmm-code">{{ s.active.topic }}</dd></div><div><dt>Geprüft</dt><dd>{{ s.active.error || 'Apple nimmt das Zertifikat an' }}</dd></div></dl>
        <p v-if="s.inherited" class="rmm-note is-info">Dieses Zertifikat stellt der Betreiber für alle Mandanten. Sie können ein eigenes hinterlegen.</p>
        <div class="rmm-actions"><button class="btn btn-secondary btn-sm" :disabled="busy" @click="check">Verbindung prüfen</button><button v-if="!request && !s.inherited" class="btn btn-secondary btn-sm" :disabled="busy" @click="start(true)">Verlängern</button><button v-if="s.inherited && !request" class="btn btn-ghost btn-sm" :disabled="busy" @click="start(false)">Eigenes Zertifikat</button></div>
      </template>
      <div v-else-if="!request" class="rmm-actions">
        <input v-model="appleId" class="input mp-in" type="email" placeholder="Apple-Account (Mailadresse) dafür" aria-label="Apple-Account" />
        <button class="btn btn-primary btn-sm" :disabled="busy" @click="start(false)">Anfrage erzeugen</button>
      </div>

      <ol v-if="request" class="mp-steps">
        <li><strong>Anfrage gegenzeichnen lassen</strong>
          <template v-if="s.vendor"><p class="rmm-muted">Dieser Server hat eine eigene Anbieter-Zulassung – die Datei ist schon gegengezeichnet.</p>
            <button class="btn btn-primary btn-sm" @click="file(true)">Anfrage herunterladen</button></template>
          <template v-else-if="s.signer"><p class="rmm-muted">Der Signaturdienst schickt die Antwort per E-Mail. Übertragen werden nur diese Mailadresse und die Anfrage, keine Gerätedaten.</p>
            <div class="rmm-actions"><input v-model="mail" class="input mp-in" type="email" placeholder="Mailadresse für die Antwort" aria-label="Mailadresse" /><button class="btn btn-primary btn-sm" :disabled="busy || !mail" @click="service">An den Signaturdienst schicken</button></div>
            <p class="rmm-muted">Den Anhang der Antwort-Mail hier hochladen:</p><label class="btn btn-secondary btn-sm">Anhang der Mail (.p7) hochladen<input type="file" class="sr-only" @change="answer" /></label></template>
          <template v-else><p class="rmm-muted">Apple nimmt nur Anfragen an, die ein zugelassener MDM-Anbieter gegengezeichnet hat. Es gibt zwei Wege: <template v-if="auth.isProvider">unten unter „Gegenzeichnung“ eine eigene Zulassung oder einen Signaturdienst eintragen</template><template v-else>der Betreiber dieses Servers trägt eine Zulassung oder einen Signaturdienst ein</template> – oder die Anfrage herunterladen und von einem Anbieter zeichnen lassen.</p>
            <button class="btn btn-secondary btn-sm" @click="file(false)">Anfrage (.csr) herunterladen</button></template></li>
        <li><strong>Bei Apple einreichen</strong><p class="rmm-muted">Auf <a href="https://identity.apple.com/pushcert/" target="_blank" rel="noopener noreferrer">identity.apple.com/pushcert</a> mit einem Apple-Account anmelden, der der Firma gehört und bleibt. {{ s.active && !s.inherited ? 'Beim vorhandenen Zertifikat „Renew“ wählen, nicht „Create“.' : '„Create a Certificate“ wählen.' }} Die Datei aus Schritt 1 hochladen und das Zertifikat (.pem) herunterladen.</p></li>
        <li><strong>Zertifikat hier hochladen</strong><div class="rmm-actions"><input v-model="appleId" class="input mp-in" type="email" placeholder="Benutzter Apple-Account – für nächstes Jahr" aria-label="Benutzter Apple-Account" /><label class="btn btn-primary btn-sm">Zertifikat (.pem) hochladen<input type="file" class="sr-only" accept=".pem,.crt,.cer" @change="install($event)" /></label></div></li>
      </ol>
      <details><summary class="rmm-muted">Schon ein Zertifikat mit Schlüssel aus einem anderen MDM?</summary>
        <div class="rmm-actions mt-2"><input v-model="password" class="input mp-in" type="password" placeholder="Kennwort der Datei" aria-label="Kennwort der Datei" autocomplete="new-password" /><label class="btn btn-secondary btn-sm">.p12 hochladen<input type="file" class="sr-only" accept=".p12,.pfx" @change="install($event)" /></label></div></details>
      <p v-if="error" class="rmm-note is-error">{{ error }}</p><p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

      <details v-if="auth.isProvider" class="mp-vendor" @toggle="$event.target.open && !vendor && loadVendor()"><summary><strong>Gegenzeichnung</strong> <span class="rmm-muted">– gilt für den ganzen Server</span></summary>
        <div v-if="vendor" class="space-y-3 mt-2">
          <p class="rmm-muted"><strong>Eigene Zulassung:</strong> Mitglieder im Apple Developer Program können bei Apple ein „MDM CSR“-Zertifikat beantragen. Damit ist RIMPERIO unabhängig von anderen.</p>
          <p v-if="vendor.vendor"><span class="badge badge-success">hinterlegt</span> {{ vendor.vendor.subject }}, gültig bis {{ day(vendor.vendor.not_after) }} <button class="btn btn-ghost btn-sm" @click="dropVendor">Entfernen</button></p>
          <div class="rmm-actions"><input v-model="vendorPw" class="input mp-in" type="password" placeholder="Kennwort der .p12-Datei" aria-label="Kennwort der .p12-Datei" autocomplete="new-password" /><label class="btn btn-secondary btn-sm">Zulassung (.p12) hochladen<input type="file" class="sr-only" accept=".p12,.pfx" @change="setVendor" /></label></div>
          <p class="rmm-muted"><strong>Signaturdienst:</strong> ein Dienst wie mdmcert.download zeichnet kostenlos gegen. Er braucht einen Schlüssel, den der Betreiber des Dienstes ausgibt – bitte dort anfragen.</p>
          <div class="rmm-form"><label>Adresse<input v-model="signer.url" class="input" placeholder="https://mdmcert.download/api/v1/signrequest" /></label><label>Schlüssel<input v-model="signer.key" class="input" type="password" autocomplete="new-password" :placeholder="vendor.signer.key ? 'hinterlegt – leer lassen zum Behalten' : ''" /></label></div>
          <button class="btn btn-secondary btn-sm" :disabled="busy" @click="setSigner">Signaturdienst speichern</button>
        </div></details>
    </div>
  </section>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import { day, download, readBase64 } from '../../utils/mdm'

const emit = defineEmits(['changed'])
const auth = useAuthStore()
const s = ref(null)
const appleId = ref('')
const mail = ref('')
const password = ref('')
const vendor = ref(null)
const vendorPw = ref('')
const signer = reactive({ url: '', key: '' })
const busy = ref(false)
const error = ref('')
const notice = ref('')
const request = computed(() => s.value?.requests?.[0] || null)

async function run(work) {
  busy.value = true; error.value = ''; notice.value = ''
  try { await work() } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function load() {
  try { s.value = await auth.api('/api/mdm/push'); appleId.value = appleId.value || s.value.active?.apple_id || '' } catch (e) { error.value = e.message }
}
const start = renew => run(async () => { await auth.api('/api/mdm/push/request', { method: 'POST', body: { apple_id: appleId.value.trim(), renew } }); await load() })
const file = signed => run(async () => { await download(auth, `/api/mdm/push/${request.value.id}/request?signed=${signed}`, 'rimperio-push.csr') })
const service = () => run(async () => { await auth.api(`/api/mdm/push/${request.value.id}/service`, { method: 'POST', body: { email: mail.value.trim() } }); notice.value = 'Abgeschickt. Die Antwort kommt in ein paar Minuten per E-Mail.' })
const take = event => { const f = event.target.files?.[0]; event.target.value = ''; return f }
function answer(event) {
  const f = take(event)
  if (f) run(async () => { await download(auth, `/api/mdm/push/${request.value.id}/service-answer`, 'rimperio-push-anfrage.plist', { method: 'POST', body: f }); notice.value = 'Entschlüsselt. Diese Datei jetzt bei Apple hochladen.' })
}
function install(event) {
  const f = take(event)
  if (f) run(async () => {
    const out = await auth.api('/api/mdm/push', { method: 'POST', body: { file: await readBase64(f), password: password.value, apple_id: appleId.value.trim() } })
    password.value = ''
    notice.value = out.checked ? 'Hinterlegt – Apple nimmt das Zertifikat an.' : `Hinterlegt, aber die Probe schlug fehl: ${out.check_error}`
    await load(); emit('changed')
  })
}
const check = () => run(async () => { const r = await auth.api(`/api/mdm/push/${s.value.active.id}/check`, { method: 'POST' }); if (!r.ok) throw new Error(r.error); notice.value = 'Apple nimmt das Zertifikat an.'; await load() })
const loadVendor = () => run(async () => { vendor.value = await auth.api('/api/mdm/vendor'); signer.url = vendor.value.signer.url })
function setVendor(event) {
  const f = take(event)
  if (f) run(async () => { vendor.value = await auth.api('/api/mdm/vendor', { method: 'PUT', body: { file: await readBase64(f), password: vendorPw.value } }); vendorPw.value = ''; await load() })
}
const setSigner = () => run(async () => { vendor.value = await auth.api('/api/mdm/vendor', { method: 'PUT', body: { signer: { ...signer } } }); signer.key = ''; notice.value = 'Gespeichert.'; await load() })
const dropVendor = () => run(async () => { await auth.api('/api/mdm/vendor', { method: 'DELETE' }); await loadVendor(); await load() })
onMounted(load)
</script>

<style scoped>
.mp { margin-bottom: 1rem; }
.mp-in { width: 20rem; max-width: 100%; }
.mp-steps { list-style: decimal; padding-left: 1.3rem; }
.mp-steps li { padding: .4rem 0; }
.mp-steps p { margin: .25rem 0 .5rem; }
.mp-vendor { border-top: 1px solid var(--color-border); padding-top: .75rem; }
.mt-2 { margin-top: .5rem; }
</style>
