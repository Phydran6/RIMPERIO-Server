<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.17.20.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Zugang eines Systems (FRITZ!Box, NAS, Proxmox, VMware): anzeigen,
                   jederzeit aendern (Benutzer, Passwort, TOTP-Schluessel) oder
                   einen vorhandenen Vaultwarden-Eintrag zuordnen
     ============================================================================== -->
<template>
  <div class="sa-stack">
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <section class="card">
      <div class="card-header"><h2 class="card-title">Zugang</h2>
        <span v-if="cur.secret" class="badge" :class="cur.secret.backend === 'vaultwarden' ? 'badge-success' : 'badge-neutral'">
          {{ cur.secret.backend === 'vaultwarden' ? (cur.secret.linked ? 'Vaultwarden · zugeordnet' : 'Vaultwarden') : 'lokal verschlüsselt' }}</span></div>
      <dl class="card-body sa-facts">
        <div><dt>Eintrag</dt><dd>{{ cur.secret?.name || '–' }}</dd></div>
        <div><dt>{{ isPve ? 'Token-ID / Benutzer' : 'Benutzer' }}</dt><dd>{{ cur.username || '–' }}</dd></div>
        <div><dt>{{ isPve ? 'Geheimnis' : 'Passwort' }}</dt><dd>{{ cur.readable ? (cur.has_password ? 'hinterlegt' : 'fehlt') : '–' }}</dd></div>
        <div v-if="!noTotp"><dt>TOTP (Einmalkennwort)</dt><dd>{{ cur.readable ? (cur.has_totp ? 'hinterlegt' : 'keins') : '–' }}</dd></div>
      </dl>
      <p v-if="cur.message" class="card-body rmm-note is-error">{{ cur.message }}</p>
      <p class="card-body rmm-muted text-sm">
        RIMPERIO liest den Zugang bei jedem Gebrauch – ein geändertes Passwort oder TOTP in Vaultwarden gilt beim nächsten Lauf.
        <template v-if="kind === 'fritzbox'"> Verlangt die Box für die Sicherung eine zusätzliche Bestätigung (Fehler 866), bestätigt
          RIMPERIO mit dem TOTP. Dafür an der Box unter <em>System → FRITZ!Box-Benutzer → {{ cur.username || 'Benutzer' }} →
          Bestätigung per App (Einmalkennwort)</em> einen Authenticator einrichten und den Einrichtungsschlüssel hier oder im
          Vaultwarden-Eintrag als TOTP hinterlegen.</template>
        <template v-if="isPve"> Benutzer mit „!“ (z. B. <code>root@pam!rimperio</code>) ist ein API-Token, das Passwort-Feld
          des Eintrags sein Geheimnis; sonst meldet sich RIMPERIO mit Benutzer (<code>benutzer@realm</code>) und Passwort an.</template>
      </p>
    </section>

    <section class="card">
      <div class="card-header"><h2 class="card-title">Vaultwarden-Eintrag zuordnen</h2></div>
      <div v-if="!cur.vault_active" class="card-body rmm-muted">Vaultwarden ist nicht angebunden –
        <router-link to="/integrations/vault">Integrationen → Vaultwarden</router-link>.</div>
      <div v-else class="card-body">
        <div class="rmm-actions">
          <input v-model="q" class="input" placeholder="Suchen: Name, Benutzer, Adresse, Ordner" @keydown.enter="search" />
          <button class="btn btn-secondary btn-sm" :disabled="busy" @click="search">{{ busy && searching ? 'Suche …' : 'Suchen' }}</button>
        </div>
        <div v-if="items.length" class="rmm-table-wrap sa-list">
          <table class="table">
            <thead><tr><th>Name</th><th>Benutzer</th><th>Ordner</th><th>TOTP</th><th></th></tr></thead>
            <tbody>
              <tr v-for="i in items" :key="i.id" :class="{ 'is-current': cur.secret && cur.secret.external_id === i.id }">
                <td><strong>{{ i.name }}</strong><div class="rmm-muted text-sm">{{ i.uri }}</div></td>
                <td>{{ i.username || '–' }}</td>
                <td class="rmm-muted">{{ i.organization || i.folder || '–' }}</td>
                <td>{{ i.has_totp ? '✓' : '–' }}</td>
                <td style="text-align:right">
                  <span v-if="cur.secret && cur.secret.external_id === i.id" class="badge badge-success">benutzt</span>
                  <button v-else class="btn btn-primary btn-sm" :disabled="busy" @click="link(i)">Zuordnen</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <p v-else-if="searched" class="rmm-muted">Keine passenden Anmelde-Einträge.</p>
        <p class="rmm-muted text-sm">Der Eintrag bleibt dein Eintrag: RIMPERIO benennt ihn nicht um und löscht ihn nie.
          <template v-if="testAt">Vor dem Zuordnen prüft RIMPERIO die Anmeldung an {{ testAt }}.</template></p>
      </div>
    </section>

    <section class="card">
      <div class="card-header"><h2 class="card-title">Zugang ändern</h2></div>
      <div class="card-body rmm-form">
        <label>{{ isPve ? 'Token-ID oder Benutzer' : 'Benutzer' }}<input v-model="form.username" class="input" autocomplete="off" :placeholder="cur.username || 'unverändert'" /></label>
        <label>{{ isPve ? 'Neues Token-Geheimnis / Passwort' : 'Neues Passwort' }}<input v-model="form.password" type="password" class="input" autocomplete="new-password" placeholder="leer = unverändert" /></label>
        <label v-if="!noTotp" class="is-wide">TOTP-Schlüssel (Einrichtungsschlüssel oder otpauth://)
          <input v-model="form.totp" class="input" autocomplete="off" :disabled="form.dropTotp"
                 :placeholder="cur.has_totp ? 'hinterlegt – leer = unverändert' : 'z. B. JBSW Y3DP EHPK 3PXP'" /></label>
        <label v-if="cur.has_totp && !noTotp" class="sa-check"><input v-model="form.dropTotp" type="checkbox" /> TOTP entfernen</label>
        <p v-if="cur.secret?.linked" class="is-wide rmm-muted text-sm">Änderungen werden in den zugeordneten Vaultwarden-Eintrag „{{ cur.secret.name }}“ geschrieben.</p>
        <div class="is-wide rmm-actions">
          <button class="btn btn-primary btn-sm" :disabled="busy || !dirty" @click="save">{{ busy && !searching ? 'Prüfe …' : 'Speichern' }}</button>
          <label v-if="testAt" class="sa-check"><input v-model="form.test" type="checkbox" /> vorher an {{ testAt }} prüfen</label>
        </div>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../stores/auth'

const props = defineProps({ kind: { type: String, required: true }, id: { type: [Number, String], required: true } })
const emit = defineEmits(['changed'])
const auth = useAuthStore()
const cur = ref({})
const items = ref([])
const q = ref('')
const searched = ref(false)
const searching = ref(false)
const busy = ref(false)
const error = ref('')
const notice = ref('')
const blank = () => ({ username: '', password: '', totp: '', dropTotp: false, test: true })
const form = ref(blank())
const dirty = computed(() => !!(form.value.username.trim() || form.value.password || form.value.totp.trim() || form.value.dropTotp))
const base = computed(() => `/api/vault/systems/${props.kind}/${props.id}`)
const isPve = computed(() => props.kind === 'pve')
const noTotp = computed(() => isPve.value || props.kind === 'vmware')   // Proxmox/VMware: kein TOTP
// Wo die Anmeldung vor dem Speichern geprüft wird (NAS: nicht)
const testAt = computed(() => ({ fritzbox: 'der Box', pve: 'Proxmox', vmware: 'VMware' })[props.kind] || '')

async function load() {
  try { cur.value = await auth.api(base.value) } catch (e) { error.value = e.message }
}
async function search() {
  busy.value = true; searching.value = true; error.value = ''
  try {
    const r = await auth.api(`/api/vault/items?q=${encodeURIComponent(q.value.trim())}`)
    items.value = r.items; searched.value = true
  } catch (e) { error.value = e.message } finally { busy.value = false; searching.value = false }
}
async function put(body, done) {
  busy.value = true; error.value = ''; notice.value = ''
  try {
    cur.value = await auth.api(base.value, { method: 'PUT', body })
    notice.value = done + (cur.value.tested ? ` Anmeldung an ${testAt.value} geprüft.` : '')
    emit('changed', cur.value)
    return true
  } catch (e) { error.value = e.message; return false } finally { busy.value = false }
}
async function link(i) {
  if (!confirm(`Vaultwarden-Eintrag „${i.name}“ (${i.username || 'ohne Benutzer'}) für dieses System verwenden?`)) return
  await put({ cipher_id: i.id, test: true }, `„${i.name}“ zugeordnet.`)
}
async function save() {
  const f = form.value
  const body = { test: f.test }
  if (f.username.trim()) body.username = f.username.trim()
  if (f.password) body.password = f.password
  if (f.dropTotp) body.totp = ''
  else if (f.totp.trim()) body.totp = f.totp.trim()
  if (await put(body, 'Zugang gespeichert.')) form.value = blank()
}
onMounted(load)
</script>

<style scoped>
.sa-stack { display: flex; flex-direction: column; gap: .75rem; }
.sa-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(10rem, 1fr)); gap: .6rem 1rem; margin: 0; font-size: .875rem; }
.sa-facts dt { color: var(--color-text-muted); font-size: .72rem; text-transform: uppercase; letter-spacing: .03em; }
.sa-facts dd { margin: 0; }
.sa-list { margin-top: .5rem; max-height: 24rem; overflow: auto; }
.sa-check { flex-direction: row !important; align-items: center; gap: .5rem !important; display: flex; font-size: .85rem; }
tr.is-current td { background: var(--color-surface-2, transparent); }
</style>
