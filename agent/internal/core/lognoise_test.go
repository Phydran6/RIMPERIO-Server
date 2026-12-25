// ---------------------------------------------------------------------------
// Datei:        lognoise_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.25.07.03.46
//
// Beschreibung: Der Rauschfilter muss im Agent genauso entscheiden wie im
//               Backend. Darum prüft dieser Test dieselben Beispielzeilen wie
//               server/backend/tests/test_lognoise.py.
// ---------------------------------------------------------------------------

package core

import (
	"encoding/json"
	"os"
	"testing"
)

type noiseSample struct {
	Rule    string `json:"rule"`
	Source  string `json:"source"`
	Level   string `json:"level"`
	Message string `json:"message"`
	EventID *int   `json:"event_id"`
	Uptime  *int64 `json:"uptime"`
	Strict  bool   `json:"strict"`
}

func (s noiseSample) line() noiseLine {
	l := noiseLine{source: s.Source, prio: minPrioFor(s.Level), message: s.Message, uptime: -1}
	if s.EventID != nil {
		l.event = *s.EventID
	}
	if s.Uptime != nil {
		l.uptime = *s.Uptime
	}
	return l
}

func noiseSamples(t *testing.T) (noise, keep []noiseSample) {
	t.Helper()
	data, err := os.ReadFile("../../../server/backend/tests/lognoise_samples.json")
	if err != nil {
		t.Fatal(err)
	}
	var doc struct{ Noise, Keep []noiseSample }
	if err := json.Unmarshal(data, &doc); err != nil {
		t.Fatal(err)
	}
	if len(doc.Noise) < 50 || len(doc.Keep) < 50 {
		t.Fatalf("zu wenige Beispiele: %d/%d", len(doc.Noise), len(doc.Keep))
	}
	return doc.Noise, doc.Keep
}

func noiseFilters(t testing.TB, s NoiseSettings) map[bool]*noiseFilter {
	t.Helper()
	out := map[bool]*noiseFilter{}
	for _, windows := range []bool{false, true} {
		f, err := newNoiseFilter(windows)
		if err != nil {
			t.Fatal(err)
		}
		f.configure(&s)
		out[windows] = f
	}
	return out
}

func TestNoiseSamples(t *testing.T) {
	noise, keep := noiseSamples(t)
	standard := noiseFilters(t, NoiseSettings{Mode: "standard"})
	strict := noiseFilters(t, NoiseSettings{Mode: "strict"})
	for _, s := range noise {
		got := standard[s.EventID != nil].check(s.line())
		if got == nil || got.ID != s.Rule {
			t.Errorf("%s erwartet, bekam %v: %s | %.100s", s.Rule, got, s.Source, s.Message)
		}
	}
	for _, s := range keep {
		windows, l := s.EventID != nil, s.line()
		if got := standard[windows].check(l); got != nil {
			t.Errorf("muss bleiben, traf %s: %s | %.100s", got.ID, s.Source, s.Message)
		}
		got := strict[windows].check(l)
		if l.prio < 5 && got != nil {
			t.Errorf("streng: Warnung/Fehler muss bleiben, traf %s: %.100s", got.ID, s.Message)
		}
		if l.prio >= 5 && s.Strict != (got == nil) {
			t.Errorf("streng: strict=%v, traf %v: %s | %.100s", s.Strict, got, s.Source, s.Message)
		}
	}
}

func TestNoiseKeepsProblems(t *testing.T) {
	noise, _ := noiseSamples(t)
	filters := noiseFilters(t, NoiseSettings{Mode: "standard"})
	for _, s := range noise {
		f, l := filters[s.EventID != nil], s.line()
		l.prio = 3
		if r := f.check(l); r != nil && r.Levels != "any" {
			t.Errorf("Regel %s darf Fehler nicht treffen: %.100s", r.ID, s.Message)
		}
	}
}

func TestNoiseSettings(t *testing.T) {
	line := noiseLine{source: "cron.service/CRON", prio: 6, message: "(root) CMD (true)", uptime: -1}
	f := noiseFilters(t, NoiseSettings{Mode: "standard"})[false]
	if r := f.check(line); r == nil || !r.drops() {
		t.Fatalf("Cron-Aufruf muss wegfallen, bekam %v", r)
	}
	f.configure(&NoiseSettings{Mode: "standard", Keep: []string{"cron"}})
	if r := f.check(line); r != nil {
		t.Errorf("Regel ausgenommen, traf trotzdem %s", r.ID)
	}
	f.configure(&NoiseSettings{Mode: "strict", Keep: []string{"cron"}})
	if r := f.check(line); r != nil {
		t.Errorf("ausgenommene Regel gilt auch in der strengen Stufe, traf %s", r.ID)
	}
	f.configure(&NoiseSettings{Mode: "neu-in-einem-spaeteren-server"})
	if r := f.check(line); r == nil {
		t.Error("unbekannte Stufe muss wie standard wirken")
	}
	for _, s := range []*NoiseSettings{nil, {Mode: "off"}} {
		f.configure(s)
		if r := f.check(line); r != nil {
			t.Errorf("Einstellung %v: Filter aus, traf trotzdem %s", s, r.ID)
		}
	}
	var none *noiseFilter
	if none.check(line) != nil {
		t.Error("ohne Filter muss alles durchgehen")
	}
}

func TestNoiseCounter(t *testing.T) {
	var c noiseCounter
	if c.pending() != nil {
		t.Fatal("leer muss nil liefern")
	}
	c.add(map[string]int{"cron": 2, "dbus": 1})
	sent := c.pending()
	c.add(map[string]int{"cron": 1}) // kommt während der Meldung dazu
	c.reported(sent)
	if got := c.pending(); len(got) != 1 || got["cron"] != 1 {
		t.Errorf("nach der Meldung bleibt nur das Neue, bekam %v", got)
	}
}

func BenchmarkNoiseCheck(b *testing.B) {
	f := noiseFilters(b, NoiseSettings{Mode: "standard"})[false]
	lines := []noiseLine{
		{source: "cron.service/CRON", prio: 6, message: "(root) CMD (true)", uptime: -1},
		{source: "init.scope/systemd", prio: 6, message: "Started nginx.service - A high performance web server.", uptime: -1},
		{source: "kernel", prio: 6, message: "usb 1-1: new high-speed USB device number 7 using xhci_hcd", uptime: 86400},
		{source: "app.service/web", prio: 6, message: "Bestellung 4711 angenommen", uptime: -1},
	}
	for i := 0; b.Loop(); i++ {
		f.check(lines[i%len(lines)])
	}
}
