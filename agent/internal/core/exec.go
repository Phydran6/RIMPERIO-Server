// ---------------------------------------------------------------------------
// Datei:        exec.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.31.12.00.00
//
// Beschreibung: Führt die Befehle aus, die der Server im Check-in mitgibt — in
//               der gewünschten Shell, mit Zeitlimit, und meldet Rückgabecode,
//               stdout und stderr zurück. Nichts wird vom Agent selbst erdacht;
//               er führt nur aus, was ein angemeldeter Benutzer veranlasst hat.
//               Hält ein Kindprozess (etwa ein Programm, das ein Skript
//               gestartet hat) die Ausgabe offen, wartet der Agent höchstens
//               execWaitDelay darauf - ein Auftrag kann ihn nicht blockieren.
//               Beim Zeitlimit endet unter Windows der ganze Prozessbaum.
//               Die Ausgabe geht schon beim Entstehen an den Server (progress.go).
// ---------------------------------------------------------------------------

package core

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os/exec"
	"runtime"
	"strings"
	"time"
)

// execWaitDelay: so lange wartet Execute nach dem Ende der Shell (bzw. nach dem
// Abbruch beim Zeitlimit) noch auf offene Ausgabe-Pipes. Ohne Grenze hing der
// Agent, solange ein vom Skript gestartetes Programm lief - z. B. ein
// Meldungsfenster, das als SYSTEM niemand sieht.
var execWaitDelay = 10 * time.Second

// shellInvocation übersetzt (Shell, Befehl) in Programm + Argumente.
func shellInvocation(shell, command string) (string, []string, error) {
	switch strings.ToLower(shell) {
	case "powershell":
		exe := "powershell"
		if runtime.GOOS != "windows" {
			exe = "pwsh" // PowerShell Core, falls auf Linux gewünscht
		}
		return exe, []string{"-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command}, nil
	case "cmd":
		return "cmd", []string{"/C", command}, nil
	case "bash":
		return "bash", []string{"-c", command}, nil
	case "sh":
		return "sh", []string{"-c", command}, nil
	default:
		return "", nil, fmt.Errorf("unbekannte Shell: %s", shell)
	}
}

// Execute führt einen Befehl aus und liefert das Ergebnis.
func Execute(pc PendingCommand) CommandResult {
	res := CommandResult{ID: pc.ID, Status: "done"}

	timeout := pc.Timeout
	if timeout <= 0 {
		timeout = 300
	}
	ctx, cancel := context.WithTimeout(context.Background(), time.Duration(timeout)*time.Second)
	defer cancel()

	name, args, err := shellInvocation(pc.Shell, pc.Command)
	if err != nil {
		code := -1
		return CommandResult{ID: pc.ID, Status: "error", ExitCode: &code, Stderr: err.Error()}
	}

	cmd := exec.CommandContext(ctx, name, args...)
	hideWindow(cmd) // auf Windows: kein aufblitzendes Konsolenfenster
	killTree(cmd)   // auf Windows: beim Zeitlimit den ganzen Prozessbaum beenden
	cmd.WaitDelay = execWaitDelay

	var out, errb bytes.Buffer
	cmd.Stdout = &out
	cmd.Stderr = &errb
	if pc.out != nil { // jemand sieht zu (progress.go)
		cmd.Stdout = io.MultiWriter(&out, pc.out)
	}
	if pc.errOut != nil {
		cmd.Stderr = io.MultiWriter(&errb, pc.errOut)
	}
	runErr := cmd.Run()

	res.Stdout = truncate(out.String(), 200_000)
	res.Stderr = truncate(errb.String(), 200_000)

	if ctx.Err() == context.DeadlineExceeded {
		code := -1
		res.Status = "timeout"
		res.ExitCode = &code
		if res.Stderr == "" {
			res.Stderr = fmt.Sprintf("Zeitlimit von %ds überschritten.", timeout)
		}
		return res
	}
	if errors.Is(runErr, exec.ErrWaitDelay) {
		// Die Shell selbst ist sauber fertig, nur ein Kindprozess hielt die
		// Ausgabe noch offen. Ergebnis gilt, mit Hinweis.
		res.Stderr = strings.TrimSpace(res.Stderr + "\nHinweis: Ein vom Befehl gestartetes Programm läuft weiter; seine Ausgabe fehlt.")
		runErr = nil
	}
	if runErr != nil {
		res.Status = "error"
		if ee, ok := runErr.(*exec.ExitError); ok {
			code := ee.ExitCode()
			res.ExitCode = &code
		} else {
			code := -1
			res.ExitCode = &code
			if res.Stderr == "" {
				res.Stderr = runErr.Error()
			}
		}
		return res
	}
	code := 0
	res.ExitCode = &code
	return res
}

// truncate kuerzt lange Ausgaben auf n Bytes. Behalten werden Anfang UND
// Ende: Skripte des Servers (DB-Updates, Sicherungen) schreiben ihre
// Abschlussmarken (@@DONE=…) ans Ende - fiel das Ende weg, galt ein
// erfolgreicher Lauf als abgebrochen.
func truncate(s string, n int) string {
	if len(s) <= n {
		return s
	}
	head := n * 2 / 5
	tail := n - head
	return s[:head] + "\n…(gekürzt)…\n" + s[len(s)-tail:]
}
