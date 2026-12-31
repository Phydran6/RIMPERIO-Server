<!-- ==============================================================================
     Name:        Phydran6
     Kontakt:     Phydran6
     Changelog:   docs/changelog/frontend.md
     Beschreibung: RIMPERIO - Ein Hypervisor (Proxmox VE, VMware vCenter/ESXi oder
                   Hyper-V) im Detail: offene Probleme, Knoten (bei VMware mit
                   Sensoren, Hardware, Cluster mit HA/DRS), alle Gäste (Zustand,
                   Auslastung, Takt-Signal, VMware Tools, Replikation,
                   Prüfpunkte/Snapshots, Platten, Netz), Speicher, Platten und
                   Pools, Replikation, HA, Sicherungen, vCenter-Alarme, Lizenzen,
                   Appliance, Ereignisse und Tasks; dazu der Verlauf je Knoten,
                   Gast, Speicher
     ============================================================================== -->
<template>
  <div class="page">
    <div class="page-header">
      <div>
        <p class="rmm-muted"><router-link to="/rmm/hypervisors">Hypervisoren</router-link> ›</p>
        <h1 class="page-title">
          {{ s.name || key }}
          <span v-if="s.platform_label" class="badge" :class="PLATFORM_BADGE[s.platform]">{{ s.platform_label }}</span>
          <span v-if="r.cluster" class="badge badge-neutral">Cluster {{ r.cluster }}</span>
          <span v-if="r.quorate === false" class="badge badge-danger">kein Quorum</span>
        </h1>
        <p class="page-subtitle">
          {{ r.version || '' }}
          <span v-if="s.collected_at"> · Stand {{ fmtAgo(s.collected_at) }}</span>
          <span v-if="s.stale" class="is-warn"> · veraltet</span>
          <template v-if="s.agent_uid"> · Rechner <router-link :to="`/rmm/agents/${s.agent_uid}`">{{ s.hostname }}</router-link></template>
          <template v-if="s.pve_host_id"> · <router-link to="/devices/proxmox">verwalten</router-link></template>
          <template v-if="s.vmw_host_id"> · <a :href="s.url" target="_blank" rel="noopener">{{ r.kind === 'esxi' ? 'Host Client' : 'vSphere Client' }}</a></template>
        </p>
      </div>
      <button v-if="auth.isAdmin && (s.pve_host_id || s.vmw_host_id)" class="btn btn-secondary btn-sm" :disabled="busy" @click="refresh">
        <AppIcon name="refresh" :size="16" /> Jetzt abfragen
      </button>
    </div>

    <LiveStrip v-if="s.pve_host_id" :about="`pve:${s.pve_host_id}`" />
    <p v-if="error" class="rmm-note is-error">{{ error }}</p>
    <p v-if="s.error" class="rmm-note is-error">Letzte Abfrage fehlgeschlagen ({{ s.fails }}×): {{ s.error }}</p>
    <p v-for="e in (r.errors || []).slice(0, 5)" :key="e" class="rmm-note">Nicht lesbar: {{ e }}</p>

    <section v-if="alerts.length" class="card mb-4">
      <div class="card-header"><h2 class="card-title">Offene Probleme <span class="rmm-muted">{{ alerts.length }}</span></h2>
        <router-link to="/rmm/alerts" class="btn btn-secondary btn-sm">Alarme quittieren</router-link></div>
      <div class="card-body">
        <ul class="hv-alerts">
          <li v-for="a in alerts" :key="a.id">
            <span class="badge" :class="a.severity === 'critical' ? 'badge-danger' : 'badge-warning'">{{ a.severity === 'critical' ? 'kritisch' : 'Warnung' }}</span>
            {{ a.message }}
            <span class="rmm-muted"> · seit {{ fmtAgo(a.created_at) }}<template v-if="a.acknowledged_by"> · quittiert von {{ a.acknowledged_by }}</template></span>
          </li>
        </ul>
      </div>
    </section>

    <nav class="rmm-tabs">
      <button v-for="t in tabs" :key="t.key" :class="{ 'is-active': tab === t.key }" @click="tab = t.key">
        {{ t.label }} <span v-if="t.count !== undefined" class="rmm-muted">{{ t.count }}</span>
      </button>
    </nav>

    <!-- Knoten --------------------------------------------------------------- -->
    <section v-if="tab === 'nodes'">
      <div class="hv-nodes">
        <article v-for="n in nodes" :key="n.name" class="card hv-node" :class="{ 'is-selected': chartObj === `node:${n.name}` }"
                 @click="n.maxmem && pick(`node:${n.name}`, `Knoten ${n.name}`)">
          <header><span class="rmm-dot" :class="NODE_STATE[n.state]?.[0]" /> <strong>{{ n.name }}</strong>
            <span class="rmm-muted">{{ NODE_STATE[n.state]?.[1] || n.state }}</span>
            <span v-if="n.local" class="badge badge-neutral">dieser Host</span>
            <span v-if="n.cluster && clusters.length > 1" class="badge badge-neutral">{{ n.cluster }}</span>
            <span v-if="badSensors(n, 'red')" class="badge badge-danger">{{ badSensors(n, 'red') }} Sensor{{ badSensors(n, 'red') === 1 ? '' : 'en' }} rot</span>
            <span v-else-if="badSensors(n, 'yellow')" class="badge badge-warning">{{ badSensors(n, 'yellow') }} Sensor{{ badSensors(n, 'yellow') === 1 ? '' : 'en' }} gelb</span></header>
          <template v-if="n.maxmem">
            <div class="hv-load">
              <span class="rmm-muted">CPU</span>
              <div class="rmm-bar"><span :class="barClass(n.cpu, 80, 95)" :style="{ width: (n.cpu || 0) + '%' }" /></div>
              <span>{{ Math.round(n.cpu || 0) }} %<span v-if="n.cpus" class="rmm-muted"> von {{ n.cpus }}</span></span>
              <span class="rmm-muted">RAM</span>
              <div class="rmm-bar"><span :class="barClass(pct(n.mem, n.maxmem), 85, settings.mem_warn)" :style="{ width: (pct(n.mem, n.maxmem) || 0) + '%' }" /></div>
              <span>{{ fmtBytes(n.mem) }} / {{ fmtBytes(n.maxmem) }}</span>
              <template v-if="n.maxdisk">
                <span class="rmm-muted">System</span>
                <div class="rmm-bar"><span :class="barClass(pct(n.disk, n.maxdisk))" :style="{ width: (pct(n.disk, n.maxdisk) || 0) + '%' }" /></div>
                <span>{{ fmtBytes(n.disk) }} / {{ fmtBytes(n.maxdisk) }}</span>
              </template>
              <template v-if="n.maxswap">
                <span class="rmm-muted">Swap</span>
                <div class="rmm-bar"><span :class="barClass(pct(n.swap, n.maxswap), 50, 80)" :style="{ width: (pct(n.swap, n.maxswap) || 0) + '%' }" /></div>
                <span>{{ fmtBytes(n.swap) }} / {{ fmtBytes(n.maxswap) }}</span>
              </template>
            </div>
            <dl class="hv-facts">
              <div><dt>Laufzeit</dt><dd>{{ fmtUptime(n.uptime) }}</dd></div>
              <div v-if="n.loadavg && n.loadavg.length"><dt>Last</dt><dd>{{ n.loadavg.join(' · ') }}</dd></div>
              <div v-if="n.iowait !== undefined"><dt>IO-Wartezeit</dt><dd :class="n.iowait >= 10 ? 'is-warn' : ''">{{ n.iowait }} %</dd></div>
              <div v-if="n.cert_expires"><dt>Zertifikat bis</dt><dd>{{ fmtDate(n.cert_expires) }}</dd></div>
              <div v-if="n.kernel" class="hv-wide"><dt>Kernel</dt><dd>{{ n.kernel }}</dd></div>
              <div v-if="n.version" class="hv-wide"><dt>Version</dt><dd>{{ n.version }}</dd></div>
              <div v-if="n.cpu_model" class="hv-wide"><dt>Prozessor</dt><dd>{{ n.cpu_model }}<span v-if="n.sockets"> · {{ n.sockets }} Sockel</span><span v-if="n.cores"> · {{ n.cores }} Kerne</span><span v-if="n.cpu_mhz"> · {{ (n.cpu_mhz / 1000).toFixed(1).replace('.', ',') }} GHz</span></dd></div>
              <div v-if="n.hardware" class="hv-wide"><dt>Hardware</dt><dd>{{ n.hardware }}</dd></div>
            </dl>
            <ul v-if="(n.sensors || []).length" class="hv-list" @click.stop>
              <li v-for="x in n.sensors" :key="x.name">
                <span class="badge" :class="x.state === 'red' ? 'badge-danger' : 'badge-warning'">{{ x.type || 'Sensor' }}</span>
                {{ x.name }}<span class="rmm-muted"><template v-if="x.label"> · {{ x.label }}</template><template v-if="x.reading !== undefined && x.unit"> · {{ x.reading }} {{ x.unit }}</template></span>
              </li>
            </ul>
            <details v-if="(n.issues || []).length" class="hv-issues" @click.stop>
              <summary class="rmm-muted">{{ n.issues.length }} Konfigurationshinweis{{ n.issues.length === 1 ? '' : 'e' }}</summary>
              <ul class="hv-list"><li v-for="t in n.issues" :key="t">{{ t }}</li></ul>
            </details>
          </template>
          <p v-else class="rmm-muted">{{ n.state === 'online' ? 'Messwerte meldet der Agent dieses Knotens.' : 'Keine Messwerte.' }}</p>
          <p v-if="n.state === 'maintenance'" class="rmm-muted">Im Wartungsmodus – keine Alarme für diesen Host.</p>
        </article>
      </div>
      <dl v-if="r.platform === 'hyperv'" class="rmm-grid mt-3">
        <div><dt>Hyper-V-Dienst</dt><dd :class="r.service && r.service !== 'running' ? 'is-bad' : ''">{{ r.service || '–' }}</dd></div>
        <div><dt>VM-Pfad</dt><dd class="rmm-code">{{ r.vm_path || '–' }}</dd></div>
        <div><dt>Platten-Pfad</dt><dd class="rmm-code">{{ r.vhd_path || '–' }}</dd></div>
      </dl>
      <div v-if="clusters.length" class="card mt-4">
        <div class="card-header"><h2 class="card-title">Cluster</h2></div>
        <div class="rmm-table-wrap"><table class="table">
          <thead><tr><th>Cluster</th><th>Hosts</th><th>HA</th><th>DRS</th><th>CPU / RAM gesamt</th><th>Zustand</th></tr></thead>
          <tbody><tr v-for="c in clusters" :key="c.id">
            <td><strong>{{ c.name }}</strong></td>
            <td :class="c.effective_hosts < c.hosts ? 'is-bad' : ''">{{ c.effective_hosts }} / {{ c.hosts }} verfügbar</td>
            <td><span class="badge" :class="c.ha ? 'badge-success' : 'badge-neutral'">{{ c.ha ? 'an' : 'aus' }}</span></td>
            <td><span class="badge" :class="c.drs ? 'badge-success' : 'badge-neutral'">{{ c.drs ? (DRS_MODE[c.drs_mode] || 'an') : 'aus' }}</span></td>
            <td>{{ c.cpu_mhz ? (c.cpu_mhz / 1000).toFixed(0) + ' GHz' : '–' }} · {{ fmtBytes(c.maxmem) }}</td>
            <td><span class="badge" :class="STATUS_COLOR[c.status]?.[0]">{{ STATUS_COLOR[c.status]?.[1] || c.status || '–' }}</span></td>
          </tr></tbody>
        </table></div>
      </div>
    </section>

    <!-- Gäste ---------------------------------------------------------------- -->
    <section v-if="tab === 'guests'">
      <div class="rmm-actions mb-3">
        <input v-model="q" class="input hv-search" placeholder="Name, ID, Knoten, IP …" />
        <select v-model="stateFilter" class="input hv-select">
          <option value="">alle Zustände</option>
          <option v-for="(v, k) in GUEST_STATE" :key="k" :value="k">{{ v[1] }}</option>
        </select>
        <span class="rmm-muted">{{ guestsShown.length }} von {{ guests.length }}</span>
      </div>
      <div class="rmm-table-wrap card">
        <table class="table table-clickable">
          <thead><tr>
            <th>Gast</th><th>Knoten</th><th>Zustand</th><th>CPU</th><th>RAM</th><th>Platte</th>
            <th v-if="rates">Netz ein/aus</th><th>Laufzeit</th><th>Hinweise</th>
          </tr></thead>
          <tbody>
            <template v-for="g in guestsShown" :key="g.id">
              <tr :class="{ 'is-selected': open === g.id }" @click="toggle(g)">
                <td><strong>{{ g.name || g.id }}</strong>
                  <span class="rmm-muted hv-gtype">{{ g.type === 'lxc' ? 'CT' : 'VM' }}<template v-if="g.vmid">&nbsp;{{ g.vmid }}</template></span></td>
                <td>{{ g.node }}</td>
                <td><span class="badge" :class="GUEST_STATE[g.state]?.[0]">{{ GUEST_STATE[g.state]?.[1] || g.state }}</span></td>
                <td>{{ g.state === 'running' ? Math.round(g.cpu || 0) + ' %' : '–' }}<span v-if="g.cpus" class="rmm-muted"> · {{ g.cpus }}</span></td>
                <td>{{ g.state === 'running' ? fmtBytes(g.mem) : '–' }}<span class="rmm-muted"> / {{ fmtBytes(g.maxmem) }}</span></td>
                <td>{{ g.maxdisk ? (g.disk ? fmtBytes(g.disk) : '–') + ' / ' + fmtBytes(g.maxdisk) : '–' }}</td>
                <td v-if="rates">{{ fmtBps(g.netin_bps) }} / {{ fmtBps(g.netout_bps) }}</td>
                <td>{{ g.state === 'running' ? fmtUptime(g.uptime) : '–' }}</td>
                <td class="hv-hints">
                  <span v-if="g.heartbeat && g.state === 'running'" class="badge" :class="HEARTBEAT[g.heartbeat]?.[0]" title="Takt-Signal">{{ HEARTBEAT[g.heartbeat]?.[1] }}</span>
                  <span v-if="g.replication" class="badge" :class="HEALTH[g.replication.health || 'unknown']?.[0]" title="Replikation">Repl. {{ HEALTH[g.replication.health || 'unknown']?.[1] }}</span>
                  <span v-if="typeof g.ha === 'string'" class="badge" :class="['error', 'fence', 'recovery'].includes(g.ha) ? 'badge-danger' : 'badge-neutral'">HA {{ g.ha }}</span>
                  <span v-else-if="g.ha === true" class="badge badge-neutral">Cluster</span>
                  <span v-if="g.checkpoints && g.checkpoints.length" class="badge badge-neutral">{{ g.checkpoints.length }} {{ g.checkpoints.length === 1 ? snapWord : snapPlural }}</span>
                  <span v-if="g.backup === false" class="badge badge-warning" title="In keinem Sicherungsauftrag">ohne Sicherung</span>
                  <span v-if="g.consolidate" class="badge badge-warning" title="Snapshot-Dateien konsolidieren">konsolidieren</span>
                  <span v-if="toolsHint(g)" class="badge" :class="toolsHint(g)[0]" title="VMware Tools">{{ toolsHint(g)[1] }}</span>
                  <span v-if="g.ip" class="rmm-muted hv-ip">{{ g.ip }}</span>
                  <span v-if="g.lock" class="badge badge-warning">gesperrt: {{ g.lock }}</span>
                  <span v-for="t in (g.tags || [])" :key="t" class="badge badge-neutral">{{ t }}</span>
                </td>
              </tr>
              <tr v-if="open === g.id" class="hv-guest-detail">
                <td :colspan="rates ? 9 : 8">
                  <div class="hv-gd">
                    <dl class="rmm-grid">
                      <div v-if="g.raw_state"><dt>Zustand (Wortlaut)</dt><dd>{{ g.raw_state }}<span v-if="g.status"> · {{ g.status }}</span></dd></div>
                      <div v-if="g.os"><dt>Betriebssystem</dt><dd>{{ g.os }}<span v-if="g.hostname" class="rmm-muted"> · {{ g.hostname }}</span></dd></div>
                      <div v-if="g.tools"><dt>VMware Tools</dt><dd>{{ g.tools.running ? 'laufen' : 'laufen nicht' }}<span class="rmm-muted"> · {{ TOOLS[g.tools.status] || g.tools.status || '–' }}</span></dd></div>
                      <div v-if="g.mem_active"><dt>RAM aktiv</dt><dd>{{ fmtBytes(g.mem_active) }}</dd></div>
                      <div v-if="g.cpu_mhz"><dt>CPU-Takt</dt><dd>{{ g.cpu_mhz }} MHz</dd></div>
                      <div v-if="g.provisioned"><dt>Platten bereitgestellt</dt><dd>{{ fmtBytes(g.provisioned) }}<span class="rmm-muted"> · belegt {{ fmtBytes(g.committed) }}</span></dd></div>
                      <div v-if="(g.datastores || []).length"><dt>Datastores</dt><dd>{{ g.datastores.join(', ') }}</dd></div>
                      <div v-if="g.mem_demand"><dt>RAM-Bedarf</dt><dd>{{ fmtBytes(g.mem_demand) }}<span v-if="g.dynamic_mem" class="rmm-muted"> · dynamisch ab {{ fmtBytes(g.mem_startup) }}</span></dd></div>
                      <div v-if="g.integration"><dt>Integrationsdienste</dt><dd>{{ g.integration }}</dd></div>
                      <div v-if="g.generation"><dt>Generation / Version</dt><dd>{{ g.generation }} / {{ g.version || '–' }}</dd></div>
                      <div v-if="g.autostart"><dt>Automatischer Start</dt><dd>{{ g.autostart }}</dd></div>
                      <div v-if="g.diskread_bps !== undefined"><dt>Platte lesen/schreiben</dt><dd>{{ fmtBps(g.diskread_bps) }} / {{ fmtBps(g.diskwrite_bps) }}</dd></div>
                      <div v-if="g.replication"><dt>Replikation</dt><dd>{{ g.replication.state }} · {{ g.replication.mode }}
                        <span class="rmm-muted">{{ g.replication.primary }} → {{ g.replication.replica }}<template v-if="g.replication.last">, zuletzt {{ fmtTime(g.replication.last) }}</template></span></dd></div>
                    </dl>
                    <div v-if="g.checkpoints && g.checkpoints.length">
                      <h3 class="hv-h3">{{ snapPlural }}</h3>
                      <ul class="hv-list"><li v-for="c in g.checkpoints" :key="c.name + c.created">
                        <strong>{{ c.name }}</strong> <span class="rmm-muted">{{ c.created ? fmtTime(c.created) + ' (' + ageDays(c.created) + ')' : '' }}<template v-if="c.kind"> · {{ c.kind }}</template></span>
                      </li></ul>
                    </div>
                    <div v-if="g.disks && g.disks.length">
                      <h3 class="hv-h3">Platten</h3>
                      <ul class="hv-list"><li v-for="d in g.disks" :key="d.name + d.path">
                        <strong>{{ d.name }}</strong> <span class="rmm-code">{{ d.path }}</span>
                        <span class="rmm-muted"> · {{ d.type }}<template v-if="d.size"> · {{ fmtBytes(d.used) }} von {{ fmtBytes(d.size) }}</template></span>
                      </li></ul>
                    </div>
                    <div v-if="g.nets && g.nets.length">
                      <h3 class="hv-h3">Netz</h3>
                      <ul class="hv-list"><li v-for="n in g.nets" :key="n.name + n.mac">
                        <strong>{{ n.name }}</strong> <span class="rmm-muted">{{ n.switch }} · {{ n.mac }}</span>
                        <span v-if="n.ips && n.ips.length"> · {{ n.ips.join(', ') }}</span>
                      </li></ul>
                    </div>
                    <div class="hv-chart-wrap">
                      <HvChart :hv-key="key" :obj="guestKey(g)" :title="g.name" :rates="rates" />
                    </div>
                  </div>
                </td>
              </tr>
            </template>
            <tr v-if="!guestsShown.length"><td :colspan="9" class="rmm-muted">Keine Gäste.</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <!-- Speicher ------------------------------------------------------------- -->
    <section v-if="tab === 'storage'">
      <div class="rmm-table-wrap card mb-4">
        <table class="table table-clickable">
          <thead><tr><th>Speicher</th><th>Knoten</th><th>Art</th><th>Zustand</th><th>Belegung</th><th></th></tr></thead>
          <tbody>
            <tr v-for="st in storages" :key="storageKey(st)" :class="{ 'is-selected': chartObj === storageKey(st) }"
                @click="st.total && pick(storageKey(st), `Speicher ${st.name}`)">
              <td><strong>{{ st.name }}</strong> <span v-if="st.vms" class="badge badge-neutral">VMs</span>
                <span v-if="st.provisioned > st.total" class="badge badge-warning" :title="`bereitgestellt ${fmtBytes(st.provisioned)}`">überbucht {{ Math.round(pct(st.provisioned, st.total) || 0) }}&nbsp;%</span>
                <span v-if="st.content && st.content.length" class="rmm-muted"> {{ st.content.join(', ') }}</span></td>
              <td>{{ st.shared ? 'gemeinsam' : st.node }}</td>
              <td>{{ st.type }}</td>
              <td><span class="badge" :class="STORAGE_STATE[st.state]?.[0] || 'badge-warning'">{{ STORAGE_STATE[st.state]?.[1] || 'nicht erreichbar' }}</span></td>
              <td class="hv-bar-cell">
                <div class="rmm-bar"><span :class="barClass(pct(st.used, st.total), settings.storage_warn, settings.storage_crit)" :style="{ width: (pct(st.used, st.total) || 0) + '%' }" /></div>
              </td>
              <td>{{ st.total ? `${Math.round(pct(st.used, st.total))} % · ${fmtBytes(st.used)} / ${fmtBytes(st.total)}` : '–' }}</td>
            </tr>
            <tr v-if="!storages.length"><td colspan="6" class="rmm-muted">Kein Speicher gemeldet.</td></tr>
          </tbody>
        </table>
      </div>
      <div v-if="(r.pools || []).length" class="card mb-4">
        <div class="card-header"><h2 class="card-title">ZFS-Pools</h2></div>
        <div class="rmm-table-wrap"><table class="table">
          <thead><tr><th>Pool</th><th>Knoten</th><th>Zustand</th><th>Belegt</th><th>Fragmentierung</th></tr></thead>
          <tbody><tr v-for="p in r.pools" :key="p.node + p.name">
            <td><strong>{{ p.name }}</strong></td><td>{{ p.node }}</td>
            <td><span class="badge" :class="p.health === 'ONLINE' ? 'badge-success' : 'badge-danger'">{{ p.health }}</span></td>
            <td>{{ fmtBytes(p.alloc) }} / {{ fmtBytes(p.size) }}</td><td>{{ p.frag }} %</td>
          </tr></tbody>
        </table></div>
      </div>
      <div v-if="(r.disks || []).length" class="card">
        <div class="card-header"><h2 class="card-title">Physische Platten</h2></div>
        <p v-if="r.platform === 'proxmox' && r.smart === false" class="card-body rmm-muted">
          SMART und Restlebensdauer werden nicht abgefragt (Hypervisoren → Schwellen).
        </p>
        <div class="rmm-table-wrap"><table class="table">
          <thead><tr><th>Platte</th><th>Knoten</th><th>Modell</th><th>Art</th><th>Größe</th><th>SMART</th><th>Restlebensdauer</th><th>genutzt für</th></tr></thead>
          <tbody><tr v-for="d in r.disks" :key="d.node + d.dev">
            <td class="rmm-code">{{ d.dev }}</td><td>{{ d.node }}</td><td>{{ d.model }} <span class="rmm-muted">{{ d.serial }}</span></td>
            <td>{{ d.type }}</td><td>{{ fmtBytes(d.size) }}</td>
            <td><span class="badge" :class="['PASSED', 'OK'].includes(String(d.health).toUpperCase()) ? 'badge-success' : (d.health && d.health !== 'UNKNOWN' ? 'badge-danger' : 'badge-neutral')">{{ d.health || '–' }}</span></td>
            <td :class="d.wearout !== null && d.wearout <= settings.wearout_warn ? 'is-bad' : ''">{{ d.wearout === null || d.wearout === undefined ? '–' : d.wearout + ' %' }}</td>
            <td>{{ d.used || '–' }}</td>
          </tr></tbody>
        </table></div>
      </div>
      <div v-if="(r.switches || []).length" class="card mt-4">
        <div class="card-header"><h2 class="card-title">Virtuelle Switches</h2></div>
        <div class="card-body"><ul class="hv-list"><li v-for="w in r.switches" :key="w.name">
          <strong>{{ w.name }}</strong> <span class="rmm-muted">{{ w.type }}<template v-if="w.adapter"> · {{ w.adapter }}</template></span>
        </li></ul></div>
      </div>
    </section>

    <!-- Replikation, HA, Sicherungen ------------------------------------------- -->
    <!-- VMware: vCenter-Alarme, Lizenzen, Appliance ------------------------- -->
    <section v-if="tab === 'vcenter'">
      <div class="card mb-4">
        <div class="card-header"><h2 class="card-title">Ausgelöste Alarme ({{ r.kind === 'esxi' ? 'ESXi' : 'vCenter' }})</h2></div>
        <div class="rmm-table-wrap"><table class="table">
          <thead><tr><th>Alarm</th><th>Objekt</th><th>seit</th><th></th></tr></thead>
          <tbody>
            <tr v-for="a in (r.alarms || [])" :key="a.alarm + a.entity">
              <td><span class="badge" :class="a.status === 'red' ? 'badge-danger' : 'badge-warning'">{{ a.status === 'red' ? 'rot' : 'gelb' }}</span> {{ a.name }}</td>
              <td>{{ a.entity_name }} <span class="rmm-muted">{{ ENTITY[a.entity_type] || a.entity_type }}</span></td>
              <td class="hv-nowrap">{{ a.time ? fmtTime(a.time) : '–' }}</td>
              <td class="rmm-muted">{{ a.acknowledged ? 'in vCenter quittiert' : '' }}</td>
            </tr>
            <tr v-if="!(r.alarms || []).length"><td colspan="4" class="rmm-muted">Kein Alarm ausgelöst.</td></tr>
          </tbody>
        </table></div>
      </div>
      <div class="card mb-4">
        <div class="card-header"><h2 class="card-title">Lizenzen</h2></div>
        <div class="rmm-table-wrap"><table class="table">
          <thead><tr><th>Lizenz</th><th>Schlüssel</th><th>Belegt</th><th>gültig bis</th></tr></thead>
          <tbody>
            <tr v-for="l in (r.licenses || [])" :key="l.key + l.name">
              <td><strong>{{ l.name || l.edition }}</strong> <span class="rmm-muted">{{ l.edition }}</span></td>
              <td class="rmm-code">{{ l.key }}</td>
              <td>{{ l.total ? `${l.used} / ${l.total}` : (l.used || '–') }} <span class="rmm-muted">{{ l.unit }}</span></td>
              <td :class="licenseClass(l)">{{ l.expires ? fmtDate(l.expires) : 'unbefristet' }}</td>
            </tr>
            <tr v-if="!(r.licenses || []).length"><td colspan="4" class="rmm-muted">Keine Lizenzen lesbar.</td></tr>
          </tbody>
        </table></div>
      </div>
      <div v-if="applianceHealth.length" class="card">
        <div class="card-header"><h2 class="card-title">vCenter-Appliance</h2></div>
        <div class="card-body"><ul class="hv-list hv-appliance">
          <li v-for="[part, color] in applianceHealth" :key="part">
            <span class="badge" :class="APPLIANCE_COLOR[color] || 'badge-neutral'">{{ color }}</span> {{ APPLIANCE[part] || part }}
          </li>
        </ul></div>
      </div>
    </section>

    <section v-if="tab === 'protect'">
      <div class="card mb-4">
        <div class="card-header"><h2 class="card-title">Replikation</h2></div>
        <div class="rmm-table-wrap"><table class="table">
          <thead><tr><th>Gast / Job</th><th>von → nach</th><th>Zustand</th><th>zuletzt</th><th>Fehler</th></tr></thead>
          <tbody>
            <tr v-for="j in replication" :key="j.key">
              <td><strong>{{ j.name }}</strong></td><td>{{ j.from }} → {{ j.to }}</td>
              <td><span class="badge" :class="HEALTH[j.health]?.[0]">{{ j.state }}</span></td>
              <td>{{ j.last ? fmtTime(j.last) : '–' }}</td><td class="rmm-muted">{{ j.error || '' }}</td>
            </tr>
            <tr v-if="!replication.length"><td colspan="5" class="rmm-muted">Keine Replikation eingerichtet.</td></tr>
          </tbody>
        </table></div>
      </div>
      <div v-if="r.platform === 'proxmox'" class="card mb-4">
        <div class="card-header"><h2 class="card-title">Sicherungen (vzdump) je Knoten</h2></div>
        <div class="card-body">
          <ul class="hv-list">
            <li v-for="(b, node) in (r.backups || {})" :key="node">
              <strong>{{ node }}</strong>
              <span class="badge" :class="b.ok ? 'badge-success' : 'badge-danger'">{{ b.ok ? 'in Ordnung' : 'fehlgeschlagen' }}</span>
              <span class="rmm-muted"> {{ b.end ? fmtTime(b.end) : '' }} · {{ b.status }}</span>
            </li>
            <li v-if="!Object.keys(r.backups || {}).length" class="rmm-muted">Noch keine Sicherung in den letzten Tasks.</li>
          </ul>
          <p v-if="unbacked.length" class="rmm-muted mt-3">
            <strong class="is-warn">Ohne Sicherungsauftrag:</strong> {{ unbacked.map(g => `${g.name} (${g.vmid})`).join(', ') }}
          </p>
        </div>
      </div>
      <div v-if="(r.ha || []).length" class="card">
        <div class="card-header"><h2 class="card-title">Hochverfügbarkeit (HA)</h2></div>
        <div class="card-body"><ul class="hv-list"><li v-for="h in r.ha" :key="h.sid">
          <strong>{{ h.sid }}</strong>
          <span class="badge" :class="['error', 'fence', 'recovery'].includes(h.state) ? 'badge-danger' : 'badge-neutral'">{{ h.state }}</span>
          <span class="rmm-muted"> auf {{ h.node }}<template v-if="h.crm_state"> · {{ h.crm_state }}</template></span>
        </li></ul></div>
      </div>
    </section>

    <!-- Ereignisse ----------------------------------------------------------- -->
    <section v-if="tab === 'events'">
      <div class="card">
        <div class="card-header"><h2 class="card-title">{{ eventsTitle }}</h2></div>
        <div class="rmm-table-wrap"><table class="table">
          <thead><tr><th>Zeit</th><th>Quelle</th><th>Meldung</th></tr></thead>
          <tbody>
            <tr v-for="(e, i) in events" :key="i">
              <td class="hv-nowrap">{{ fmtTime(e.time) }}</td>
              <td><span class="badge" :class="e.level === 'critical' || (vmware && e.level === 'error') ? 'badge-danger' : 'badge-warning'">{{ e.source }}</span></td>
              <td>{{ e.message }}</td>
            </tr>
            <tr v-if="!events.length"><td colspan="3" class="rmm-muted">Keine Fehler.</td></tr>
          </tbody>
        </table></div>
      </div>
    </section>

    <section v-if="chartObj && tab !== 'guests'" class="card mt-4">
      <div class="card-header"><h2 class="card-title">Verlauf: {{ chartTitle }}</h2>
        <button class="btn btn-secondary btn-sm" @click="chartObj = ''">schließen</button></div>
      <div class="card-body"><HvChart :hv-key="key" :obj="chartObj" :title="chartTitle" /></div>
    </section>
  </div>
</template>

<script setup>
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import AppIcon from '../components/AppIcon.vue'
import LiveStrip from '../components/LiveStrip.vue'
import HvChart from '../components/HvChart.vue'
import { useAuthStore } from '../stores/auth'
import { fmtAgo, fmtTime, fmtUptime } from '../utils/rmm'
import {
  APPLIANCE, APPLIANCE_COLOR, DRS_MODE, ENTITY, GUEST_STATE, HEALTH, HEARTBEAT, NODE_STATE, PLATFORM_BADGE,
  STATUS_COLOR, STORAGE_STATE, TOOLS, barClass, fmtBps, fmtBytes, guestKey, pct, storageKey, toolsHint,
} from '../utils/hypervisor'
import { serverDate } from '../utils/time'
import { every } from '../utils/poll'

const auth = useAuthStore()
const route = useRoute()
const key = computed(() => String(route.params.key || ''))
const data = ref({ summary: {}, report: {}, alerts: [] })
const settings = ref({ storage_warn: 85, storage_crit: 95, mem_warn: 95, wearout_warn: 10 })
const error = ref('')
const busy = ref(false)
const tab = ref('nodes')
const q = ref('')
const stateFilter = ref('')
const open = ref('')
const chartObj = ref('')
const chartTitle = ref('')
let timer = null

const s = computed(() => data.value.summary || {})
const r = computed(() => data.value.report || {})
const alerts = computed(() => data.value.alerts || [])
const nodes = computed(() => r.value.nodes || [])
const guests = computed(() => (r.value.guests || []).filter(g => !g.template))
const storages = computed(() => r.value.storages || [])
const snapWord = computed(() => (r.value.platform === 'hyperv' ? 'Prüfpunkt' : 'Snapshot'))
const snapPlural = computed(() => (r.value.platform === 'hyperv' ? 'Prüfpunkte' : 'Snapshots'))
const unbacked = computed(() => guests.value.filter(g => g.backup === false))
const vmware = computed(() => r.value.platform === 'vmware')
const rates = computed(() => ['proxmox', 'vmware'].includes(r.value.platform))
const clusters = computed(() => r.value.clusters || [])
const applianceHealth = computed(() => Object.entries(r.value.appliance?.health || {}))
const eventsTitle = computed(() => ({ hyperv: 'Fehler der Hyper-V-Protokolle (24 h)', vmware: 'Fehler und Warnungen (24 h)' }[r.value.platform] || 'Fehlgeschlagene Tasks'))
const events = computed(() => (['hyperv', 'vmware'].includes(r.value.platform)
  ? (r.value.events || [])
  : (r.value.tasks_failed || []).map(t => ({ time: t.end, level: 'error', source: `${t.node} · ${t.type}${t.id ? ' ' + t.id : ''}`, message: `${t.status} (${t.user})` }))))

const replication = computed(() => {
  if (r.value.platform === 'proxmox') {
    const byId = Object.fromEntries(guests.value.map(g => [String(g.vmid), g.name]))
    return (r.value.replication || []).map(j => ({
      key: j.id, name: `${byId[j.guest] || j.guest} (${j.id})`, from: j.source, to: j.target,
      state: j.state === 'ok' ? 'in Ordnung' : `${j.fail_count}× fehlgeschlagen`, health: j.state === 'ok' ? 'ok' : (j.fail_count >= 3 ? 'critical' : 'warning'),
      last: j.last_sync, error: j.error,
    }))
  }
  return guests.value.filter(g => g.replication).map(g => ({
    key: g.id, name: g.name, from: g.replication.primary, to: g.replication.replica, state: g.replication.state,
    health: g.replication.health || 'unknown', last: g.replication.last, error: '',
  }))
})

const guestsShown = computed(() => {
  const needle = q.value.trim().toLowerCase()
  return guests.value.filter(g => (!stateFilter.value || g.state === stateFilter.value)
    && (!needle || [g.name, g.id, g.vmid, g.node, ...(g.tags || []), ...(g.nets || []).flatMap(n => n.ips || [])]
      .some(x => String(x ?? '').toLowerCase().includes(needle))))
})

const tabs = computed(() => [
  { key: 'nodes', label: vmware.value ? 'Hosts' : 'Knoten', count: nodes.value.length },
  { key: 'guests', label: vmware.value ? 'VMs' : 'Gäste', count: guests.value.length },
  { key: 'storage', label: vmware.value ? 'Datastores' : 'Speicher', count: storages.value.length },
  vmware.value
    ? { key: 'vcenter', label: 'Alarme & Lizenzen', count: (r.value.alarms || []).length }
    : { key: 'protect', label: 'Replikation & Sicherung' },
  { key: 'events', label: r.value.platform === 'proxmox' ? 'Tasks' : 'Ereignisse', count: events.value.length },
])

const fmtDate = iso => (iso ? serverDate(iso).toLocaleDateString('de-DE') : '–')
const badSensors = (n, color) => (n.sensors || []).filter(x => x.state === color).length
function licenseClass(l) {
  if (!l.expires) return ''
  const days = (serverDate(l.expires).getTime() - Date.now()) / 86400000
  return days < 0 ? 'is-bad' : (days < (settings.value.license_days || 30) ? 'is-warn' : '')
}
function ageDays(iso) {
  const d = Math.floor((Date.now() - serverDate(iso).getTime()) / 86400000)
  return d <= 0 ? 'heute' : `${d} Tag${d === 1 ? '' : 'e'}`
}
function toggle(g) { open.value = open.value === g.id ? '' : g.id }
function pick(obj, title) {
  chartObj.value = chartObj.value === obj ? '' : obj
  chartTitle.value = title
}

async function load() {
  try {
    data.value = await auth.api(`/api/hypervisors/${encodeURIComponent(key.value)}`)
    error.value = ''
  } catch (e) { error.value = e.message }
}

async function loadSettings() {
  try { settings.value = (await auth.api('/api/hypervisors/settings')).settings } catch { /* Standardwerte */ }
}

async function refresh() {
  busy.value = true
  try {
    data.value = await auth.api(`/api/hypervisors/${encodeURIComponent(key.value)}/refresh`, { method: 'POST' })
    error.value = ''
  } catch (e) { error.value = e.message } finally { busy.value = false }
}

watch(key, () => { open.value = ''; chartObj.value = ''; load() })
onMounted(() => { load(); loadSettings(); timer = every(load, 60000) })
onBeforeUnmount(() => timer?.())
</script>

<style scoped>
.hv-alerts { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .4rem; }
.hv-nodes { display: grid; grid-template-columns: repeat(auto-fill, minmax(20rem, 1fr)); gap: 1rem; }
.hv-node { padding: 1rem; display: flex; flex-direction: column; gap: .6rem; cursor: pointer; }
.hv-node header { display: flex; align-items: center; gap: .5rem; flex-wrap: wrap; }
.hv-node.is-selected, tr.is-selected { outline: 2px solid var(--color-primary); outline-offset: -2px; }
.hv-load { display: grid; grid-template-columns: auto 1fr auto; gap: .3rem .6rem; align-items: center; font-size: .8rem; }
.hv-facts { display: grid; grid-template-columns: repeat(2, 1fr); gap: .4rem 1rem; margin: 0; font-size: .85rem; }
.hv-facts dt { font-size: .72rem; color: var(--color-text-muted); text-transform: uppercase; letter-spacing: .03em; }
.hv-facts dd { margin: 0; overflow-wrap: anywhere; }
.hv-wide { grid-column: 1 / -1; }
.hv-search { max-width: 18rem; }
.hv-select { max-width: 12rem; }
.hv-hints { display: flex; flex-wrap: wrap; gap: .25rem; }
.hv-guest-detail > td { background: var(--color-surface); }
.hv-gd { display: flex; flex-direction: column; gap: .75rem; padding: .5rem 0; }
.hv-h3 { font-size: .85rem; font-weight: 600; margin: 0 0 .25rem; }
.hv-list { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: .25rem; font-size: .85rem; }
.hv-bar-cell { min-width: 8rem; }
.hv-nowrap { white-space: nowrap; }
.hv-gtype { margin-left: .35rem; }
.hv-chart-wrap { max-width: 56rem; }
.hv-ip { font-size: .78rem; }
.hv-issues summary { cursor: pointer; font-size: .8rem; }
.hv-appliance { flex-direction: row; flex-wrap: wrap; gap: .5rem 1.25rem; }
</style>
