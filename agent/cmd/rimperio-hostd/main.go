// ---------------------------------------------------------------------------
// Datei:        main.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        main
// Autor:        Phydran6
// Version:      2027.01.01.20.00.00
//
// Beschreibung: Kommandozeile des Host-Helfers.
//
//                 serve        Dienst (systemd, Konto rimperio-ops)
//                 privileged   root-Teil, nur über sudo vom Dienst gerufen
//                 actions      die Aktionsliste ausgeben
//                 version      Version ausgeben
//                 ssh-setup    Zertifizierungsstelle und sshd für das Terminal
//                              einrichten (root; install-hostd.sh)
//                 terminal-user <konto>
//                              Konto für das Terminal im Browser setzen (root)
//                 ssh-keys     Konten mit SSH-Schlüsseln als JSON (root; vom
//                              root-Teil außerhalb der Sandbox gerufen)
//                 bao-setup    OpenBao initialisieren, entsperren und einrichten,
//                              Datenbank auf kurzlebige Konten umstellen
//                              (root; install.sh und Update; --no-db: ohne;
//                              im Cluster nur mit --cluster von rimperio-cluster)
//                 db-static    Notweg: Datenbank wieder mit Passwort in der .env
//                 bao-status   Zustand von OpenBao als JSON (ohne Geheimnisse)
//                 bao-unseal, bao-recovery, bao-seal, bao-snapshot, bao-restore
//                              Entsperren, Wiederherstellungsschlüssel, TPM
//                              (root; siehe recovery.go)
//                 passkey-add <code>, passkey-list, passkey-remove <fingerabdruck>
//                              Passkeys für die Freigabe von Releases (root;
//                              rimperio-trust.sh, siehe passkey.go)
//                 release-approval <produkt> <version>
//                              gültige Freigabe? Dann ihr Manifest ausgeben
//                              (root; rimperio-update.sh)
//                 mtls-reset   Token wieder annehmen und die Kopie für das
//                              Backend neu anlegen (root; Rückfall des Updates
//                              auf einen Stand ohne mTLS)
//                 bao-cluster  OpenBao im Zwei-Knoten-Cluster (root; nur
//                              rimperio-cluster): status [--kv] | set <ich> <partner>
//                              | unset | lead [--force] [--drop-peer] | follow
//                              | handover | seal | key-export | key-import
//
//               Der Host-Helfer ersetzt den früheren Weg des Backends auf den
//               Host (privileged, pid:host, nsenter). Das Backend kann nur
//               noch benannte Aktionen anfragen - keine freien Befehle.
// ---------------------------------------------------------------------------

package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"os"
	"os/signal"
	"sort"
	"strings"
	"syscall"
	"time"

	"github.com/Phydran6/RIMPERIO-Server/agent/internal/hostd"
)

func main() {
	if len(os.Args) < 2 {
		usage()
		os.Exit(2)
	}
	configFile := os.Getenv("RIMPERIO_HOSTD_CONFIG")
	if configFile == "" || os.Args[1] == "privileged" {
		// Der root-Teil nimmt nie eine Einstellungsdatei aus der Umgebung.
		configFile = hostd.DefaultConfigFile
	}
	switch os.Args[1] {
	case "serve":
		os.Exit(serve(configFile))
	case "privileged":
		os.Exit(hostd.RunPrivileged(os.Stdin, os.Stdout, configFile))
	case "actions":
		names := make([]string, 0, len(hostd.Actions))
		for n, a := range hostd.Actions {
			mark := ""
			if a.Privileged {
				mark = " (root)"
			}
			names = append(names, n+mark)
		}
		sort.Strings(names)
		for _, n := range names {
			fmt.Println(n)
		}
	case "ssh-setup":
		os.Exit(sshSetup(configFile))
	case "bao-setup":
		os.Exit(baoSetup(configFile, hasArg(os.Args[2:], "--no-db"), hasArg(os.Args[2:], "--cluster")))
	case "db-static":
		os.Exit(dbStatic(configFile))
	case "mtls-reset":
		os.Exit(mtlsReset(configFile))
	case "bao-cluster":
		os.Exit(baoCluster(configFile, os.Args[2:]))
	case "bao-unseal":
		os.Exit(baoUnsealCmd(configFile, os.Args[2:]))
	case "bao-recovery":
		os.Exit(baoRecoveryCmd(configFile, os.Args[2:]))
	case "bao-snapshot":
		os.Exit(baoSnapshotCmd(configFile, os.Args[2:]))
	case "bao-restore":
		os.Exit(baoRestoreCmd(configFile, os.Args[2:]))
	case "bao-seal":
		os.Exit(baoSealCmd(configFile, os.Args[2:]))
	case "bao-status":
		cfg, err := hostd.LoadConfig(configFile)
		if err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		_ = json.NewEncoder(os.Stdout).Encode(hostd.BaoStatus(ctx, cfg))
	case "terminal-user":
		if len(os.Args) != 3 {
			usage()
			os.Exit(2)
		}
		if os.Geteuid() != 0 {
			fmt.Fprintln(os.Stderr, "Bitte als root (sudo).")
			os.Exit(1)
		}
		if _, err := hostd.LoadConfig(configFile); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		if problem, _ := hostd.TerminalUserProblem(context.Background(), hostd.ExecRunner{}, os.Args[2]); problem != "" {
			fmt.Fprintln(os.Stderr, "Nicht übernommen: "+problem)
			os.Exit(1)
		}
		if err := hostd.SetTerminalUser(configFile, os.Args[2]); err != nil {
			fmt.Fprintln(os.Stderr, err)
			os.Exit(1)
		}
		os.Exit(sshSetup(configFile))
	case "ssh-keys":
		if os.Geteuid() != 0 {
			fmt.Fprintln(os.Stderr, "Bitte als root.")
			os.Exit(1)
		}
		_ = json.NewEncoder(os.Stdout).Encode(hostd.SSHKeyAccounts())
	case "passkey-add", "passkey-list", "passkey-remove", "release-approval":
		os.Exit(passkeyCmd(os.Args[1], os.Args[2:]))
	case "version", "--version", "-v":
		fmt.Println("rimperio-hostd", hostd.Version)
	default:
		usage()
		os.Exit(2)
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, "Aufruf: rimperio-hostd serve|privileged|actions|version|ssh-setup|terminal-user <konto>|ssh-keys|bao-setup [--no-db] [--cluster]|bao-status|bao-unseal [--boot]|bao-recovery ...|bao-snapshot --out F|bao-restore --bundle F|bao-seal ...|bao-cluster ...|db-static|mtls-reset|passkey-add <code>|passkey-list|passkey-remove <fingerabdruck>|release-approval <produkt> <version>")
}

func baoCluster(configFile string, args []string) int {
	if os.Geteuid() != 0 {
		fmt.Fprintln(os.Stderr, "Bitte als root (sudo).")
		return 1
	}
	if len(args) == 0 {
		usage()
		return 2
	}
	cfg, err := hostd.LoadConfig(configFile)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	h := &hostd.Host{Cfg: cfg, Runner: hostd.ExecRunner{}, Now: time.Now}
	say := func(s string) { fmt.Fprintln(os.Stderr, "[rimperio-hostd] "+s) }
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	flag := func(name string) bool {
		for _, a := range args[1:] {
			if a == name {
				return true
			}
		}
		return false
	}
	switch args[0] {
	case "status":
		res := hostd.BaoClusterStatus(ctx, h)
		if flag("--kv") {
			for _, line := range hostd.StatusKV(res) {
				fmt.Println(line)
			}
			return 0
		}
		_ = json.NewEncoder(os.Stdout).Encode(res)
		return 0
	case "set":
		if len(args) != 3 {
			usage()
			return 2
		}
		err = hostd.BaoClusterSet(cfg, args[1], args[2])
	case "unset":
		err = hostd.BaoClusterUnset(cfg)
	case "lead":
		err = hostd.BaoClusterLead(ctx, h, flag("--force"), flag("--drop-peer"), say)
	case "follow":
		err = hostd.BaoClusterFollow(ctx, h, say)
	case "handover":
		err = hostd.BaoClusterHandover(ctx, h, say)
	case "seal":
		err = hostd.BaoClusterSeal(ctx, cfg)
	case "key-export":
		var raw []byte
		if raw, err = hostd.BaoKeyExport(cfg); err == nil {
			_, err = os.Stdout.Write(append(raw, '\n'))
		}
	case "key-import":
		var raw []byte
		if raw, err = io.ReadAll(io.LimitReader(os.Stdin, 1<<16)); err == nil {
			err = hostd.BaoKeyImport(cfg, raw)
		}
	default:
		usage()
		return 2
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "[rimperio-hostd] FEHLER: "+err.Error())
		return 1
	}
	return 0
}

func sshSetup(configFile string) int {
	if os.Geteuid() != 0 {
		fmt.Fprintln(os.Stderr, "Bitte als root (sudo).")
		return 1
	}
	cfg, err := hostd.LoadConfig(configFile)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	say := func(s string) { fmt.Println("[rimperio-hostd] " + s) }
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	if err := hostd.SetupSSH(ctx, cfg, hostd.ExecRunner{}, say); err != nil {
		fmt.Fprintln(os.Stderr, "[rimperio-hostd] FEHLER: "+err.Error())
		return 1
	}
	return 0
}

// baoSetup: OpenBao initialisieren, entsperren, einrichten (Installer,
// Update). Wartet bis zu 90 s, bis der Container antwortet. Danach (ohne
// --no-db) die Datenbank auf kurzlebige Konten - install-hostd.sh nimmt
// --no-db, weil ein Update dort noch zurückrollen kann. Im Cluster stellt
// nur --cluster um (ruft rimperio-cluster, siehe bao_db.go).
func hasArg(args []string, name string) bool {
	for _, a := range args {
		if a == name {
			return true
		}
	}
	return false
}

func baoSetup(configFile string, noDB, cluster bool) int {
	if os.Geteuid() != 0 {
		fmt.Fprintln(os.Stderr, "Bitte als root (sudo).")
		return 1
	}
	cfg, err := hostd.LoadConfig(configFile)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	say := func(s string) { fmt.Println("[rimperio-hostd] " + s) }
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Minute)
	defer cancel()
	end := time.Now().Add(90 * time.Second)
	var st *hostd.BaoState
	for {
		st, err = hostd.BaoEnsure(ctx, cfg, say)
		if err == nil || !strings.Contains(err.Error(), "nicht erreichbar") || time.Now().After(end) {
			break
		}
		time.Sleep(3 * time.Second)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "[rimperio-hostd] FEHLER: "+err.Error())
		return 1
	}
	say("OpenBao bereit")
	if noDB {
		return 0
	}
	h := &hostd.Host{Cfg: cfg, Runner: hostd.ExecRunner{}, Now: time.Now}
	if err := hostd.BaoDBSetup(ctx, h, st, cluster, say); err != nil {
		fmt.Fprintln(os.Stderr, "[rimperio-hostd] Datenbank: "+err.Error())
		return 5
	}
	return 0
}

func dbStatic(configFile string) int {
	if os.Geteuid() != 0 {
		fmt.Fprintln(os.Stderr, "Bitte als root (sudo).")
		return 1
	}
	cfg, err := hostd.LoadConfig(configFile)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	say := func(s string) { fmt.Println("[rimperio-hostd] " + s) }
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	h := &hostd.Host{Cfg: cfg, Runner: hostd.ExecRunner{}, Now: time.Now}
	if err := hostd.DBStatic(ctx, h, say); err != nil {
		fmt.Fprintln(os.Stderr, "[rimperio-hostd] FEHLER: "+err.Error())
		return 1
	}
	return 0
}

func mtlsReset(configFile string) int {
	if os.Geteuid() != 0 {
		fmt.Fprintln(os.Stderr, "Bitte als root (sudo).")
		return 1
	}
	cfg, err := hostd.LoadConfig(configFile)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		return 1
	}
	if err := hostd.MTLSReset(cfg); err != nil {
		fmt.Fprintln(os.Stderr, "[rimperio-hostd] FEHLER: "+err.Error())
		return 1
	}
	fmt.Println("[rimperio-hostd] Token gilt wieder (mTLS nicht mehr erzwungen)")
	return 0
}

func serve(configFile string) int {
	logger := log.New(os.Stdout, "", 0)
	if os.Geteuid() == 0 {
		logger.Print("Warnung: rimperio-hostd läuft als root - vorgesehen ist das Konto " + hostd.ServiceUser)
	}
	cfg, err := hostd.LoadConfig(configFile)
	if err != nil {
		logger.Printf("Einstellungen (%s): %v", configFile, err)
		return 1
	}
	token, err := cfg.ReadToken()
	if err != nil {
		logger.Printf("Token (%s): %v", cfg.TokenFile, err)
		return 1
	}
	h := &hostd.Host{
		Cfg:        cfg,
		Runner:     hostd.ExecRunner{},
		Now:        time.Now,
		Privileged: hostd.SudoCaller(cfg.Binary),
	}
	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGTERM, os.Interrupt)
	defer stop()
	if err := hostd.NewServer(h, token, logger).Serve(ctx); err != nil {
		logger.Print(err)
		return 1
	}
	return 0
}
