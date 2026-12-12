//go:build !linux && !windows

// ---------------------------------------------------------------------------
// Datei:        raid_other.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.12.12.00.00
//
// Beschreibung: Andere Systeme (macOS …): RAID wird noch nicht gelesen.
// ---------------------------------------------------------------------------

package core

func collectRaidPlatform(r *RaidReport) {}
