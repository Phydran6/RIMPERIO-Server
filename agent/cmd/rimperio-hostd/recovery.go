// ---------------------------------------------------------------------------
// Datei:        recovery.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        main
// Autor:        Phydran6
// Version:      2026.12.23.12.30.00
//
// Beschreibung: Stufe 5a-5c - Kommandozeile für Entsperren und Wiederherstellung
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
//                 bao-snapshot --out DATEI
//                              Tresor sichern (Raft-Snapshot + Token des
//                              Helfers, nur mit dem Wiederherstellungsschlüssel
//                              zu öffnen) - Einzelserver
//                 bao-restore --bundle DATEI
//                              Tresor zurückspielen: fragt die Teile des
//                              Wiederherstellungsschlüssels der Sicherung ab,
//                              gibt danach einen NEUEN aus
//                 bao-recovery setup --scheme 1|2of3|3of5 [--json]
//                              neuen Wiederherstellungsschlüssel erzeugen und
//                              die Teile EINMAL ausgeben (der alte gilt nicht mehr)
//                 bao-recovery assistant
//                              Assistent an der Konsole (5b): Modell wählen,
//                              erzeugen, jeden Teil einzeln zeigen (Text, QR
//                              mit qrencode), zur Kontrolle neu eingeben
//                              lassen und den Ort festhalten
//                 bao-recovery mark --id ID --place TEXT
//                              Ort eines Teils festhalten (ohne den Teil)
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
	case "mark":
		res, err := hostd.BaoRecoveryMark(cfg, argValue(args, "--id", ""), argValue(args, "--place", ""))
		if err != nil {
			return fail(err)
		}
		_ = json.NewEncoder(os.Stdout).Encode(res)
		return 0
	case "assistant":
		return recoveryAssistant(ctx, cfg)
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
	fmt.Fprintln(os.Stderr, "Aufruf: rimperio-hostd bao-recovery assistant | setup --scheme 1|2of3|3of5 [--json] | mark --id ID --place TEXT | status")
	return 2
}

func askLine(r *bufio.Reader, prompt string) string {
	fmt.Fprint(os.Stderr, prompt)
	line, _ := r.ReadString('\n')
	return strings.TrimSpace(line)
}

// recoveryAssistant: geführt an der Konsole. Cloud-Ablage gibt es in der
// Oberfläche (dort liegen die Zugänge zu den Backup-Orten).
func recoveryAssistant(ctx context.Context, cfg hostd.Config) int {
	if !isTerminal(os.Stdin) {
		sayErr("Der Assistent braucht eine Konsole - ohne: bao-recovery setup --json")
		return 2
	}
	r := bufio.NewReader(os.Stdin)
	meta, _ := json.Marshal(hostd.BaoStatus(ctx, cfg))
	var st struct {
		Sealed   bool `json:"sealed"`
		Recovery struct {
			Configured bool   `json:"configured"`
			Scheme     string `json:"scheme"`
		} `json:"recovery"`
	}
	_ = json.Unmarshal(meta, &st)
	if st.Sealed {
		sayErr("OpenBao ist versiegelt - zuerst entsperren (bao-unseal).")
		return 1
	}
	fmt.Fprintln(os.Stderr, "\nWiederherstellungsschlüssel für OpenBao")
	fmt.Fprintln(os.Stderr, "Er entsperrt OpenBao, wenn der Host es nicht mehr allein kann (TPM getauscht, Firmware")
	fmt.Fprintln(os.Stderr, "geändert). Er öffnet nur OpenBao - kein SSH, kein root. Jeden Teil an einem anderen Ort ablegen.")
	fmt.Fprintln(os.Stderr, "\n  1) 2 von 3  (Standard: drei Teile, zwei genügen)\n  2) 3 von 5\n  3) 1 Teil   (einfach, aber nur ein Ort)")
	scheme := map[string]string{"": "2of3", "1": "2of3", "2": "3of5", "3": "1"}[askLine(r, "Auswahl [1]: ")]
	if scheme == "" {
		sayErr("Abgebrochen.")
		return 2
	}
	if st.Recovery.Configured {
		if a := strings.ToLower(askLine(r, "Es gibt schon einen ("+st.Recovery.Scheme+"); der gilt danach nicht mehr. Weiter? [j/N] ")); a != "j" && a != "ja" {
			sayErr("Abgebrochen - der bisherige gilt weiter.")
			return 2
		}
	}
	res, err := hostd.BaoRecoverySetup(ctx, cfg, scheme, sayErr)
	if err != nil {
		return fail(err)
	}
	shares, _ := res["shares"].([]string)
	ids, _ := res["ids"].([]string)
	qr, _ := exec.LookPath("qrencode")
	for i, s := range shares {
		fmt.Fprintf(os.Stderr, "\n========== Teil %d von %d  (Kennung %s) ==========\n\n  %s\n\n", i+1, len(shares), ids[i], groupShare(s))
		if qr != "" {
			c := exec.Command(qr, "-t", "ANSIUTF8", "-m", "2")
			c.Stdin, c.Stdout, c.Stderr = strings.NewReader(s), os.Stderr, os.Stderr
			_ = c.Run()
		}
		for {
			again, _ := readSecretLine(r, "Zur Kontrolle diesen Teil abschreiben/eingeben (leer = überspringen): ", true)
			if again == "" {
				sayErr("Nicht geprüft.")
				break
			}
			if hostd.ShareID(hostd.NormalizeShare(again)) == ids[i] {
				fmt.Fprintln(os.Stderr, "Stimmt.")
				break
			}
			fmt.Fprintln(os.Stderr, "Weicht ab - bitte noch einmal.")
		}
		place := askLine(r, "Wo liegt dieser Teil? (z. B. Ausdruck im Tresor Büro, Passwortmanager Inhaber): ")
		if place != "" {
			if _, err := hostd.BaoRecoveryMark(cfg, ids[i], place); err != nil {
				sayErr("Ort nicht gespeichert: " + err.Error())
			}
		}
		askLine(r, "Weiter mit Enter (der Teil verschwindet vom Bildschirm) ")
		fmt.Fprint(os.Stderr, "\033[2J\033[3J\033[H")
	}
	if w, _ := res["warning"].(string); w != "" {
		sayErr("WARNUNG: " + w)
	}
	fmt.Fprintf(os.Stderr, "Fertig: %d Teil(e), je %v entsperren OpenBao (sudo rimperio-hostd bao-unseal).\n", len(shares), res["threshold"])
	return 0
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

func baoSnapshotCmd(configFile string, args []string) int {
	cfg, ok := rootConfig(configFile)
	if !ok {
		return 1
	}
	out := argValue(args, "--out", "")
	if out == "" {
		fmt.Fprintln(os.Stderr, "Aufruf: rimperio-hostd bao-snapshot --out DATEI")
		return 2
	}
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	bd, err := hostd.BaoSnapshot(ctx, cfg)
	if err != nil {
		return fail(err)
	}
	raw, err := json.Marshal(bd)
	if err != nil {
		return fail(err)
	}
	if err := os.WriteFile(out, raw, 0o600); err != nil {
		return fail(err)
	}
	sayErr(fmt.Sprintf("Tresor gesichert: %s (%d Bytes) - zurückspielen nur mit %d Teil(en) des aktuellen Wiederherstellungsschlüssels", out, len(raw), bd.Threshold))
	return 0
}

func baoRestoreCmd(configFile string, args []string) int {
	cfg, ok := rootConfig(configFile)
	if !ok {
		return 1
	}
	in := argValue(args, "--bundle", "")
	if in == "" {
		fmt.Fprintln(os.Stderr, "Aufruf: rimperio-hostd bao-restore --bundle DATEI   (Teile danach eingeben oder zeilenweise auf stdin)")
		return 2
	}
	raw, err := os.ReadFile(in)
	if err != nil {
		return fail(err)
	}
	var head struct {
		Threshold int    `json:"threshold"`
		Created   string `json:"created"`
		Server    string `json:"server"`
	}
	if err := json.Unmarshal(raw, &head); err != nil || head.Threshold < 1 {
		return fail(fmt.Errorf("%s ist keine Sicherung des Tresors", in))
	}
	tty := isTerminal(os.Stdin)
	if tty {
		sayErr(fmt.Sprintf("Sicherung von %s (%s). Bitte %d Teil(e) des Wiederherstellungsschlüssels eingeben, der damals galt.", head.Server, head.Created, head.Threshold))
		sayErr("ACHTUNG: Der jetzige Inhalt des Tresors wird ersetzt.")
	}
	r := bufio.NewReader(os.Stdin)
	shares := []string{}
	for len(shares) < head.Threshold {
		s, err := readSecretLine(r, fmt.Sprintf("Teil %d von %d: ", len(shares)+1, head.Threshold), tty)
		if err != nil {
			break
		}
		if s != "" {
			shares = append(shares, s)
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Minute)
	defer cancel()
	h := &hostd.Host{Cfg: cfg, Runner: hostd.ExecRunner{}, Now: time.Now}
	res, err := hostd.BaoRestore(ctx, h, raw, shares, sayErr)
	if err != nil {
		return fail(err)
	}
	if rec, _ := res["recovery"].(map[string]any); rec != nil {
		if list, _ := rec["shares"].([]string); len(list) > 0 {
			fmt.Fprintln(os.Stderr)
			sayErr("NEUER Wiederherstellungsschlüssel - jetzt aufschreiben und getrennt ablegen (wird nicht wieder angezeigt):")
			for i, sh := range list {
				fmt.Fprintf(os.Stderr, "  Teil %d: %s\n", i+1, groupShare(sh))
			}
			sayErr("Ablegen mit Prüfung: rimperio-hostd bao-recovery assistant (fragt einen neuen ab) oder in der Oberfläche.")
			delete(rec, "shares")
		}
	}
	_ = json.NewEncoder(os.Stdout).Encode(res)
	return 0
}
