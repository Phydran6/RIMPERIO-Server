//go:build windows

// ---------------------------------------------------------------------------
// Datei:        config_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.11.14.00.00
//
// Beschreibung: Zugriffsrechte für C:\ProgramData\RIMPERIO, und die Reparatur
//               einer gesperrten agent.json.
//
// Warum: Unter Windows ignoriert os.WriteFile die Unix-Rechte 0600. Das
// Verzeichnis erbt die Rechte von ProgramData, und dort darf die Gruppe
// "Benutzer" lesen. Damit konnte jeder angemeldete Benutzer agent.json öffnen
// und den Agent-Token lesen, und während der Installation sogar den
// Zugangsschlüssel. Mit dem Token kann man sich gegenüber dem Server als dieser
// Rechner ausgeben.
//
// Jetzt: Vererbung aus, Vollzugriff nur für SYSTEM und Administratoren. Die
// SIDs statt der Gruppennamen, weil die Namen auf einem deutschen Windows
// anders heißen ("Administratoren").
//
// Reparatur: Bricht das Schreiben einer vorhandenen agent.json mit „Zugriff
// verweigert“ ab, obwohl der Agent als Administrator bzw. SYSTEM läuft, hat
// die Datei meist einen fremden Besitzer, eigene (kaputte) Rechte oder den
// Schreibschutz - Reste einer früheren Installation. Dann bekommen die
// Administratoren die Datei (takeown /a), sie erbt wieder die Rechte des
// Verzeichnisses (icacls /reset) und verliert den Schreibschutz.
// ---------------------------------------------------------------------------

package core

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strings"
	"syscall"
)

func secureConfigDir(dir string) error {
	cmd := exec.Command("icacls", dir,
		"/inheritance:r",
		"/grant:r", "*S-1-5-18:(OI)(CI)F", // SYSTEM
		"/grant:r", "*S-1-5-32-544:(OI)(CI)F", // Administratoren
		"/T", "/C", "/Q")
	cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: createNoWindow}
	if out, err := cmd.CombinedOutput(); err != nil {
		return fmt.Errorf("Rechte für %s setzen: %v (%s)", dir, err, out)
	}
	return nil
}

// repairConfigFile macht eine gesperrte agent.json wieder beschreibbar.
func repairConfigFile(path string) error {
	var problems []string
	run := func(name string, args ...string) {
		cmd := exec.Command(name, args...)
		cmd.SysProcAttr = &syscall.SysProcAttr{HideWindow: true, CreationFlags: createNoWindow}
		if out, err := cmd.CombinedOutput(); err != nil {
			problems = append(problems, fmt.Sprintf("%s: %v (%s)", name, err, strings.TrimSpace(string(out))))
		}
	}
	run("takeown", "/f", path, "/a")
	run("icacls", path, "/reset", "/C", "/Q")
	// Schreibschutz weg (0600 enthält das Schreibrecht des Besitzers).
	if err := os.Chmod(path, 0o600); err != nil {
		problems = append(problems, "Schreibschutz entfernen: "+err.Error())
	}
	if len(problems) > 0 {
		return errors.New(strings.Join(problems, "; "))
	}
	return nil
}

// permissionHint ergänzt „Zugriff verweigert“ um das, was dann noch bleibt.
func permissionHint(err error) string {
	if !os.IsPermission(err) {
		return ""
	}
	return " - als Administrator gestartet? Sonst blockiert vermutlich ein Virenschutz/EDR das" +
		" (unsignierte) Programm: rimperio-agent.exe dort freigeben"
}
