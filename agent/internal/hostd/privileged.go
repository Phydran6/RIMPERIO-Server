// ---------------------------------------------------------------------------
// Datei:        privileged.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.23.15.00.00
//
// Beschreibung: Der Weg zu root. Der Dienst (Konto rimperio-ops) ruft sich
//               selbst über sudo auf:
//
//                 sudo -n /usr/local/lib/rimperio/rimperio-hostd privileged
//
//               Die sudo-Regel erlaubt genau diese eine Befehlszeile. Die
//               Anfrage kommt als JSON über stdin; der root-Teil liest seine
//               Einstellungen selbst (nie vom Aufrufer), prüft die Anfrage
//               ein zweites Mal gegen die Aktionsliste und lässt nur
//               privilegierte Aktionen zu.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"strings"
	"time"
)

// ServiceUser: das Dienstkonto, das den root-Teil rufen darf.
const ServiceUser = "rimperio-ops"

// SudoCaller ruft den root-Teil über sudo.
func SudoCaller(binary string) func(ctx context.Context, action string, p Params) (any, error) {
	return func(ctx context.Context, action string, p Params) (any, error) {
		payload, err := json.Marshal(Request{Action: action, Params: p})
		if err != nil {
			return nil, err
		}
		cmd := exec.CommandContext(ctx, "sudo", "-n", binary, "privileged")
		cmd.Env = baseEnv()
		cmd.Stdin = strings.NewReader(string(payload))
		// Die Antwort darf so groß sein wie eine Anfrage: bao.snapshot gibt
		// den Raft-Snapshot zurück (sonst schnitte maxOutput sie ab).
		out, errb := cappedBuffer{limit: maxBody + 1<<20}, cappedBuffer{}
		cmd.Stdout, cmd.Stderr = &out, &errb
		cmd.WaitDelay = 5 * time.Second
		runErr := cmd.Run()
		var resp Response
		if err := json.Unmarshal(out.Bytes(), &resp); err != nil {
			detail := strings.TrimSpace(errb.String())
			if runErr != nil && detail == "" {
				detail = runErr.Error()
			}
			return nil, fmt.Errorf("root-Teil antwortet nicht (sudo-Regel vorhanden?): %s", lastChars(detail, 400))
		}
		if !resp.OK {
			return nil, errors.New(resp.Error)
		}
		return resp.Result, nil
	}
}

// RunPrivileged ist der root-Teil: eine Anfrage von stdin, die Antwort auf stdout.
func RunPrivileged(stdin io.Reader, stdout io.Writer, configFile string) int {
	reply := func(r Response) int {
		_ = json.NewEncoder(stdout).Encode(r)
		if r.OK {
			return 0
		}
		return 1
	}
	if os.Geteuid() != 0 {
		return reply(Response{Error: "privileged braucht root (über sudo)"})
	}
	if u := os.Getenv("SUDO_USER"); u != "" && u != ServiceUser && u != "root" {
		return reply(Response{Error: "nur " + ServiceUser + " darf den root-Teil rufen"})
	}
	cfg, err := LoadConfig(configFile)
	if err != nil {
		return reply(Response{Error: "Einstellungen: " + err.Error()})
	}
	var req Request
	if err := json.NewDecoder(io.LimitReader(stdin, maxBody+1)).Decode(&req); err != nil {
		return reply(Response{Error: "Anfrage nicht lesbar"})
	}
	if req.Params == nil {
		req.Params = Params{}
	}
	h := &Host{Cfg: cfg, Runner: ExecRunner{}, Now: time.Now}
	result, err := ExecutePrivileged(context.Background(), h, req.Action, req.Params)
	if err != nil {
		return reply(Response{Error: err.Error()})
	}
	return reply(Response{OK: true, Result: result})
}
