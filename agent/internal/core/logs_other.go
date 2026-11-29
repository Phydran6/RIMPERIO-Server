// ---------------------------------------------------------------------------
// Datei:        logs_other.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.11.29.12.00.00
//
// Beschreibung: Log-Quelle für übrige Plattformen (macOS & Co.): noch keine.
// ---------------------------------------------------------------------------

//go:build !linux && !windows

package core

import "errors"

func legacyLogAgent() string { return "" }

func newLogReader() (logReader, error) {
	return nil, errors.New("auf dieser Plattform liest der Agent noch keine Logs")
}
