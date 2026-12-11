//go:build !windows

// ---------------------------------------------------------------------------
// Datei:        config_other.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
//
// Version:      2026.12.11.14.00.00
//
// Beschreibung: Zugriffsrechte für /etc/rimperio. Die Datei selbst wird schon
//               mit 0600 geschrieben; hier wird das Verzeichnis auf 0700
//               gezogen, falls es vorher schon lockerer angelegt war. Eine
//               gesperrte agent.json wird hier nicht repariert - unter Linux
//               ist das eine Frage von Besitzer und Dienstkonto
//               (install-agent.sh).
// ---------------------------------------------------------------------------

package core

import (
	"fmt"
	"os"
)

func secureConfigDir(dir string) error {
	return os.Chmod(dir, 0o700)
}

func repairConfigFile(string) error {
	return fmt.Errorf("keine automatische Reparatur auf diesem System")
}

func permissionHint(error) string { return "" }
