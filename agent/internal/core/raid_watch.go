// ---------------------------------------------------------------------------
// Datei:        raid_watch.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.18.00.00
//
// Beschreibung: Schnelle Meldung bei mdadm: liest alle 10 Sekunden
//               /proc/mdstat (kostet nichts, fasst keine Platte an) und stößt
//               einen sofortigen Check-in an, wenn sich der Zustand eines
//               Verbunds geändert hat. Der Takt von 5 Minuten bleibt als
//               Rückfall und Lebenszeichen.
// ---------------------------------------------------------------------------

package core

import (
	"os"
	"strconv"
	"strings"
	"time"
)

const raidWatchEvery = 10 * time.Second

// mdSignature fasst zusammen, was einen Alarm ändern kann. Fortschritt und
// Prüfläufe gehören nicht dazu, sonst gäbe es ständig vorzeitige Check-ins.
func mdSignature(text string) string {
	var b strings.Builder
	for _, a := range ParseMdstat(text) {
		st := a.State
		if st == "checking" {
			st = "ok"
		}
		b.WriteString(a.Name + "|" + st + "|" + strconv.Itoa(a.Missing))
		for _, m := range a.Members {
			if m.State == "failed" {
				b.WriteString("|" + m.Name)
			}
		}
		b.WriteString("\n")
	}
	return b.String()
}

// watchMdstat ruft changed, sobald ein neuer Zustand zweimal hintereinander
// gelesen wurde. So löst das Zusammensetzen eines Verbunds keinen Fehlalarm aus.
func watchMdstat(path string, every time.Duration, stop <-chan struct{}, changed func()) {
	read := func() (string, bool) {
		b, err := os.ReadFile(path)
		if err != nil {
			return "", os.IsNotExist(err)
		}
		return mdSignature(string(b)), true
	}
	known, ok := read()
	pending, waiting := "", false
	t := time.NewTicker(every)
	defer t.Stop()
	for {
		select {
		case <-stop:
			return
		case <-t.C:
		}
		now, readable := read()
		switch {
		case !readable:
		case !ok:
			known, ok = now, true
		case now == known:
			waiting = false
		case waiting && now == pending:
			known, waiting = now, false
			changed()
		default:
			pending, waiting = now, true
		}
	}
}
