//go:build !windows

// ---------------------------------------------------------------------------
// Datei:        main_other.go
// Projekt:      RIMPERIO — Agent (Tray-Programm)
// Paket:        main
// Autor:        Phydran6
// Version:      2026.12.01.12.00.00
//
// Beschreibung: Das Tray-Programm gibt es nur unter Windows. Damit
//               "go build ./..." auf allen Plattformen durchläuft, gibt es hier
//               nur einen Hinweis.
// ---------------------------------------------------------------------------

package main

import (
	"fmt"
	"os"
)

func main() {
	fmt.Fprintln(os.Stderr, "rimperio-tray gibt es nur unter Windows.")
	os.Exit(1)
}
