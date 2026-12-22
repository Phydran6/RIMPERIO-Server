// ---------------------------------------------------------------------------
// Datei:        run.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.23.15.00.00
//
// Beschreibung: Programme ausführen - immer als Argumentliste, nie über eine
//               Shell, mit Zeitlimit und gekappter Ausgabe. Lange Läufe
//               (Update, Datenbank-Umzug, Sicherheitsupdates) laufen über
//               systemd-run als eigene Unit: so überleben sie den Neubau der
//               Container und laufen außerhalb der Sandbox dieses Dienstes.
// ---------------------------------------------------------------------------

package hostd

import (
	"bytes"
	"context"
	"errors"
	"os"
	"os/exec"
	"strings"
	"time"
)

// maxOutput: mehr Ausgabe nimmt kein Aufruf mit (der Rest wird abgeschnitten).
const maxOutput = 2 << 20

// CmdResult ist das Ergebnis eines Programmaufrufs.
type CmdResult struct {
	OK       bool   `json:"ok"`
	ExitCode int    `json:"exit_code"`
	Stdout   string `json:"stdout"`
	Stderr   string `json:"stderr"`
	Error    string `json:"error,omitempty"`
}

// Output: stdout, sonst stderr (für kurze Auskünfte).
func (r CmdResult) Output() string {
	if s := strings.TrimSpace(r.Stdout); s != "" {
		return s
	}
	return strings.TrimSpace(r.Stderr)
}

// cappedBuffer schneidet nach maxOutput Bytes ab (oder nach limit, wenn gesetzt).
type cappedBuffer struct {
	bytes.Buffer
	limit int
}

func (c *cappedBuffer) Write(p []byte) (int, error) {
	max := maxOutput
	if c.limit > 0 {
		max = c.limit
	}
	if room := max - c.Len(); room > 0 {
		if len(p) > room {
			c.Buffer.Write(p[:room])
		} else {
			c.Buffer.Write(p)
		}
	}
	return len(p), nil
}

// Runner führt Programme aus. In Tests wird er ersetzt.
type Runner interface {
	Run(ctx context.Context, dir string, stdin string, argv ...string) CmdResult
}

// ExecRunner ist der echte Runner.
type ExecRunner struct {
	Env []string // zusätzliche Umgebung (KEY=WERT)
}

// Run führt argv aus.
func (e ExecRunner) Run(ctx context.Context, dir string, stdin string, argv ...string) CmdResult {
	if len(argv) == 0 {
		return CmdResult{ExitCode: -1, Error: "kein Programm angegeben"}
	}
	cmd := exec.CommandContext(ctx, argv[0], argv[1:]...)
	cmd.Dir = dir
	cmd.Env = append(baseEnv(), e.Env...)
	if stdin != "" {
		cmd.Stdin = strings.NewReader(stdin)
	}
	var out, errb cappedBuffer
	cmd.Stdout, cmd.Stderr = &out, &errb
	cmd.WaitDelay = 5 * time.Second
	err := cmd.Run()
	res := CmdResult{Stdout: out.String(), Stderr: errb.String()}
	if err == nil {
		res.OK = true
		return res
	}
	var exitErr *exec.ExitError
	if errors.As(err, &exitErr) {
		res.ExitCode = exitErr.ExitCode()
	} else {
		res.ExitCode = -1
	}
	if ctx.Err() == context.DeadlineExceeded {
		res.Error = "Zeitüberschreitung: " + strings.Join(argv, " ")
	} else if res.ExitCode == -1 {
		res.Error = err.Error()
	}
	return res
}

// baseEnv: eine kleine, feste Umgebung - nichts vom Aufrufer.
//
// HOME: der root-Teil nutzt den eigenen Zustandsordner (Docker-Anmeldungen),
// das Dienstkonto /tmp (in der Unit privat) - den Zustandsordner (root, 0700)
// darf es nicht lesen, und git & Co. stolpern sonst über ihn.
func baseEnv() []string {
	home := DefaultStateDir
	if os.Geteuid() != 0 {
		home = os.TempDir()
	}
	return []string{
		"PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
		"LANG=C.UTF-8",
		"HOME=" + home,
		"DOCKER_CONFIG=" + home + "/docker",
	}
}

// fileExists: gibt es die Datei (oder den Ordner)?
func fileExists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

// systemdRunArgs baut einen losgelösten Lauf als eigene Unit. Die Ausgabe geht
// in logFile (angehängt), die Unit räumt sich nach dem Ende selbst weg.
func systemdRunArgs(unit, workdir, logFile string, argv ...string) []string {
	args := []string{
		"systemd-run", "--quiet", "--collect", "--no-block",
		"--unit=" + unit,
		"--description=RIMPERIO Wartungslauf (" + unit + ")",
		"--property=WorkingDirectory=" + workdir,
		"--setenv=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
		"--setenv=LANG=C.UTF-8",
	}
	if logFile != "" {
		args = append(args,
			"--property=StandardOutput=append:"+logFile,
			"--property=StandardError=append:"+logFile)
	}
	return append(append(args, "--"), argv...)
}

// systemdRunWaitArgs: wie systemdRunArgs, aber wartet auf das Ende und reicht
// die Ausgabe durch (für Aufgaben außerhalb der Sandbox, etwa apt).
func systemdRunWaitArgs(unit string, argv ...string) []string {
	args := []string{
		"systemd-run", "--quiet", "--collect", "--wait", "--pipe",
		"--unit=" + unit,
		"--description=RIMPERIO Host-Aufgabe (" + unit + ")",
		"--setenv=PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
		"--setenv=LANG=C.UTF-8",
		"--setenv=DEBIAN_FRONTEND=noninteractive",
		"--",
	}
	return append(args, argv...)
}
