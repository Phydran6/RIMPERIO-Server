//go:build !windows && !linux

// ---------------------------------------------------------------------------
// Datei:        system_other.go
// Projekt:      RIMPERIO — Agent
// Paket:        family
// Autor:        Phydran6
// Version:      2026.12.25.20.00.00
//
// Beschreibung: Kindersicherung gibt es nur für Windows und Linux.
// ---------------------------------------------------------------------------

package family

import "errors"

// Helper gibt es nur unter Linux.
var Helper string

type otherSystem struct{}

func system() System { return otherSystem{} }

var errMissing = errors.New("auf diesem System nicht verfügbar")

func (otherSystem) Sessions() ([]Session, error)   { return nil, errMissing }
func (otherSystem) Accounts() []string             { return nil }
func (otherSystem) Processes(string) []Process     { return nil }
func (otherSystem) Kill(string, Process) error     { return errMissing }
func (otherSystem) Notify(Session, string, string) {}
func (otherSystem) Lock(Session, int) error        { return errMissing }
