//go:build !linux && !windows

// ---------------------------------------------------------------------------
// Datei:        specs_other.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.12.14.00.00
//
// Beschreibung: Andere Systeme (macOS …): nur die Angaben, die gopsutil kennt.
// ---------------------------------------------------------------------------

package core

import (
	"runtime"

	"github.com/shirou/gopsutil/v4/cpu"
	"github.com/shirou/gopsutil/v4/host"
	"github.com/shirou/gopsutil/v4/mem"
)

func collectSpecsPlatform(s *Specs) {
	if ci, err := cpu.Info(); err == nil && len(ci) > 0 {
		s.CPUs = []SpecsCPU{{Name: ci[0].ModelName, Threads: runtime.NumCPU()}}
	}
	if vm, err := mem.VirtualMemory(); err == nil {
		s.MemoryMB = int(vm.Total / mib)
	}
	if info, err := host.Info(); err == nil {
		s.OS = SpecsOS{Name: info.Platform, Version: info.PlatformVersion, Kernel: info.KernelVersion, Arch: info.KernelArch}
	}
	s.Gaps = append(s.Gaps, "Auf diesem System liest der Agent nur Grundangaben.")
	finishSpecs(s)
}

func collectHwHealthPlatform(h *HwHealth) {}
