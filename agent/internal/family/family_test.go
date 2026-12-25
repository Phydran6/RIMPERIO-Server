// ---------------------------------------------------------------------------
// Datei:        family_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        family
// Autor:        Phydran6
// Version:      2026.12.25.20.00.00
//
// Beschreibung: Kindersicherung: gemeinsame Fälle, Zählen, Warnen, Sperren.
// ---------------------------------------------------------------------------

package family

import (
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"
)

func TestSharedCases(t *testing.T) {
	data, err := os.ReadFile("family_cases.json")
	if err != nil {
		t.Fatal(err)
	}
	// Dieselbe Datei wie beim Server – sonst prüfen beide Verschiedenes.
	if other, err := os.ReadFile("../../../server/backend/tests/family_cases.json"); err == nil && string(other) != string(data) {
		t.Fatal("family_cases.json weicht von server/backend/tests ab")
	}
	var file struct {
		Plan  Plan
		Cases []struct {
			Name                       string
			Now, Pause, Free, Learning int64
			Used                       int
			Mode, Reason               string
			Until                      int64
			Left                       *int
		}
	}
	if err := json.Unmarshal(data, &file); err != nil {
		t.Fatal(err)
	}
	for _, c := range file.Cases {
		p := file.Plan
		p.Pause, p.Free, p.Learning = c.Pause, c.Free, c.Learning
		v := Judge(p, c.Now, c.Used)
		if v.Mode != c.Mode || v.Reason != c.Reason || v.Until != c.Until || (v.Left == nil) != (c.Left == nil) || v.Left != nil && *v.Left != *c.Left {
			t.Errorf("%s: %+v", c.Name, v)
		}
	}
}

type fake struct {
	sessions []Session
	procs    []Process
	said     []string
	locks    []int
	killed   []string
	broken   error
}

func (f *fake) Sessions() ([]Session, error)      { return f.sessions, f.broken }
func (f *fake) Accounts() []string                { return []string{"mia", "papa"} }
func (f *fake) Processes(string) []Process        { return f.procs }
func (f *fake) Notify(_ Session, title, _ string) { f.said = append(f.said, title) }
func (f *fake) Lock(_ Session, tries int) error   { f.locks = append(f.locks, tries); return nil }
func (f *fake) Kill(_ string, p Process) error {
	f.killed = append(f.killed, p.Name)
	f.procs = slices.DeleteFunc(f.procs, func(q Process) bool { return q == p })
	return nil
}

var start = time.Date(2026, 12, 25, 15, 0, 0, 0, time.Local)

func plan(limit int, hours int) Plan {
	midnight := time.Date(2026, 12, 25, 0, 0, 0, 0, time.Local)
	d := Day{Day: "2026-12-25", Start: midnight.Unix(), End: midnight.AddDate(0, 0, 1).Unix(),
		Open: [][2]int64{{midnight.Add(7 * time.Hour).Unix(), start.Add(time.Duration(hours) * time.Hour).Unix()}}}
	if limit >= 0 {
		d.Limit = &limit
	}
	return Plan{Days: []Day{d}}
}

func keeper(t *testing.T, f *fake, u User) *Keeper {
	t.Helper()
	k := newKeeper(f, t.TempDir(), t.Logf)
	k.Set(&Orders{Users: []User{u}})
	return k
}

// run lässt die Zeit laufen: alle fünf Sekunden ein Schritt.
func (k *Keeper) runFor(from time.Time, d time.Duration) time.Time {
	for end := from.Add(d); from.Before(end); from = from.Add(tick) {
		k.step(from)
	}
	return from
}

func TestCountWarnLock(t *testing.T) {
	f := &fake{sessions: []Session{{ID: "2", User: "MIA", Active: true}, {ID: "3", User: "papa", Active: true}}, procs: []Process{{PID: 5, Name: "Minecraft.exe"}}}
	k := keeper(t, f, User{User: "mia", Plan: plan(60, 5), Other: 45})
	now := k.runFor(start, 6*time.Minute)
	if len(f.said) != 1 || f.said[0] != "Noch 10 Minuten" {
		t.Fatalf("Warnung bei 10 Minuten: %v", f.said)
	}
	now = k.runFor(now, 9*time.Minute)
	if want := []string{"Noch 10 Minuten", "Noch 5 Minuten", "Noch eine Minute"}; !slices.Equal(f.said[:3], want) {
		t.Fatalf("Warnungen: %v", f.said)
	}
	now = k.runFor(now, 40*time.Second)
	if f.said[len(f.said)-1] != "Die Zeit für heute ist aufgebraucht." || len(f.locks) == 0 || f.locks[0] != 1 {
		t.Fatalf("Sperre: %v %v", f.said, f.locks)
	}
	// Gesperrter Bildschirm: Ruhe. Entsperrt: gleich wieder zu, ohne neue Frist.
	f.sessions[0].Active, f.locks = false, nil
	now = k.runFor(now, time.Minute)
	if len(f.locks) != 0 {
		t.Fatal("gesperrte Sitzung noch einmal gesperrt")
	}
	f.sessions[0].Active = true
	k.runFor(now, 10*time.Second)
	if !slices.Equal(f.locks, []int{1}) {
		t.Fatalf("nach dem Entsperren: %v", f.locks)
	}
	r := k.Report()
	if len(r.Usage) != 1 || r.Usage[0].Minutes != 15 || r.Usage[0].Apps["minecraft.exe"] != 15 || !slices.Equal(r.Users, []string{"mia", "papa"}) {
		t.Fatalf("Meldung: %+v", r)
	}
	// Der Stand übersteht einen Neustart.
	k.save()
	again := newKeeper(f, filepath.Dir(k.path), t.Logf)
	if again.used(again.state.Orders.Users[0], start) != 60 {
		t.Fatal("Stand nach Neustart verloren")
	}
	again.Set(nil) // Server sagt nichts: Plan bleibt
	if len(again.state.Orders.Users) != 1 {
		t.Fatal("Plan ohne Anlass vergessen")
	}
}

func TestSleepDoesNotCount(t *testing.T) {
	f := &fake{sessions: []Session{{ID: "2", User: "mia", Active: true}}}
	k := keeper(t, f, User{User: "mia", Plan: plan(-1, 8)})
	k.step(start)
	k.step(start.Add(3 * time.Hour))
	f.sessions[0].Active = false
	k.runFor(start.Add(3*time.Hour), 5*time.Minute)
	if n := k.used(k.state.Orders.Users[0], start); n != 0 {
		t.Fatalf("%d Minuten gezählt", n)
	}
}

func TestPrograms(t *testing.T) {
	f := &fake{sessions: []Session{{ID: "2", User: "mia", Active: true}},
		procs: []Process{{1, "Steam.exe"}, {2, "roblox"}, {3, "winword.exe"}}}
	k := keeper(t, f, User{User: "mia", Plan: plan(-1, 5), Blocked: []string{"steam"}, Limits: map[string]int{"roblox.exe": 2}})
	k.runFor(start, 10*time.Second)
	if !slices.Equal(f.killed, []string{"Steam.exe"}) {
		t.Fatalf("beendet: %v", f.killed)
	}
	k.runFor(start.Add(10*time.Second), 3*time.Minute)
	if !slices.Equal(f.killed, []string{"Steam.exe", "roblox"}) {
		t.Fatalf("beendet: %v", f.killed)
	}
}

func TestErrorsReachTheServer(t *testing.T) {
	f := &fake{broken: errors.New("kaputt")}
	k := keeper(t, f, User{User: "mia", Plan: plan(-1, 5)})
	k.step(start)
	if e := k.Report().Errors["mia"]; !strings.Contains(e, "kaputt") {
		t.Fatalf("Fehler fehlt: %q", e)
	}
	k.Set(&Orders{})
	f.broken = nil
	if k.step(start.Add(tick)) || len(k.Report().Usage) != 0 {
		t.Fatal("ohne Kind darf nichts passieren")
	}
}
