// ---------------------------------------------------------------------------
// Datei:        recovery.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        main
// Autor:        Phydran6
// Version:      2026.12.22.18.00.00
//
// Beschreibung: Stufe 5a - Kommandozeile für Entsperren und Wiederherstellung
//               (alles als root):
//
//                 bao-unseal --boot [--wait SEK]
//                              beim Start (rimperio-openbao-unseal.service):
//                              auf OpenBao warten, Klartext-Schlüssel
//                              verschlüsseln, mit den Teilen des Hosts entsperren
//                 bao-unseal   mit dem Wiederherstellungsschlüssel entsperren -
//                              fragt die Teile ab (oder liest sie zeilenweise
//                              von stdin); bindet danach neu an den TPM, wenn
//                              der Host allein nicht mehr konnte
//                 bao-recovery setup --scheme 1|2of3|3of5 [--json]
//                              neuen Wiederherstellungsschlüssel erzeugen und
//                              die Teile EINMAL ausgeben (der alte gilt nicht mehr)
//                 bao-recovery status
//                 bao-seal status | bind [--pcrs 7|none]
//                              wo der Schlüssel liegt; neu verschlüsseln bzw.
//                              an PCRs binden
// ---------------------------------------------------------------------------

package main

import (
	"bufio"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"os/exec"
	"strconv"
	"strings"
	"time"

	"github.com/Phydran6/RIMPERIO-Server/agent/internal/hostd"
)

func argValue(args []string, name, def string) string {
	for i, a := range args {
		if a == name && i+1 < len(args) {
			return args[i+1]
		}
		if strings.HasPrefix(a, name+"=") {
			return strings.TrimPrefix(a, name+"=")
		}
	}
	return def
}

func rootConfig(configFile string) (hostd.Config, bool) {
	if os.Geteuid() != 0 {
		fmt.Fprintln(os.Stderr, "Bitte als root (sudo).")
		return hostd.Config{}, false
	}
	cfg, err := hostd.LoadConfig(configFile)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return cfg, false
	}
	return cfg, true
}

func sayErr(s string) { fmt.Fprintln(os.Stderr, "[rimperio-hostd] "+s) }

func fail(err error) int {
	fmt.Fprintln(os.Stderr, "[rimperio-hostd] FEHLER: "+err.Error())
	return 1
}

func isTerminal(f *os.File) bool {
	st, err := f.Stat()
	return err == nil && st.Mode()&os.ModeCharDevice != 0
}

// readSecretLine: eine Zeile ohne Echo (Konsole) bzw. einfach lesen (stdin).
func readSecretLine(r *bufio.Reader, prompt string, tty bool) (string, error) {
	if tty {
		fmt.Fprint(os.Stderr, prompt)
		off := exec.Command("stty", "-echo")
		off.Stdin = os.Stdin
		if off.Run() == nil {
			defer func() {
				on := exec.Command("stty", "echo")
				on.Stdin = os.Stdin
				_ = on.Run()
				fmt.Fprintln(os.Stderr)
			}()
		}
	}
	line, err := r.ReadString('\n')
	if err != nil && line == "" {
		return "", err
	}
	return strings.TrimSpace(line), nil
}

func baoUnsealCmd(configFile string, args []string) int {
	cfg, ok := rootConfig(configFile)
	if !ok {
		return 1
	}
	if hasArg(args, "--boot") {
		wait, _ := strconv.Atoi(argValue(args, "--wait", "600"))
		ctx, cancel := context.WithTimeout(context.Background(), time.Duration(wait+120)*time.Second)
		defer cancel()
		if err := hostd.BaoUnsealBoot(ctx, cfg, time.Duration(wait)*time.Second, sayErr); err != nil {
			return fail(err)
		}
		return 0
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	meta, _ := json.Marshal(hostd.BaoStatus(ctx, cfg))
	var st struct {
		Sealed   bool `json:"sealed"`
		Recovery struct {
			Threshold int `json:"threshold"`
			Shares    int `json:"shares"`
		} `json:"recovery"`
	}
	_ = json.Unmarshal(meta, &st)
	if !st.Sealed {
		sayErr("OpenBao ist nicht versiegelt - nichts zu tun.")
		return 0
	}
	need := st.Recovery.Threshold
	if need == 0 {
		need = 1
	}
	tty := isTerminal(os.Stdin)
	if tty {
		sayErr(fmt.Sprintf("OpenBao ist versiegelt. Bitte %d Teil(e) des Wiederherstellungsschlüssels eingeben (Leerzeichen und Bindestriche egal).", need))
	}
	r := bufio.NewReader(os.Stdin)
	shares := []string{}
	for len(shares) < need {
		s, err := readSecretLine(r, fmt.Sprintf("Teil %d von %d: ", len(shares)+1, need), tty)
		if err != nil {
			break
		}
		if s == "" {
			continue
		}
		shares = append(shares, s)
	}
	res, err := hostd.BaoUnsealRecovery(ctx, cfg, shares, sayErr)
	if err != nil {
		return fail(err)
	}
	_ = json.NewEncoder(os.Stdout).Encode(res)
	return 0
}

func baoRecoveryCmd(configFile string, args []string) int {
	cfg, ok := rootConfig(configFile)
	if !ok {
		return 1
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	sub := ""
	if len(args) > 0 {
		sub = args[0]
	}
	switch sub {
	case "status":
		res := hostd.BaoStatus(ctx, cfg)
		_ = json.NewEncoder(os.Stdout).Encode(map[string]any{"recovery": res["recovery"], "seal": res["seal"]})
		return 0
	case "setup":
		scheme := argValue(args, "--scheme", "2of3")
		res, err := hostd.BaoRecoverySetup(ctx, cfg, scheme, sayErr)
		if err != nil {
			return fail(err)
		}
		if hasArg(args, "--json") {
			_ = json.NewEncoder(os.Stdout).Encode(res)
			return 0
		}
		shares, _ := res["shares"].([]string)
		ids, _ := res["ids"].([]string)
		fmt.Printf("\nWiederherstellungsschlüssel (%s): %d Teil(e), je %v davon entsperren OpenBao.\n", scheme, len(shares), res["threshold"])
		fmt.Println("Jeden Teil an einem anderen Ort ablegen. Er wird nur dieses eine Mal angezeigt.")
		for i, s := range shares {
			fmt.Printf("\n  Teil %d  (Kennung %s)\n  %s\n", i+1, ids[i], groupShare(s))
		}
		fmt.Println()
		if w, _ := res["warning"].(string); w != "" {
			sayErr("WARNUNG: " + w)
		}
		return 0
	}
	fmt.Fprintln(os.Stderr, "Aufruf: rimperio-hostd bao-recovery setup --scheme 1|2of3|3of5 [--json] | status")
	return 2
}

// groupShare: in Vierergruppen - leichter abzuschreiben.
func groupShare(s string) string {
	var b strings.Builder
	for i, r := range s {
		if i > 0 && i%4 == 0 {
			b.WriteByte(' ')
		}
		b.WriteRune(r)
	}
	return b.String()
}

func baoSealCmd(configFile string, args []string) int {
	cfg, ok := rootConfig(configFile)
	if !ok {
		return 1
	}
	sub := ""
	if len(args) > 0 {
		sub = args[0]
	}
	switch sub {
	case "", "status":
		_ = json.NewEncoder(os.Stdout).Encode(hostd.BaoSealStatus(cfg))
		return 0
	case "bind":
		res, err := hostd.BaoSealBind(cfg, argValue(args, "--pcrs", ""), sayErr)
		if err != nil {
			return fail(err)
		}
		_ = json.NewEncoder(os.Stdout).Encode(res)
		return 0
	}
	fmt.Fprintln(os.Stderr, "Aufruf: rimperio-hostd bao-seal status | bind [--pcrs 7|none]")
	return 2
}
