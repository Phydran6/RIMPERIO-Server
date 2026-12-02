//go:build !windows

// ---------------------------------------------------------------------------
// Datei:        exec_other.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.01.20.00.00
//
// Beschreibung: Nicht-Windows — kein Fenster zu verstecken, Abbruch wie üblich
//               (Kill der Shell); offene Pipes begrenzt execWaitDelay.
// ---------------------------------------------------------------------------

package core

import "os/exec"

func hideWindow(cmd *exec.Cmd) {}

func killTree(cmd *exec.Cmd) {}
