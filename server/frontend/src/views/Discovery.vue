<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Version:     2026.12.27.15.30.00
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Systeme im Netz. Zeigt, was die Netzwerksuche
                   gefunden hat, ob es schon Logs liefert und wie man es
                   einbindet.
     ============================================================================== -->

<template>
  <div class="page">
    <div class="page-header">
      <div>
        <h2 class="page-title">Systeme im Netz</h2>
        <p class="page-subtitle">
          {{ visibleCount }} Systeme · {{ counts.delivering }} liefern Logs ·
          {{ counts.open }} noch nicht eingebunden
        </p>
      </div>
      <div class="flex items-center gap-2">
        <button class="btn btn-secondary btn-sm" @click="openSettings">
          <AppIcon name="settings" :size="16" />
          Einstellungen
        </button>
        <button class="btn btn-primary btn-sm" :disabled="scan.running" @click="startScan">
          <AppIcon name="search" :size="16" />
          {{ scan.running ? 'Suche läuft…' : 'Jetzt suchen' }}
        </button>
      </div>
    </div>

    <!-- ================================================================
         LAUFENDE SUCHE / LETZTER LAUF
         ================================================================ -->
    <div v-if="scan.running" class="card mb-4">
      <div class="card-body space-y-2">
        <div class="flex items-center justify-between text-sm">
          <span class="font-medium">{{ scan.phase || 'Startet…' }}</span>
          <span class="tabular" style="color: var(--color-text-muted)">
            <template v-if="scan.total">{{ scan.done }} / {{ scan.total }} · </template>{{ scan.found }} gefunden
          </span>
        </div>
        <div class="progress"><div class="progress-bar" :style="{ width: progress + '%' }" /></div>
      </div>
    </div>

    <div v-else-if="lastRun.finished_at || lastRun.error" class="card mb-4">
      <div class="card-body text-sm space-y-2">
        <p v-if="lastRun.error" style="color: var(--color-danger)">Letzte Suche fehlgeschlagen: {{ lastRun.error }}</p>
        <p v-else style="color: var(--color-text-secondary)">
          Letzte Suche {{ formatTime(lastRun.finished_at) }}
          {{ lastRun.trigger === 'auto' ? '(automatisch)' : '(von Hand)' }} ·
          {{ lastRun.addresses?.toLocaleString('de-DE') }} Adressen in {{ lastRun.duration_s }} s ·
          {{ lastRun.alive }} Systeme, davon {{ lastRun.new }} neu
        </p>
        <p v-if="routerSummary" style="color: var(--color-text-muted)">{{ routerSummary }}</p>
        <ul v-if="lastRun.notes?.length" class="notes">
          <li v-for="(note, i) in lastRun.notes" :key="i">
            <AppIcon name="warning" :size="14" /> <span>{{ note }}</span>
          </li>
        </ul>
      </div>
    </div>

    <!-- ================================================================
         NETZE - was durchsucht wird, und weitere Netze eintragen
         ================================================================ -->
    <div class="card mb-4">
      <div class="card-header">
        <h3 class="card-title">Durchsuchte Netze</h3>
        <button v-if="!netForm" class="btn btn-secondary btn-sm" @click="openNetForm()">
          <AppIcon name="plus" :size="16" /> Netz hinzufügen
        </button>
      </div>
      <div class="card-body space-y-3 text-sm">
        <ul class="net-list">
          <li v-for="i in host.interfaces || []" :key="'if-' + i.network" class="net-row">
            <span class="font-mono">{{ i.network }}</span>
            <span class="badge badge-neutral">lokal · {{ i.iface }}</span>
            <span class="net-muted">{{ config.scan_local ? 'wird durchsucht' : 'abgeschaltet (Einstellungen)' }}</span>
          </li>
          <li v-for="(n, idx) in config.networks || []" :key="'net-' + idx" class="net-row" :style="n.enabled === false ? 'opacity:.55' : ''">
            <span class="font-mono">{{ n.range }}</span>
            <strong v-if="n.name">{{ n.name }}</strong>
            <span v-if="n.gateway" class="net-muted">Gateway {{ n.gateway }}</span>
            <span v-if="n.note" class="net-muted">· {{ n.note }}</span>
            <span class="flex-1" />
            <button class="btn btn-ghost btn-sm" :disabled="netBusy" @click="retestNetwork(n)">Testen</button>
            <button class="btn btn-ghost btn-sm" @click="toggleNetwork(idx)">{{ n.enabled === false ? 'Einschalten' : 'Pausieren' }}</button>
            <button class="btn btn-ghost btn-sm" @click="openNetForm(idx)">Bearbeiten</button>
            <button class="btn btn-danger btn-sm" @click="removeNetwork(idx)">Entfernen</button>
          </li>
          <li v-for="r in config.extra_ranges || []" :key="'r-' + r" class="net-row">
            <span class="font-mono">{{ r }}</span><span class="badge badge-neutral">Bereich</span>
          </li>
        </ul>
        <p v-if="netTest && !netForm" class="net-note" :class="netTest.ok ? 'is-ok' : 'is-error'">{{ netTest.message }}</p>

        <div v-if="netForm" class="net-form">
          <div class="flex items-center justify-between">
            <p class="font-medium">{{ netForm.index === null ? 'Weiteres Netz eintragen' : 'Netz bearbeiten' }}</p>
            <button class="btn-icon" title="Abbrechen" @click="closeNetForm"><AppIcon name="close" :size="16" /></button>
          </div>
          <p class="hint">
            Für Netze, an denen der Server nicht selbst hängt: VM-Netze hinter einem Router, Server-VLANs,
            Außenstandorte per VPN. Vor der Aufnahme wird getestet, ob aus dem Netz jemand antwortet
            (Ping, TCP, SNMP). Klappt das, startet die Suche sofort.
          </p>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div><label class="label">Name</label><input v-model="netForm.name" class="input" placeholder="z.B. VM-Netz Proxmox"></div>
            <div><label class="label">Netz / Bereich</label><input v-model="netForm.range" class="input font-mono" placeholder="10.20.0.0/24 oder 10.20.0.10-80" @keydown.enter="testAndAdd"></div>
            <div><label class="label">Gateway (optional)</label><input v-model="netForm.gateway" class="input font-mono" placeholder="10.20.0.1">
              <p class="hint">Wird mitgetestet und per SNMP nach seinen Nachbarn gefragt.</p></div>
            <div><label class="label">Notiz (optional)</label><input v-model="netForm.note" class="input" placeholder="VLAN 20, Standort Lager"></div>
          </div>
          <div v-if="netTest" class="net-note" :class="netTest.ok ? 'is-ok' : 'is-error'">
            <p>{{ netTest.message }}</p>
            <p v-if="netTest.answers?.length" class="net-muted mt-1">
              <span v-for="(a, i) in netTest.answers.slice(0, 8)" :key="a.ip">{{ i ? ' · ' : '' }}<span class="font-mono">{{ a.ip }}</span><template v-if="a.name"> ({{ a.name }})</template> – {{ a.by.join(', ') }}</span>
              <span v-if="netTest.answers.length > 8"> · …</span>
            </p>
          </div>
          <p v-if="netError" class="text-sm" style="color: var(--color-danger)">{{ netError }}</p>
          <div class="flex flex-wrap gap-2">
            <button class="btn btn-primary btn-sm" :disabled="netBusy || !netForm.range" @click="testAndAdd">
              {{ netBusy ? 'Teste…' : 'Testen und suchen' }}
            </button>
            <button v-if="netTest && !netTest.ok" class="btn btn-secondary btn-sm" :disabled="netBusy" @click="storeNetwork(false)">Trotzdem speichern</button>
            <button class="btn btn-ghost btn-sm" @click="closeNetForm">Abbrechen</button>
          </div>
        </div>
      </div>
    </div>

    <!-- ================================================================
         FILTER
         ================================================================ -->
    <div class="card mb-4">
      <div class="card-body flex flex-col lg:flex-row gap-3">
        <div class="flex flex-wrap gap-2">
          <button
            v-for="f in FILTERS"
            :key="f.key"
            class="btn btn-sm"
            :class="filter === f.key ? 'btn-primary' : 'btn-secondary'"
            @click="filter = f.key"
          >{{ f.label }} <span class="tabular opacity-70">{{ counts[f.key] }}</span></button>
        </div>
        <div class="search-wrap flex-1">
          <AppIcon name="search" :size="16" class="search-icon" />
          <input v-model="search" type="text" placeholder="Name, IP, MAC, Art…" class="input pl-9">
        </div>
      </div>
    </div>

    <!-- ================================================================
         LISTE
         ================================================================ -->
    <div class="card">
      <div class="card-body p-0">
        <div v-if="loading && !devices.length" class="p-5 space-y-3">
          <div v-for="n in 5" :key="n" class="skeleton h-6 w-full" />
        </div>

        <div v-else-if="!filtered.length" class="empty-state">
          <AppIcon name="network" :size="30" />
          <p class="empty-state-title">
            {{ devices.length ? 'Für diese Auswahl gibt es keine Systeme.' : 'Noch nichts gefunden.' }}
          </p>
          <p v-if="!devices.length" class="text-sm">
            {{ scan.running ? 'Die Suche läuft gerade.' : 'Mit „Jetzt suchen“ wird das Netz abgesucht.' }}
          </p>
        </div>

        <div v-else class="overflow-x-auto">
          <table class="table table-clickable">
            <thead>
              <tr>
                <th style="width: 10rem">Status</th>
                <th>System</th>
                <th style="width: 11rem">Art</th>
                <th style="width: 9rem">Netz</th>
                <th>Dienste</th>
                <th style="width: 10rem">Zuletzt gesehen</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="d in filtered" :key="d.id" :class="{ 'row-absent': !d.present }" @click="openDevice(d)">
                <td>
                  <span class="badge" :class="statusOf(d).badge">{{ statusOf(d).label }}</span>
                </td>
                <td class="min-w-0">
                  <div v-if="d.hostname" class="font-medium truncate" :title="d.hostname_source_label ? `Name über ${d.hostname_source_label}` : ''">{{ d.hostname }}</div>
                  <div v-else class="truncate italic" style="color: var(--color-text-muted)">kein Name gefunden</div>
                  <div class="text-xs font-mono" style="color: var(--color-text-muted)">
                    {{ d.ip_address }}<template v-if="d.mac_address"> · {{ d.mac_address }}</template>
                  </div>
                </td>
                <td>
                  <div>{{ d.kind_label }}</div>
                  <div v-if="d.os_guess" class="text-xs truncate" style="color: var(--color-text-muted)">{{ d.os_guess }}</div>
                </td>
                <td class="text-xs" style="color: var(--color-text-secondary)">
                  {{ d.same_subnet === false ? 'anderes Subnetz' : d.same_subnet ? 'eigenes Subnetz' : '–' }}
                </td>
                <td>
                  <div class="flex flex-wrap gap-1">
                    <span v-for="p in d.open_ports.slice(0, 6)" :key="p.port" class="port">{{ p.name }}</span>
                    <span v-if="d.open_ports.length > 6" class="port">+{{ d.open_ports.length - 6 }}</span>
                  </div>
                </td>
                <td class="text-xs whitespace-nowrap" style="color: var(--color-text-muted)">
                  {{ formatTime(d.last_seen) }}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <!-- ================================================================
         DETAILS + ANLEITUNG (MODAL)
         ================================================================ -->
    <div v-if="selected" class="modal-backdrop" @click.self="selected = null">
      <div class="modal max-w-2xl">
        <div class="card-header">
          <span class="card-title truncate">{{ selected.hostname || selected.ip_address }}</span>
          <button class="btn-icon" aria-label="Schließen" @click="selected = null">
            <AppIcon name="close" :size="18" />
          </button>
        </div>

        <div class="card-body space-y-5 overflow-y-auto">
          <dl class="facts">
            <div><dt>Status</dt><dd><span class="badge" :class="statusOf(selected).badge">{{ statusOf(selected).label }}</span></dd></div>
            <div><dt>Art</dt><dd>{{ selected.kind_label }}<template v-if="selected.os_guess"> · {{ selected.os_guess }}</template></dd></div>
            <div>
              <dt>Hostname</dt>
              <dd>
                <template v-if="selected.hostname">
                  <span class="font-mono">{{ selected.hostname }}</span>
                  <span v-if="selected.hostname_source_label" style="color: var(--color-text-muted)"> · über {{ selected.hostname_source_label }}</span>
                </template>
                <span v-else style="color: var(--color-text-muted)">nicht ermittelbar (weder DNS, mDNS, NetBIOS noch SNMP)</span>
              </dd>
            </div>
            <div v-if="otherNames(selected).length">
              <dt>Weitere Namen</dt>
              <dd class="font-mono">{{ otherNames(selected).join(', ') }}</dd>
            </div>
            <div><dt>IP</dt><dd class="font-mono">{{ selected.ip_address }}</dd></div>
            <div><dt>MAC</dt><dd class="font-mono">{{ selected.mac_address || '–' }}<template v-if="selected.details?.random_mac"> (zufällig)</template></dd></div>
            <div><dt>Netz</dt><dd>{{ selected.network || '–' }}</dd></div>
            <div><dt>Gefunden über</dt><dd>{{ foundBy(selected) }}</dd></div>
            <div><dt>Erstmals gesehen</dt><dd>{{ formatTime(selected.first_seen) }}</dd></div>
            <div><dt>Zuletzt gesehen</dt><dd>{{ formatTime(selected.last_seen) }}</dd></div>
          </dl>

          <div v-if="selected.open_ports.length">
            <p class="label">Offene Dienste</p>
            <div class="flex flex-wrap gap-1">
              <span v-for="p in selected.open_ports" :key="p.port" class="port">{{ p.name }} <span class="opacity-60">{{ p.port }}</span></span>
            </div>
          </div>

          <div v-if="selected.details?.ssh_banner || selected.details?.snmp" class="space-y-1 text-xs">
            <p v-if="selected.details.ssh_banner"><span class="label inline">SSH:</span> <span class="font-mono">{{ selected.details.ssh_banner }}</span></p>
            <p v-if="selected.details.snmp?.sys_descr"><span class="label inline">SNMP:</span> {{ selected.details.snmp.sys_descr }}</p>
          </div>

          <!-- Abgleich mit den Geräten -->
          <div v-if="selected.agent" class="callout">
            <AppIcon name="agents" :size="16" />
            <div class="text-sm">
              Gehört zum Gerät <router-link class="link" :to="{ name: 'DeviceLogs', params: { hostname: selected.agent.hostname } }">{{ selected.agent.hostname }}</router-link>
              ({{ AGENT_TYPES[selected.agent.device_type] || selected.agent.device_type }}, erkannt an {{ MATCHED_BY[selected.agent.matched_by] }}).
              Letzte Logzeile: {{ formatTime(selected.agent.last_seen) }}.
              <template v-if="selected.status === 'stale'"> Seitdem kommt nichts mehr.</template>
              <p v-if="selected.agent.rmm" class="mt-1">
                Fernwartung ist eingerichtet:
                <router-link class="link" :to="`/rmm/agents/${selected.agent.agent_uid}`">Rechner öffnen</router-link>.
              </p>
              <p v-else-if="logsOnly(selected)" class="mt-1">
                <strong>Nur als Log-Quelle eingebunden.</strong> Der RIMPERIO-Agent fehlt – darum gibt es für dieses
                Gerät keine Updates, Checks, Konsole und Sicherungen.
              </p>
            </div>
          </div>

          <!-- Empfehlung -->
          <section v-if="method !== 'none'" class="space-y-3">
            <p class="section-title">{{ selected.method === 'none' ? 'Einrichtung' : logsOnly(selected) ? 'Fernwartung nachrüsten' : 'So wird es eingebunden' }}</p>

            <template v-if="method === 'agent_linux'">
              <p v-if="logsOnly(selected)" class="text-sm">
                Der <strong>RIMPERIO-Agent</strong> löst den bisherigen Log-Agent ab und schickt dessen Logs weiter.
                Gerät und Verlauf bleiben erhalten.
              </p>
              <p v-else-if="selected.method !== 'none'" class="text-sm">
                Empfohlen: der <strong>RIMPERIO-Agent</strong> — Logs, Updates, Checks und Konsole, verschlüsselt
                über HTTPS, auch aus anderen Netzen.
              </p>

              <!-- Automatisch über SSH -->
              <div v-if="!onboard.open && !onboard.state" class="flex flex-wrap gap-2">
                <button class="btn btn-primary btn-sm" @click="beginOnboard">
                  <AppIcon name="terminal" :size="16" /> {{ logsOnly(selected) ? 'Per SSH nachrüsten' : 'Automatisch einbinden (SSH)' }}
                </button>
                <button class="btn btn-secondary btn-sm" @click="onboard.manual = !onboard.manual">
                  Einzeiler anzeigen
                </button>
              </div>

              <!-- Schritt 1: Fingerabdruck bestätigen + Zugangsdaten -->
              <div v-if="onboard.open" class="onboard-panel space-y-3">
                <div v-if="onboard.fpLoading" class="text-sm" style="color: var(--color-text-muted)">
                  SSH-Hostschlüssel wird geholt…
                </div>
                <template v-else-if="onboard.fingerprint">
                  <div>
                    <p class="label">SSH-Hostschlüssel von {{ selected.ip_address }}</p>
                    <p class="font-mono text-xs" style="overflow-wrap: anywhere">{{ onboard.fingerprint }}</p>
                    <p class="hint">
                      Nur fortfahren, wenn dieser Fingerabdruck zum Zielsystem passt — er schützt davor,
                      dass sich jemand dazwischenschaltet.
                    </p>
                  </div>
                  <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label class="label">Benutzer (mit sudo, nicht root)</label>
                      <input v-model="onboard.username" type="text" class="input" autocomplete="off" placeholder="z. B. admin">
                    </div>
                    <div>
                      <label class="label">Passwort</label>
                      <input v-model="onboard.password" type="password" class="input" autocomplete="off">
                    </div>
                  </div>
                  <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label class="label">sudo-Passwort (nur falls abweichend)</label>
                      <input v-model="onboard.sudoPassword" type="password" class="input" autocomplete="off" placeholder="leer = wie oben">
                    </div>
                    <div>
                      <label class="label">Dienstkonto für den Agent</label>
                      <input v-model="onboard.serviceUser" type="text" class="input font-mono" autocomplete="off"
                             spellcheck="false" placeholder="rimperio">
                    </div>
                  </div>
                  <p v-if="serviceUserError" class="text-sm" style="color: var(--color-danger)">{{ serviceUserError }}</p>
                  <label v-if="!logsOnly(selected)" class="toggle">
                    <input v-model="onboard.withRmm" type="checkbox">
                    <span>Den <strong>RIMPERIO-Agent</strong> einrichten (Logs, Patchen, Checks, Inventur, Befehle)</span>
                  </label>
                  <p v-if="logsOnly(selected)" class="hint">
                    Das Programm lädt das Zielsystem selbst aus dem GitHub-Release (braucht curl oder wget
                    und Zugang zu github.com).
                  </p>
                  <p v-else class="hint">
                    Das Programm lädt das Zielsystem selbst aus dem GitHub-Release (braucht curl oder wget
                    und Zugang zu github.com). Ohne Haken nur der frühere Log-Agent — er kommt ohne Internet
                    aus, das System erscheint dann aber nur als Log-Quelle.
                  </p>
                  <p class="hint">
                    Die Agents laufen unter diesem Konto, <strong>nicht als root</strong> — fehlt es, wird es
                    angelegt (ohne Anmeldung, ohne Passwort). Alles liegt unter <code>/opt/RMM/rimperio</code>;
                    <code>sudo</code> braucht nur die Einrichtung.
                  </p>
                  <p class="hint">
                    Die Zugangsdaten gelten nur für diesen Vorgang und werden danach verworfen —
                    nichts davon landet in der Datenbank oder im Tagebuch.
                  </p>
                </template>
                <p v-else-if="onboard.error" class="text-sm" style="color: var(--color-danger)">{{ onboard.error }}</p>
                <div class="flex gap-2">
                  <button class="btn btn-ghost btn-sm" @click="cancelOnboard">Abbrechen</button>
                  <button class="btn btn-primary btn-sm"
                          :disabled="!onboard.fingerprint || !onboard.username || !onboard.password || !!serviceUserError"
                          @click="runOnboard">Einbinden starten</button>
                </div>
              </div>

              <!-- Schritt 2: Fortschritt -->
              <div v-if="onboard.state" class="onboard-panel space-y-2">
                <ol class="onboard-steps">
                  <li v-for="(s, i) in onboard.state.steps" :key="i" :class="{ bad: !s.ok }">
                    <AppIcon :name="s.ok ? 'check' : 'warning'" :size="14" /> <span>{{ s.text }}</span>
                  </li>
                  <li v-if="onboard.state.running" class="pending">
                    <span class="spinner" /> <span>{{ onboard.state.phase || 'Läuft…' }}</span>
                  </li>
                </ol>
                <p v-if="onboard.state.error" class="text-sm" style="color: var(--color-danger)">{{ onboard.state.error }}</p>
                <div v-if="!onboard.state.running" class="flex gap-2">
                  <button class="btn btn-secondary btn-sm" @click="onboard.state = null">Schließen</button>
                  <button v-if="!onboard.state.ok" class="btn btn-primary btn-sm" @click="beginOnboard">Erneut versuchen</button>
                </div>
              </div>

              <template v-if="onboard.manual && !onboard.open && !onboard.state">
                <p class="text-sm">Oder von Hand auf dem System ausführen:</p>
                <CopyBlock :text="linuxCommand" @copy="copy" />
                <p class="hint">
                  <code>EINLADUNG</code> durch eine Einladung ersetzen: Geräte →
                  <router-link class="link" to="/agent-tokens">Zugangsschlüssel</router-link>, Art „Einladung“.
                </p>
              </template>
            </template>

            <template v-else-if="method === 'agent_windows'">
              <p class="text-sm">
                Empfohlen: der <strong>RIMPERIO-Agent für Windows</strong> — Ereignisprotokoll, Patchen,
                Checks, Inventur und Befehle, verschlüsselt über HTTPS.
              </p>

              <!-- Automatisch über WinRM -->
              <div v-if="!onboard.open && !onboard.state" class="flex flex-wrap gap-2">
                <button class="btn btn-primary btn-sm" @click="beginWinOnboard">
                  <AppIcon name="terminal" :size="16" /> Automatisch einbinden (WinRM)
                </button>
                <button class="btn btn-secondary btn-sm" @click="onboard.manual = !onboard.manual">
                  Einzeiler anzeigen
                </button>
              </div>

              <!-- Schritt 1: Weg und Zertifikat bestätigen + Zugangsdaten -->
              <div v-if="onboard.open" class="onboard-panel space-y-3">
                <div v-if="onboard.fpLoading" class="text-sm" style="color: var(--color-text-muted)">
                  WinRM wird geprüft…
                </div>
                <template v-else-if="onboard.win">
                  <div v-if="onboard.win.https && onboard.win.http" class="flex flex-wrap gap-3">
                    <label class="toggle"><input v-model="onboard.transport" type="radio" value="https">
                      <span><strong>HTTPS</strong> (Port 5986) — empfohlen</span></label>
                    <label class="toggle"><input v-model="onboard.transport" type="radio" value="http">
                      <span>HTTP (Port 5985)</span></label>
                  </div>

                  <div v-if="onboard.transport === 'https'">
                    <p class="label">Zertifikat von {{ selected.ip_address }} (WinRM, Port 5986)</p>
                    <dl class="facts">
                      <div><dt>Fingerabdruck</dt><dd class="font-mono text-xs" style="overflow-wrap: anywhere">{{ onboard.win.https.thumbprint }}</dd></div>
                      <div><dt>SHA-256</dt><dd class="font-mono text-xs" style="overflow-wrap: anywhere">{{ onboard.win.https.sha256 }}</dd></div>
                      <div v-if="onboard.win.https.subject"><dt>Ausgestellt für</dt><dd class="text-xs" style="overflow-wrap: anywhere">{{ onboard.win.https.subject }}<template v-if="onboard.win.https.self_signed"> (selbstsigniert)</template></dd></div>
                      <div v-if="onboard.win.https.not_after"><dt>Gültig bis</dt><dd class="text-xs">{{ onboard.win.https.not_after }}</dd></div>
                    </dl>
                    <p class="hint">
                      Vergleichen mit <code>winrm enumerate winrm/config/listener</code> auf dem Server
                      (<code>CertificateThumbprint</code>). Nur fortfahren, wenn er passt — danach wird genau
                      dieses Zertifikat erwartet, ein anderes bricht ab, bevor das Passwort gesendet wird.
                    </p>
                  </div>
                  <div v-else class="space-y-1">
                    <p v-if="!onboard.win.https" class="text-sm">
                      Nur WinRM über <strong>HTTP</strong> (Port 5985) ist offen.
                    </p>
                    <label class="toggle">
                      <input v-model="onboard.acceptHttp" type="checkbox">
                      <span>Trotzdem über HTTP verbinden</span>
                    </label>
                    <p class="hint" style="color: var(--color-warning)">
                      Der Inhalt ist per NTLM verschlüsselt, aber es lässt sich nicht nachweisen, wer antwortet.
                      Nur im eigenen Netz — besser auf dem Server einen HTTPS-Listener einrichten
                      (<code>winrm quickconfig -transport:https</code>).
                    </p>
                  </div>

                  <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label class="label">Benutzer (Administrator)</label>
                      <input v-model="onboard.username" type="text" class="input" autocomplete="off"
                             spellcheck="false" placeholder="DOMÄNE\admin oder Administrator">
                    </div>
                    <div>
                      <label class="label">Passwort</label>
                      <input v-model="onboard.password" type="password" class="input" autocomplete="off">
                    </div>
                  </div>
                  <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
                    <div>
                      <label class="label">Standort</label>
                      <input v-model="onboard.site" type="text" class="input" autocomplete="off" placeholder="Standard">
                    </div>
                  </div>
                  <p v-if="siteError" class="text-sm" style="color: var(--color-danger)">{{ siteError }}</p>
                  <p class="hint">
                    Domänenkonto als <code>DOMÄNE\benutzer</code>, lokal nur der Name. Lokale Administratoren außer
                    dem eingebauten „Administrator“ dürfen über das Netz nur mit
                    <code>LocalAccountTokenFilterPolicy = 1</code>.
                  </p>
                  <p class="hint">
                    Der Server lädt den Agent selbst aus dem GitHub-Release (braucht Zugang zu github.com) und richtet
                    ihn als Dienst <code>rimperio-agent</code> ein. Die Zugangsdaten gelten nur für diesen Vorgang
                    und werden danach verworfen — nichts davon landet in der Datenbank oder im Tagebuch.
                  </p>
                </template>
                <template v-else-if="onboard.error">
                  <p class="text-sm" style="color: var(--color-danger)">{{ onboard.error }}</p>
                  <p class="hint">
                    WinRM einschalten (PowerShell als Administrator): <code>Enable-PSRemoting -Force</code>.
                    Auf Windows Server ab 2012 ist es meist schon an; die Firewall muss 5986 bzw. 5985 vom
                    RIMPERIO-Server durchlassen.
                  </p>
                </template>
                <p v-if="onboard.win && onboard.error" class="text-sm" style="color: var(--color-danger)">{{ onboard.error }}</p>
                <div class="flex gap-2">
                  <button class="btn btn-ghost btn-sm" @click="cancelOnboard">Abbrechen</button>
                  <button class="btn btn-primary btn-sm" :disabled="!winReady" @click="runWinOnboard">Einbinden starten</button>
                </div>
              </div>

              <!-- Schritt 2: Fortschritt -->
              <div v-if="onboard.state" class="onboard-panel space-y-2">
                <ol class="onboard-steps">
                  <li v-for="(s, i) in onboard.state.steps" :key="i" :class="{ bad: !s.ok }">
                    <AppIcon :name="s.ok ? 'check' : 'warning'" :size="14" /> <span>{{ s.text }}</span>
                  </li>
                  <li v-if="onboard.state.running" class="pending">
                    <span class="spinner" /> <span>{{ onboard.state.phase || 'Läuft…' }}</span>
                  </li>
                </ol>
                <p v-if="onboard.state.error" class="text-sm" style="color: var(--color-danger); white-space: pre-line">{{ onboard.state.error }}</p>
                <div v-if="!onboard.state.running" class="flex gap-2">
                  <button class="btn btn-secondary btn-sm" @click="onboard.state = null">Schließen</button>
                  <button v-if="!onboard.state.ok" class="btn btn-primary btn-sm" @click="beginWinOnboard">Erneut versuchen</button>
                </div>
              </div>

              <template v-if="onboard.manual && !onboard.open && !onboard.state">
                <p class="text-sm">Oder in einer PowerShell <strong>als Administrator</strong> auf dem Rechner ausführen:</p>
                <CopyBlock :text="windowsCommand" @copy="copy" />
                <p class="hint">
                  <code>EINLADUNG</code> durch eine Einladung ersetzen: Geräte →
                  <router-link class="link" to="/agent-tokens">Zugangsschlüssel</router-link>, Art „Einladung“.
                  Für Verteilung per GPO oder Intune gibt es das MSI unter
                  <router-link class="link" to="/rmm">RMM-Agents</router-link>.
                </p>
              </template>
            </template>

            <template v-else-if="method === 'syslog'">
              <p class="text-sm">
                Auf {{ articleFor(selected.kind) }} läuft kein Agent — hier ist <strong>Syslog</strong> der Weg.
                In der Verwaltungsoberfläche des Geräts als Syslog-Server eintragen:
              </p>
              <dl class="facts">
                <div><dt>Server</dt><dd class="font-mono">{{ selected.syslog_target || serverHost }}</dd></div>
                <div><dt>Port / Protokoll</dt><dd class="font-mono">514 / UDP (oder TCP)</dd></div>
              </dl>
              <p class="hint">{{ SYSLOG_HINTS[selected.kind] }}</p>
              <p v-if="selected.same_subnet === false" class="hint" style="color: var(--color-warning)">
                Das Gerät steht in einem anderen Subnetz. Syslog ist unverschlüsselt — der Weg dorthin
                sollte im eigenen Netz bleiben, und eine Firewall dazwischen muss Port 514 durchlassen.
              </p>
            </template>

            <template v-else-if="method === 'nas_api'">
              <p class="text-sm">
                <template v-if="selected.details?.nas">Hier antwortet <strong>{{ selected.details.nas.label }}</strong>
                  ({{ selected.details.nas.scheme }}, Port {{ selected.details.nas.port }}).</template>
                <template v-else>Ein NAS.</template>
                RIMPERIO spricht es über seine HTTPS-Schnittstelle an – Zustand, Platten, DSM- und Paket-Updates,
                SNMP und Sicherungen, ganz ohne Agent. Anmeldung mit einem Administratorkonto, Zwei-Faktor (TOTP) geht.
              </p>
              <router-link class="btn btn-primary btn-sm" :to="{ path: '/devices/nas', query: { connect: selected.ip_address } }">Als NAS anbinden</router-link>
              <p class="hint">Logs des NAS zusätzlich per Syslog: {{ SYSLOG_HINTS.nas }} Server {{ selected.syslog_target || serverHost }}, Port 514.</p>
            </template>

            <template v-else-if="method === 'collector'">
              <p class="text-sm">
                Die FRITZ!Box spricht kein Syslog. RIMPERIO fragt sie <strong>über einen Agent im selben Netz als Sonde</strong>
                ab – Zustand, Internet, WLAN, Heimnetz und das Ereignisprotokoll (landet in den Logs).
              </p>
              <router-link class="btn btn-primary btn-sm" to="/devices/fritzbox">Als FRITZ!Box anbinden</router-link>
              <p class="hint">Ohne Agent im Netz geht weiterhin der n8n-Sammler (Vorlage <code>server/n8n/rimperio.json</code>).</p>
            </template>

            <template v-else-if="method === 'unsupported'">
              <p class="text-sm">
                Smartphones und Tablets lassen sich nicht einbinden: es gibt dort weder Syslog noch einen Agent,
                und Fernzugriff ist gesperrt. Ausblenden hält die Liste übersichtlich.
              </p>
            </template>

            <template v-else>
              <p class="text-sm">
                Was das ist, ließ sich nicht sicher erkennen. Hat das Gerät eine Weboberfläche, lohnt ein
                Blick nach einer Syslog-Einstellung — Ziel wäre
                <span class="font-mono">{{ selected.syslog_target || serverHost }}</span>, Port 514.
                Ist es ein Server, hilft ein offener SSH-Zugang (Port 22) bei der Erkennung.
              </p>
            </template>
          </section>

          <!-- Notiz & Ausblenden -->
          <div class="space-y-2">
            <label class="label">Notiz</label>
            <textarea v-model="noteDraft" class="textarea" rows="2" placeholder="z. B. „Drucker Büro 2. OG“" />
            <label class="flex items-center gap-2 text-sm cursor-pointer">
              <input v-model="ignoredDraft" type="checkbox">
              <span>Ausblenden — taucht dann nur noch unter „Ausgeblendet“ auf</span>
            </label>
          </div>

          <p v-if="copied" class="hint" style="color: var(--color-success)">In die Zwischenablage kopiert.</p>
          <p v-if="error" class="text-sm" style="color: var(--color-danger)">{{ error }}</p>
        </div>

        <div class="modal-footer">
          <button class="btn btn-ghost mr-auto device-delete" @click="removeDevice(selected)">
            <AppIcon name="trash" :size="16" /> Aus der Liste entfernen
          </button>
          <button class="btn btn-ghost" @click="selected = null">Schließen</button>
          <button class="btn btn-primary" @click="saveDevice">Speichern</button>
        </div>
      </div>
    </div>

    <!-- ================================================================
         EINSTELLUNGEN (MODAL)
         ================================================================ -->
    <div v-if="settingsOpen" class="modal-backdrop" @click.self="settingsOpen = false">
      <div class="modal max-w-2xl">
        <div class="card-header">
          <span class="card-title">Netzwerksuche einstellen</span>
          <button class="btn-icon" aria-label="Schließen" @click="settingsOpen = false">
            <AppIcon name="close" :size="18" />
          </button>
        </div>

        <div class="card-body space-y-5 overflow-y-auto">
          <!-- Was der Server sieht -->
          <div class="callout">
            <AppIcon name="network" :size="16" />
            <div class="text-sm space-y-1">
              <template v-if="host.host_access">
                <p>
                  Eigene Netze:
                  <span v-if="!host.interfaces?.length">keine erkannt</span>
                  <span v-for="(i, n) in host.interfaces" :key="i.network" class="font-mono">
                    {{ n ? ', ' : '' }}{{ i.network }} ({{ i.iface }})
                  </span>
                </p>
                <p>Gateway: <span class="font-mono">{{ host.gateways?.join(', ') || '–' }}</span></p>
              </template>
              <p v-else style="color: var(--color-warning)">
                Kein Zugriff auf das Netz des Hosts (gehärteter Betrieb). Es werden nur eingetragene Bereiche
                und Router abgesucht, und MAC-Adressen fehlen.
              </p>
            </div>
          </div>

          <div class="space-y-2">
            <label class="flex items-start gap-2 text-sm cursor-pointer">
              <input v-model="form.auto_scan" type="checkbox" class="mt-0.5">
              <span>
                Automatisch suchen
                <span class="hint block">
                  Einmal kurz nach dem ersten Start, danach im Takt unten. Die Suche baut nur Verbindungen
                  auf — eine Firewall mit Angriffserkennung kann trotzdem anschlagen.
                </span>
              </span>
            </label>
            <div class="flex items-center gap-2 text-sm pl-6">
              <span>Alle</span>
              <input v-model.number="form.interval_hours" type="number" min="0" max="720" class="input w-24">
              <span>Stunden (0 = nur von Hand)</span>
            </div>
          </div>

          <div class="space-y-2">
            <p class="label">Wo gesucht wird</p>
            <label class="flex items-center gap-2 text-sm cursor-pointer">
              <input v-model="form.scan_local" type="checkbox"> Eigene Subnetze des Servers
            </label>
            <label class="flex items-start gap-2 text-sm cursor-pointer">
              <input v-model="form.query_gateway" type="checkbox" class="mt-0.5">
              <span>
                Standard-Gateway per SNMP fragen
                <span class="hint block">Ein Router kennt, was hinter ihm hängt: ARP-Tabelle (IP + MAC) und angeschlossene Subnetze.</span>
              </span>
            </label>
            <label class="flex items-center gap-2 text-sm cursor-pointer">
              <input v-model="form.scan_router_subnets" type="checkbox"> Vom Router gemeldete Subnetze mit absuchen
            </label>
          </div>

          <div>
            <label class="label">Weitere Router (einer pro Zeile: <code>IP [Community]</code>)</label>
            <textarea v-model="routersText" class="textarea font-mono" rows="3" placeholder="10.0.0.1&#10;10.20.0.1 meinecommunity" />
          </div>

          <div>
            <label class="label">Weitere Bereiche (einer pro Zeile)</label>
            <textarea v-model="rangesText" class="textarea font-mono" rows="3" placeholder="10.20.0.0/24&#10;10.30.0.10-10.30.0.80&#10;172.16.5.12" />
            <p class="hint">Für Netze, die weder lokal sind noch von einem Router gemeldet werden — etwa hinter einem VPN.</p>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label class="label">SNMP-Communities (nur lesen, mehrere mit Komma)</label>
              <input v-model="form.snmp_community" type="text" class="input font-mono" autocomplete="off">
              <p class="hint">Zusätzlich werden alle Zugangsdaten unter „SNMP-Geräte → Zugangsdaten“ (auch v3) benutzt, Communities jeweils als v2c und v1.</p>
            </div>
            <div>
              <label class="label">Höchstzahl Adressen je Suche</label>
              <input v-model.number="form.max_hosts" type="number" min="1" max="65536" class="input">
            </div>
          </div>
          <label class="flex items-center gap-2 text-sm cursor-pointer">
            <input v-model="form.snmp_probe_hosts" type="checkbox"> Jede Adresse per SNMP fragen (findet auch Geräte, die Ping sperren)
          </label>

          <p v-if="settingsError" class="text-sm" style="color: var(--color-danger)">{{ settingsError }}</p>
        </div>

        <div class="modal-footer">
          <button class="btn btn-ghost mr-auto" @click="forgetMissing">Seit 30 Tagen nicht Gesehenes entfernen</button>
          <button class="btn btn-ghost" @click="settingsOpen = false">Abbrechen</button>
          <button class="btn btn-primary" @click="saveSettings">Speichern</button>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onBeforeUnmount, h } from 'vue'
import { useRoute } from 'vue-router'
import { useAuthStore } from '../stores/auth'
import AppIcon from '../components/AppIcon.vue'
import { serverDate } from '../utils/time'

const auth = useAuthStore()
const route = useRoute()

const STATUS = {
  delivering: { label: 'Liefert Logs', badge: 'badge-success' },
  stale: { label: 'Liefert nicht mehr', badge: 'badge-warning' },
  open: { label: 'Nicht eingebunden', badge: 'badge-primary' },
  unsupported: { label: 'Nicht einbindbar', badge: 'badge-neutral' },
  self: { label: 'RIMPERIO', badge: 'badge-neutral' },
}

// Logs kommen an, aber ohne RIMPERIO-Agent: weder Updates noch Checks noch Konsole.
const logsOnly = d => !!d?.agent && !d.agent.rmm && ['agent_linux', 'agent_windows'].includes(d.method)
const statusOf = d => (d.status === 'delivering' && logsOnly(d)
  ? { label: 'Nur Logs', badge: 'badge-warning' } : STATUS[d.status])

const FILTERS = [
  { key: 'todo', label: 'Zu erledigen' },
  { key: 'delivering', label: 'Liefert' },
  { key: 'unsupported', label: 'Nicht einbindbar' },
  { key: 'all', label: 'Alle' },
  { key: 'ignored', label: 'Ausgeblendet' },
]

const AGENT_TYPES = {
  syslog: 'Syslog', linux_agent: 'Linux-Agent', windows_agent: 'Windows-Agent', fritzbox: 'FRITZ!Box',
}
const MATCHED_BY = { mac: 'der MAC-Adresse', ip: 'der IP-Adresse', hostname: 'dem Hostnamen' }
const FOUND_BY = { icmp: 'Ping', tcp: 'TCP', arp: 'ARP-Tabelle', router: 'Router (SNMP)', snmp: 'SNMP' }
const NAME_SOURCES = { dns: 'DNS', 'dns-lan': 'DNS des LANs', mdns: 'mDNS', netbios: 'NetBIOS', snmp: 'SNMP' }

// Namen, die andere Wege gemeldet haben, wenn sie vom angezeigten abweichen -
// z.B. DNS sagt "pc-12.fritz.box", NetBIOS "buchhaltung".
function otherNames(d) {
  const shown = (d.hostname || '').toLowerCase().split('.')[0]
  const seen = new Set([shown])
  const out = []
  for (const [source, name] of Object.entries(d.details?.names || {})) {
    const short = name.toLowerCase().split('.')[0]
    if (seen.has(short)) continue
    seen.add(short)
    out.push(`${name} (${NAME_SOURCES[source] || source})`)
  }
  return out
}

const SYSLOG_HINTS = {
  network: 'Bei Switches und Firewalls heißt das meist „Syslog“, „Remote Logging“ oder „Log-Server“ unter System → Protokollierung.',
  printer: 'Bei Druckern steht es oft unter Netzwerk → Protokolle oder Sicherheit → Syslog. Nicht jedes Modell kann es.',
  nas: 'Synology: Protokoll-Center → Protokolle senden. QNAP: QuLog Center → Remote-Protokoll. TrueNAS: System → Allgemein → Syslog-Server.',
  appliance: 'Meist unter System, Protokollierung oder Wartung zu finden.',
  iot: 'Shelly: Einstellungen → Debug → UDP-Debug. Tasmota: Konfiguration → Logging → SysLog-Host.',
}

// Kleiner Baustein: Befehl in einem Kasten mit Kopier-Knopf
const CopyBlock = (props, { emit }) => h('div', { class: 'copy-block' }, [
  h('pre', { class: 'font-mono' }, props.text),
  h('button', { class: 'btn btn-secondary btn-sm', onClick: () => emit('copy', props.text) }, 'Kopieren'),
])
CopyBlock.props = ['text']
CopyBlock.emits = ['copy']

const devices = ref([])
const loading = ref(false)
const filter = ref('todo')
const search = ref('')
const scan = ref({ running: false })
const lastRun = ref({})
const host = ref({})
const siteUrl = ref(null)
const config = ref({})
const selected = ref(null)
const noteDraft = ref('')
const ignoredDraft = ref(false)
const copied = ref(false)
const error = ref('')

// Unter diesem Konto läuft der Agent auf dem Ziel — nie root.
const DEFAULT_SERVICE_USER = 'rimperio'
function freshOnboard() {
  return { open: false, manual: false, fpLoading: false, fingerprint: '',
    username: '', password: '', sudoPassword: '', serviceUser: DEFAULT_SERVICE_USER, withRmm: true,
    // Windows (WinRM)
    win: null, transport: 'https', acceptHttp: false, site: 'Standard',
    error: '', state: null }
}
const onboard = ref(freshOnboard())
let onboardTimer = null

// Nach dem Einbinden meldet der Server "none" - der Fortschritt soll trotzdem stehen bleiben.
const method = computed(() => {
  const d = selected.value
  if (!d) return 'none'
  if (d.method === 'none' && onboard.value.state) return d.kind === 'windows' ? 'agent_windows' : 'agent_linux'
  return d.method
})

const serviceUserError = computed(() => {
  const u = (onboard.value.serviceUser || '').trim()
  if (!u) return ''
  if (u === 'root') return 'Der Agent läuft absichtlich nicht als root — bitte ein eigenes Konto nennen.'
  if (!/^[a-z_][a-z0-9_-]{0,31}$/.test(u)) return 'Dienstkonto: nur Kleinbuchstaben, Ziffern, _ und - (höchstens 32 Zeichen).'
  return ''
})

// Standort fuer den Windows-Agent: geht als Argument an powershell.exe.
const siteError = computed(() => {
  const s = onboard.value.site || ''
  if (!s.trim()) return ''
  if (s !== s.trim() || !/^[\p{L}\p{N}_ .,()+-]{1,64}$/u.test(s)) {
    return 'Standort: Buchstaben, Ziffern, Leerzeichen und . , ( ) + - (höchstens 64 Zeichen).'
  }
  return ''
})

const winReady = computed(() => {
  const o = onboard.value
  if (!o.win || !o.username || !o.password || siteError.value) return false
  return o.transport === 'https' ? !!o.win.https : (!!o.win.http && o.acceptHttp)
})

const settingsOpen = ref(false)
const form = ref({})
const routersText = ref('')
const rangesText = ref('')
const settingsError = ref('')

// Weitere Netze
const netForm = ref(null)
const netTest = ref(null)
const netBusy = ref(false)
const netError = ref('')

let pollTimer = null

const progress = computed(() => {
  const s = scan.value
  return s.total ? Math.round((s.done / s.total) * 100) : 5
})

function matchesFilter(d, key) {
  if (key === 'ignored') return d.ignored
  if (d.ignored) return false
  if (key === 'all') return true
  if (key === 'todo') return d.status === 'open' || d.status === 'stale'
  return d.status === key
}

const counts = computed(() => {
  const result = {}
  for (const f of FILTERS) result[f.key] = devices.value.filter(d => matchesFilter(d, f.key)).length
  result.open = result.todo
  return result
})

const visibleCount = computed(() => devices.value.filter(d => !d.ignored).length)

const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  return devices.value
    .filter(d => matchesFilter(d, filter.value))
    .filter(d => !q || [d.hostname, d.ip_address, d.mac_address, d.kind_label, d.os_guess, d.note,
      d.details?.snmp?.sys_name].some(v => (v || '').toLowerCase().includes(q)))
})

const routerSummary = computed(() => {
  const routers = lastRun.value.routers || []
  if (!routers.length) return ''
  return routers.map(r => r.ok
    ? `Router ${r.host}${r.name ? ` (${r.name})` : ''}: ${r.neighbors} Nachbarn, ${(r.subnets || []).length + (r.routes || []).length} Subnetze`
    : `Router ${r.host}: keine SNMP-Antwort`).join(' · ')
})

// Unter diesem Namen erreichen die Agents den Server. SITE_URL hat Vorrang,
// sonst die Adresse, unter der diese Seite gerade offen ist.
const serverHost = computed(() => {
  try {
    if (siteUrl.value) return new URL(siteUrl.value).hostname
  } catch { /* SITE_URL ohne Schema */ }
  return window.location.hostname
})

// Der RIMPERIO-Agent selbst (Patchen, Checks, Inventur, Befehle und Logs) - nicht mehr
// der fruehere Log-Agent aus agent/logship, der ein Geraet nur als Log-Quelle anlegt.
// Er laeuft unter Linux als Dienstkonto (--user), nicht als root.
const RMM_RAW = 'https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/agent/installer'
const linuxCommand = computed(() =>
  `curl -sSL ${RMM_RAW}/linux/install-agent.sh | sudo bash -s -- ` +
  `--server https://${serverHost.value} --secret EINLADUNG --site Standard --user ${DEFAULT_SERVICE_USER}`)
const windowsCommand = computed(() =>
  `& ([scriptblock]::Create((irm ${RMM_RAW}/windows/install-agent.ps1))) -Server https://${serverHost.value} -Secret EINLADUNG -Site Standard`)

onMounted(async () => {
  await loadStatus()
  await loadDevices()
  if (scan.value.running) startPolling()
  // Sprung aus anderen Seiten (z. B. Raspberry Pi & Spezialsysteme): ?ip=… oeffnet das Geraet,
  // &onboard=1 gleich die Einrichtung per SSH.
  if (route.query.ip) {
    const d = devices.value.find(x => x.ip_address === String(route.query.ip))
    if (d) openDevice(d)
    if (d && route.query.onboard && d.method === 'agent_linux') beginOnboard()
  }
})

onBeforeUnmount(() => { stopPolling(); stopOnboardPoll() })

async function loadStatus() {
  try {
    const data = await auth.api('/api/discovery/status')
    const wasRunning = scan.value.running
    scan.value = data.scan
    lastRun.value = data.last_run || {}
    host.value = data.host || {}
    siteUrl.value = data.site_url
    config.value = data.config || {}
    if (wasRunning && !data.scan.running) {
      stopPolling()
      await loadDevices()
    }
  } catch (e) {
    error.value = e.message
  }
}

async function loadDevices() {
  loading.value = true
  try {
    const data = await auth.api('/api/discovery/devices')
    devices.value = data.items
  } catch (e) {
    console.error('Systeme laden fehlgeschlagen:', e)
  } finally {
    loading.value = false
  }
}

function startPolling() {
  stopPolling()
  pollTimer = setInterval(loadStatus, 1500)
}

function stopPolling() {
  if (pollTimer) clearInterval(pollTimer)
  pollTimer = null
}

async function startScan() {
  try {
    const data = await auth.api('/api/discovery/scan', { method: 'POST' })
    scan.value = data.scan
    startPolling()
  } catch (e) {
    alert(e.message)
  }
}

function openDevice(d) {
  selected.value = d
  noteDraft.value = d.note || ''
  ignoredDraft.value = d.ignored
  copied.value = false
  error.value = ''
  resetOnboard()
}

function resetOnboard() {
  stopOnboardPoll()
  onboard.value = freshOnboard()
}

async function beginOnboard() {
  onboard.value.state = null
  onboard.value.open = true
  onboard.value.fpLoading = true
  onboard.value.error = ''
  onboard.value.fingerprint = ''
  try {
    const data = await auth.api(`/api/discovery/devices/${selected.value.id}/fingerprint`)
    onboard.value.fingerprint = `${data.fingerprint} (${data.key_type})`
    onboard.value.fingerprintRaw = data.fingerprint
  } catch (e) {
    onboard.value.error = e.message
  } finally {
    onboard.value.fpLoading = false
  }
}

async function beginWinOnboard() {
  const keep = { username: onboard.value.username, site: onboard.value.site }
  onboard.value = { ...freshOnboard(), ...keep, open: true, fpLoading: true }
  try {
    const data = await auth.api(`/api/discovery/devices/${selected.value.id}/winrm`)
    onboard.value.win = data
    onboard.value.transport = data.https ? 'https' : 'http'
  } catch (e) {
    onboard.value.error = e.message
  } finally {
    onboard.value.fpLoading = false
  }
}

async function runWinOnboard() {
  const o = onboard.value
  o.error = ''
  try {
    await auth.api(`/api/discovery/devices/${selected.value.id}/onboard-windows`, {
      method: 'POST',
      body: {
        username: o.username, password: o.password, transport: o.transport,
        cert_sha256: o.transport === 'https' ? o.win.https.sha256 : '',
        accept_http: o.transport === 'http' && o.acceptHttp,
        site: (o.site || '').trim() || 'Standard',
      },
    })
  } catch (e) {
    o.error = e.message
    return
  }
  // Passwort nicht länger als nötig in der Seite halten.
  o.password = ''
  o.open = false
  o.state = { running: true, steps: [], phase: 'Startet…' }
  startOnboardPoll()
}

function cancelOnboard() {
  // Zugangsdaten sofort aus dem Speicher der Seite nehmen.
  resetOnboard()
}

async function runOnboard() {
  const o = onboard.value
  try {
    await auth.api(`/api/discovery/devices/${selected.value.id}/onboard`, {
      method: 'POST',
      body: {
        username: o.username, password: o.password,
        sudo_password: o.sudoPassword, fingerprint: o.fingerprintRaw,
        service_user: (o.serviceUser || '').trim() || DEFAULT_SERVICE_USER,
        with_rmm: o.withRmm !== false,
      },
    })
  } catch (e) {
    o.error = e.message
    return
  }
  // Passwörter nicht länger als nötig in der Seite halten.
  o.password = ''
  o.sudoPassword = ''
  o.open = false
  o.state = { running: true, steps: [], phase: 'Startet…' }
  startOnboardPoll()
}

function startOnboardPoll() {
  stopOnboardPoll()
  const id = selected.value.id
  onboardTimer = setInterval(async () => {
    try {
      const state = await auth.api(`/api/discovery/devices/${id}/onboard`)
      onboard.value.state = state
      if (!state.running) {
        stopOnboardPoll()
        await loadDevices()
        if (selected.value) selected.value = devices.value.find(d => d.id === id) || selected.value
      }
    } catch {
      stopOnboardPoll()
    }
  }, 1500)
}

function stopOnboardPoll() {
  if (onboardTimer) clearInterval(onboardTimer)
  onboardTimer = null
}

async function saveDevice() {
  error.value = ''
  try {
    await auth.api(`/api/discovery/devices/${selected.value.id}`, {
      method: 'PUT', body: { note: noteDraft.value, ignored: ignoredDraft.value },
    })
    selected.value = null
    await loadDevices()
  } catch (e) {
    error.value = e.message
  }
}

async function removeDevice(d) {
  if (!confirm(`„${d.hostname || d.ip_address}“ aus der Liste entfernen? Findet die nächste Suche es wieder, taucht es wieder auf.`)) return
  try {
    await auth.api(`/api/discovery/devices/${d.id}`, { method: 'DELETE' })
    selected.value = null
    await loadDevices()
  } catch (e) {
    error.value = e.message
  }
}

async function copy(text) {
  try {
    await navigator.clipboard.writeText(text)
    copied.value = true
  } catch {
    error.value = 'Kopieren nicht möglich (Zwischenablage braucht HTTPS) — bitte von Hand markieren.'
  }
}

function openSettings() {
  form.value = { ...config.value }
  routersText.value = (config.value.routers || [])
    .map(r => (r.community ? `${r.host} ${r.community}` : r.host)).join('\n')
  rangesText.value = (config.value.extra_ranges || []).join('\n')
  settingsError.value = ''
  settingsOpen.value = true
}

async function saveSettings() {
  settingsError.value = ''
  const routers = routersText.value.split('\n').map(l => l.trim()).filter(Boolean).map(l => {
    const [hostPart, community] = l.split(/\s+/, 2)
    return { host: hostPart, community: community || '' }
  })
  try {
    config.value = await auth.api('/api/discovery/config', {
      method: 'PUT',
      body: {
        ...form.value,
        routers,
        extra_ranges: rangesText.value.split('\n').map(l => l.trim()).filter(Boolean),
      },
    })
    settingsOpen.value = false
  } catch (e) {
    settingsError.value = e.message
  }
}

// =============================================================================
// Weitere Netze: eintragen -> testen -> bei Erfolg speichern und suchen
// =============================================================================
function openNetForm(index = null) {
  const n = index === null ? {} : (config.value.networks || [])[index] || {}
  netForm.value = { index, name: n.name || '', range: n.range || '', gateway: n.gateway || '', note: n.note || '', enabled: n.enabled !== false }
  netTest.value = null
  netError.value = ''
}

function closeNetForm() {
  netForm.value = null
  netTest.value = null
  netError.value = ''
}

async function saveNetworks(networks) {
  config.value = await auth.api('/api/discovery/config', { method: 'PUT', body: { ...config.value, networks } })
}

async function storeNetwork(scanNow) {
  netError.value = ''
  netBusy.value = true
  try {
    const { index, ...entry } = netForm.value
    entry.range = entry.range.trim()
    entry.gateway = entry.gateway.trim()
    const list = [...(config.value.networks || [])]
    if (index === null) list.push(entry)
    else list[index] = entry
    await saveNetworks(list)
    const tested = netTest.value
    closeNetForm()
    netTest.value = tested
    if (scanNow && !scan.value.running) await startScan()
  } catch (e) {
    netError.value = e.message
  } finally {
    netBusy.value = false
  }
}

async function testAndAdd() {
  if (netBusy.value || !netForm.value?.range) return
  netError.value = ''
  netTest.value = null
  netBusy.value = true
  try {
    netTest.value = await auth.api('/api/discovery/networks/test', {
      method: 'POST', body: { range: netForm.value.range.trim(), gateway: netForm.value.gateway.trim() },
    })
  } catch (e) {
    netError.value = e.message
  } finally {
    netBusy.value = false
  }
  if (netTest.value?.ok) await storeNetwork(true)
}

async function retestNetwork(n) {
  netBusy.value = true
  try {
    netTest.value = await auth.api('/api/discovery/networks/test', { method: 'POST', body: { range: n.range, gateway: n.gateway || '' } })
  } catch (e) {
    netTest.value = { ok: false, message: e.message }
  } finally {
    netBusy.value = false
  }
}

async function toggleNetwork(index) {
  const list = (config.value.networks || []).map((n, i) => (i === index ? { ...n, enabled: n.enabled === false } : n))
  try { await saveNetworks(list) } catch (e) { alert(e.message) }
}

async function removeNetwork(index) {
  const n = config.value.networks[index]
  if (!confirm('Netz ' + (n.name || n.range) + ' nicht mehr durchsuchen? Gefundene Systeme bleiben in der Liste.')) return
  try { await saveNetworks(config.value.networks.filter((_, i) => i !== index)) } catch (e) { alert(e.message) }
}

async function forgetMissing() {
  if (!confirm('Alle Systeme entfernen, die seit 30 Tagen keine Suche mehr gefunden hat? Ausgeblendete bleiben.')) return
  try {
    const data = await auth.api('/api/discovery/forget?days=30', { method: 'POST' })
    settingsError.value = ''
    alert(`${data.removed} Einträge entfernt.`)
    await loadDevices()
  } catch (e) {
    settingsError.value = e.message
  }
}

function foundBy(d) {
  return (d.details?.alive_by || []).map(k => FOUND_BY[k] || k).join(', ') || '–'
}

function articleFor(kind) {
  return {
    network: 'Netzwerkgeräten', printer: 'Druckern', nas: 'einem NAS', appliance: 'Appliances',
    iot: 'IoT-Geräten',
  }[kind] || 'diesem Gerät'
}

function formatTime(ts) {
  if (!ts) return '–'
  const date = serverDate(ts)
  return isNaN(date) ? '–' : date.toLocaleString('de-DE')
}
</script>

<style scoped>
.net-list { display: flex; flex-direction: column; gap: .25rem; }
.net-row { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; padding: .35rem 0; border-bottom: 1px solid var(--color-border); }
.net-row:last-child { border-bottom: 0; }
.net-muted { color: var(--color-text-muted); }
.net-note { padding: .5rem .75rem; border-radius: var(--radius); font-size: .8125rem; }
.net-note.is-ok { background: var(--success-soft); color: var(--color-success); }
.net-note.is-error { background: var(--danger-soft); color: var(--color-danger); }
.net-form { display: flex; flex-direction: column; gap: .75rem; padding: .875rem; border: 1px solid var(--color-border); border-radius: var(--radius); background: var(--color-bg); }

.search-wrap {
  position: relative;
}

.search-icon {
  position: absolute;
  top: 50%;
  left: 0.75rem;
  transform: translateY(-50%);
  color: var(--color-text-muted);
  pointer-events: none;
}

.progress {
  height: 0.375rem;
  border-radius: 999px;
  background-color: var(--color-border);
  overflow: hidden;
}

.progress-bar {
  height: 100%;
  background-color: var(--color-primary);
  transition: width 0.4s ease;
}

.notes li {
  display: flex;
  gap: 0.375rem;
  align-items: flex-start;
  color: var(--color-warning);
  font-size: 0.8125rem;
}

.notes li :deep(svg) {
  flex-shrink: 0;
  margin-top: 0.15rem;
}

.port {
  display: inline-flex;
  gap: 0.25rem;
  padding: 0.0625rem 0.375rem;
  border-radius: var(--radius);
  background-color: var(--primary-soft);
  color: var(--color-text-secondary);
  font-size: 0.6875rem;
  white-space: nowrap;
}

.row-absent td {
  opacity: 0.55;
}

.facts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 0.75rem 1rem;
  font-size: 0.8125rem;
}

.facts dt {
  font-size: 0.6875rem;
  text-transform: uppercase;
  letter-spacing: 0.04em;
  color: var(--color-text-muted);
  margin-bottom: 0.125rem;
}

.facts dd {
  color: var(--color-text-secondary);
  overflow-wrap: anywhere;
}

.callout {
  display: flex;
  gap: 0.625rem;
  align-items: flex-start;
  padding: 0.75rem;
  border-radius: var(--radius);
  background-color: var(--primary-soft);
}

.callout :deep(svg) {
  flex-shrink: 0;
  margin-top: 0.15rem;
}

.copy-block {
  display: flex;
  gap: 0.5rem;
  align-items: flex-start;
}

.copy-block pre {
  flex: 1;
  min-width: 0;
  padding: 0.625rem 0.75rem;
  border-radius: var(--radius);
  background-color: var(--color-surface-elevated);
  border: 1px solid var(--color-border);
  font-size: 0.75rem;
  white-space: pre-wrap;
  word-break: break-all;
}

.label.inline {
  display: inline;
}

.device-delete:hover {
  background-color: var(--danger-soft);
  color: var(--color-danger);
}

.modal-footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 0.5rem;
  padding: 0.875rem 1.25rem;
  border-top: 1px solid var(--color-border);
}

.onboard-panel {
  padding: 0.875rem;
  border-radius: var(--radius);
  border: 1px solid var(--color-border);
  background-color: var(--color-surface-elevated);
}

.onboard-steps {
  display: flex;
  flex-direction: column;
  gap: 0.375rem;
  font-size: 0.8125rem;
}

.onboard-steps li {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  color: var(--color-success);
}

.onboard-steps li.bad {
  color: var(--color-danger);
}

.onboard-steps li.pending {
  color: var(--color-text-muted);
}

.spinner {
  width: 0.875rem;
  height: 0.875rem;
  border: 2px solid var(--color-border);
  border-top-color: var(--color-primary);
  border-radius: 50%;
  animation: spin 0.7s linear infinite;
  flex-shrink: 0;
}

@keyframes spin {
  to { transform: rotate(360deg); }
}
</style>
