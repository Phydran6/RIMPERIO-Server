// ---------------------------------------------------------------------------
// Datei:        hyperv.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.15.12.00.00
//
// Beschreibung: Hypervisor-Überwachung, hier für Hyper-V: Datentypen (gleiche
//               Form wie die Proxmox-Abfrage des Servers, app/hypervisor.py),
//               die Auswertung der PowerShell-Ausgabe (plattformunabhängig,
//               getestet) und der Takt: alle 5 Minuten ein Bericht mit Host,
//               Cluster-Knoten, allen VMs (Zustand, CPU, RAM, Takt-Signal,
//               Integrationsdienste, Replikation, Prüfpunkte, Platten, Netz),
//               Speicher (Volumes, CSV), virtuellen Switches und den Fehlern
//               aus den Hyper-V-Ereignisprotokollen. Erhoben im Hintergrund,
//               der Check-in wartet nie darauf. Der Server macht daraus
//               Alarme und den Verlauf.
// ---------------------------------------------------------------------------

package core

import (
	"encoding/base64"
	"encoding/json"
	"errors"
	"sort"
	"strings"
	"sync"
	"time"
	"unicode/utf16"
)

// HvNode ist ein Hypervisor-Knoten: der Host selbst (mit Messwerten) oder ein
// anderer Knoten im Failover-Cluster (nur Zustand).
type HvNode struct {
	Name    string  `json:"name"`
	State   string  `json:"state"`         // online | offline | paused | unknown
	Raw     string  `json:"raw,omitempty"` // Zustand im Wortlaut
	Local   bool    `json:"local,omitempty"`
	CPU     float64 `json:"cpu"` // Prozent (Hypervisor-Laufzeit aller logischen CPUs)
	CPUs    int     `json:"cpus,omitempty"`
	Mem     int64   `json:"mem,omitempty"` // Bytes belegt
	MaxMem  int64   `json:"maxmem,omitempty"`
	Uptime  int64   `json:"uptime,omitempty"`
	Version string  `json:"version,omitempty"`
}

// HvCheckpoint ist ein Prüfpunkt (Hyper-V) bzw. Snapshot (Proxmox).
type HvCheckpoint struct {
	Name    string `json:"name"`
	Created string `json:"created,omitempty"` // ISO-8601, UTC
	Kind    string `json:"kind,omitempty"`    // Standard | Production | Recovery …
}

// HvDisk ist eine virtuelle Platte eines Gastes.
type HvDisk struct {
	Name   string `json:"name"`
	Path   string `json:"path,omitempty"`
	Type   string `json:"type,omitempty"` // Dynamic | Fixed | Differencing | PassThrough
	Size   int64  `json:"size,omitempty"` // maximale Größe
	Used   int64  `json:"used,omitempty"` // Dateigröße auf dem Speicher
	Parent string `json:"parent,omitempty"`
}

// HvNet ist ein Netzwerkadapter eines Gastes.
type HvNet struct {
	Name   string   `json:"name"`
	Switch string   `json:"switch,omitempty"`
	Mac    string   `json:"mac,omitempty"`
	IPs    []string `json:"ips,omitempty"`
	Status string   `json:"status,omitempty"`
}

// HvReplication ist der Zustand der Hyper-V-Replikation einer VM.
type HvReplication struct {
	State   string `json:"state"`
	Health  string `json:"health"` // ok | warning | critical | unknown
	Raw     string `json:"raw,omitempty"`
	Mode    string `json:"mode,omitempty"`
	Primary string `json:"primary,omitempty"`
	Replica string `json:"replica,omitempty"`
	Last    string `json:"last,omitempty"` // letzte Replikation, ISO-8601
}

// HvGuest ist eine VM.
type HvGuest struct {
	ID          string         `json:"id"`
	Name        string         `json:"name"`
	Node        string         `json:"node"`
	Type        string         `json:"type"`      // vm
	State       string         `json:"state"`     // running | stopped | paused | saved | starting | stopping | critical | unknown
	RawState    string         `json:"raw_state"` // Zustand im Wortlaut (Running, OffCritical …)
	Status      string         `json:"status,omitempty"`
	CPU         float64        `json:"cpu"`
	CPUs        int            `json:"cpus"`
	Mem         int64          `json:"mem"`
	MaxMem      int64          `json:"maxmem"`
	MemDemand   int64          `json:"mem_demand,omitempty"`
	MemStartup  int64          `json:"mem_startup,omitempty"`
	DynamicMem  bool           `json:"dynamic_mem,omitempty"`
	Disk        int64          `json:"disk"`
	MaxDisk     int64          `json:"maxdisk"`
	Uptime      int64          `json:"uptime"`
	Heartbeat   string         `json:"heartbeat,omitempty"` // ok | lost | none | error | paused | disabled | unknown
	HeartRaw    string         `json:"heartbeat_raw,omitempty"`
	Integration string         `json:"integration,omitempty"` // Integrationsdienste: aktuell / Update nötig
	Generation  int            `json:"generation,omitempty"`
	Version     string         `json:"version,omitempty"` // Konfigurationsversion
	Clustered   bool           `json:"ha,omitempty"`
	AutoStart   string         `json:"autostart,omitempty"`
	Replication *HvReplication `json:"replication,omitempty"`
	Checkpoints []HvCheckpoint `json:"checkpoints"`
	Disks       []HvDisk       `json:"disks"`
	Nets        []HvNet        `json:"nets"`
}

// HvStorage ist ein Speicher, auf dem VMs liegen können (Volume, CSV).
type HvStorage struct {
	Name   string `json:"name"`
	Node   string `json:"node,omitempty"`
	Type   string `json:"type"`  // volume | csv
	State  string `json:"state"` // ok | offline | unknown
	Raw    string `json:"raw,omitempty"`
	Used   int64  `json:"used"`
	Total  int64  `json:"total"`
	Shared bool   `json:"shared,omitempty"`
	Path   string `json:"path,omitempty"`
	VMs    bool   `json:"vms,omitempty"` // hier liegen VM-Dateien
}

// HvSwitch ist ein virtueller Switch.
type HvSwitch struct {
	Name    string `json:"name"`
	Type    string `json:"type"` // External | Internal | Private
	Adapter string `json:"adapter,omitempty"`
}

// HvEvent ist ein Fehler aus den Hyper-V-Ereignisprotokollen (24 h).
type HvEvent struct {
	Time    string `json:"time"`
	Level   string `json:"level"` // critical | error
	Source  string `json:"source"`
	ID      int    `json:"id"`
	Message string `json:"message"`
}

// HvReport geht mit dem Check-in an den Server (Feld "hypervisor").
type HvReport struct {
	Platform    string      `json:"platform"` // hyperv
	CollectedAt time.Time   `json:"collected_at"`
	Name        string      `json:"name"`
	Version     string      `json:"version,omitempty"`
	Cluster     string      `json:"cluster,omitempty"`
	Service     string      `json:"service,omitempty"` // Zustand des Dienstes vmms
	VMPath      string      `json:"vm_path,omitempty"`
	VHDPath     string      `json:"vhd_path,omitempty"`
	Nodes       []HvNode    `json:"nodes"`
	Guests      []HvGuest   `json:"guests"`
	Storages    []HvStorage `json:"storages"`
	Switches    []HvSwitch  `json:"switches"`
	Events      []HvEvent   `json:"events"`
	Errors      []string    `json:"errors,omitempty"`
}

// --- Takt ----------------------------------------------------------------------

const hvEvery = 5 * time.Minute

var hvState struct {
	mu      sync.Mutex
	last    time.Time
	running bool
	ready   *HvReport
}

// DueHypervisor liefert einen fertigen Bericht, sobald einer vorliegt — sonst
// nil (kein Hypervisor, oder noch nicht Zeit). Erhoben wird im Hintergrund
// alle 5 Minuten: Auf Hosts mit vielen VMs dauert das, und der Check-in soll
// darauf nie warten. Der Bericht geht mit dem nächsten Check-in mit.
func DueHypervisor() *HvReport {
	if !hypervisorPresent() {
		return nil
	}
	hvState.mu.Lock()
	defer hvState.mu.Unlock()
	if r := hvState.ready; r != nil {
		hvState.ready = nil
		return r
	}
	if !hvState.running && time.Since(hvState.last) >= hvEvery {
		hvState.running, hvState.last = true, time.Now()
		go func() {
			r := collectHypervisor()
			hvState.mu.Lock()
			hvState.ready, hvState.running = r, false
			hvState.mu.Unlock()
		}()
	}
	return nil
}

// encodePowerShell macht aus einem Skript den Wert für -EncodedCommand
// (UTF-16LE, Base64).
func encodePowerShell(script string) string {
	u := utf16.Encode([]rune(script))
	b := make([]byte, len(u)*2)
	for i, c := range u {
		b[2*i], b[2*i+1] = byte(c), byte(c>>8)
	}
	return base64.StdEncoding.EncodeToString(b)
}

// --- Auswertung der PowerShell-Ausgabe ------------------------------------------

// Rohform, wie sie das Skript in hyperv_windows.go liefert.
type psHyperV struct {
	Present  bool            `json:"present"`
	Error    string          `json:"error"`
	Name     string          `json:"name"`
	OS       string          `json:"os"`
	Service  string          `json:"service"`
	VMPath   string          `json:"vmpath"`
	VHDPath  string          `json:"vhdpath"`
	CPUs     int             `json:"cpus"`
	MemTotal int64           `json:"memtotal"`
	MemFree  int64           `json:"memfree"`
	CPURaw   json.RawMessage `json:"cpu"`
	Uptime   int64           `json:"uptime"`
	Cluster  string          `json:"cluster"`
	Nodes    []struct {
		Name  string `json:"name"`
		State string `json:"state"`
	} `json:"nodes"`
	VMs []struct {
		ID          string  `json:"id"`
		Name        string  `json:"name"`
		Node        string  `json:"node"`
		State       string  `json:"state"`
		Status      string  `json:"status"`
		CPU         float64 `json:"cpu"`
		CPUs        int     `json:"cpus"`
		Mem         int64   `json:"mem"`
		MemDemand   int64   `json:"memdemand"`
		MemStartup  int64   `json:"memstartup"`
		MemMax      int64   `json:"memmax"`
		Dynamic     bool    `json:"dynamic"`
		Uptime      float64 `json:"uptime"`
		Heartbeat   string  `json:"heartbeat"`
		Integration string  `json:"integration"`
		Generation  int     `json:"generation"`
		Version     string  `json:"version"`
		Clustered   bool    `json:"clustered"`
		AutoStart   string  `json:"autostart"`
		Repl        *struct {
			State   string `json:"state"`
			Health  string `json:"health"`
			Mode    string `json:"mode"`
			Primary string `json:"primary"`
			Replica string `json:"replica"`
			Last    string `json:"last"`
		} `json:"repl"`
		Checkpoints []struct {
			Name    string `json:"name"`
			Created string `json:"created"`
			Kind    string `json:"kind"`
		} `json:"checkpoints"`
		Disks []struct {
			Name   string `json:"name"`
			Path   string `json:"path"`
			Type   string `json:"type"`
			Size   int64  `json:"size"`
			Used   int64  `json:"used"`
			Parent string `json:"parent"`
		} `json:"disks"`
		Nets []struct {
			Name   string          `json:"name"`
			Switch string          `json:"switch"`
			Mac    string          `json:"mac"`
			IPs    json.RawMessage `json:"ips"`
			Status string          `json:"status"`
		} `json:"nets"`
	} `json:"vms"`
	Volumes []struct {
		Name  string `json:"name"`
		Label string `json:"label"`
		Size  int64  `json:"size"`
		Free  int64  `json:"free"`
	} `json:"volumes"`
	CSVs []struct {
		Name  string `json:"name"`
		State string `json:"state"`
		Owner string `json:"owner"`
		Path  string `json:"path"`
		Size  int64  `json:"size"`
		Free  int64  `json:"free"`
	} `json:"csvs"`
	Switches []struct {
		Name    string `json:"name"`
		Type    string `json:"type"`
		Adapter string `json:"adapter"`
	} `json:"switches"`
	Events []struct {
		Time    string `json:"time"`
		Level   int    `json:"level"`
		Source  string `json:"source"`
		ID      int    `json:"id"`
		Message string `json:"message"`
	} `json:"events"`
	Errors []string `json:"errors"`
}

// ErrNoHyperV: Das Skript lief, aber Hyper-V ist nicht (mehr) da.
var ErrNoHyperV = errors.New("Hyper-V nicht installiert")

// HyperVState ordnet den Zustand einer VM (Wortlaut von Get-VM) einem
// gemeinsamen Zustand zu. Die „…Critical“-Zustände heißen: Hyper-V erreicht
// den Speicher der VM nicht mehr.
func HyperVState(raw string) string {
	s := strings.ToLower(strings.TrimSpace(raw))
	switch {
	case s == "":
		return "unknown"
	case strings.HasSuffix(s, "critical"):
		return "critical"
	case s == "running":
		return "running"
	case s == "off":
		return "stopped"
	case s == "paused" || s == "pausing":
		return "paused"
	case s == "saved" || s == "fastsaved" || s == "saving" || s == "fastsaving" || s == "hibernated":
		return "saved"
	case s == "starting" || s == "resuming" || s == "reset" || s == "componentservicing":
		return "starting"
	case s == "stopping":
		return "stopping"
	}
	return "unknown"
}

// HyperVHeartbeat ordnet das Takt-Signal der Integrationsdienste zu.
func HyperVHeartbeat(raw string) string {
	s := strings.ToLower(strings.TrimSpace(raw))
	switch {
	case s == "":
		return ""
	case s == "okapplicationscritical":
		return "error"
	case strings.HasPrefix(s, "ok"):
		return "ok"
	case s == "lostcommunication":
		return "lost"
	case s == "nocontact":
		return "none"
	case s == "error":
		return "error"
	case s == "paused":
		return "paused"
	case s == "disabled":
		return "disabled"
	}
	return "unknown"
}

func hvHealth(raw string) string {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "normal":
		return "ok"
	case "warning":
		return "warning"
	case "critical":
		return "critical"
	case "", "notapplicable":
		return ""
	}
	return "unknown"
}

func hvNodeState(raw string) string {
	switch strings.ToLower(strings.TrimSpace(raw)) {
	case "up":
		return "online"
	case "down":
		return "offline"
	case "paused":
		return "paused"
	}
	return "unknown"
}

// stringList liest ein Feld, das PowerShell als Text oder als Liste liefert.
func stringList(raw json.RawMessage) []string {
	if len(raw) == 0 || string(raw) == "null" {
		return nil
	}
	var list []string
	if json.Unmarshal(raw, &list) == nil {
		return list
	}
	var one string
	if json.Unmarshal(raw, &one) == nil && one != "" {
		return []string{one}
	}
	return nil
}

func numberOrNil(raw json.RawMessage) *float64 {
	if len(raw) == 0 || string(raw) == "null" {
		return nil
	}
	var f float64
	if json.Unmarshal(raw, &f) == nil {
		return &f
	}
	return nil
}

// underPath: liegt die Datei p auf dem Speicher root (Laufwerk oder CSV)?
func underPath(p, root string) bool {
	p, root = strings.ToLower(strings.TrimSpace(p)), strings.ToLower(strings.TrimRight(strings.TrimSpace(root), `\`))
	return root != "" && (p == root || strings.HasPrefix(p, root+`\`))
}

// ParseHyperV macht aus der Skript-Ausgabe einen Bericht.
func ParseHyperV(out string) (HvReport, error) {
	r := HvReport{Platform: "hyperv", CollectedAt: time.Now().UTC(), Nodes: []HvNode{}, Guests: []HvGuest{},
		Storages: []HvStorage{}, Switches: []HvSwitch{}, Events: []HvEvent{}}
	out = strings.TrimSpace(out)
	if i := strings.Index(out, "{"); i > 0 {
		out = out[i:] // Vorspann (Warnungen) überspringen
	}
	var ps psHyperV
	if err := json.Unmarshal([]byte(out), &ps); err != nil {
		return r, err
	}
	if !ps.Present {
		return r, ErrNoHyperV
	}
	r.Name, r.Version, r.Cluster, r.Service = ps.Name, ps.OS, ps.Cluster, strings.ToLower(ps.Service)
	r.VMPath, r.VHDPath = ps.VMPath, ps.VHDPath
	if ps.Error != "" {
		r.Errors = append(r.Errors, ps.Error)
	}
	r.Errors = append(r.Errors, ps.Errors...)

	host := HvNode{Name: ps.Name, State: "online", Raw: "Up", Local: true, CPUs: ps.CPUs,
		MaxMem: ps.MemTotal, Uptime: ps.Uptime, Version: ps.OS}
	if ps.MemTotal > 0 && ps.MemFree >= 0 && ps.MemFree <= ps.MemTotal {
		host.Mem = ps.MemTotal - ps.MemFree
	}
	if c := numberOrNil(ps.CPURaw); c != nil {
		host.CPU = *c
	}
	r.Nodes = append(r.Nodes, host)
	for _, n := range ps.Nodes {
		if strings.EqualFold(n.Name, ps.Name) {
			r.Nodes[0].Raw = n.State
			r.Nodes[0].State = hvNodeState(n.State)
			continue
		}
		r.Nodes = append(r.Nodes, HvNode{Name: n.Name, State: hvNodeState(n.State), Raw: n.State})
	}

	var vmFiles []string
	for _, v := range ps.VMs {
		g := HvGuest{ID: v.ID, Name: v.Name, Node: v.Node, Type: "vm", RawState: v.State,
			State: HyperVState(v.State), Status: v.Status, CPU: v.CPU, CPUs: v.CPUs,
			Mem: v.Mem, MaxMem: v.MemMax, MemDemand: v.MemDemand, MemStartup: v.MemStartup,
			DynamicMem: v.Dynamic, Uptime: int64(v.Uptime), HeartRaw: v.Heartbeat,
			Heartbeat: HyperVHeartbeat(v.Heartbeat), Integration: v.Integration,
			Generation: v.Generation, Version: v.Version, Clustered: v.Clustered, AutoStart: v.AutoStart,
			Checkpoints: []HvCheckpoint{}, Disks: []HvDisk{}, Nets: []HvNet{}}
		if g.Node == "" {
			g.Node = ps.Name
		}
		if !g.DynamicMem || g.MaxMem <= 0 {
			// Feste Zuweisung: das Maximum ist, was beim Start zugewiesen wird.
			if g.MemStartup > 0 {
				g.MaxMem = g.MemStartup
			}
		}
		if g.State != "running" {
			g.CPU, g.Mem, g.Uptime = 0, 0, 0
		}
		if v.Repl != nil && v.Repl.State != "" && !strings.EqualFold(v.Repl.State, "Disabled") {
			g.Replication = &HvReplication{State: v.Repl.State, Raw: v.Repl.Health, Health: hvHealth(v.Repl.Health),
				Mode: v.Repl.Mode, Primary: v.Repl.Primary, Replica: v.Repl.Replica, Last: v.Repl.Last}
		}
		for _, c := range v.Checkpoints {
			g.Checkpoints = append(g.Checkpoints, HvCheckpoint{Name: c.Name, Created: c.Created, Kind: c.Kind})
		}
		sort.SliceStable(g.Checkpoints, func(i, j int) bool { return g.Checkpoints[i].Created > g.Checkpoints[j].Created })
		for _, d := range v.Disks {
			g.Disks = append(g.Disks, HvDisk{Name: d.Name, Path: d.Path, Type: d.Type, Size: d.Size, Used: d.Used, Parent: d.Parent})
			g.MaxDisk += d.Size
			g.Disk += d.Used
			if d.Path != "" {
				vmFiles = append(vmFiles, d.Path)
			}
		}
		for _, n := range v.Nets {
			g.Nets = append(g.Nets, HvNet{Name: n.Name, Switch: n.Switch, Mac: n.Mac, IPs: stringList(n.IPs), Status: n.Status})
		}
		r.Guests = append(r.Guests, g)
	}
	sort.SliceStable(r.Guests, func(i, j int) bool { return strings.ToLower(r.Guests[i].Name) < strings.ToLower(r.Guests[j].Name) })
	if ps.VMPath != "" {
		vmFiles = append(vmFiles, ps.VMPath)
	}

	for _, c := range ps.CSVs {
		st := "unknown"
		switch strings.ToLower(c.State) {
		case "online":
			st = "ok"
		case "offline", "failed":
			st = "offline"
		}
		s := HvStorage{Name: c.Name, Node: c.Owner, Type: "csv", State: st, Raw: c.State, Total: c.Size,
			Shared: true, Path: c.Path}
		if c.Size > 0 && c.Free >= 0 && c.Free <= c.Size {
			s.Used = c.Size - c.Free
		}
		r.Storages = append(r.Storages, s)
	}
	for _, v := range ps.Volumes {
		if v.Size <= 0 || strings.Contains(strings.ToLower(v.Name), `\clusterstorage\`) {
			continue // CSV steht oben schon
		}
		name := strings.TrimRight(v.Name, `\`)
		if v.Label != "" {
			name += " (" + v.Label + ")"
		}
		s := HvStorage{Name: name, Node: ps.Name, Type: "volume", State: "ok", Total: v.Size, Path: v.Name}
		if v.Free >= 0 && v.Free <= v.Size {
			s.Used = v.Size - v.Free
		}
		r.Storages = append(r.Storages, s)
	}
	// Jede Datei gehört zum Speicher mit dem längsten passenden Pfad:
	// C:\ClusterStorage\Volume1\… liegt auf dem CSV, nicht auf C:.
	for _, f := range vmFiles {
		best, bestLen := -1, 0
		for i, s := range r.Storages {
			if underPath(f, s.Path) && len(s.Path) > bestLen {
				best, bestLen = i, len(s.Path)
			}
		}
		if best >= 0 {
			r.Storages[best].VMs = true
		}
	}

	for _, s := range ps.Switches {
		r.Switches = append(r.Switches, HvSwitch{Name: s.Name, Type: s.Type, Adapter: s.Adapter})
	}
	for _, e := range ps.Events {
		lvl := "error"
		if e.Level == 1 {
			lvl = "critical"
		}
		r.Events = append(r.Events, HvEvent{Time: e.Time, Level: lvl, Source: e.Source, ID: e.ID, Message: truncate(e.Message, 400)})
	}
	return r, nil
}
