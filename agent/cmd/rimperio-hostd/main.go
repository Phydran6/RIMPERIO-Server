// ---------------------------------------------------------------------------
// Datei:        main.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        main
// Autor:        Phydran6
// Version:      2026.12.18.23.00.00
//
// Beschreibung: Kommandozeile des Host-Helfers.
//
//                 serve        Dienst (systemd, Konto rimperio-ops)
//                 privileged   root-Teil, nur über sudo vom Dienst gerufen
//                 actions      die Aktionsliste ausgeben
//                 version      Version ausgeben
//
//               Der Host-Helfer ersetzt den früheren Weg des Backends auf den
//               Host (privileged, pid:host, nsenter). Das Backend kann nur
//               noch benannte Aktionen anfragen - keine freien Befehle.
// ---------------------------------------------------------------------------

package main

import (
	"context"
	"fmt"
	"log"
	"os"
	"os/signal"
	"sort"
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
	case "version", "--version", "-v":
		fmt.Println("rimperio-hostd", hostd.Version)
	default:
		usage()
		os.Exit(2)
	}
}

func usage() {
	fmt.Fprintln(os.Stderr, "Aufruf: rimperio-hostd serve|privileged|actions|version")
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
