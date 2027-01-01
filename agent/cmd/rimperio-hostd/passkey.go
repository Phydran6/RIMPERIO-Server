// ---------------------------------------------------------------------------
// Datei:        passkey.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        main
// Autor:        Phydran6
// Version:      2027.01.01.20.00.00
//
// Beschreibung: Kommandozeile für die Freigabe von Releases mit Passkey
//               (rimperio-trust.sh, rimperio-update.sh). Die Ordner stehen fest;
//               RIMPERIO_TRUST_DIR und RIMPERIO_STATE_DIR sind für die Tests.
//               Den Dienst und seinen root-Teil erreichen sie nicht.
// ---------------------------------------------------------------------------

package main

import (
	"fmt"
	"os"

	"github.com/Phydran6/RIMPERIO-Server/agent/internal/hostd"
)

func passkeyCmd(cmd string, args []string) int {
	fail := func(err any) int {
		fmt.Fprintln(os.Stderr, "Fehler:", err)
		return 1
	}
	if os.Geteuid() != 0 {
		return fail("Bitte als root (sudo).")
	}
	cfg := hostd.DefaultConfig()
	if d := os.Getenv("RIMPERIO_TRUST_DIR"); d != "" {
		cfg.TrustDir = d
	}
	if d := os.Getenv("RIMPERIO_STATE_DIR"); d != "" {
		cfg.StateDir = d
	}
	if want := map[string]int{"passkey-add": 1, "passkey-list": 0, "passkey-remove": 1, "release-approval": 2}[cmd]; len(args) != want {
		usage()
		return 2
	}
	if cmd == "release-approval" {
		manifest, err := hostd.LoadApproval(cfg, args[0], args[1])
		if err != nil {
			return fail(err)
		}
		fmt.Print(manifest)
		return 0
	}
	keys, err := hostd.LoadPasskeys(cfg.TrustDir)
	if err != nil {
		return fail(err)
	}
	switch cmd {
	case "passkey-list":
		for _, k := range keys {
			fmt.Println(k.Fingerprint(), "passkey", k.RP, k.Name)
		}
		return 0
	case "passkey-add":
		k, err := hostd.ParsePasskeyCode(args[0])
		if err != nil {
			return fail(err)
		}
		for _, old := range keys {
			if old.ID == k.ID {
				fmt.Println("Schon hinterlegt:", old.Fingerprint())
				return 0
			}
		}
		if err := hostd.SavePasskeys(cfg.TrustDir, append(keys, k)); err != nil {
			return fail(err)
		}
		fmt.Printf("Hinterlegt: %s (%s, %s)\n", k.Fingerprint(), k.Name, k.Origin)
		return 0
	}
	rest := []hostd.Passkey{}
	for _, k := range keys {
		if k.Fingerprint() != args[0] {
			rest = append(rest, k)
		}
	}
	if len(rest) == len(keys) {
		return fail("Diesen Fingerabdruck gibt es hier nicht.")
	}
	// Leere Liste heißt: Pflicht gilt weiter, aber kein Passkey passt. Ob das
	// gewollt ist, entscheidet rimperio-trust.sh.
	if err := hostd.SavePasskeys(cfg.TrustDir, rest); err != nil {
		return fail(err)
	}
	fmt.Println("Entfernt:", args[0])
	return 0
}
