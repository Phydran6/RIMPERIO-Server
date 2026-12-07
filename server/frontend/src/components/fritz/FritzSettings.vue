<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.07.12.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - FRITZ!Box: WLAN (an/aus, Name, Schluessel, Kanal,
                   Sichtbarkeit) und Portfreigaben direkt aus RIMPERIO
     ============================================================================== -->
<template>
  <div class="fz-stack">
    <p class="rmm-note">Hier die häufigsten Einstellungen direkt. <strong>Jede andere Einstellung</strong> der Box:
      <button class="btn btn-secondary btn-sm" @click="$emit('open-web')">Oberfläche der Box öffnen</button>
      oder unter <em>Alle Funktionen</em> (TR-064).</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>

    <!-- WLAN ------------------------------------------------------------------ -->
    <section class="card">
      <div class="card-header fz-head">
        <h2 class="card-title">WLAN</h2>
        <div class="rmm-actions">
          <button class="btn btn-ghost btn-sm" :disabled="busy" @click="loadWlan(true)">Schlüssel anzeigen</button>
          <button class="btn btn-secondary btn-sm" :disabled="busy" @click="loadWlan(false)"><AppIcon name="refresh" :size="15" /> Neu laden</button>
        </div>
      </div>
      <p v-if="wlanError" class="rmm-note is-error">{{ wlanError }}</p>
      <div class="card-body fz-wlans">
        <p v-if="!wlans.length" class="rmm-muted">{{ busy ? 'Lade …' : 'Keine Funknetze gemeldet.' }}</p>
        <div v-for="w in wlans" :key="w.index" class="fz-wlan">
          <div class="fz-wlan-title">
            <strong>{{ bandLabel(w) }}</strong>
            <span class="badge" :class="w.enabled ? 'badge-success' : 'badge-neutral'">{{ w.enabled ? 'an' : 'aus' }}</span>
            <span class="rmm-muted">{{ w.standard ? '802.11' + w.standard : '' }}{{ w.channel ? ' · Kanal ' + w.channel : '' }}</span>
          </div>
          <div class="rmm-form">
            <label class="pol-check"><input v-model="w.edit.enabled" type="checkbox" /> eingeschaltet</label>
            <label v-if="w.visible !== undefined" class="pol-check"><input v-model="w.edit.visible" type="checkbox" /> Name sichtbar</label>
            <label>Name (SSID)<input v-model="w.edit.ssid" class="input" maxlength="32" /></label>
            <label>Kanal
              <select v-model.number="w.edit.channel" class="select">
                <option :value="0">automatisch</option>
                <option v-for="c in w.possible_channels" :key="c" :value="Number(c)">{{ c }}</option>
                <option v-if="w.edit.channel && !w.possible_channels.includes(String(w.edit.channel))" :value="w.edit.channel">{{ w.edit.channel }}</option>
              </select></label>
            <label class="is-wide">WLAN-Schlüssel
              <input v-model="w.edit.passphrase" class="input" :type="w.passphrase !== undefined ? 'text' : 'password'" autocomplete="off"
                     :placeholder="w.passphrase !== undefined ? '' : 'unverändert – zum Ändern neuen Schlüssel eingeben'" minlength="8" maxlength="63" /></label>
            <div class="is-wide rmm-actions">
              <button class="btn btn-primary btn-sm" :disabled="busy || !changed(w)" @click="saveWlan(w)">Speichern</button>
              <span v-if="w.error" class="rmm-note is-error">{{ w.error }}</span>
            </div>
          </div>
        </div>
      </div>
      <p class="card-body rmm-muted text-sm">Achtung: Hängt die Sonde selbst am WLAN, trennt ein Ausschalten oder ein neuer Schlüssel auch RIMPERIO von der Box.</p>
    </section>

    <!-- Portfreigaben --------------------------------------------------------- -->
    <section class="card">
      <div class="card-header fz-head">
        <h2 class="card-title">Portfreigaben <span v-if="portSvc" class="rmm-muted">· {{ portSvc }}</span></h2>
        <div class="rmm-actions">
          <button class="btn btn-secondary btn-sm" :disabled="busy" @click="loadPorts"><AppIcon name="refresh" :size="15" /> Neu laden</button>
        </div>
      </div>
      <p v-if="portError" class="rmm-note is-error">{{ portError }}</p>
      <div class="rmm-table-wrap">
        <table class="table">
          <thead><tr><th>An</th><th>Bezeichnung</th><th>Protokoll</th><th>Port außen</th><th>Ziel</th><th></th></tr></thead>
          <tbody>
            <tr v-if="!portItems.length"><td colspan="6" class="rmm-muted">{{ busy ? 'Lade …' : 'Keine Portfreigaben über TR-064 sichtbar.' }}</td></tr>
            <tr v-for="p in portItems" :key="p.protocol + p.external_port + p.remote_host">
              <td><input type="checkbox" :checked="p.enabled" :disabled="busy" @change="togglePort(p)" /></td>
              <td>{{ p.description || '–' }}</td>
              <td>{{ p.protocol }}</td>
              <td class="rmm-code">{{ p.external_port }}<span v-if="p.remote_host" class="rmm-muted"> von {{ p.remote_host }}</span></td>
              <td class="rmm-code">{{ p.internal_client }}:{{ p.internal_port }}</td>
              <td style="text-align:right"><button class="btn btn-ghost btn-sm" :disabled="busy" @click="delPort(p)">Entfernen</button></td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="card-body">
        <div class="rmm-form">
          <label>Bezeichnung<input v-model="np.description" class="input" maxlength="64" /></label>
          <label>Protokoll<select v-model="np.protocol" class="select"><option>TCP</option><option>UDP</option></select></label>
          <label>Port außen<input v-model.number="np.external_port" type="number" min="1" max="65535" class="input" /></label>
          <label>Gerät (IP im Heimnetz)
            <input v-model="np.internal_client" class="input" list="fz-hosts" placeholder="192.168.178.20" />
            <datalist id="fz-hosts"><option v-for="h in hosts" :key="h.mac + h.ip" :value="h.ip">{{ h.name }}</option></datalist></label>
          <label>Port innen<input v-model.number="np.internal_port" type="number" min="1" max="65535" class="input" /></label>
          <div class="is-wide rmm-actions"><button class="btn btn-primary btn-sm" :disabled="busy || !np.external_port || !np.internal_client" @click="addPort">Freigabe anlegen</button></div>
        </div>
        <p class="rmm-muted text-sm">Freigaben über TR-064 gelten für das Gerät im Heimnetz. Freigaben, die die Box selbst betreffen
          (MyFRITZ!, Fernzugang) und IPv6-Freigaben stehen in der Oberfläche der Box.</p>
      </div>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../../stores/auth'
import AppIcon from '../AppIcon.vue'

const props = defineProps({ box: { type: Object, required: true } })
defineEmits(['open-web'])
const auth = useAuthStore()
const busy = ref(false)
const notice = ref('')
const wlans = ref([])
const wlanError = ref('')
const portItems = ref([])
const portSvc = ref('')
const portError = ref('')
const np = ref({ description: '', protocol: 'TCP', external_port: null, internal_client: '', internal_port: null })
const hosts = computed(() => (props.box.state?.hosts || []).filter(h => h.ip))

function bandLabel(w) {
  const band = { 2400: '2,4 GHz', 5000: '5 GHz', 6000: '6 GHz', 60000: '60 GHz' }[w.band] || w.band
  return (band || `WLAN ${w.index}`) + (w.index >= 3 && !band ? ' (Gast?)' : '')
}
function editOf(w) {
  return { enabled: w.enabled, ssid: w.ssid, channel: w.channel || 0, visible: w.visible, passphrase: w.passphrase ?? '' }
}
function changed(w) {
  const e = w.edit
  return e.enabled !== w.enabled || e.ssid !== w.ssid || (e.channel || 0) !== (w.channel || 0) ||
    (w.visible !== undefined && e.visible !== w.visible) || (e.passphrase && e.passphrase !== (w.passphrase ?? ''))
}
async function loadWlan(keys = false) {
  busy.value = true; wlanError.value = ''
  try {
    const list = await auth.api(`/api/fritzbox/${props.box.id}/wlan${keys ? '?keys=true' : ''}`)
    wlans.value = list.map(w => ({ ...w, edit: editOf(w), error: '' }))
  } catch (e) { wlanError.value = e.message } finally { busy.value = false }
}
async function saveWlan(w) {
  const e = w.edit
  const body = {}
  if (e.enabled !== w.enabled) body.enabled = e.enabled
  if (e.ssid !== w.ssid) body.ssid = e.ssid.trim()
  if ((e.channel || 0) !== (w.channel || 0)) body.channel = e.channel || 0
  if (w.visible !== undefined && e.visible !== w.visible) body.visible = e.visible
  if (e.passphrase && e.passphrase !== (w.passphrase ?? '')) {
    if (e.passphrase.length < 8 || e.passphrase.length > 63) { w.error = 'Der Schlüssel braucht 8 bis 63 Zeichen.'; return }
    body.passphrase = e.passphrase
  }
  if (body.enabled === false && !window.confirm(`WLAN „${w.ssid}“ ausschalten? Geräte in diesem Funknetz verlieren die Verbindung.`)) return
  busy.value = true; w.error = ''
  try {
    const r = await auth.api(`/api/fritzbox/${props.box.id}/wlan/${w.index}`, { method: 'PUT', body })
    notice.value = r.message
    busy.value = false
    await loadWlan(w.passphrase !== undefined)
  } catch (err) { w.error = err.message } finally { busy.value = false }
}
async function loadPorts() {
  busy.value = true; portError.value = ''
  try {
    const r = await auth.api(`/api/fritzbox/${props.box.id}/ports`)
    portItems.value = r.items; portSvc.value = r.service
  } catch (e) { portError.value = e.message } finally { busy.value = false }
}
async function sendPort(p) {
  busy.value = true; portError.value = ''
  try {
    const r = await auth.api(`/api/fritzbox/${props.box.id}/ports`, { method: 'POST', body: p })
    notice.value = r.message
    busy.value = false
    await loadPorts()
    return true
  } catch (e) { portError.value = e.message; return false } finally { busy.value = false }
}
async function togglePort(p) {
  await sendPort({ external_port: p.external_port, protocol: p.protocol, internal_client: p.internal_client,
    internal_port: p.internal_port, description: p.description, enabled: !p.enabled, remote_host: p.remote_host })
}
async function addPort() {
  const p = { ...np.value, internal_port: np.value.internal_port || np.value.external_port, enabled: true,
    internal_client: np.value.internal_client.trim(), description: np.value.description.trim() }
  if (await sendPort(p)) np.value = { description: '', protocol: 'TCP', external_port: null, internal_client: '', internal_port: null }
}
async function delPort(p) {
  if (!window.confirm(`Portfreigabe ${p.protocol} ${p.external_port} → ${p.internal_client}:${p.internal_port} entfernen?`)) return
  busy.value = true; portError.value = ''
  try {
    const r = await auth.api(`/api/fritzbox/${props.box.id}/ports/delete`, { method: 'POST',
      body: { external_port: p.external_port, protocol: p.protocol, remote_host: p.remote_host } })
    notice.value = r.message
    busy.value = false
    await loadPorts()
  } catch (e) { portError.value = e.message } finally { busy.value = false }
}
onMounted(async () => { await loadWlan(); await loadPorts() })
</script>

<style scoped>
.fz-stack { display: flex; flex-direction: column; gap: .75rem; }
.fz-head { display: flex; flex-wrap: wrap; gap: .5rem; justify-content: space-between; align-items: center; }
.fz-wlans { display: flex; flex-direction: column; gap: 1rem; }
.fz-wlan { border: 1px solid var(--color-border); border-radius: var(--radius-sm); padding: .75rem; }
.fz-wlan-title { display: flex; gap: .5rem; align-items: center; flex-wrap: wrap; margin-bottom: .5rem; }
.pol-check { flex-direction: row !important; align-items: center; gap: .5rem !important; display: flex; font-size: .85rem; }
</style>
