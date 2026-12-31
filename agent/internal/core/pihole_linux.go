//go:build linux

// ---------------------------------------------------------------------------
// Datei:        pihole_linux.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.31.12.00.00
//
// Beschreibung: Pi-hole suchen und aktualisieren. Beides braucht root und geht
//               über das Hilfsskript (Aufgaben pihole-check, pihole-update).
//               "pihole -up" endet auch bei Fehlern mit 0. Ob es geklappt hat,
//               zeigen darum erst die Versionen danach — und ob der DNS-Dienst
//               pihole-FTL noch läuft.
//
//               Pi-hole im Container gehört nicht hierher: das ist ein
//               Container-Update (docker.go).
// ---------------------------------------------------------------------------

package core

import (
	"fmt"
	"os"
	"strings"
	"time"
)

const (
	piholeProgram  = "/usr/local/bin/pihole"
	piholeVersions = "/etc/pihole/versions"
)

func readPihole() []piholePart {
	b, err := os.ReadFile(piholeVersions)
	if err != nil {
		return nil
	}
	return parsePihole(string(b))
}

// refreshPihole lässt Pi-hole selbst nachsehen, was es Neues gibt. Scheitert
// das, gilt der letzte Stand — Pi-hole frischt ihn täglich selbst auf.
func refreshPihole() CommandResult {
	r := Execute(PendingCommand{Shell: "sh", Command: asRoot(piholeProgram+" updatechecker", "pihole-check"), Timeout: 180})
	if err := exitErr(r); err != nil {
		logf("Pi-hole: Suche nach Updates nicht möglich: %s", strings.TrimSpace(privilegeHint(r)+" "+combine(r)))
	}
	return r
}

func piholeScan() *PatchUpdate {
	if !fileExists(piholeProgram) {
		return nil
	}
	refreshPihole()
	return piholeUpdate(readPihole())
}

func ftlRunning() bool {
	r := Execute(PendingCommand{Shell: "sh", Command: "systemctl is-active --quiet pihole-FTL", Timeout: 20})
	return exitErr(r) == nil
}

// piholeApply trägt das Ergebnis in res ein.
func piholeApply(res *PatchApplyResult) error {
	fail := func(text string) error {
		res.Failed = append(res.Failed, PatchFailure{ID: piholeID, Title: "Pi-hole", Error: text})
		res.Message = strings.TrimSpace(res.Message + " Pi-hole: " + text)
		return fmt.Errorf("Pi-hole: %s", text)
	}
	done := func(text string) error {
		res.Installed = append(res.Installed, piholeID)
		res.Message = strings.TrimSpace(res.Message + " Pi-hole " + text)
		return nil
	}
	if !fileExists(piholeProgram) {
		return fail("ist auf diesem Rechner nicht installiert")
	}
	if r := refreshPihole(); privilegeHint(r) != "" {
		return fail(privilegeHint(r))
	}
	before := readPihole()
	wanted := piholeOutdated(before)
	if len(wanted) == 0 {
		for _, p := range before {
			if p.Remote == "" {
				return fail("die neuesten Versionen ließen sich nicht abfragen (GitHub nicht erreichbar?)")
			}
		}
		if len(before) == 0 {
			return fail("Versionen nicht lesbar (" + piholeVersions + ")")
		}
		return done("ist schon aktuell.")
	}
	ran := ftlRunning()
	r := Execute(PendingCommand{Shell: "sh", Command: asRoot(piholeProgram+" -up", "pihole-update"), Timeout: 3600, out: liveJob.Load(), errOut: liveJob.Load()})
	log := ansiCodes.ReplaceAllString(combine(r), "")
	res.Log = truncate(strings.TrimSpace(res.Log+"\n\n== pihole -up\n"+log), 100_000)
	if hint := privilegeHint(r); hint != "" {
		return fail(hint)
	}
	refreshPihole()
	if missing := piholeMissing(wanted, readPihole()); len(missing) > 0 {
		return fail("nach dem Lauf weiterhin offen: " + strings.Join(missing, ", "))
	}
	if ran {
		for i := 0; !ftlRunning(); i++ {
			if i >= 12 {
				return fail("aktualisiert, aber der DNS-Dienst pihole-FTL läuft nicht mehr")
			}
			time.Sleep(5 * time.Second)
		}
	}
	return done("aktualisiert.")
}
