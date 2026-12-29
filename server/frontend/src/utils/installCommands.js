// ------------------------------------------------------------------------------
// Datei:        utils/installCommands.js
// Projekt:      RIMPERIO
// Autor:        Phydran6
// Version:      2026.12.29.12.00.00
// Beschreibung: Anfang der Installationsbefehle für den Agent. Der Server nennt
//               ihn (app/releasetrust.py): Nimmt er nur unterschriebene
//               Releases, prüft schon der Befehl die Prüfsummen. Bis die Antwort
//               da ist oder wenn sie fehlt, steht statt eines ungeprüften
//               Befehls der Grund da.
// ------------------------------------------------------------------------------
import { reactive } from 'vue'

export function useInstallCommands(auth) {
  const wait = '# Befehl wird geladen …'
  const prefix = reactive({ linux: wait, linux_root: wait, windows: wait, dbserver: wait })
  const fail = text => { prefix.linux = prefix.linux_root = prefix.windows = prefix.dbserver = `# ${text}\n#` }
  auth.api('/api/agent-tokens/installers')
    .then(data => (data.commands?.linux ? Object.assign(prefix, data.commands) : fail(data.commands?.error || 'Keine Befehle vom Server.')))
    .catch(e => fail(e.message))
  return prefix
}
