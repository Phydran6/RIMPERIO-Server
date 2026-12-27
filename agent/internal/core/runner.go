// ---------------------------------------------------------------------------
// Datei:        runner.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.18.00.00
//
// Beschreibung: Herzschlag und Dienstlogik. Als Systemdienst (Windows-Service
//               bzw. systemd/launchd über kardianos/service): im Takt Messwerte
//               erheben, einchecken, mitgegebene Befehle ausführen, Ergebnisse
//               zurückmelden, ab und zu die Inventur erneuern. Dazu Anmeldung,
//               das Ein-/Ausrichten des Dienstes und die vom Server verlangte
//               Deinstallation (Befehl "uninstall", siehe uninstall.go).
//               Vor dem Herunterfahren, Ruhezustand oder Dienst-Stopp sagt
//               der Agent dem Server kurz Bescheid (Goodbye) — so gilt ein
//               ausgeschalteter Arbeitsplatz nicht als ausgefallen.
//               Unter Windows legt er nach jedem Check-in seinen Zustand für
//               das Tray-Programm ab (internal/status). Nach dem ersten
//               Check-in steht "Erster Check-in ok" im Log (für den Installer).
// ---------------------------------------------------------------------------

package core

import (
	"errors"
	"fmt"
	"log"
	"os"
	"os/signal"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/kardianos/service"

	"github.com/Phydran6/RIMPERIO-Server/agent/internal/family"
	"github.com/Phydran6/RIMPERIO-Server/agent/internal/status"
)

var logger service.Logger

func logf(format string, args ...any) {
	msg := fmt.Sprintf(format, args...)
	if logger != nil {
		_ = logger.Info(msg)
	}
	log.Println(msg)
}

// --- Dienst ----------------------------------------------------------------
type program struct {
	cfg       *Config
	stop      chan struct{}
	wg        sync.WaitGroup
	checkLast map[int]time.Time // wann ein Check zuletzt lief
	jobs      chan PendingCommand
	snmp      *snmpScheduler
	logs      logShipper // Logs über den Agent (logship.go)
	family    *family.Keeper
	early     chan struct{} // vorzeitig einchecken (Kindersicherung: gesperrt, Zeit verbraucht)
	checkedIn bool          // nach dem ersten erfolgreichen Check-in seit dem Start
	lastOK    time.Time     // letzter erfolgreicher Check-in (für das Tray-Programm)

	client      atomic.Pointer[Client] // für den Abschiedsgruß aus Stop/Shutdown
	suspended   atomic.Bool            // Rechner schläft gleich: kein Check-in mehr
	uninstalled atomic.Bool            // Token ist weg: kein Abschiedsgruß
	wake        chan struct{}          // nach dem Aufwachen sofort einchecken
	byeOnce     sync.Once
}

// publish legt den Zustand für das Tray-Programm ab (nur Windows, siehe
// internal/status). Fehler dabei sind unwichtig: Der Dienst läuft weiter.
func (p *program) publish(state, msg string) {
	if p.cfg == nil {
		return
	}
	_ = status.Write(status.Status{
		State:       state,
		Message:     msg,
		Server:      p.cfg.ServerURL,
		AgentID:     p.cfg.AgentUID,
		Site:        p.cfg.Site,
		Version:     Version,
		LastCheckin: p.lastOK,
	})
}

// goodbye meldet dem Server, dass der Rechner bewusst geht ("shutdown",
// "sleep", "stop"). Höchstens einmal je Stopp; beim Ruhezustand jedes Mal.
func (p *program) goodbye(reason string) {
	c := p.client.Load()
	if c == nil || p.uninstalled.Load() {
		return
	}
	if err := c.Goodbye(reason); err != nil {
		logf("Abmeldung (%s) nicht zugestellt: %v", reason, err)
		return
	}
	logf("Beim Server abgemeldet (%s).", reason)
}

// liveLoop hält die Warte-Verbindung zum Server offen und führt Aufträge aus,
// sobald sie eingereiht werden — Befehle aus der Oberfläche laufen so sofort,
// nicht erst beim nächsten Check-in. Kennt der Server die Verbindung nicht
// (älterer Server), bleibt es beim Check-in-Takt; nach Fehlern geht es mit
// wachsender Pause weiter.
func (p *program) liveLoop(client *Client) {
	pause := 5 * time.Second
	for {
		select {
		case <-p.stop:
			return
		default:
		}
		resp, err := client.Wait(Capabilities(p.cfg))
		if err != nil {
			wait := pause
			if errors.Is(err, ErrNoWait) {
				wait = 30 * time.Minute
			} else if pause < 2*time.Minute {
				pause *= 2
			}
			select {
			case <-p.stop:
				return
			case <-time.After(wait):
			}
			continue
		}
		pause = 5 * time.Second
		p.family.Set(resp.Family)
		for _, r := range resp.Relay {
			p.handleRelay(client, r)
		}
		for _, c := range resp.Commands {
			p.dispatchLive(client, c)
		}
	}
}

// dispatchLive führt einen sofort zugestellten Auftrag aus: lange Aufträge
// über den Hintergrund-Arbeiter, alles andere nebenher in eigener Goroutine.
func (p *program) dispatchLive(client *Client, c PendingCommand) {
	if c.Kind == "uninstall" {
		return // läuft nur über den Check-in (der Server stellt sie hier nicht zu)
	}
	if longRunning(c.Kind) && p.jobs != nil {
		select {
		case p.jobs <- c:
			logf("Auftrag #%d (%s) sofort eingereiht.", c.ID, c.Kind)
		default:
			_ = client.SendResults([]CommandResult{{ID: c.ID, Status: "error", ExitCode: intPtr(1),
				Stderr: "Warteschlange des Agents ist voll — später erneut versuchen."}})
		}
		return
	}
	go func() {
		logf("Führe Befehl #%d sofort aus (%s).", c.ID, c.Kind)
		res := HandleCommand(c, client)
		for attempt := 0; attempt < 5; attempt++ {
			if err := client.SendResults([]CommandResult{res}); err == nil {
				return
			}
			time.Sleep(10 * time.Second)
		}
	}()
}

// worker arbeitet lange Aufträge (Patch-Suche, Installation, Docker) der Reihe
// nach ab — neben dem Check-in, damit der Rechner währenddessen online bleibt.
// Nacheinander, weil sich Windows Update und Paketmanager nicht gern teilen.
func (p *program) worker(client *Client) {
	for {
		select {
		case <-p.stop:
			return
		case c := <-p.jobs:
			logf("Starte langen Auftrag #%d (%s).", c.ID, c.Kind)
			res := HandleCommand(c, client)
			for attempt := 0; attempt < 10; attempt++ {
				if err := client.SendResults([]CommandResult{res}); err == nil {
					break
				} else {
					logf("Ergebnis #%d senden fehlgeschlagen (%v) — neuer Versuch.", c.ID, err)
				}
				select {
				case <-p.stop:
					return
				case <-time.After(30 * time.Second):
				}
			}
			logf("Langer Auftrag #%d (%s) fertig: %s.", c.ID, c.Kind, res.Status)
		}
	}
}

func (p *program) Start(s service.Service) error {
	cfg, err := Load()
	if err != nil || cfg.AgentToken == "" {
		// Noch nicht angemeldet? Dann gelten die Eckdaten, die der MSI-Installer
		// in die Registry geschrieben hat — auch vor einer älteren, noch nicht
		// angemeldeten Konfiguration. So greift eine Neuinstallation mit
		// korrigierter Server-Adresse oder neuem Schlüssel.
		if boot, berr := bootstrapFromSystem(); berr == nil {
			cfg, err = boot, nil
		} else if err != nil {
			return fmt.Errorf("keine Konfiguration und kein Bootstrap: %w", berr)
		}
	}
	if cfg.AgentToken != "" {
		clearBootstrapSecret() // auch nach einer MSI-Reparatur
	}
	p.cfg = cfg
	p.stop = make(chan struct{})
	p.checkLast = map[int]time.Time{}
	p.wake = make(chan struct{}, 1)
	p.early = make(chan struct{}, 1)
	family.Helper = filepath.Join(HomeDir(), "lib", "rimperio-helper")
	p.family = family.New(ConfigDir(), logf)
	p.wg.Add(1)
	go p.run()
	return nil
}

func (p *program) Stop(s service.Service) error {
	p.byeOnce.Do(func() { p.goodbye("stop") })
	return p.halt()
}

// Shutdown ruft der Dienstmanager unter Windows beim Herunterfahren oder
// Neustart des Rechners (statt Stop). Mit Schnellstart kommt das nicht an —
// dafür gibt es das Energieereignis (power_windows.go).
func (p *program) Shutdown(s service.Service) error {
	p.byeOnce.Do(func() { p.goodbye("shutdown") })
	return p.halt()
}

func (p *program) halt() error {
	if p.stop != nil {
		close(p.stop)
	}
	// Höchstens 15 s warten: Ein langer Befehl soll weder den Stopp noch eine
	// Deinstallation aufhalten (das MSI wartet auf den Dienst).
	done := make(chan struct{})
	go func() { p.wg.Wait(); close(done) }()
	select {
	case <-done:
	case <-time.After(15 * time.Second):
		logf("Laufender Befehl blockiert den Stopp — beende trotzdem.")
	}
	p.publish(status.StateStopped, "")
	return nil
}

func (p *program) run() {
	defer p.wg.Done()

	// Kindersicherung zuerst: Der gespeicherte Plan gilt auch, wenn der Server
	// gerade nicht zu erreichen ist.
	familyStop, familyDone := make(chan struct{}), make(chan struct{})
	go func() {
		defer close(familyDone)
		p.family.Run(familyStop, func() {
			select {
			case p.early <- struct{}{}:
			default:
			}
		})
	}()
	defer func() { close(familyStop); <-familyDone }()

	// Erster Start nach einer MSI-Installation: Es liegt nur ein Geheimnis,
	// noch kein Token vor. Dann meldet sich der Agent jetzt selbst an und
	// versucht es geduldig erneut, falls der Server gerade nicht erreichbar ist.
	if p.cfg.AgentToken == "" {
		// Schon vor der Inventur: Sie dauert auf langsamen Rechnern über 30 s,
		// so lange stünde das Tray-Programm ohne jeden Zustand da.
		p.publish(status.StateEnrolling, "")
	}
	for p.cfg.AgentToken == "" {
		if err := p.selfEnroll(); err != nil {
			logf("Selbst-Anmeldung fehlgeschlagen: %v — neuer Versuch in 30s.", err)
			p.publish(status.StateEnrolling, err.Error())
			select {
			case <-p.stop:
				return
			case <-time.After(30 * time.Second):
				continue
			}
		}
	}

	SetClusterNodes(p.cfg.ClusterNodes)
	client := NewClient(p.cfg.ServerURL, p.cfg.AgentToken, p.cfg.Insecure)
	p.client.Store(client)
	stopPower := watchPower(func() {
		p.suspended.Store(true)
		p.goodbye("sleep")
	}, func() {
		p.suspended.Store(false)
		select {
		case p.wake <- struct{}{}:
		default:
		}
	})
	defer stopPower()
	logf("RIMPERIO-Agent %s startet. Server: %s, Takt: %ds", Version, p.cfg.ServerURL, p.cfg.Interval)
	p.jobs = make(chan PendingCommand, 32)
	p.snmp = newSnmpScheduler()
	go p.worker(client)

	if err := client.SendInventory(CollectInventory()); err != nil {
		logf("Inventur zu Beginn fehlgeschlagen: %v", err)
	}

	interval := time.Duration(p.cfg.Interval) * time.Second
	if interval < 10*time.Second {
		interval = 60 * time.Second
	}

	if p.cycle(client) { // sofort, nicht erst nach einem Takt
		return // deinstalliert — der Dienst wird gleich gestoppt
	}
	// Erst nach dem ersten Check-in: Der räumt beim Server die Aufträge ab,
	// die der vorige Prozess nicht mehr fertig bekommen hat.
	go p.liveLoop(client)
	if runtime.GOOS == "linux" {
		go watchMdstat("/proc/mdstat", raidWatchEvery, p.stop, func() {
			logf("RAID-Zustand hat sich geändert — checke sofort ein.")
			markRaidDue()
			select {
			case p.early <- struct{}{}:
			default:
			}
		})
	}
	lastInv := time.Now()

	ticker := time.NewTicker(interval)
	defer ticker.Stop()
	for {
		select {
		case <-p.stop:
			logf("RIMPERIO-Agent hält an.")
			return
		case <-p.wake:
			logf("Rechner ist aufgewacht — checke sofort ein.")
			if p.cycle(client) {
				return
			}
		case <-p.early:
			if p.cycle(client) {
				return
			}
		case <-ticker.C:
			if p.cycle(client) {
				return
			}
			if time.Since(lastInv) > 30*time.Minute {
				if err := client.SendInventory(CollectInventory()); err == nil {
					lastInv = time.Now()
				}
			}
		}
	}
}

// cycle ist ein einzelner Takt: Messwerte, Check-in, Befehle, Checks. Liefert
// true, wenn der Server die Deinstallation verlangt hat und sie läuft.
func (p *program) cycle(client *Client) (uninstalled bool) {
	if p.suspended.Load() {
		return false // gleich im Ruhezustand: der Server hat das Goodbye schon
	}
	tel := CollectTelemetry()
	skipped := p.logs.skipped.pending()
	raid := DueRaid()
	resp, err := client.Checkin(CheckinRequest{
		Version:   Version,
		LocalIP:   LocalIP(),
		Telemetry: &tel,
		Restarted: !p.checkedIn,
		Raid:      raid,
		HwHealth:  DueHwHealth(),
		// Hyper-V-Host: VMs, Speicher, Replikation (hyperv.go)
		Hypervisor: DueHypervisor(),
		LogNoise:   skipped,
		Family:     p.family.Report(),
	})
	if err != nil {
		logf("Check-in fehlgeschlagen: %v", err)
		if raid != nil {
			markRaidDue() // nicht angekommen: beim nächsten Check-in wieder mitschicken
		}
		p.publish(status.StateError, err.Error())
		return false
	}
	p.logs.skipped.reported(skipped)
	first := !p.checkedIn
	p.checkedIn = true
	p.lastOK = time.Now()
	p.publish(status.StateOK, "")
	p.family.Set(resp.Family)

	// Cluster: Ausweichziele merken (auch über einen Neustart hinweg).
	var nodes []string
	if resp.Cluster != nil {
		nodes = resp.Cluster.Nodes
	}
	if SetClusterNodes(nodes) {
		p.cfg.ClusterNodes = ClusterNodes()
		if err := p.cfg.Save(); err != nil {
			logf("Cluster-Knoten nicht gespeichert: %v", err)
		} else if len(p.cfg.ClusterNodes) > 0 {
			logf("Cluster: Ausweichziele %s", strings.Join(p.cfg.ClusterNodes, ", "))
		}
	}

	// Befehle ausführen (gewöhnliche Shell oder eingebaute Aktionen wie Patch).
	// Lange Aufträge gehen an den Hintergrund-Arbeiter.
	if len(resp.Commands) > 0 {
		results := make([]CommandResult, 0, len(resp.Commands))
		for _, c := range resp.Commands {
			if c.Kind == "uninstall" {
				// Was schon lief, noch melden — danach gibt es kein Token mehr.
				_ = client.SendResults(results)
				p.uninstalled.Store(true)
				uninstallRequested(client, true)
				return true
			}
			if longRunning(c.Kind) && p.jobs != nil {
				select {
				case p.jobs <- c:
					logf("Auftrag #%d (%s) eingereiht.", c.ID, c.Kind)
				default:
					results = append(results, CommandResult{ID: c.ID, Status: "error", ExitCode: intPtr(1),
						Stderr: "Warteschlange des Agents ist voll — später erneut versuchen."})
				}
				continue
			}
			logf("Führe Befehl #%d aus (%s).", c.ID, c.Kind)
			results = append(results, HandleCommand(c, client))
		}
		if err := client.SendResults(results); err != nil {
			logf("Ergebnisse senden fehlgeschlagen: %v", err)
		}
	}

	// Erst nach den Befehlen: Eine eingereihte Deinstallation kehrt oben schon
	// zurück. install-agent.sh wartet auf diese Zeile.
	if first {
		logf("Erster Check-in ok — mit dem Server verbunden.")
	}

	// Fällige Checks ausführen.
	p.runDueChecks(client, resp.Checks)

	// Logs über den Agent: an/aus und Mindeststufe kommen mit dem Check-in.
	p.logs.apply(client, p.stop, resp.Logs)

	// Zugewiesene SNMP-Geräte abfragen (nebenher, eine Runde zur Zeit).
	if p.snmp != nil {
		if due := p.snmp.due(resp.Snmp); len(due) > 0 {
			go p.snmp.run(client, due)
		}
	}
	return false
}

// runDueChecks führt jene Checks aus, deren Intervall abgelaufen ist, und meldet
// die Ergebnisse zurück.
func (p *program) runDueChecks(client *Client, specs []CheckSpec) {
	now := time.Now()
	out := make([]CheckResultOut, 0)
	for _, spec := range specs {
		interval := time.Duration(spec.Interval) * time.Second
		if interval < 30*time.Second {
			interval = 30 * time.Second
		}
		if last, ok := p.checkLast[spec.ID]; ok && now.Sub(last) < interval {
			continue
		}
		p.checkLast[spec.ID] = now
		out = append(out, RunCheck(spec))
	}
	if len(out) > 0 {
		if err := client.SendCheckResults(out); err != nil {
			logf("Check-Ergebnisse senden fehlgeschlagen: %v", err)
		}
	}
}

// --- Anmeldung -------------------------------------------------------------

// enrollRequest baut die Anmeldung aus der frisch erhobenen Inventur.
func enrollRequest(secret, site, desc string) EnrollRequest {
	inv := CollectInventory()
	if inv.Hostname == "" {
		if h, err := os.Hostname(); err == nil {
			inv.Hostname = h
		}
	}
	return EnrollRequest{
		EnrollSecret: secret,
		Hostname:     inv.Hostname,
		OS:           inv.OS,
		Platform:     inv.Platform,
		Arch:         inv.Arch,
		Version:      Version,
		LocalIP:      inv.LocalIP,
		Site:         site,
		Description:  desc,
	}
}

// EnrollAndSave meldet den Agent am Server an und legt die Konfiguration mit
// dem erhaltenen Token ab. Für die manuelle/PowerShell-Einrichtung.
func EnrollAndSave(server, secret, site, desc string, insecure bool) (*EnrollResponse, error) {
	// Erst prüfen, ob die Konfiguration geschrieben werden kann: Nach der
	// Anmeldung gilt das Gerät am Server als angemeldet, und die Einladung ist
	// verbraucht - scheitert dann das Speichern, kommt man nur noch über die
	// Oberfläche weiter.
	if err := PrepareConfig(); err != nil {
		return nil, fmt.Errorf("vor der Anmeldung: %w", err)
	}
	client := NewClient(server, "", insecure)
	res, err := client.Enroll(enrollRequest(secret, site, desc))
	if err != nil {
		return nil, err
	}
	cfg := &Config{
		ServerURL:   server,
		AgentUID:    res.AgentUID,
		AgentToken:  res.AgentToken,
		Interval:    res.CheckinInterval,
		Site:        site,
		Description: desc,
		Insecure:    insecure,
	}
	if err := cfg.Save(); err != nil {
		return nil, fmt.Errorf("Konfiguration speichern: %w", err)
	}
	return res, nil
}

// Bootstrap legt die Konfiguration an, ohne das Netz zu berühren: Server und
// Enrollment-Geheimnis werden hinterlegt, die eigentliche Anmeldung passiert
// beim ersten Dienststart. So braucht der MSI-Installer keine Verbindung.
func Bootstrap(server, secret, site, desc string, insecure bool) error {
	cfg := &Config{
		ServerURL:    server,
		Interval:     60,
		Site:         site,
		Description:  desc,
		Insecure:     insecure,
		EnrollSecret: secret,
	}
	if err := cfg.Save(); err != nil {
		return fmt.Errorf("Konfiguration speichern: %w", err)
	}
	return nil
}

// selfEnroll meldet den Agent anhand des hinterlegten Geheimnisses an und
// löscht dieses danach aus der Konfiguration.
func (p *program) selfEnroll() error {
	if p.cfg.EnrollSecret == "" {
		return fmt.Errorf("kein Enrollment-Geheimnis hinterlegt")
	}
	client := NewClient(p.cfg.ServerURL, "", p.cfg.Insecure)
	res, err := client.Enroll(enrollRequest(p.cfg.EnrollSecret, p.cfg.Site, p.cfg.Description))
	if err != nil {
		return err
	}
	p.cfg.AgentUID = res.AgentUID
	p.cfg.AgentToken = res.AgentToken
	if res.CheckinInterval > 0 {
		p.cfg.Interval = res.CheckinInterval
	}
	p.cfg.EnrollSecret = "" // Geheimnis nicht länger als nötig aufbewahren.
	if err := p.cfg.Save(); err != nil {
		return fmt.Errorf("Konfiguration speichern: %w", err)
	}
	clearBootstrapSecret()
	logf("Selbst-Anmeldung erfolgreich. Agent-ID: %s", res.AgentUID)
	return nil
}

// --- Dienststeuerung -------------------------------------------------------
func svcConfig() *service.Config {
	return &service.Config{
		Name:        "rimperio-agent",
		DisplayName: "RIMPERIO Agent",
		Description: "RIMPERIO — Remote Monitoring & Management Agent.",
		Arguments:   []string{"run"},
	}
}

func newService() (service.Service, error) {
	s, err := service.New(&program{}, svcConfig())
	if err != nil {
		return nil, err
	}
	if l, err := s.Logger(nil); err == nil {
		logger = l
	}
	return s, nil
}

// ServiceControl führt eine Dienstaktion aus: install, uninstall, start, stop, restart.
func ServiceControl(action string) error {
	s, err := newService()
	if err != nil {
		return err
	}
	return service.Control(s, action)
}

// RunService läuft als Dienst (blockiert bis zum Stopp durch den Dienstmanager).
func RunService() error {
	s, err := newService()
	if err != nil {
		return err
	}
	return s.Run()
}

// RunForeground läuft ohne Dienstmanager im Vordergrund, bis SIGTERM/SIGINT
// kommt — für Paketformen, deren Startskript den Prozess selbst verwaltet
// (Paket, Container).
func RunForeground() error {
	p := &program{}
	if err := p.Start(nil); err != nil {
		return err
	}
	sig := make(chan os.Signal, 1)
	signal.Notify(sig, os.Interrupt, syscall.SIGTERM)
	select {
	case <-sig:
	case <-p.done():
	}
	return p.Stop(nil)
}

// done ist zu, sobald die Hauptschleife endet (etwa nach einer Deinstallation).
func (p *program) done() <-chan struct{} {
	ch := make(chan struct{})
	go func() { p.wg.Wait(); close(ch) }()
	return ch
}

// RunOnce führt genau einen Takt aus — zum Prüfen der Einrichtung.
func RunOnce() error {
	cfg, err := Load()
	if err != nil {
		return err
	}
	client := NewClient(cfg.ServerURL, cfg.AgentToken, cfg.Insecure)
	if err := client.SendInventory(CollectInventory()); err != nil {
		return fmt.Errorf("Inventur: %w", err)
	}
	tel := CollectTelemetry()
	resp, err := client.Checkin(CheckinRequest{Version: Version, LocalIP: LocalIP(), Telemetry: &tel, Raid: DueRaid(), HwHealth: DueHwHealth(), Hypervisor: DueHypervisor()})
	if err != nil {
		return fmt.Errorf("Check-in: %w", err)
	}
	logf("Check-in ok. CPU %.0f%%, RAM %.0f%%, %d Befehl(e), %d Check(s).",
		tel.CPUPercent, tel.MemPercent, len(resp.Commands), len(resp.Checks))
	results := make([]CommandResult, 0, len(resp.Commands))
	for _, c := range resp.Commands {
		if c.Kind == "uninstall" {
			_ = client.SendResults(results)
			uninstallRequested(client, false)
			return nil
		}
		results = append(results, HandleCommand(c, client))
	}
	if err := client.SendResults(results); err != nil {
		return err
	}
	crs := make([]CheckResultOut, 0, len(resp.Checks))
	for _, spec := range resp.Checks {
		crs = append(crs, RunCheck(spec))
	}
	if err := client.SendCheckResults(crs); err != nil {
		return err
	}
	snmp := make([]SnmpResult, 0, len(resp.Snmp))
	for _, t := range resp.Snmp {
		snmp = append(snmp, pollSnmp(t))
	}
	return client.SendSnmpResults(snmp)
}
