<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.22.18.00.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Integrationen -> Zugangsdaten -> Vaultwarden. Tresor
                   per HTTPS anbinden; NAS-Anmeldungen, Backup-Passwoerter und
                   Zugaenge zu Backup-Orten liegen dann dort. Vorhandene Eintraege
                   lassen sich einem System zuordnen (FRITZ!Box/NAS -> Zugang).
                   Ohne Vaultwarden: OpenBao des Servers (Zustand und Umzug),
                   Entsperren und Wiederherstellungsschluessel (OpenBaoRecovery).
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h1 class="page-title">Vaultwarden</h1>
        <p class="page-subtitle">
          Alle Zugänge, die RIMPERIO braucht – NAS-Anmeldungen (samt TOTP), das Backup-Passwort, Zugänge zu Backup-Orten –
          liegen in deinem Vaultwarden, im Ordner „{{ cfg.folder || 'RIMPERIO' }}“ (oder einer Sammlung deiner Organisation).
          RIMPERIO spricht den Tresor über dieselbe HTTPS-Schnittstelle an wie die Bitwarden-Apps und ver-/entschlüsselt selbst –
          Vaultwarden sieht nie einen Klartext. In Vaultwarden geändert = sofort in RIMPERIO geändert.
        </p>
      </div>
    </div>
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="notice" class="rmm-note is-ok">{{ notice }}</p>
    <p v-if="info.warning" class="rmm-note is-error">{{ info.warning }}</p>

    <section v-if="cfg.locked" class="card vs-locked">
      <div class="card-header"><h2 class="card-title">Tresor gesperrt</h2><span class="badge badge-warning">gesperrt</span></div>
      <div class="card-body rmm-form">
        <p class="is-wide rmm-muted">RIMPERIO wurde neu gestartet. Das Master-Passwort liegt bewusst nur im Arbeitsspeicher – bis zum Entsperren
          pausieren Backup-Aufträge, NAS- und FRITZ!Box-Abfragen.</p>
        <label>Master-Passwort<input v-model="unlockForm.master_password" type="password" class="input" autocomplete="off" /></label>
        <label>Dein Zweitfaktor (RIMPERIO)<input v-model="unlockForm.mfa_code" class="input" inputmode="numeric" autocomplete="one-time-code" placeholder="123456 oder Backup-Code" /></label>
        <label v-if="needTotp">Zwei-Faktor-Code des Vaultwarden-Kontos<input v-model="unlockForm.totp" class="input" inputmode="numeric" maxlength="8" /></label>
        <div class="is-wide rmm-actions">
          <button class="btn btn-primary btn-sm" :disabled="busy || !unlockForm.master_password || unlockForm.mfa_code.length < 6" @click="unlock">{{ busy ? 'Entsperre …' : 'Entsperren' }}</button>
        </div>
      </div>
    </section>

    <div class="vs-grid">
      <section class="card">
        <div class="card-header"><h2 class="card-title">Verbindung</h2>
          <span class="badge" :class="cfg.enabled && cfg.url ? 'badge-success' : 'badge-neutral'">{{ cfg.enabled && cfg.url ? 'aktiv' : 'nicht eingerichtet' }}</span></div>
        <div class="card-body rmm-form">
          <label class="is-wide">Adresse<input v-model="form.url" class="input" placeholder="https://vault.firma.de" /></label>
          <label>E-Mail des Kontos<input v-model="form.email" class="input" autocomplete="off" placeholder="rimperio@firma.de" /></label>
          <label>Master-Passwort<input v-model="form.master_password" type="password" class="input" autocomplete="off" :placeholder="cfg.master_password_set ? 'hinterlegt – leer = unverändert' : 'zum Entschlüsseln nötig'" /></label>
          <label>API-Schlüssel: client_id<input v-model="form.client_id" class="input" autocomplete="off" placeholder="user.xxxxxxxx-… (empfohlen)" /></label>
          <label>client_secret<input v-model="form.client_secret" type="password" class="input" autocomplete="off" :placeholder="cfg.client_secret_set ? 'hinterlegt – leer = unverändert' : ''" /></label>
          <label v-if="needTotp" class="is-wide">Zwei-Faktor-Code des Vaultwarden-Kontos<input v-model="form.totp" class="input" inputmode="numeric" maxlength="8" /></label>
          <details class="is-wide">
            <summary class="rmm-muted" style="cursor:pointer">Organisation, Ordner, Zertifikat</summary>
            <div class="rmm-form mt-2">
              <label>Organisation (optional)
                <select v-model="form.organization_id" class="select">
                  <option value="">— persönlicher Tresor —</option>
                  <option v-for="o in info.organizations || []" :key="o.id" :value="o.id">{{ o.name }}</option>
                  <option v-if="form.organization_id && !(info.organizations || []).some(o => o.id === form.organization_id)" :value="form.organization_id">{{ form.organization_id }}</option>
                </select></label>
              <label v-if="form.organization_id">Sammlung
                <select v-model="form.collection_id" class="select">
                  <option value="">— wählen —</option>
                  <option v-for="c in (info.collections || []).filter(c => c.organization_id === form.organization_id)" :key="c.id" :value="c.id">{{ c.name || c.id }}</option>
                  <option v-if="form.collection_id && !(info.collections || []).some(c => c.id === form.collection_id)" :value="form.collection_id">{{ form.collection_id }}</option>
                </select></label>
              <label v-else>Ordner<input v-model="form.folder" class="input" placeholder="RIMPERIO" /></label>
              <label class="pol-check"><input v-model="form.verify_tls" type="checkbox" /> Zertifikat prüfen</label>
              <label class="pol-check"><input v-model="form.allow_http" type="checkbox" /> unverschlüsselt (http) erlauben – nur für Tests</label>
            </div>
          </details>
          <label class="pol-check is-wide"><input v-model="form.unlock_on_boot" type="checkbox" /> Master-Passwort nicht speichern – nach jedem Neustart entsperren (empfohlen, wenn RIMPERIO aus dem Internet erreichbar ist)</label>
          <p v-if="form.unlock_on_boot" class="is-wide rmm-muted">Das Master-Passwort lebt dann nur im Arbeitsspeicher. Nach einem Neustart ist der Tresor gesperrt,
            bis ein Administrator ihn hier mit Master-Passwort und eigenem Zweitfaktor entsperrt; bis dahin pausieren Backup-Aufträge, NAS- und FRITZ!Box-Abfragen
            und es kommt die Meldung „Tresor gesperrt“. Dein Konto braucht dafür Zwei-Faktor.</p>
          <label v-if="mfaNeeded">Dein Zweitfaktor (RIMPERIO)<input v-model="form.mfa_code" class="input" inputmode="numeric" autocomplete="one-time-code" placeholder="123456 oder Backup-Code" /></label>
          <p class="is-wide rmm-note is-error"><strong>Eigenes Konto nur für RIMPERIO verwenden, nicht das persönliche.</strong>
            Mit dem hier hinterlegten Master-Passwort lässt sich der GANZE Tresor des Kontos öffnen – wer RIMPERIO übernimmt, hätte sonst alle deine Passwörter.</p>
          <p class="is-wide rmm-muted">Empfohlen: eigenes Vaultwarden-Konto für RIMPERIO (oder eine Organisation, in der das Team mitliest) und dessen
            <strong>persönlicher API-Schlüssel</strong> (Vaultwarden → Konto → Sicherheit → Schlüssel → API-Schlüssel anzeigen). Damit geht die Anmeldung auch
            mit Zwei-Faktor ohne Code. Das Master-Passwort braucht RIMPERIO trotzdem – nur damit lassen sich die Einträge entschlüsseln. Es liegt lokal verschlüsselt.</p>
          <div class="is-wide rmm-actions">
            <button class="btn btn-primary btn-sm" :disabled="busy || !form.url || !form.email" @click="save">{{ busy ? 'Verbinde …' : 'Verbinden und speichern' }}</button>
            <button v-if="cfg.url" class="btn btn-secondary btn-sm" :disabled="busy" @click="test">Testen</button>
            <button v-if="cfg.enabled" class="btn btn-ghost btn-sm" :disabled="busy" @click="disable">Abschalten</button>
            <button v-if="cfg.unlock_on_boot && !cfg.locked" class="btn btn-ghost btn-sm" :disabled="busy" @click="lockNow">Jetzt sperren</button>
          </div>
        </div>
      </section>

      <section class="card">
        <div class="card-header"><h2 class="card-title">Stand</h2></div>
        <dl class="card-body vs-facts">
          <div><dt>Zuletzt verbunden</dt><dd>{{ cfg.last_ok_at ? fmtTime(cfg.last_ok_at) : '–' }}</dd></div>
          <div><dt>Gerät gemerkt (2FA)</dt><dd>{{ cfg.remembered ? 'ja' : 'nein' }}</dd></div>
          <div><dt>Master-Passwort</dt><dd>{{ cfg.unlock_on_boot ? (cfg.locked ? 'gesperrt' : 'nur im Arbeitsspeicher') : 'verschlüsselt gespeichert' }}</dd></div>
          <div><dt>In Vaultwarden</dt><dd>{{ cfg.counts?.vaultwarden || 0 }}</dd></div>
          <div><dt>Lokal verschlüsselt</dt><dd>{{ cfg.counts?.local || 0 }}</dd></div>
        </dl>
        <div v-if="cfg.enabled && (cfg.counts?.local || cfg.counts?.openbao)" class="card-body">
          <p class="rmm-muted">{{ cfg.counts.local + (cfg.counts.openbao || 0) }} Zugänge liegen noch in RIMPERIO (OpenBao bzw. Datenbank). Ein Klick legt sie in Vaultwarden an; lokal bleibt dann nichts Geheimes.</p>
          <button class="btn btn-primary btn-sm" :disabled="busy" @click="migrate">Alle nach Vaultwarden verschieben</button>
        </div>
      </section>

      <section v-if="bao.enabled" class="card">
        <div class="card-header"><h2 class="card-title">OpenBao (Tresor des Servers)</h2>
          <span class="badge" :class="baoBadge.cls">{{ baoBadge.text }}</span></div>
        <div class="card-body">
          <p class="rmm-muted">Ohne Vaultwarden liegen Zugänge und die Geheimnisse der Einstellungen (SMTP-Passwort, API-Schlüssel,
            Client-Secrets …) in OpenBao. In der Datenbank steht nur ein Verweis. Der Host-Helfer öffnet OpenBao nach jedem Start;
            RIMPERIO meldet sich ohne gespeichertes Passwort an.</p>
          <p v-if="bao.error" class="rmm-note is-error">{{ bao.error }}</p>
          <dl class="vs-facts">
            <dt>Zugänge</dt><dd>{{ bao.secrets?.openbao || 0 }} in OpenBao<span v-if="bao.secrets?.local">, {{ bao.secrets.local }} noch verschlüsselt in der Datenbank</span><span v-if="bao.secrets?.vaultwarden">, {{ bao.secrets.vaultwarden }} in Vaultwarden</span></dd>
            <dt>Einstellungen</dt><dd>{{ baoSettings }}</dd>
            <dt>Entsperrschlüssel</dt><dd>{{ bao.host?.key_on_host ? 'beim Host-Helfer (nur root, verschlüsselt)' : (bao.host?.error || '–') }}</dd>
            <dt>Datenbank</dt><dd>{{ baoDb }}</dd>
            <dt>Host-Helfer</dt><dd>{{ baoHostd }}</dd>
            <dt>Terminal (SSH-CA)</dt><dd>{{ bao.host?.ssh_ca === 'openbao' ? 'in OpenBao – kein Schlüssel auf dem Host' : 'auf dem Host' }}</dd>
          </dl>
          <OpenBaoRecovery v-if="bao.host && !bao.host.error" :bao="bao" @changed="load" />
          <div v-if="bao.secrets?.local || baoPending || baoDbPossible" class="rmm-actions">
            <button v-if="bao.secrets?.local || baoPending" class="btn btn-secondary btn-sm" :disabled="busy || !bao.logged_in && bao.sealed !== false" @click="baoMigrate">Jetzt nach OpenBao umziehen</button>
            <button v-if="baoDbPossible" class="btn btn-secondary btn-sm" :disabled="busy" @click="baoDbSwitch"
                    title="Backend und Syslog bekommen kurzlebige Datenbank-Konten aus OpenBao; das Passwort verschwindet aus der .env. Backend und Syslog starten dafür kurz neu.">Datenbank auf kurzlebige Konten umstellen</button>
          </div>
        </div>
      </section>

      <section class="card">
        <div class="card-header"><h2 class="card-title">Schlüssel für lokale Geheimnisse</h2>
          <span class="badge" :class="key.external ? 'badge-success' : 'badge-warning'">{{ key.external ? 'außerhalb des Volumes' : 'im Volume (unsicher)' }}</span></div>
        <div class="card-body">
          <p class="rmm-muted">Mit diesem Schlüssel liegen der Vaultwarden-Zugang und lokale Zugänge verschlüsselt in der Datenbank.
            Er gehört <strong>nicht</strong> in die RIMPERIO-Sicherung – auf dem Server unter <code>secrets/secret_key</code> und separat aufbewahren.</p>
          <p v-if="!key.external" class="rmm-note is-error">Der Schlüssel liegt noch im Datenverzeichnis (<code>secret.key</code>). Wer das Volume oder eine alte
            Sicherung hat, kann die Geheimnisse lesen. <code>RIMPERIO_SECRET_KEY_FILE</code> einrichten (install.sh/Update legt <code>secrets/secret_key</code> an) und das Backend neu starten.</p>
          <p v-if="(key.unreadable || []).length" class="rmm-note is-error">Nicht lesbar (Schlüssel fehlt): {{ key.unreadable.join(', ') }}</p>
          <p v-if="key.legacy_file" class="rmm-muted">Der alte Schlüssel im Volume ist noch vorhanden. Nach dem Umschlüsseln entfernen.</p>
          <div class="rmm-actions">
            <button class="btn btn-secondary btn-sm" :disabled="busy" @click="reencrypt">Neu verschlüsseln</button>
            <button v-if="key.legacy_file" class="btn btn-ghost btn-sm" :disabled="busy" @click="retire">Alten Schlüssel entfernen</button>
          </div>
        </div>
      </section>
    </div>

    <section class="card">
      <div class="card-header"><h2 class="card-title">Zugänge, die RIMPERIO benutzt</h2></div>
      <div class="rmm-table-wrap">
        <table class="table">
          <thead><tr><th>Name</th><th>Art</th><th>Benutzer</th><th>Wo</th><th>Benutzt von</th><th></th></tr></thead>
          <tbody>
            <tr v-if="!entries.length"><td colspan="6" class="rmm-muted">Noch keine. Sie entstehen beim Verbinden eines NAS, beim ersten verschlüsselten Backup und bei Backup-Orten mit Anmeldung.</td></tr>
            <tr v-for="e in entries" :key="e.id">
              <td><strong>{{ e.name }}</strong><div v-if="e.last_error" class="rmm-muted vs-err">{{ e.last_error }}</div></td>
              <td>{{ KIND[e.kind] || e.kind }}</td>
              <td>{{ e.username || '–' }}</td>
              <td><span class="badge" :class="e.backend === 'local' ? 'badge-neutral' : 'badge-success'">{{ e.backend === 'vaultwarden' ? (e.linked ? 'Vaultwarden · zugeordnet' : 'Vaultwarden') : e.backend === 'openbao' ? 'OpenBao' : 'lokal (verschlüsselt)' }}</span></td>
              <td class="rmm-muted">{{ (e.used_by || []).join(', ') || '–' }}</td>
              <td><button class="btn btn-ghost btn-sm" @click="check(e)">{{ checks[e.id] || 'Lesbar?' }}</button></td>
            </tr>
          </tbody>
        </table>
      </div>
      <p class="card-body rmm-muted">Den Backup-Schlüssel nie löschen – ohne ihn lassen sich verschlüsselte Sicherungen nicht zurückholen.
        Einträge in Vaultwarden heißen „RIMPERIO · …“; Passwort oder TOTP dort ändern wirkt beim nächsten Gebrauch.
        Einen <strong>vorhandenen</strong> Eintrag verwenden: beim System unter <em>Zugang</em> → „Vaultwarden-Eintrag zuordnen“ –
        RIMPERIO liest ihn dann samt TOTP, benennt ihn nicht um und löscht ihn nie.</p>
    </section>
  </div>
</template>

<script setup>
import { computed, onMounted, ref } from 'vue'
import { useAuthStore } from '../stores/auth'
import { fmtTime } from '../utils/rmm'
import OpenBaoRecovery from '../components/OpenBaoRecovery.vue'

const auth = useAuthStore()
const cfg = ref({})
const info = ref({})
const key = ref({})
const bao = ref({})
const baoBadge = computed(() => {
  const b = bao.value
  if (b.reachable === false) return { cls: 'badge-danger', text: 'nicht erreichbar' }
  if (b.sealed) return { cls: 'badge-warning', text: 'versiegelt' }
  if (b.logged_in) return { cls: 'badge-success', text: 'aktiv' }
  return { cls: 'badge-neutral', text: b.initialized === false ? 'nicht eingerichtet' : 'bereit' }
})
const baoPending = computed(() => Object.values(bao.value.settings || {}).some(f => Object.values(f).some(k => k !== 'openbao')))
const baoSettings = computed(() => {
  const all = Object.values(bao.value.settings || {}).flatMap(f => Object.values(f))
  if (!all.length) return 'keine Geheimnisse hinterlegt'
  const inBao = all.filter(k => k === 'openbao').length
  return inBao === all.length ? `${all.length} Geheimnisse, alle in OpenBao` : `${inBao} von ${all.length} Geheimnissen in OpenBao, Rest verschlüsselt in der Datenbank`
})
const entries = ref([])
const checks = ref({})
const form = ref({ url: '', email: '', master_password: '', client_id: '', client_secret: '', organization_id: '', collection_id: '',
  folder: 'RIMPERIO', verify_tls: true, allow_http: false, totp: '', unlock_on_boot: false, mfa_code: '' })
const unlockForm = ref({ master_password: '', mfa_code: '', totp: '' })
// Zweitfaktor nötig: Entsperren nach Neustart einschalten oder neues Master-Passwort in den Arbeitsspeicher legen.
const mfaNeeded = computed(() => form.value.unlock_on_boot && (!cfg.value.unlock_on_boot || !!form.value.master_password))
const needTotp = ref(false)
const error = ref('')
const notice = ref('')
const busy = ref(false)
const KIND = { nas: 'NAS-Anmeldung', fritzbox: 'FRITZ!Box-Anmeldung', fritzbox_export: 'FRITZ!Box-Sicherung',
  backup_key: 'Backup-Schlüssel', backup_target: 'Backup-Ort', ssh: 'SSH', other: 'Sonstiges' }

async function load() {
  try {
    cfg.value = await auth.api('/api/vault/config')
    entries.value = await auth.api('/api/vault/entries')
    key.value = await auth.api('/api/vault/key').catch(() => ({}))
    bao.value = await auth.api('/api/vault/openbao').catch(() => ({}))
    Object.assign(form.value, { url: cfg.value.url, email: cfg.value.email, client_id: cfg.value.client_id,
      organization_id: cfg.value.organization_id, collection_id: cfg.value.collection_id, folder: cfg.value.folder || 'RIMPERIO',
      verify_tls: cfg.value.verify_tls, allow_http: cfg.value.allow_http, master_password: '', client_secret: '', totp: '',
      unlock_on_boot: !!cfg.value.unlock_on_boot, mfa_code: '' })
    error.value = ''
  } catch (e) { error.value = e.message }
}
const baoDb = computed(() => {
  const d = bao.value.db || {}, h = bao.value.db_host || {}
  if (d.source === 'openbao') {
    const until = d.valid_until ? new Date(d.valid_until * 1000).toLocaleTimeString() : '–'
    return `kurzlebige Konten aus OpenBao (aktuell ${d.user || '–'}, gültig bis ${until}); kein Passwort in der .env`
  }
  if (h.static_reason) return `Passwort in der .env – ${h.static_reason}`
  return 'Passwort in der .env'
})
const baoHostd = computed(() => {
  const t = bao.value.hostd || {}
  const m = (bao.value.host || {}).mtls || {}
  if (t.mtls) {
    const until = t.until ? new Date(t.until * 1000).toLocaleString('de-DE') : ''
    return `mTLS mit Zertifikat aus OpenBao${until ? ` (bis ${until})` : ''}${m.enforced ? ', Token abgeschaltet' : ''}`
  }
  if (m.ready) return 'mTLS bereit – das Backend holt sein Zertifikat beim nächsten Aufruf'
  return t.error ? `Token (mTLS: ${t.error})` : 'Token (mTLS nach der Einrichtung von OpenBao)'
})
const baoDbPossible = computed(() => (bao.value.db || {}).source !== 'openbao' && bao.value.db_host && !bao.value.db_host.static_reason && bao.value.logged_in)
async function baoDbSwitch() {
  if (!confirm('Datenbank auf kurzlebige Konten aus OpenBao umstellen? Backend und Syslog starten dafür neu (etwa eine Minute). Klappt die Anmeldung nicht, nimmt der Server die Umstellung von selbst zurück.')) return
  busy.value = true
  try {
    await auth.api('/api/vault/openbao/db', { method: 'POST' })
    notice.value = 'Umstellung läuft – das Backend startet gleich neu. Seite in einer Minute neu laden.'
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function baoMigrate() {
  busy.value = true
  try {
    const r = await auth.api('/api/vault/openbao/migrate', { method: 'POST' })
    notice.value = `Nach OpenBao umgezogen: ${r.moved} Zugänge, Einstellungen: ${Object.keys(r.settings || {}).join(', ') || 'keine'}.`
    await load()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function save() {
  busy.value = true
  error.value = ''
  try {
    const r = await auth.api('/api/vault/config', { method: 'PUT', body: { ...form.value, enabled: true } })
    info.value = r.info || {}
    needTotp.value = false
    notice.value = `Verbunden als ${r.info?.email} – ${r.info?.ciphers ?? 0} Einträge im Tresor.`
    await load()
  } catch (e) {
    const msg = String(e.message || '')
    if (msg.startsWith('need_totp')) { needTotp.value = true; error.value = 'Das Konto verlangt einen Zwei-Faktor-Code (einmalig) – oder API-Schlüssel eintragen.' } else error.value = msg
  } finally { busy.value = false }
}
async function test() {
  busy.value = true
  try {
    const r = await auth.api('/api/vault/test', { method: 'POST' })
    if (r.ok) { notice.value = r.message; info.value = r.info || {}; error.value = '' } else { error.value = r.message; needTotp.value = !!r.need_totp }
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function disable() {
  if (!confirm('Vaultwarden für neue Zugänge abschalten? Vorhandene Einträge bleiben in Vaultwarden und werden weiter von dort gelesen.')) return
  try { await auth.api('/api/vault/config', { method: 'DELETE' }); await load() } catch (e) { error.value = e.message }
}
async function migrate() {
  busy.value = true
  try {
    const r = await auth.api('/api/vault/migrate', { method: 'POST' })
    notice.value = `${r.moved} Zugänge nach Vaultwarden verschoben.` + (r.failed.length ? ` ${r.failed.length} fehlgeschlagen.` : '')
    await load()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function unlock() {
  busy.value = true
  error.value = ''
  try {
    const r = await auth.api('/api/vault/unlock', { method: 'POST', body: unlockForm.value })
    info.value = r.info || {}
    needTotp.value = false
    unlockForm.value = { master_password: '', mfa_code: '', totp: '' }
    notice.value = 'Tresor entsperrt.'
    await load()
  } catch (e) {
    const msg = String(e.message || '')
    if (msg.startsWith('need_totp')) { needTotp.value = true; error.value = 'Das Vaultwarden-Konto verlangt einen Zwei-Faktor-Code.' } else error.value = msg
  } finally { busy.value = false }
}
async function lockNow() {
  if (!confirm('Tresor jetzt sperren? Bis zum Entsperren pausieren Backup-Aufträge, NAS- und FRITZ!Box-Abfragen.')) return
  try { await auth.api('/api/vault/lock', { method: 'POST' }); notice.value = 'Tresor gesperrt.'; await load() } catch (e) { error.value = e.message }
}
async function reencrypt() {
  busy.value = true
  try {
    const r = await auth.api('/api/vault/key/reencrypt', { method: 'POST' })
    notice.value = `${r.rewrapped} Geheimnisse neu verschlüsselt.` + (r.failed.length ? ` ${r.failed.length} nicht lesbar.` : '')
    await load()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function retire() {
  if (!confirm('Alten Schlüssel (secret.key im Volume) endgültig entfernen? Alte Sicherungen, die ihn noch enthalten, bleiben davon unberührt.')) return
  busy.value = true
  try {
    const r = await auth.api('/api/vault/key/retire-legacy', { method: 'POST' })
    notice.value = r.removed ? 'Alter Schlüssel entfernt.' : 'Kein alter Schlüssel vorhanden.'
    await load()
  } catch (e) { error.value = e.message } finally { busy.value = false }
}
async function check(e) {
  checks.value = { ...checks.value, [e.id]: '…' }
  try {
    const r = await auth.api(`/api/vault/entries/${e.id}/check`, { method: 'POST' })
    checks.value = { ...checks.value, [e.id]: r.ok ? `lesbar ✓${r.has_totp ? ' · TOTP' : ''}` : 'Fehler' }
    if (!r.ok) error.value = r.message
  } catch (err) { checks.value = { ...checks.value, [e.id]: 'Fehler' }; error.value = err.message }
}
onMounted(load)
</script>

<style scoped>
.pol-check { flex-direction: row !important; align-items: center; gap: .5rem !important; }
.vs-grid { display: grid; gap: .75rem; grid-template-columns: repeat(auto-fit, minmax(min(100%, 26rem), 1fr)); align-items: start; }
.vs-facts { display: grid; grid-template-columns: 1fr 1fr; gap: .6rem 1rem; margin: 0; font-size: .875rem; }
.vs-facts dt { color: var(--color-text-muted); font-size: .72rem; text-transform: uppercase; letter-spacing: .03em; }
.vs-facts dd { margin: 0; }
.vs-err { color: var(--color-danger); }
.vs-locked { border-color: var(--color-warning); margin-bottom: .75rem; }
</style>
