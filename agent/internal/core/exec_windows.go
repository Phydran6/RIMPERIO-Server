//go:build windows

// ---------------------------------------------------------------------------
// Datei:        exec_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.01.20.00.00
//
// Beschreibung: Windows-spezifisch — Befehle laufen ohne sichtbares Fenster;
//               beim Zeitlimit endet der ganze Prozessbaum (taskkill /T), nicht
//               nur die Shell - sonst bleiben gestartete Programme liegen.
// ---------------------------------------------------------------------------

package core

import (
	"errors"
	"os"
	"os/exec"
	"strconv"
	"syscall"
)

const createNoWindow = 0x08000000 // CREATE_NO_WINDOW

func hideWindow(cmd *exec.Cmd) {
	cmd.SysProcAttr = &syscall.SysProcAttr{
		HideWindow:    true,
		CreationFlags: createNoWindow,
	}
}

func killTree(cmd *exec.Cmd) {
	cmd.Cancel = func() error {
		tk := exec.Command("taskkill", "/T", "/F", "/PID", strconv.Itoa(cmd.Process.Pid))
		hideWindow(tk)
		_ = tk.Run()
		if err := cmd.Process.Kill(); err != nil && !errors.Is(err, os.ErrProcessDone) {
			return err
		}
		return nil
	}
}
