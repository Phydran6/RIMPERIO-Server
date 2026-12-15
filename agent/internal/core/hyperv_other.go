//go:build !windows

// ---------------------------------------------------------------------------
// Datei:        hyperv_other.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.15.12.00.00
//
// Beschreibung: Hyper-V gibt es nur unter Windows. Proxmox VE fragt der
//               Server selbst über die API ab (app/hypervisor.py) - dafür
//               braucht es auf den Knoten keinen Agent.
// ---------------------------------------------------------------------------

package core

func hypervisorPresent() bool { return false }

func collectHypervisor() *HvReport { return nil }
