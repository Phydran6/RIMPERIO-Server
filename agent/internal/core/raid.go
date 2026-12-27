// ---------------------------------------------------------------------------
// Datei:        raid.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.18.00.00
//
// Beschreibung: RAID-Zustand: Software-RAID (mdadm, ZFS, Btrfs, Storage
//               Spaces, Windows-Spiegel) und Hardware-Controller über die
//               Werkzeuge der Hersteller (storcli/perccli, MegaCli, ssacli,
//               arcconf, Dell omreport). Hier stehen Datentypen, die Auswertung
//               der Werkzeug-Ausgaben (plattformunabhängig, getestet) und der
//               Takt: alle 5 Minuten neu, die Werkzeuge, die root brauchen,
//               alle 15 Minuten. Ändert sich ein mdadm-Verbund, geht der
//               Bericht sofort raus (raid_watch.go). Der Server macht
//               daraus Alarme.
//
//               Zustände eines Verbunds: ok | checking (Prüflauf, kein
//               Problem) | rebuilding (wird wieder aufgebaut) | degraded
//               (läuft ohne volle Redundanz) | failed (ausgefallen) | unknown.
// ---------------------------------------------------------------------------

package core

import (
	"context"
	"encoding/json"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

// RaidMember ist eine Platte (oder ein Unter-Verbund) in einem Verbund.
type RaidMember struct {
	Name  string `json:"name"`
	State string `json:"state"`         // ok | failed | rebuilding | spare | missing | unknown
	Raw   string `json:"raw,omitempty"` // Zustand im Wortlaut des Werkzeugs
	Model string `json:"model,omitempty"`
	// Seriennummer: Buchstaben wie sdb ändern sich beim Umstecken.
	Serial string `json:"serial,omitempty"`
	Size   string `json:"size,omitempty"`
	Note   string `json:"note,omitempty"`
}

// RaidArray ist ein Verbund: md-Gerät, ZFS-Pool, virtuelles Laufwerk …
type RaidArray struct {
	Source     string       `json:"source"`               // mdadm | zfs | btrfs | storcli | perccli | megacli | ssacli | arcconf | omreport | storage_spaces | dynamic_disk
	Controller string       `json:"controller,omitempty"` // Hardware-RAID: Controller-Modell
	Name       string       `json:"name"`
	Level      string       `json:"level,omitempty"`
	State      string       `json:"state"`
	Raw        string       `json:"raw,omitempty"`
	Size       string       `json:"size,omitempty"`
	Total      int          `json:"total,omitempty"`    // mdadm: Plätze im Verbund
	Missing    int          `json:"missing,omitempty"`  // mdadm: davon ohne synchrone Platte
	Progress   *float64     `json:"progress,omitempty"` // Wiederaufbau/Prüfung in %
	Members    []RaidMember `json:"members,omitempty"`
	Note       string       `json:"note,omitempty"`
}

// RaidGap ist ein Controller, den der Agent sieht, aber nicht lesen kann.
type RaidGap struct {
	Controller string `json:"controller"`
	Hint       string `json:"hint"`
}

// RaidReport geht mit dem Check-in an den Server.
type RaidReport struct {
	CollectedAt time.Time   `json:"collected_at"`
	Arrays      []RaidArray `json:"arrays"`
	Sources     []string    `json:"sources"`               // gelesene Quellen (auch ohne Verbund)
	Unmonitored []RaidGap   `json:"unmonitored,omitempty"` // Controller ohne lesbares Werkzeug
	Errors      []string    `json:"errors,omitempty"`      // Werkzeug lief, aber mit Fehler
}

// Rangfolge der Zustände: der schlechteste gewinnt.
var raidRank = map[string]int{"ok": 0, "checking": 1, "unknown": 2, "rebuilding": 3, "degraded": 4, "failed": 5}

func worseRaid(a, b string) string {
	if raidRank[b] > raidRank[a] {
		return b
	}
	return a
}

func (r *RaidReport) addSource(s string) {
	for _, x := range r.Sources {
		if x == s {
			return
		}
	}
	r.Sources = append(r.Sources, s)
}

// --- Takt ----------------------------------------------------------------------

const (
	raidEvery     = 5 * time.Minute
	raidRootEvery = 15 * time.Minute
)

type raidCache struct {
	mu       sync.Mutex
	last     time.Time
	lastRoot time.Time
	root     map[string]string // letzte Ausgaben der root-Werkzeuge
	rootErr  string
}

var raidState raidCache

// DueRaid liefert einen frischen Bericht, wenn es Zeit dafür ist — sonst nil.
// So geht der RAID-Zustand alle 5 Minuten mit dem Check-in mit.
func DueRaid() *RaidReport {
	raidState.mu.Lock()
	due := time.Since(raidState.last) >= raidEvery
	if due {
		raidState.last = time.Now()
	}
	raidState.mu.Unlock()
	if !due {
		return nil
	}
	r := CollectRaid()
	return &r
}

// markRaidDue: Der nächste Check-in nimmt wieder einen Bericht mit (Zustand
// geändert, oder der letzte Bericht kam nicht an).
func markRaidDue() {
	raidState.mu.Lock()
	raidState.last = time.Time{}
	raidState.mu.Unlock()
}

// CollectRaid erhebt den RAID-Zustand sofort (Check-in, Inventur).
func CollectRaid() RaidReport {
	r := RaidReport{CollectedAt: time.Now().UTC(), Arrays: []RaidArray{}, Sources: []string{}}
	collectRaidPlatform(&r)
	sort.SliceStable(r.Arrays, func(i, j int) bool {
		if r.Arrays[i].Source != r.Arrays[j].Source {
			return r.Arrays[i].Source < r.Arrays[j].Source
		}
		return r.Arrays[i].Name < r.Arrays[j].Name
	})
	return r
}

// rootOutputs liefert die Ausgaben der root-Werkzeuge, höchstens alle 15
// Minuten frisch geholt (sudo und Hersteller-Werkzeuge sind nicht billig).
func rootOutputs(fetch func() (map[string]string, string)) (map[string]string, string) {
	raidState.mu.Lock()
	defer raidState.mu.Unlock()
	if raidState.root == nil || time.Since(raidState.lastRoot) >= raidRootEvery {
		raidState.root, raidState.rootErr = fetch()
		raidState.lastRoot = time.Now()
	}
	return raidState.root, raidState.rootErr
}

// runTool führt ein Programm direkt aus (ohne Shell) und liefert stdout.
func runTool(timeout time.Duration, name string, args ...string) (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, name, args...)
	hideWindow(cmd)
	out, err := cmd.Output()
	return string(out), err
}

// splitSections zerlegt "@@SECTION name\n…" in name → Inhalt (Hilfsskript).
func splitSections(out string) map[string]string {
	res := map[string]string{}
	cur, buf := "", []string{}
	flush := func() {
		if cur != "" {
			res[cur] = strings.Join(buf, "\n")
		}
	}
	for _, line := range strings.Split(out, "\n") {
		if strings.HasPrefix(line, "@@SECTION ") {
			flush()
			cur, buf = strings.TrimSpace(strings.TrimPrefix(line, "@@SECTION ")), nil
			continue
		}
		buf = append(buf, line)
	}
	flush()
	return res
}

// applyVendorOutputs wertet die Ausgaben der Hersteller-Werkzeuge aus. Die
// Schlüssel sind die Abschnitte des Hilfsskripts (storage-report).
func applyVendorOutputs(r *RaidReport, outs map[string]string) {
	haveMega := false
	for _, tool := range []string{"storcli", "perccli"} {
		if out, ok := outs[tool]; ok && strings.TrimSpace(out) != "" {
			arrays, err := ParseStorcli(out, tool)
			if err != "" {
				r.Errors = append(r.Errors, tool+": "+err)
				continue
			}
			r.addSource(tool)
			r.Arrays = append(r.Arrays, arrays...)
			haveMega = true
		}
	}
	if out, ok := outs["megacli"]; ok && !haveMega && strings.TrimSpace(out) != "" {
		arrays := ParseMegacli(out)
		r.addSource("megacli")
		r.Arrays = append(r.Arrays, arrays...)
		haveMega = len(arrays) > 0
	}
	if out, ok := outs["omreport"]; ok && !haveMega && strings.TrimSpace(out) != "" {
		r.addSource("omreport")
		r.Arrays = append(r.Arrays, ParseOmreport(out)...)
	}
	if out, ok := outs["ssacli"]; ok && strings.TrimSpace(out) != "" {
		r.addSource("ssacli")
		r.Arrays = append(r.Arrays, ParseSsacli(out)...)
	}
	if out, ok := outs["arcconf"]; ok && strings.TrimSpace(out) != "" {
		r.addSource("arcconf")
		r.Arrays = append(r.Arrays, ParseArcconf(out)...)
	}
}

// --- mdadm (/proc/mdstat) ------------------------------------------------------

var (
	mdHeadRe   = regexp.MustCompile(`^(md\S*)\s*:\s*(\S+)\s*(.*)$`)
	mdCountRe  = regexp.MustCompile(`\[(\d+)/(\d+)\]\s*\[([U_]+)\]`)
	mdBlocksRe = regexp.MustCompile(`^\s*(\d+)\s+blocks`)
	mdSyncRe   = regexp.MustCompile(`(recovery|resync|reshape|check|repair)\s*=\s*([\d.]+)%`)
	mdDelayRe  = regexp.MustCompile(`(recovery|resync|reshape)\s*=\s*(DELAYED|PENDING)`)
	mdMemberRe = regexp.MustCompile(`^([^\[\s]+)\[(\d+)\](\([A-Z]\))*$`)
)

// ParseMdstat wertet /proc/mdstat aus.
func ParseMdstat(text string) []RaidArray {
	var out []RaidArray
	var cur *RaidArray
	flush := func() {
		if cur != nil {
			out = append(out, *cur)
			cur = nil
		}
	}
	for _, line := range strings.Split(text, "\n") {
		if m := mdHeadRe.FindStringSubmatch(strings.TrimSpace(line)); m != nil && !strings.HasPrefix(line, " ") && !strings.HasPrefix(line, "\t") {
			flush()
			cur = &RaidArray{Source: "mdadm", Name: m[1], State: "ok", Raw: m[2]}
			fields := strings.Fields(m[3])
			for _, f := range fields {
				switch {
				case strings.HasPrefix(f, "("): // (auto-read-only), (read-only)
					cur.Raw += " " + f
				case strings.HasPrefix(f, "raid") || f == "linear" || f == "multipath" || f == "faulty":
					if cur.Level == "" {
						cur.Level = f
					}
				default:
					if mm := mdMemberRe.FindStringSubmatch(f); mm != nil {
						mem := RaidMember{Name: mm[1], State: "ok"}
						flags := f[strings.Index(f, "]")+1:]
						switch {
						case strings.Contains(flags, "(F)"):
							mem.State, mem.Raw = "failed", "faulty"
						case strings.Contains(flags, "(S)"):
							mem.State, mem.Raw = "spare", "spare"
						case strings.Contains(flags, "(R)"):
							mem.State, mem.Raw = "rebuilding", "replacement"
						}
						cur.Members = append(cur.Members, mem)
					}
				}
			}
			if m[2] == "inactive" {
				cur.State = "failed"
				cur.Note = "Verbund ist nicht aktiv (nicht zusammengesetzt)"
			}
			continue
		}
		if cur == nil {
			continue
		}
		if m := mdBlocksRe.FindStringSubmatch(line); m != nil {
			if kb, err := strconv.ParseFloat(m[1], 64); err == nil {
				cur.Size = humanBytes(kb * 1024)
			}
		}
		if m := mdCountRe.FindStringSubmatch(line); m != nil {
			total, _ := strconv.Atoi(m[1])
			up, _ := strconv.Atoi(m[2])
			if up < total {
				cur.State = worseRaid(cur.State, "degraded")
				cur.Note = strings.TrimSpace(cur.Note + " " + strconv.Itoa(total-up) + " von " + strconv.Itoa(total) + " Platten fehlen [" + m[3] + "]")
				// Als defekt markierte Platten stehen schon in der Liste.
				gone := total - up
				for _, mem := range cur.Members {
					if mem.State == "failed" {
						gone--
					}
				}
				for i := 0; i < gone; i++ {
					cur.Members = append(cur.Members, RaidMember{Name: "(fehlt)", State: "missing"})
				}
			}
			cur.Total, cur.Missing = total, max(0, total-up)
		}
		if m := mdSyncRe.FindStringSubmatch(line); m != nil {
			p, _ := strconv.ParseFloat(m[2], 64)
			cur.Progress = &p
			switch m[1] {
			case "recovery":
				if cur.State == "degraded" {
					cur.State = "rebuilding"
				}
				cur.Raw += " recovery"
			default:
				if cur.State == "ok" {
					cur.State = "checking"
				}
				cur.Raw += " " + m[1]
			}
		} else if m := mdDelayRe.FindStringSubmatch(line); m != nil {
			cur.Raw += " " + m[1] + "=" + strings.ToLower(m[2])
		}
	}
	flush()
	for i := range out {
		a := &out[i]
		for _, mem := range a.Members {
			if mem.State == "failed" {
				if a.State != "rebuilding" {
					a.State = worseRaid(a.State, "degraded")
				}
				if !strings.Contains(a.Note, "fehlerhaft") {
					a.Note = strings.TrimSpace(a.Note + " Platte " + mem.Name + " als fehlerhaft markiert")
				}
			}
		}
		if a.Level == "raid0" || a.Level == "linear" {
			// Ohne Redundanz: ein fehlerhaftes Mitglied heißt Ausfall.
			if a.State == "degraded" {
				a.State = "failed"
			}
		}
	}
	return out
}

// --- ZFS (zpool status) -----------------------------------------------------------

var (
	zfsProgressRe = regexp.MustCompile(`([\d.]+)%\s+done`)
	zfsVdevRe     = regexp.MustCompile(`^(mirror|raidz\d?|draid\d?[^\s]*|replacing|spare)-\d+$`)
)

func zfsState(s string) string {
	switch strings.ToUpper(s) {
	case "ONLINE", "AVAIL", "INUSE":
		return "ok"
	case "DEGRADED":
		return "degraded"
	case "FAULTED", "UNAVAIL", "REMOVED", "OFFLINE", "SUSPENDED":
		return "failed"
	}
	return "unknown"
}

// ParseZpoolStatus wertet "zpool status" (alle Pools) aus.
func ParseZpoolStatus(text string) []RaidArray {
	var out []RaidArray
	var cur *RaidArray
	inConfig, section := false, ""
	scan := ""
	flush := func() {
		if cur == nil {
			return
		}
		levels := map[string]bool{}
		var lv []string
		for _, m := range cur.Members {
			if m.Note == "vdev" {
				t := strings.SplitN(m.Name, "-", 2)[0]
				if !levels[t] {
					levels[t] = true
					lv = append(lv, t)
				}
			}
		}
		if len(lv) == 0 {
			cur.Level = "einzeln"
		} else {
			cur.Level = strings.Join(lv, "+")
		}
		// vdev-Zeilen sind nur Gliederung, keine Platten.
		mem := cur.Members[:0]
		for _, m := range cur.Members {
			if m.Note != "vdev" {
				mem = append(mem, m)
			}
		}
		cur.Members = mem
		if strings.Contains(scan, "resilver in progress") {
			if cur.State == "degraded" || cur.State == "ok" {
				cur.State = "rebuilding"
			}
		} else if strings.Contains(scan, "scrub in progress") && cur.State == "ok" {
			cur.State = "checking"
		}
		out = append(out, *cur)
		cur, scan, inConfig, section = nil, "", false, ""
	}
	lines := strings.Split(text, "\n")
	for i, line := range lines {
		t := strings.TrimSpace(line)
		switch {
		case strings.HasPrefix(t, "pool:"):
			flush()
			cur = &RaidArray{Source: "zfs", Name: strings.TrimSpace(strings.TrimPrefix(t, "pool:")), State: "ok"}
			continue
		case cur == nil:
			continue
		case strings.HasPrefix(t, "state:"):
			cur.Raw = strings.TrimSpace(strings.TrimPrefix(t, "state:"))
			cur.State = zfsState(cur.Raw)
			continue
		case strings.HasPrefix(t, "scan:"):
			scan = strings.TrimSpace(strings.TrimPrefix(t, "scan:"))
			// Fortschritt steht in den Folgezeilen.
			for j := i + 1; j < len(lines) && j <= i+3; j++ {
				if m := zfsProgressRe.FindStringSubmatch(lines[j]); m != nil {
					p, _ := strconv.ParseFloat(m[1], 64)
					cur.Progress = &p
					break
				}
			}
			continue
		case strings.HasPrefix(t, "config:"):
			inConfig = true
			continue
		case strings.HasPrefix(t, "errors:"):
			inConfig = false
			e := strings.TrimSpace(strings.TrimPrefix(t, "errors:"))
			if e != "" && !strings.HasPrefix(e, "No known data errors") {
				cur.State = worseRaid(cur.State, "degraded")
				cur.Note = strings.TrimSpace(cur.Note + " Datenfehler: " + e)
			}
			continue
		}
		if !inConfig || t == "" {
			continue
		}
		f := strings.Fields(t)
		if len(f) >= 1 && f[0] == "NAME" {
			continue
		}
		switch f[0] {
		case "logs", "cache", "spares", "special", "dedup":
			section = f[0]
			continue
		}
		if f[0] == cur.Name && section == "" {
			continue // Zeile des Pools selbst
		}
		mem := RaidMember{Name: f[0]}
		if len(f) >= 2 {
			mem.Raw = f[1]
			mem.State = zfsState(f[1])
		}
		if section == "spares" {
			mem.State = "spare"
		}
		if section == "cache" || section == "logs" {
			mem.Note = section
		}
		if zfsVdevRe.MatchString(f[0]) {
			mem.Note = "vdev"
		}
		if len(f) >= 5 && (f[2] != "0" || f[3] != "0" || f[4] != "0") && mem.Note != "vdev" {
			mem.Note = strings.TrimSpace(mem.Note + " Fehler L/S/P " + f[2] + "/" + f[3] + "/" + f[4])
		}
		if strings.Contains(t, "(resilvering)") {
			mem.State = "rebuilding"
		}
		if len(f) > 5 && !strings.Contains(t, "(resilvering)") {
			extra := strings.Join(f[5:], " ")
			mem.Note = strings.TrimSpace(mem.Note + " " + extra)
		}
		cur.Members = append(cur.Members, mem)
	}
	flush()
	return out
}

// --- storcli / perccli (JSON) -----------------------------------------------------

type storcliOut struct {
	Controllers []struct {
		CommandStatus struct {
			Controller  any    `json:"Controller"`
			Status      string `json:"Status"`
			Description string `json:"Description"`
		} `json:"Command Status"`
		ResponseData map[string]json.RawMessage `json:"Response Data"`
	} `json:"Controllers"`
}

func storcliVDState(s string) string {
	switch strings.ToLower(strings.TrimSpace(s)) {
	case "optl", "optimal":
		return "ok"
	case "dgrd", "pdgd", "degraded", "partially degraded":
		return "degraded"
	case "rec", "rbld":
		return "rebuilding"
	case "ofln", "offline", "failed":
		return "failed"
	case "cac", "chkcons", "bgi":
		return "checking"
	}
	return "unknown"
}

func storcliPDState(s string) string {
	switch strings.ToLower(strings.TrimSpace(s)) {
	case "onln", "online", "jbod":
		return "ok"
	case "rbld", "cpybck", "copyback":
		return "rebuilding"
	case "ghs", "dhs":
		return "spare"
	case "ugood", "ugunsp":
		return "unknown"
	case "failed", "offln", "ubad", "ubunsp", "missing":
		return "failed"
	}
	return "unknown"
}

// ParseStorcli wertet "storcli64 /call show J" bzw. "perccli64 /call show J" aus.
func ParseStorcli(text, tool string) ([]RaidArray, string) {
	var doc storcliOut
	if err := json.Unmarshal([]byte(strings.TrimSpace(text)), &doc); err != nil {
		return nil, "Ausgabe nicht lesbar: " + err.Error()
	}
	var out []RaidArray
	for ci, c := range doc.Controllers {
		if !strings.EqualFold(c.CommandStatus.Status, "Success") {
			if len(doc.Controllers) == 1 && strings.Contains(strings.ToLower(c.CommandStatus.Description), "controller") {
				return nil, "" // kein Controller dieses Herstellers
			}
			continue
		}
		rd := c.ResponseData
		ctrl := ""
		for _, k := range []string{"Product Name", "Model"} {
			if raw, ok := rd[k]; ok {
				_ = json.Unmarshal(raw, &ctrl)
				if ctrl != "" {
					break
				}
			}
		}
		if raw, ok := rd["Basics"]; ok && ctrl == "" {
			var b map[string]any
			if json.Unmarshal(raw, &b) == nil {
				if s, ok := b["Model"].(string); ok {
					ctrl = s
				}
			}
		}
		idx := strconv.Itoa(ci)
		switch v := c.CommandStatus.Controller.(type) {
		case float64:
			idx = strconv.Itoa(int(v))
		case string:
			if v != "" {
				idx = v
			}
		}
		var vds, pds []map[string]any
		if raw, ok := rd["VD LIST"]; ok {
			_ = json.Unmarshal(raw, &vds)
		}
		if raw, ok := rd["PD LIST"]; ok {
			_ = json.Unmarshal(raw, &pds)
		}
		str := func(m map[string]any, k string) string {
			switch v := m[k].(type) {
			case string:
				return strings.TrimSpace(v)
			case float64:
				return strconv.Itoa(int(v))
			}
			return ""
		}
		for _, vd := range vds {
			dgvd := str(vd, "DG/VD")
			dg := strings.SplitN(dgvd, "/", 2)[0]
			name := "c" + idx + "/v" + dgvd
			if n := str(vd, "Name"); n != "" {
				name += " " + n
			}
			a := RaidArray{Source: tool, Controller: ctrl, Name: name, Level: str(vd, "TYPE"),
				Raw: str(vd, "State"), Size: str(vd, "Size")}
			a.State = storcliVDState(a.Raw)
			for _, pd := range pds {
				if str(pd, "DG") != dg {
					continue
				}
				m := RaidMember{Name: str(pd, "EID:Slt"), Raw: str(pd, "State"), Model: str(pd, "Model"),
					Size: str(pd, "Size")}
				m.State = storcliPDState(m.Raw)
				if m.State == "rebuilding" && a.State != "failed" {
					a.State = "rebuilding"
				}
				a.Members = append(a.Members, m)
			}
			out = append(out, a)
		}
		// Ausgefallene Platten ohne Verbund (UBad) gehören auch gemeldet.
		for _, pd := range pds {
			st := storcliPDState(str(pd, "State"))
			if st == "failed" && (str(pd, "DG") == "" || str(pd, "DG") == "-") {
				out = append(out, RaidArray{Source: tool, Controller: ctrl, Name: "c" + idx + " Platte " + str(pd, "EID:Slt"),
					Level: "Platte", State: "failed", Raw: str(pd, "State"), Size: str(pd, "Size"),
					Note: "Platte ohne Verbund als defekt gemeldet (" + str(pd, "Model") + ")"})
			}
		}
	}
	return out, ""
}

// --- MegaCli (Text) -------------------------------------------------------------------

var megaAdapterRe = regexp.MustCompile(`^Adapter\s+(\d+)`)

// ParseMegacli wertet "MegaCli64 -LDInfo -Lall -aALL -NoLog" aus.
func ParseMegacli(text string) []RaidArray {
	var out []RaidArray
	var cur *RaidArray
	adapter := "0"
	for _, line := range strings.Split(text, "\n") {
		t := strings.TrimSpace(line)
		if m := megaAdapterRe.FindStringSubmatch(t); m != nil {
			adapter = m[1]
			continue
		}
		if strings.HasPrefix(t, "Virtual Drive:") || strings.HasPrefix(t, "Virtual Disk:") {
			if cur != nil {
				out = append(out, *cur)
			}
			id := strings.Fields(strings.SplitN(t, ":", 2)[1])
			n := "?"
			if len(id) > 0 {
				n = id[0]
			}
			cur = &RaidArray{Source: "megacli", Name: "a" + adapter + "/v" + n, State: "unknown"}
			continue
		}
		if cur == nil || !strings.Contains(t, ":") {
			continue
		}
		kv := strings.SplitN(t, ":", 2)
		k, v := strings.TrimSpace(kv[0]), strings.TrimSpace(kv[1])
		switch k {
		case "Name":
			if v != "" {
				cur.Name += " " + v
			}
		case "RAID Level":
			if m := regexp.MustCompile(`Primary-(\d+)`).FindStringSubmatch(v); m != nil {
				cur.Level = "RAID" + m[1]
			} else {
				cur.Level = v
			}
		case "Size":
			cur.Size = v
		case "State":
			cur.Raw = v
			cur.State = storcliVDState(v)
		}
	}
	if cur != nil {
		out = append(out, *cur)
	}
	return out
}

// --- HPE ssacli (Text) ------------------------------------------------------------

var (
	ssaCtrlRe  = regexp.MustCompile(`^(.*?)\s+in\s+Slot\s+(\S+)`)
	ssaLDRe    = regexp.MustCompile(`^logicaldrive\s+(\S+)\s+\((.*)\)$`)
	ssaPDRe    = regexp.MustCompile(`^physicaldrive\s+(\S+)\s+\((.*)\)$`)
	ssaArrayRe = regexp.MustCompile(`^(Array\s+\S+|unassigned|HBA Drives)`)
	ssaPctRe   = regexp.MustCompile(`(\d+(?:\.\d+)?)%\s+complete`)
)

func ssaLDState(s string) string {
	l := strings.ToLower(s)
	switch {
	case l == "ok":
		return "ok"
	case strings.Contains(l, "recovering") || strings.Contains(l, "rebuild"):
		return "rebuilding"
	case strings.Contains(l, "interim recovery") || strings.Contains(l, "degraded"):
		return "degraded"
	case strings.Contains(l, "failed") || strings.Contains(l, "offline"):
		return "failed"
	case strings.Contains(l, "expanding") || strings.Contains(l, "transforming") || strings.Contains(l, "queued"):
		return "checking"
	}
	return "unknown"
}

func ssaPDState(s string) string {
	l := strings.ToLower(s)
	switch {
	case strings.Contains(l, "spare"):
		if strings.Contains(l, "failed") {
			return "failed"
		}
		return "spare"
	case l == "ok":
		return "ok"
	case strings.Contains(l, "rebuilding"):
		return "rebuilding"
	case strings.Contains(l, "predictive failure"):
		return "failed"
	case strings.Contains(l, "failed"):
		return "failed"
	}
	return "unknown"
}

// ParseSsacli wertet "ssacli ctrl all show config" aus.
func ParseSsacli(text string) []RaidArray {
	var out []RaidArray
	ctrl, slot := "", ""
	var block []*RaidArray // logische Laufwerke im aktuellen Array
	var pending []RaidMember
	closeBlock := func() {
		for _, a := range block {
			a.Members = append(a.Members, pending...)
			for _, m := range pending {
				if m.State == "failed" && a.State == "ok" {
					a.State = "degraded"
					a.Note = "Platte " + m.Name + ": " + m.Raw
				}
			}
			out = append(out, *a)
		}
		block, pending = nil, nil
	}
	for _, line := range strings.Split(text, "\n") {
		t := strings.TrimSpace(line)
		if t == "" {
			continue
		}
		if !strings.HasPrefix(line, " ") {
			if m := ssaCtrlRe.FindStringSubmatch(t); m != nil {
				closeBlock()
				ctrl, slot = strings.TrimSpace(m[1]), m[2]
			}
			continue
		}
		if ssaArrayRe.MatchString(t) {
			closeBlock()
			continue
		}
		if m := ssaLDRe.FindStringSubmatch(t); m != nil {
			parts := strings.Split(m[2], ",")
			a := &RaidArray{Source: "ssacli", Controller: ctrl, Name: "Slot " + slot + " LD " + m[1], State: "unknown"}
			if len(parts) >= 3 {
				a.Size = strings.TrimSpace(parts[0])
				a.Level = strings.TrimSpace(parts[1])
				a.Raw = strings.TrimSpace(strings.Join(parts[2:], ","))
				a.State = ssaLDState(a.Raw)
				if pm := ssaPctRe.FindStringSubmatch(a.Raw); pm != nil {
					p, _ := strconv.ParseFloat(pm[1], 64)
					a.Progress = &p
				}
			}
			block = append(block, a)
			continue
		}
		if m := ssaPDRe.FindStringSubmatch(t); m != nil {
			parts := strings.Split(m[2], ",")
			mem := RaidMember{Name: m[1], State: "unknown"}
			if len(parts) >= 4 {
				mem.Model = strings.TrimSpace(parts[1])
				mem.Size = strings.TrimSpace(parts[2])
				mem.Raw = strings.TrimSpace(strings.Join(parts[3:], ","))
				mem.State = ssaPDState(mem.Raw)
			}
			if len(block) == 0 {
				// Platte ohne logisches Laufwerk (unassigned): nur melden, wenn defekt.
				if mem.State == "failed" {
					out = append(out, RaidArray{Source: "ssacli", Controller: ctrl, Name: "Slot " + slot + " Platte " + mem.Name,
						Level: "Platte", State: "failed", Raw: mem.Raw, Size: mem.Size, Note: "Platte ohne Verbund als defekt gemeldet"})
				}
				continue
			}
			pending = append(pending, mem)
		}
	}
	closeBlock()
	return out
}

// --- Adaptec / Microchip arcconf (Text) ---------------------------------------------

var arcCtrlRe = regexp.MustCompile(`^@@CONTROLLER\s+(\d+)`)

// ParseArcconf wertet "arcconf GETCONFIG <n> LD" aus; mehrere Controller
// stehen hintereinander, jeweils mit einer Zeile "@@CONTROLLER n" davor.
func ParseArcconf(text string) []RaidArray {
	var out []RaidArray
	var cur *RaidArray
	ctrl := "1"
	flush := func() {
		if cur != nil {
			out = append(out, *cur)
			cur = nil
		}
	}
	for _, line := range strings.Split(text, "\n") {
		t := strings.TrimSpace(line)
		if m := arcCtrlRe.FindStringSubmatch(t); m != nil {
			flush()
			ctrl = m[1]
			continue
		}
		if strings.HasPrefix(t, "Logical Device number") || strings.HasPrefix(t, "Logical device number") {
			flush()
			n := strings.TrimSpace(t[len("Logical Device number"):])
			cur = &RaidArray{Source: "arcconf", Name: "c" + ctrl + "/ld" + n, State: "unknown"}
			continue
		}
		if cur == nil || !strings.Contains(t, ":") {
			continue
		}
		kv := strings.SplitN(t, ":", 2)
		k, v := strings.TrimSpace(kv[0]), strings.TrimSpace(kv[1])
		switch k {
		case "Logical Device name", "Logical device name":
			if v != "" {
				cur.Name += " " + v
			}
		case "RAID level", "RAID Level":
			cur.Level = "RAID " + v
		case "Size":
			cur.Size = v
		case "Status of Logical Device", "Status of logical device":
			cur.Raw = v
			l := strings.ToLower(v)
			switch {
			case l == "optimal":
				cur.State = "ok"
			case strings.Contains(l, "rebuild"):
				cur.State = "rebuilding"
			case strings.Contains(l, "degraded") || strings.Contains(l, "suboptimal") || strings.Contains(l, "impacted"):
				cur.State = "degraded"
			case strings.Contains(l, "fail") || strings.Contains(l, "offline"):
				cur.State = "failed"
			}
		}
	}
	flush()
	return out
}

// --- Dell OpenManage omreport (Text) ------------------------------------------------

// ParseOmreport wertet "omreport storage vdisk" aus.
func ParseOmreport(text string) []RaidArray {
	var out []RaidArray
	var cur *RaidArray
	ctrl := ""
	flush := func() {
		if cur != nil {
			out = append(out, *cur)
			cur = nil
		}
	}
	for _, line := range strings.Split(text, "\n") {
		t := strings.TrimSpace(line)
		if strings.HasPrefix(t, "Controller ") && !strings.Contains(t, ":") {
			flush()
			ctrl = strings.TrimSpace(strings.TrimPrefix(t, "Controller "))
			continue
		}
		if !strings.Contains(t, ":") {
			continue
		}
		kv := strings.SplitN(t, ":", 2)
		k, v := strings.TrimSpace(kv[0]), strings.TrimSpace(kv[1])
		if k == "ID" {
			flush()
			cur = &RaidArray{Source: "omreport", Controller: ctrl, Name: "vdisk " + v, State: "unknown"}
			continue
		}
		if cur == nil {
			continue
		}
		switch k {
		case "Name":
			if v != "" {
				cur.Name += " " + v
			}
		case "Layout":
			cur.Level = v
		case "Size":
			cur.Size = strings.TrimSpace(strings.SplitN(v, "(", 2)[0])
		case "State":
			cur.Raw = v
			l := strings.ToLower(v)
			switch {
			case l == "ready" || l == "online":
				cur.State = worseRaid("ok", cur.State)
				if cur.State == "unknown" {
					cur.State = "ok"
				}
			case strings.Contains(l, "rebuild") || strings.Contains(l, "reconstruct"):
				cur.State = "rebuilding"
			case strings.Contains(l, "degraded"):
				cur.State = "degraded"
			case strings.Contains(l, "fail") || strings.Contains(l, "offline"):
				cur.State = "failed"
			case strings.Contains(l, "background") || strings.Contains(l, "resync"):
				cur.State = "checking"
			}
		case "Status":
			l := strings.ToLower(v)
			if l == "critical" && cur.State != "failed" {
				cur.State = worseRaid(cur.State, "degraded")
			}
		}
	}
	flush()
	return out
}

// --- Windows: Spiegel über die Datenträgerverwaltung (diskpart) ----------------------

// ParseDiskpartVolumes wertet "list volume" von diskpart aus (englisch oder
// deutsch). Gemeldet werden nur gespiegelte und RAID-5-Volumes.
func ParseDiskpartVolumes(text string) []RaidArray {
	lines := strings.Split(strings.ReplaceAll(text, "\r", ""), "\n")
	var cols [][2]int
	var out []RaidArray
	for i, line := range lines {
		t := strings.TrimSpace(line)
		if cols == nil {
			if strings.HasPrefix(t, "---") && i > 0 {
				// Spaltengrenzen aus der Strichzeile
				start := -1
				for j, ch := range line + " " {
					if ch == '-' && start < 0 {
						start = j
					} else if ch != '-' && start >= 0 {
						cols = append(cols, [2]int{start, j})
						start = -1
					}
				}
			}
			continue
		}
		if t == "" || len(cols) < 7 {
			continue
		}
		cell := func(k int) string {
			a, b := cols[k][0], cols[k][1]
			if k == len(cols)-1 {
				b = len(line)
			}
			if a >= len(line) {
				return ""
			}
			if b > len(line) {
				b = len(line)
			}
			return strings.TrimSpace(line[a:b])
		}
		typ, status := cell(4), cell(6)
		lt := strings.ToLower(typ)
		level := ""
		switch {
		case strings.Contains(lt, "mirror") || strings.Contains(lt, "spiegel"):
			level = "Spiegel"
		case strings.Contains(lt, "raid"):
			level = "RAID-5"
		default:
			continue
		}
		name := strings.TrimSpace(cell(0))
		if ltr := cell(1); ltr != "" {
			name += " (" + ltr + ":)"
		}
		if lbl := cell(2); lbl != "" {
			name += " " + lbl
		}
		a := RaidArray{Source: "dynamic_disk", Name: name, Level: level, Raw: status, Size: cell(5)}
		ls := strings.ToLower(status)
		switch {
		case ls == "healthy" || strings.HasPrefix(ls, "fehlerfr") || strings.HasPrefix(ls, "intakt"):
			a.State = "ok"
		case strings.Contains(ls, "rebuild") || strings.Contains(ls, "resynch") || strings.Contains(ls, "synchron") || strings.Contains(ls, "neu"):
			a.State = "rebuilding"
		case ls == "failed" || ls == "fehlerhaft" || strings.Contains(ls, "ausgefallen"):
			a.State = "failed"
		default:
			a.State = "degraded" // Failed Rd, At Risk, Redundanzfehler, Gefährdet …
		}
		out = append(out, a)
	}
	return out
}

// --- Windows: Speicherplätze (Storage Spaces) -----------------------------------------

type winRaidOut struct {
	VirtualDisks []struct {
		Name       string   `json:"name"`
		Resiliency string   `json:"resiliency"`
		Health     string   `json:"health"`
		Op         []string `json:"op"`
		Size       float64  `json:"size"`
		Pool       string   `json:"pool"`
		Disks      []struct {
			Name   string   `json:"name"`
			Serial string   `json:"serial"`
			Health string   `json:"health"`
			Op     []string `json:"op"`
			Usage  string   `json:"usage"`
			Size   float64  `json:"size"`
		} `json:"disks"`
	} `json:"vdisks"`
	Jobs []struct {
		Name    string  `json:"name"`
		Percent float64 `json:"percent"`
		State   string  `json:"state"`
	} `json:"jobs"`
	Controllers []string `json:"controllers"`
	Dynamic     int      `json:"dynamic"`
}

// ParseStorageSpaces wertet die JSON-Ausgabe des PowerShell-Teils aus.
func ParseStorageSpaces(text string) (arrays []RaidArray, controllers []string, dynamic int, err error) {
	var o winRaidOut
	if err = json.Unmarshal([]byte(strings.TrimSpace(text)), &o); err != nil {
		return
	}
	running := map[string]float64{}
	for _, j := range o.Jobs {
		if !strings.EqualFold(j.State, "Completed") {
			running[j.Name] = j.Percent
		}
	}
	for _, v := range o.VirtualDisks {
		a := RaidArray{Source: "storage_spaces", Name: v.Name, Level: v.Resiliency,
			Raw: strings.TrimSpace(v.Health + " " + strings.Join(v.Op, ", ")), Size: humanBytes(v.Size)}
		if v.Pool != "" {
			a.Controller = "Pool " + v.Pool
		}
		op := strings.ToLower(strings.Join(normOps(v.Op), ","))
		h := normHealth(v.Health)
		switch {
		case strings.Contains(op, "detached") || strings.Contains(op, "lost communication") || h == "unhealthy":
			a.State = "failed"
		case strings.Contains(op, "in service"):
			a.State = "rebuilding"
		case strings.Contains(op, "degraded") || strings.Contains(op, "incomplete") || strings.Contains(op, "no redundancy") || h == "warning":
			a.State = "degraded"
		case h == "healthy":
			a.State = "ok"
		default:
			a.State = "unknown"
		}
		if a.State == "degraded" || a.State == "rebuilding" {
			for n, p := range running {
				if strings.Contains(strings.ToLower(n), "repair") || strings.Contains(strings.ToLower(n), "regenerat") {
					pp := p
					a.Progress = &pp
					a.State = "rebuilding"
					break
				}
			}
		}
		for _, d := range v.Disks {
			m := RaidMember{Name: d.Name, Raw: strings.TrimSpace(d.Health + " " + strings.Join(d.Op, ", ")),
				Size: humanBytes(d.Size), Model: d.Serial}
			dh := normHealth(d.Health)
			switch {
			case strings.EqualFold(d.Usage, "Hot Spare"):
				m.State = "spare"
			case dh == "healthy":
				m.State = "ok"
			case dh == "warning":
				m.State = "unknown"
				m.Note = "Warnung"
			case dh == "unhealthy":
				m.State = "failed"
			default:
				m.State = "unknown"
			}
			if m.Model != "" {
				m.Model = "S/N " + m.Model
			}
			a.Members = append(a.Members, m)
		}
		arrays = append(arrays, a)
	}
	return arrays, o.Controllers, o.Dynamic, nil
}

// normHealth: HealthStatus kommt je nach PowerShell als Name oder Zahl.
func normHealth(s string) string {
	switch strings.ToLower(strings.TrimSpace(s)) {
	case "0", "healthy":
		return "healthy"
	case "1", "warning":
		return "warning"
	case "2", "unhealthy":
		return "unhealthy"
	}
	return strings.ToLower(strings.TrimSpace(s))
}

// normOps: OperationalStatus als Name oder Zahl.
func normOps(ops []string) []string {
	names := map[string]string{"2": "ok", "3": "degraded", "6": "error", "10": "stopped", "11": "in service",
		"13": "lost communication", "15": "dormant", "53250": "detached", "53251": "incomplete"}
	out := make([]string, 0, len(ops))
	for _, o := range ops {
		if n, ok := names[strings.TrimSpace(o)]; ok {
			out = append(out, n)
		} else {
			out = append(out, o)
		}
	}
	return out
}

// --- Controller ohne Werkzeug ----------------------------------------------------------

// raidControllerHint ordnet einen Controller-Namen (Windows) bzw. Treiber
// (Linux) dem passenden Werkzeug zu. "" = kein Hardware-RAID, das wir kennen.
func raidControllerHint(name string) (tool string, known bool) {
	l := strings.ToLower(name)
	switch {
	case strings.Contains(l, "perc") || strings.Contains(l, "dell"):
		return "perccli (Dell PERC)", true
	case strings.Contains(l, "megaraid") || strings.Contains(l, "lsi") || strings.Contains(l, "avago") ||
		strings.Contains(l, "broadcom") || strings.Contains(l, "megaraid_sas") || strings.Contains(l, "servraid") ||
		strings.Contains(l, "serveraid"):
		return "storcli (Broadcom/LSI MegaRAID)", true
	case strings.Contains(l, "smart array") || strings.Contains(l, "hpsa") || strings.Contains(l, "hpe") ||
		strings.Contains(l, "cciss") || strings.Contains(l, "smartpqi") || strings.Contains(l, "smartraid"):
		return "ssacli (HPE Smart Array) bzw. arcconf (Microchip SmartRAID)", true
	case strings.Contains(l, "adaptec") || strings.Contains(l, "aacraid") || strings.Contains(l, "microsemi") ||
		strings.Contains(l, "microchip"):
		return "arcconf (Adaptec/Microchip)", true
	case strings.Contains(l, "areca") || strings.Contains(l, "arcmsr"):
		return "Areca-CLI (wird noch nicht ausgewertet)", true
	case strings.Contains(l, "3ware") || strings.Contains(l, "3w-"):
		return "tw_cli (3ware, wird noch nicht ausgewertet)", true
	}
	return "", false
}

// coveredBy: hat ein Werkzeug den Controller schon gelesen?
func coveredBy(hint string, sources []string) bool {
	for _, s := range sources {
		switch s {
		case "storcli", "perccli", "megacli", "omreport":
			if strings.Contains(hint, "storcli") || strings.Contains(hint, "perccli") {
				return true
			}
		case "ssacli":
			if strings.Contains(hint, "ssacli") {
				return true
			}
		case "arcconf":
			if strings.Contains(hint, "arcconf") {
				return true
			}
		}
	}
	return false
}

// --- Hilfen ------------------------------------------------------------------------

func humanBytes(b float64) string {
	if b <= 0 {
		return ""
	}
	units := []string{"B", "KB", "MB", "GB", "TB", "PB"}
	i := 0
	for b >= 1024 && i < len(units)-1 {
		b /= 1024
		i++
	}
	if b >= 100 || i == 0 {
		return strconv.FormatFloat(b, 'f', 0, 64) + " " + units[i]
	}
	return strconv.FormatFloat(b, 'f', 1, 64) + " " + units[i]
}

// --- Hersteller-Werkzeuge direkt aufrufen -------------------------------------------

var arcCountRe = regexp.MustCompile(`Controllers found:\s*(\d+)`)

// findTool sucht ein Werkzeug: absolute Pfade direkt, sonst im PATH.
func findTool(names []string) string {
	for _, n := range names {
		if filepath.IsAbs(n) {
			if st, err := os.Stat(n); err == nil && !st.IsDir() {
				return n
			}
			continue
		}
		if p, err := exec.LookPath(n); err == nil {
			return p
		}
	}
	return ""
}

// runVendorTools ruft die gefundenen Hersteller-Werkzeuge auf (nur lesend)
// und liefert ihre Ausgaben unter denselben Schlüsseln wie das Hilfsskript.
func runVendorTools(cands map[string][]string) map[string]string {
	out := map[string]string{}
	const long = 90 * time.Second
	for key, names := range cands {
		p := findTool(names)
		if p == "" {
			continue
		}
		var o string
		switch key {
		case "storcli", "perccli":
			o, _ = runTool(long, p, "/call", "show", "J")
		case "megacli":
			o, _ = runTool(long, p, "-LDInfo", "-Lall", "-aALL", "-NoLog")
		case "omreport":
			o, _ = runTool(long, p, "storage", "vdisk")
		case "ssacli":
			o, _ = runTool(long, p, "ctrl", "all", "show", "config")
		case "arcconf":
			list, _ := runTool(long, p, "LIST")
			n := 0
			if m := arcCountRe.FindStringSubmatch(list); m != nil {
				n, _ = strconv.Atoi(m[1])
			}
			var b strings.Builder
			for i := 1; i <= n && i <= 8; i++ {
				ld, _ := runTool(long, p, "GETCONFIG", strconv.Itoa(i), "LD")
				b.WriteString("@@CONTROLLER " + strconv.Itoa(i) + "\n" + ld + "\n")
			}
			o = b.String()
		}
		if strings.TrimSpace(o) != "" {
			out[key] = o
		}
	}
	return out
}
