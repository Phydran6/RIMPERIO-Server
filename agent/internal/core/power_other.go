// ---------------------------------------------------------------------------
// Datei:        power_other.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.02.10.00.00
//
// Beschreibung: Energiezustand außerhalb von Windows: keine Anmeldung. Ein
//               Herunterfahren kommt dort als Dienst-Stopp an (Goodbye "stop").
// ---------------------------------------------------------------------------

//go:build !windows

package core

func watchPower(onSuspend, onResume func()) func() { return func() {} }
