// ---------------------------------------------------------------------------
// Datei:        keeper.go
// Projekt:      RIMPERIO — Agent
// Paket:        family
// Autor:        Phydran6
// Version:      2026.12.25.20.00.00
//
// Beschreibung: Kindersicherung: Plan merken, Zeit zählen, warnen, sperren.
//               Gesperrt heißt: Der Bildschirm wird gesperrt bzw. die Sitzung
//               getrennt — Programme und Ungespeichertes bleiben, wie sie sind.
//               Meldet sich das Kind wieder an, folgt die nächste Sperre nach
//               ein paar Sekunden.
// ---------------------------------------------------------------------------

package family

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"time"
)

const (
	tick     = 5 * time.Second
	keepDays = 8
	grace    = 15 * time.Second // so lange bleibt nach dem Hinweis Zeit
	namesTTL = time.Hour
)

// User ist der Plan für ein Benutzerkonto, so wie ihn der Server schickt.
type User struct {
	User    string         `json:"user"`
	Name    string         `json:"name"`
	Plan    Plan           `json:"plan"`
	Other   int            `json:"other"` // heute schon auf anderen Geräten verbraucht
	Blocked []string       `json:"blocked"`
	Limits  map[string]int `json:"limits"`
}

type Orders struct {
	Users []User `json:"users"`
}

// Usage: Minuten eines Benutzers an einem Tag.
type Usage struct {
	User    string         `json:"user"`
	Day     string         `json:"day"`
	Minutes int            `json:"minutes"`
	Apps    map[string]int `json:"apps,omitempty"`
}

type Report struct {
	Users  []string          `json:"users,omitempty"` // Konten auf diesem Rechner, zum Auswählen
	Usage  []Usage           `json:"usage,omitempty"`
	Errors map[string]string `json:"errors,omitempty"`
}

// Session ist eine angemeldete Sitzung. Active: Jemand sitzt davor, der
// Bildschirm ist nicht gesperrt.
type Session struct {
	ID     string
	User   string
	Active bool
}

type Process struct {
	PID  int32
	Name string
}

// System ist alles, was vom Betriebssystem abhängt.
type System interface {
	Sessions() ([]Session, error)
	Accounts() []string
	Processes(user string) []Process
	Kill(user string, p Process) error
	Notify(s Session, title, text string)
	// Lock sperrt die Sitzung. tries zählt, wie oft das hintereinander nötig war.
	Lock(s Session, tries int) error
}

type count struct {
	Seconds float64            `json:"s"`
	Apps    map[string]float64 `json:"apps,omitempty"`
}

type disk struct {
	Orders Orders                       `json:"orders"`
	Use    map[string]map[string]*count `json:"use"` // Benutzer → Tag → Zeit
}

type Keeper struct {
	sys  System
	path string
	log  func(string, ...any)
	wake chan struct{}

	mu       sync.Mutex
	state    disk
	errors   map[string]string
	lastStep time.Time
	saved    time.Time
	names    []string
	namesAt  time.Time
	warned   map[string]int
	told     map[string]time.Time // Sitzung → Hinweis auf die Sperre
	tries    map[string]int       // Sitzung → vergebliche Sperren hintereinander
	quick    map[string]bool      // Sitzung war in dieser Sperrzeit schon gesperrt
	verdicts map[string]string
}

// New lädt den letzten Plan. Fehlt die Datei oder ist sie kaputt, beginnt es leer.
func New(dir string, log func(string, ...any)) *Keeper { return newKeeper(system(), dir, log) }

func newKeeper(sys System, dir string, log func(string, ...any)) *Keeper {
	k := &Keeper{sys: sys, path: filepath.Join(dir, "family.json"), log: log, wake: make(chan struct{}, 1), errors: map[string]string{},
		warned: map[string]int{}, told: map[string]time.Time{}, tries: map[string]int{}, quick: map[string]bool{}, verdicts: map[string]string{}}
	if data, err := os.ReadFile(k.path); err == nil {
		if json.Unmarshal(data, &k.state) != nil {
			k.state = disk{}
		}
	}
	if k.state.Use == nil {
		k.state.Use = map[string]map[string]*count{}
	}
	return k
}

// Set übernimmt den Plan vom Server. nil heißt: Der Server sagt nichts dazu
// (älterer Server oder Störung) — dann gilt der letzte weiter.
func (k *Keeper) Set(o *Orders) {
	if o == nil {
		return
	}
	k.mu.Lock()
	before, _ := json.Marshal(k.state.Orders)
	after, _ := json.Marshal(o)
	changed := string(before) != string(after)
	if changed {
		k.state.Orders = *o
		k.save()
	}
	k.mu.Unlock()
	if changed {
		k.log("Kindersicherung: neuer Plan für %d Benutzer.", len(o.Users))
		select {
		case k.wake <- struct{}{}:
		default:
		}
	}
}

func (k *Keeper) save() {
	data, err := json.Marshal(k.state)
	if err == nil {
		tmp := k.path + ".neu"
		if err = os.WriteFile(tmp, data, 0o600); err == nil {
			err = os.Rename(tmp, k.path)
		}
	}
	if err != nil {
		k.log("Kindersicherung: Stand nicht gespeichert: %v", err)
	}
	k.saved = time.Now()
}

// Run läuft, bis stop schließt. news wird gerufen, wenn der Server bald etwas
// erfahren sollte (gesperrt, freigegeben, wieder fünf Minuten verbraucht).
func (k *Keeper) Run(stop <-chan struct{}, news func()) {
	timer := time.NewTicker(tick)
	defer timer.Stop()
	for {
		if k.step(time.Now()) {
			go news()
		}
		select {
		case <-stop:
			k.mu.Lock()
			k.save()
			k.mu.Unlock()
			return
		case <-k.wake:
		case <-timer.C:
		}
	}
}

func key(user string) string { return strings.ToLower(user) }

func today(p Plan, now time.Time) string {
	for _, d := range p.Days {
		if now.Unix() >= d.Start && now.Unix() < d.End {
			return d.Day
		}
	}
	return now.Format("2006-01-02")
}

func (k *Keeper) used(u User, now time.Time) int {
	day, sum := today(u.Plan, now), 0
	if c := k.state.Use[key(u.User)][day]; c != nil {
		sum = int(c.Seconds / 60)
	}
	if len(u.Plan.Days) > 0 && u.Plan.Days[0].Day == day {
		sum += u.Other
	}
	return sum
}

func (k *Keeper) step(now time.Time) (news bool) {
	k.mu.Lock()
	defer k.mu.Unlock()
	spent := now.Sub(k.lastStep)
	if k.lastStep.IsZero() || spent < 0 || spent > time.Minute {
		spent = 0 // gerade gestartet oder aufgewacht: Schlaf zählt nicht
	}
	k.lastStep = now
	if len(k.state.Orders.Users) == 0 {
		return false
	}
	sessions, err := k.sys.Sessions()
	for _, u := range k.state.Orders.Users {
		if err != nil {
			k.errors[u.User] = "Sitzungen nicht lesbar: " + err.Error()
			continue
		}
		delete(k.errors, u.User)
		if k.user(u, sessions, now, spent) {
			news = true
		}
	}
	if now.Sub(k.saved) > time.Minute {
		k.save()
	}
	return news
}

func (k *Keeper) user(u User, sessions []Session, now time.Time, spent time.Duration) (news bool) {
	var mine []Session
	active := false
	for _, s := range sessions {
		if key(s.User) == key(u.User) {
			mine = append(mine, s)
			active = active || s.Active
		}
	}
	before := k.used(u, now)
	v := Judge(u.Plan, now.Unix(), before)
	var procs []Process
	if active && !v.Blocked() {
		procs = k.sys.Processes(u.User)
		k.count(u, today(u.Plan, now), spent.Seconds(), procs)
		v = Judge(u.Plan, now.Unix(), k.used(u, now))
	}
	if state := v.Mode + v.Reason; k.verdicts[key(u.User)] != state {
		k.verdicts[key(u.User)] = state
		news = true
	}
	for _, s := range mine {
		if !v.Blocked() || !s.Active {
			delete(k.told, s.ID)
			delete(k.tries, s.ID)
			if !v.Blocked() {
				delete(k.quick, s.ID)
			}
			continue
		}
		if at, ok := k.told[s.ID]; !ok {
			k.told[s.ID] = now
			k.sys.Notify(s, Title(v), strings.TrimSpace(Hint(v, now)+" Der Bildschirm wird gleich gesperrt."))
		} else if now.Sub(at) >= grace || k.quick[s.ID] {
			k.quick[s.ID] = true
			k.tries[s.ID]++
			if err := k.sys.Lock(s, k.tries[s.ID]); err != nil {
				k.errors[u.User] = "Sperren hat nicht geklappt: " + err.Error()
			}
		}
	}
	if active && !v.Blocked() {
		k.warn(u, mine, v, now)
		k.programs(u, mine, procs, v, now)
	}
	return news || k.used(u, now)/5 != before/5
}

func (k *Keeper) count(u User, day string, seconds float64, procs []Process) {
	days := k.state.Use[key(u.User)]
	if days == nil {
		days = map[string]*count{}
		k.state.Use[key(u.User)] = days
	}
	c := days[day]
	if c == nil {
		c = &count{}
		days[day] = c
	}
	c.Seconds += seconds
	if c.Apps == nil {
		c.Apps = map[string]float64{}
	}
	seen := map[string]bool{}
	for _, p := range procs {
		if n := key(p.Name); !seen[n] {
			seen[n] = true
			c.Apps[n] += seconds
		}
	}
	if len(days) > keepDays {
		var names []string
		for d := range days {
			names = append(names, d)
		}
		slices.Sort(names)
		for _, d := range names[:len(names)-keepDays] {
			delete(days, d)
		}
	}
}

// warn: einmal bei zehn, fünf und einer Minute.
func (k *Keeper) warn(u User, mine []Session, v Verdict, now time.Time) {
	rest := -1
	if v.Until > 0 {
		rest = int((v.Until - now.Unix() + 59) / 60)
	}
	if v.Left != nil && (rest < 0 || *v.Left < rest) {
		rest = *v.Left
	}
	stage := 0
	for _, n := range []int{10, 5, 1} {
		if rest >= 0 && rest <= n {
			stage = n
		}
	}
	last := k.warned[key(u.User)]
	k.warned[key(u.User)] = stage
	if stage == 0 || last != 0 && stage >= last {
		return
	}
	text := fmt.Sprintf("Noch %d Minuten", rest)
	if rest == 1 {
		text = "Noch eine Minute"
	}
	for _, s := range mine {
		if s.Active {
			k.sys.Notify(s, text, "Bitte speichern. Danach wird der Bildschirm gesperrt.")
		}
	}
}

func same(rule, name string) bool {
	rule, name = key(rule), key(name)
	return strings.TrimSuffix(rule, ".exe") == strings.TrimSuffix(name, ".exe")
}

// programs beendet gesperrte Programme und solche, deren Zeit um ist.
func (k *Keeper) programs(u User, mine []Session, procs []Process, v Verdict, now time.Time) {
	c := k.state.Use[key(u.User)][today(u.Plan, now)]
	told := map[string]bool{}
	for _, p := range procs {
		why := ""
		for _, b := range u.Blocked {
			if same(b, p.Name) {
				why = "ist nicht erlaubt"
			}
		}
		for rule, limit := range u.Limits {
			if why == "" && v.Reason != "free" && c != nil && same(rule, p.Name) && c.Apps[key(p.Name)] >= float64(limit*60) {
				why = "hat für heute genug Zeit gehabt"
			}
		}
		if why == "" {
			continue
		}
		if err := k.sys.Kill(u.User, p); err != nil {
			k.errors[u.User] = p.Name + " lässt sich nicht beenden: " + err.Error()
			continue
		}
		if n := key(p.Name); !told[n] {
			told[n] = true
			for _, s := range mine {
				if s.Active {
					k.sys.Notify(s, "Programm beendet", p.Name+" "+why+".")
				}
			}
		}
	}
}

// Report ist der Teil „family“ im Check-in.
func (k *Keeper) Report() *Report {
	k.mu.Lock()
	defer k.mu.Unlock()
	out := &Report{Errors: map[string]string{}}
	if time.Since(k.namesAt) > namesTTL {
		k.names, k.namesAt = k.sys.Accounts(), time.Now()
	}
	out.Users = k.names
	for _, u := range k.state.Orders.Users {
		if e := k.errors[u.User]; e != "" {
			out.Errors[u.User] = e
		}
		for day, c := range k.state.Use[key(u.User)] {
			row := Usage{User: u.User, Day: day, Minutes: int(c.Seconds / 60), Apps: map[string]int{}}
			for name, s := range c.Apps {
				if s >= 60 {
					row.Apps[name] = int(s / 60)
				}
			}
			out.Usage = append(out.Usage, row)
		}
	}
	return out
}

func Title(v Verdict) string {
	switch v.Reason {
	case "pause":
		return "Gerade ist Pause."
	case "limit":
		return "Die Zeit für heute ist aufgebraucht."
	}
	return "Jetzt ist keine Gerätezeit."
}

func Hint(v Verdict, now time.Time) string {
	if v.Until == 0 {
		return ""
	}
	at := time.Unix(v.Until, 0)
	text := at.Format("15:04") + " Uhr"
	switch {
	case at.Format("2006-01-02") == now.Format("2006-01-02"):
	case at.Format("2006-01-02") == now.AddDate(0, 0, 1).Format("2006-01-02"):
		text = "morgen, " + text
	default:
		text = at.Format("02.01., ") + text
	}
	return "Weiter geht es: " + text + "."
}
