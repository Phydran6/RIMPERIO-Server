//go:build !windows

// ---------------------------------------------------------------------------
// Datei:        status_other.go
// Projekt:      RIMPERIO — Agent
// Paket:        status
// Autor:        Phydran6
// Version:      2026.12.01.12.00.00
//
// Beschreibung: Ohne Windows gibt es kein Tray-Programm — nichts zu tun.
// ---------------------------------------------------------------------------

package status

import "errors"

// Write tut außerhalb von Windows nichts.
func Write(Status) error { return nil }

// Read gibt es nur unter Windows.
func Read() (Status, error) { return Status{}, errors.New("nur unter Windows") }

// Remove tut außerhalb von Windows nichts.
func Remove() {}
