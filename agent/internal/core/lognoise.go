// ---------------------------------------------------------------------------
// Datei:        lognoise.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.25.07.03.46
//
// Beschreibung: Rauschfilter für den Log-Versand (logship.go): bekannte
//               Routine-Zeilen — Cron-Aufrufe, Sitzungen auf/zu, Zwischen-
//               schritte von systemd, virtuelle Netzwerkkarten, Netzwerk-
//               anmeldungen unter Windows — gehen gar nicht erst über die
//               Leitung. Warnungen und Fehler bleiben, wenn eine Regel sie
//               nicht ausdrücklich nennt.
//
//               Die Regeln stehen in lognoise.json, einer Kopie von
//               server/backend/app/lognoise.json (scripts/lognoise.sh sync).
//               Das Backend prüft mit denselben Regeln in Python
//               (app/lognoise.py) — beide müssen gleich entscheiden, darum
//               prüfen die Tests beider Seiten dieselben Beispielzeilen.
//
//               Stufe und Ausnahmen gibt der Server beim Check-in vor
//               (LogSettings.Noise). Ein älterer Server kennt den Filter nicht
//               — dann schickt der Agent alles wie bisher.
// ---------------------------------------------------------------------------

package core

import (
	_ "embed"
	"encoding/json"
	"maps"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
)

//go:embed lognoise.json
var noiseRulesJSON []byte

// NoiseSettings ist der Rauschfilter, wie ihn der Server eingestellt hat.
type NoiseSettings struct {
	Mode string   `json:"mode"` // standard, strict, off
	Keep []string `json:"keep"` // Regeln, deren Zeilen trotzdem ankommen sollen
}

const (
	noiseTextMax    = 2000 // Rauschen erkennt man am Anfang der Meldung
	noiseMaxSources = 5000
)

// noiseRule ist eine Regel aus lognoise.json.
type noiseRule struct {
	ID            string           `json:"id"`
	Action        string           `json:"action"` // leer = weglassen, "info" = gilt nur noch als Info
	Levels        string           `json:"levels"` // leer = Debug bis Hinweis, "any", "debug"
	Contains      []string         `json:"contains"`
	Message       string           `json:"message"`
	Except        string           `json:"except"`
	UptimeMax     *int64           `json:"uptime_max"`
	Programs      []string         `json:"programs"`
	Source        string           `json:"source"`
	Channel       string           `json:"channel"`
	ChannelExcept string           `json:"channel_except"`
	Providers     map[string][]int `json:"providers"`
	Events        []int            `json:"events"`
	EventsExcept  []int            `json:"events_except"`

	message, except, source, channel, channelExcept, trouble *regexp.Regexp
}

func (r *noiseRule) drops() bool { return r.Action != "info" }

func (r *noiseRule) compile(trouble *regexp.Regexp) error {
	for _, f := range []struct {
		pattern string
		into    **regexp.Regexp
	}{{r.Message, &r.message}, {r.Except, &r.except}, {r.Source, &r.source},
		{r.Channel, &r.channel}, {r.ChannelExcept, &r.channelExcept}} {
		if f.pattern == "" {
			continue
		}
		re, err := regexp.Compile(f.pattern)
		if err != nil {
			return err
		}
		*f.into = re
	}
	if len(r.Programs) > 0 && r.message == nil {
		r.trouble = trouble // Regel für ein ganzes Programm: nie für Zeilen, die nach einem Problem klingen
	}
	return nil
}

func (r *noiseRule) forProgram(program, source string) bool {
	if !slices.ContainsFunc(r.Programs, func(name string) bool {
		prefix, wild := strings.CutSuffix(name, "*")
		return name == program || (wild && strings.HasPrefix(program, prefix))
	}) {
		return false
	}
	return r.source == nil || r.source.MatchString(source)
}

// forChannel sagt, ob die Regel für diesen Kanal und Anbieter gilt — und wenn
// ja, für welche Ereignisse (nil = alle).
func (r *noiseRule) forChannel(channel, provider string) (events []int, ok bool) {
	if r.channel == nil || !r.channel.MatchString(channel) ||
		(r.channelExcept != nil && r.channelExcept.MatchString(channel)) {
		return nil, false
	}
	if len(r.Providers) == 0 {
		return r.Events, true
	}
	if ids, ok := r.Providers[provider]; ok {
		return ids, true
	}
	for name, ids := range r.Providers {
		if prefix, wild := strings.CutSuffix(name, "*"); wild && strings.HasPrefix(provider, prefix) {
			return ids, true
		}
	}
	return nil, false
}

func (r *noiseRule) hits(text string, uptime int64) bool {
	if r.UptimeMax != nil && (uptime < 0 || uptime > *r.UptimeMax) {
		return false
	}
	if len(r.Contains) > 0 && !slices.ContainsFunc(r.Contains, func(part string) bool { return strings.Contains(text, part) }) {
		return false
	}
	if r.message != nil {
		if !r.message.MatchString(text) {
			return false
		}
	} else if r.trouble != nil && r.trouble.MatchString(text) {
		return false
	}
	return r.except == nil || !r.except.MatchString(text)
}

// noiseStrict steht für alles Übrige unterhalb von Warnung in der strengen Stufe.
var noiseStrict = &noiseRule{ID: "strict"}

// noiseCandidate ist eine Regel, die für eine Quelle infrage kommt.
type noiseCandidate struct {
	rule   *noiseRule
	events []int
}

type noiseCandidates struct {
	noise, important []noiseCandidate
	anyLevel, kernel bool
}

// noiseLine ist eine Zeile, wie der Filter sie braucht.
type noiseLine struct {
	source  string // Einheit/Programm bzw. Kanal/Anbieter
	prio    int    // Syslog-Schweregrad, 0 = Notfall … 7 = Debug
	message string
	event   int   // Windows-Ereignisnummer
	uptime  int64 // Sekunden seit dem Hochfahren, -1 = unbekannt
}

// noiseFilter prüft Zeilen gegen die Regeln. Welche für eine Quelle infrage
// kommen, steht nach der ersten Zeile fest (known).
type noiseFilter struct {
	windows   bool // Ereignisprotokoll statt Journal
	rules     []*noiseRule
	important []*noiseRule
	known     map[string]*noiseCandidates
	mode      string
	keep      []string
}

// newNoiseFilter lädt die Regeln für Windows bzw. für Journal und Syslog. Die
// jeweils anderen bleiben unübersetzt — das spart Speicher.
func newNoiseFilter(windows bool) (*noiseFilter, error) {
	var doc struct {
		Trouble   string       `json:"trouble"`
		Rules     []*noiseRule `json:"rules"`
		Important []*noiseRule `json:"important"`
	}
	if err := json.Unmarshal(noiseRulesJSON, &doc); err != nil {
		return nil, err
	}
	trouble, err := regexp.Compile(doc.Trouble)
	if err != nil {
		return nil, err
	}
	f := &noiseFilter{windows: windows, known: map[string]*noiseCandidates{}, mode: "off"}
	pick := func(all []*noiseRule, trouble *regexp.Regexp) (own []*noiseRule, err error) {
		for _, r := range all {
			if (r.Channel != "") != windows {
				continue
			}
			if err := r.compile(trouble); err != nil {
				return nil, err
			}
			own = append(own, r)
		}
		return own, nil
	}
	if f.rules, err = pick(doc.Rules, trouble); err != nil {
		return nil, err
	}
	f.important, err = pick(doc.Important, nil)
	return f, err
}

// configure übernimmt die Einstellung des Servers. nil: älterer Server ohne Filter.
func (f *noiseFilter) configure(s *NoiseSettings) {
	if s == nil {
		f.mode = "off"
		return
	}
	f.mode, f.keep = s.Mode, s.Keep
	if f.mode != "off" && f.mode != "strict" {
		f.mode = "standard"
	}
}

func (f *noiseFilter) candidates(source string) *noiseCandidates {
	if c, ok := f.known[source]; ok {
		return c
	}
	low := strings.ToLower(source)
	head, last := "", low
	if i := strings.LastIndexByte(low, '/'); i >= 0 {
		head, last = low[:i], low[i+1:]
	}
	pick := func(rules []*noiseRule) (found []noiseCandidate) {
		for _, r := range rules {
			if f.windows {
				if events, ok := r.forChannel(head, last); ok {
					found = append(found, noiseCandidate{r, events})
				}
			} else if r.forProgram(last, low) {
				found = append(found, noiseCandidate{r, nil})
			}
		}
		return found
	}
	c := &noiseCandidates{noise: pick(f.rules), important: pick(f.important), kernel: last == "kernel"}
	c.anyLevel = slices.ContainsFunc(c.noise, func(n noiseCandidate) bool { return n.rule.Levels == "any" })
	if len(f.known) >= noiseMaxSources { // Programme mit ständig neuen Namen
		clear(f.known)
	}
	f.known[source] = c
	return c
}

var kernelClock = regexp.MustCompile(`^\[\s*(\d+)\.\d+\]\s*`)

// check liefert die Regel, die diese Zeile trifft — oder nil: ganz normal
// weiterreichen. Bei drops() fällt die Zeile weg, sonst gilt sie nur noch als
// Info.
func (f *noiseFilter) check(l noiseLine) *noiseRule {
	if f == nil || f.mode == "off" {
		return nil
	}
	c := f.candidates(l.source)
	low := l.prio >= 5
	if !low && !c.anyLevel {
		return nil
	}
	text := clip(l.message, noiseTextMax)
	if c.kernel && strings.HasPrefix(text, "[") {
		if m := kernelClock.FindStringSubmatch(text); m != nil {
			text = text[len(m[0]):]
			if l.uptime < 0 {
				l.uptime, _ = strconv.ParseInt(m[1], 10, 64)
			}
		}
	}
	fits := func(n noiseCandidate) bool {
		return (len(n.events) == 0 || slices.Contains(n.events, l.event)) && !slices.Contains(n.rule.EventsExcept, l.event)
	}
	var found *noiseRule
	for _, n := range c.noise {
		if n.rule.Levels != "any" && (!low || (n.rule.Levels == "debug" && l.prio < 7)) {
			continue
		}
		if !fits(n) || !n.rule.hits(text, l.uptime) {
			continue
		}
		if slices.Contains(f.keep, n.rule.ID) {
			return nil
		}
		if n.rule.drops() {
			return n.rule
		}
		if l.prio < 6 { // sonst ist es schon Info: nichts zu tun
			found = n.rule
		}
		break
	}
	if f.mode == "strict" && (low || found != nil) {
		for _, n := range c.important {
			if fits(n) && n.rule.hits(text, l.uptime) {
				return found
			}
		}
		return noiseStrict
	}
	return found
}

// noiseCounter zählt, was der Filter weggelassen hat, bis der nächste Check-in
// es dem Server gemeldet hat.
type noiseCounter struct {
	mu    sync.Mutex
	lines map[string]int
}

func (c *noiseCounter) add(lines map[string]int) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.lines == nil {
		c.lines = map[string]int{}
	}
	for rule, n := range lines {
		c.lines[rule] += n
	}
}

// pending liefert den Stand für den Check-in (nil = nichts zu melden).
func (c *noiseCounter) pending() map[string]int {
	c.mu.Lock()
	defer c.mu.Unlock()
	if len(c.lines) == 0 {
		return nil
	}
	return maps.Clone(c.lines)
}

// reported zieht ab, was beim Server angekommen ist.
func (c *noiseCounter) reported(sent map[string]int) {
	c.mu.Lock()
	defer c.mu.Unlock()
	for rule, n := range sent {
		if c.lines[rule] -= n; c.lines[rule] <= 0 {
			delete(c.lines, rule)
		}
	}
}
