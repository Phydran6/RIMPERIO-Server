//go:build windows

// ---------------------------------------------------------------------------
// Datei:        main_windows.go
// Projekt:      RIMPERIO — Agent (Tray-Programm)
// Paket:        main
// Autor:        Phydran6
// Version:      2026.12.01.12.00.00
//
// Beschreibung: RIMPERIO-Symbol im Infobereich der Taskleiste. Läuft als der
//               angemeldete Benutzer (Autostart über HKLM\…\Run, Startmenü-
//               Eintrag „RIMPERIO Agent“) und zeigt, was der Dienst gerade tut:
//
//                 * Dienst läuft / angehalten / nicht installiert,
//                 * mit Server verbunden, letzte Meldung, letzter Fehler,
//                 * Weboberfläche öffnen, Dienst neu starten (fragt per UAC),
//                 * Info (Version, Agent-ID, Standort).
//
//               Den Zustand legt der Dienst in HKLM\SOFTWARE\RIMPERIO\Agent\
//               Status ab (internal/status) — die Konfiguration mit dem Token
//               bleibt SYSTEM vorbehalten. Das Tray-Programm hat selbst keinen
//               Zugang zum Server und braucht keine Rechte.
//
//               Je Sitzung läuft höchstens eine Instanz; in Sitzung 0 (Dienste,
//               Installation als SYSTEM) beendet es sich sofort.
//
// Bauen:        build-agent.ps1 (mit Symbol, Manifest und -H windowsgui)
// ---------------------------------------------------------------------------

package main

import (
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"time"

	"fyne.io/systray"
	"golang.org/x/sys/windows"

	"github.com/Phydran6/RIMPERIO-Server/agent/internal/brand"
	"github.com/Phydran6/RIMPERIO-Server/agent/internal/status"
)

// version setzt build-agent.ps1 per -ldflags "-X main.version=…".
var version = "dev"

const (
	serviceName = "rimperio-agent"
	appTitle    = "RIMPERIO Agent"
	refresh     = 10 * time.Second
	// Ohne neue Meldung so lange: Der Dienst hängt oder schreibt nicht mehr.
	staleAfter = 10 * time.Minute
)

func main() {
	// Nicht in Sitzung 0: Dort sieht niemand ein Symbol (z. B. wenn das MSI
	// als SYSTEM verteilt wird und am Ende das Tray-Programm startet).
	var session uint32
	if windows.ProcessIdToSessionId(windows.GetCurrentProcessId(), &session) == nil && session == 0 {
		return
	}
	// Eine Instanz je Sitzung.
	name, _ := windows.UTF16PtrFromString(`Local\RIMPERIO-Tray`)
	h, err := windows.CreateMutex(nil, false, name)
	if err == windows.ERROR_ALREADY_EXISTS {
		return
	}
	if h != 0 {
		defer windows.CloseHandle(h)
	}
	systray.Run(onReady, func() {})
}

// --- Menü ---------------------------------------------------------------------

type menu struct {
	header, service, server, last *systray.MenuItem
	open, restart, info, quit     *systray.MenuItem
	st                            status.Status
	svc                           string
}

func onReady() {
	systray.SetIcon(brand.Icon)
	systray.SetTitle(appTitle)
	systray.SetTooltip(appTitle)

	m := &menu{}
	m.header = systray.AddMenuItem(appTitle, "")
	m.header.Disable()
	m.service = systray.AddMenuItem("Dienst: …", "")
	m.service.Disable()
	m.server = systray.AddMenuItem("Server: …", "")
	m.server.Disable()
	m.last = systray.AddMenuItem("Letzte Meldung: …", "")
	m.last.Disable()
	systray.AddSeparator()
	m.open = systray.AddMenuItem("Weboberfläche öffnen", "RIMPERIO-Server im Browser öffnen")
	m.restart = systray.AddMenuItem("Dienst neu starten …", "Braucht Administratorrechte")
	m.info = systray.AddMenuItem("Info", "Version, Agent-ID, Standort")
	systray.AddSeparator()
	m.quit = systray.AddMenuItem("Symbol ausblenden", "Der Agent-Dienst läuft weiter; das Symbol kommt bei der nächsten Anmeldung wieder.")

	m.update()
	go m.loop()
}

func (m *menu) loop() {
	t := time.NewTicker(refresh)
	defer t.Stop()
	for {
		select {
		case <-t.C:
			m.update()
		case <-m.open.ClickedCh:
			if u := webURL(m.st.Server); u != "" {
				shellOpen(u)
			}
		case <-m.restart.ClickedCh:
			restartService()
			// Gleich nachsehen, nicht erst im nächsten Takt.
			go func() { time.Sleep(3 * time.Second); m.update() }()
		case <-m.info.ClickedCh:
			go showInfo(m.st, m.svc)
		case <-m.quit.ClickedCh:
			systray.Quit()
			return
		}
	}
}

// update liest Dienst- und Agent-Zustand und schreibt Menü und Tooltip neu.
func (m *menu) update() {
	m.svc = serviceState()
	st, err := status.Read()
	if err != nil {
		st = status.Status{}
	}
	m.st = st

	ver := st.Version
	if ver == "" {
		ver = version
	}
	m.header.SetTitle(fmt.Sprintf("%s %s", appTitle, ver))
	m.service.SetTitle("Dienst: " + m.svc)

	if host := hostOf(st.Server); host != "" {
		m.server.SetTitle("Server: " + host)
		m.open.Enable()
	} else {
		m.server.SetTitle("Server: noch nicht eingerichtet")
		m.open.Disable()
	}

	if st.LastCheckin.IsZero() {
		m.last.SetTitle("Letzte Meldung: noch keine")
	} else {
		m.last.SetTitle("Letzte Meldung: " + ago(st.LastCheckin))
	}

	tip := appTitle + " – " + summary(m.svc, st)
	systray.SetTooltip(truncate(tip, 127)) // NOTIFYICONDATA erlaubt 128 Zeichen
}

// summary ist der eine Satz für den Tooltip.
func summary(svc string, st status.Status) string {
	switch {
	case svc == svcMissing:
		return "Dienst nicht installiert"
	case svc != svcRunning:
		return "Dienst " + svc
	case st.State == status.StateEnrolling:
		return "Anmeldung am Server läuft"
	case st.State == status.StateError:
		return "keine Verbindung zum Server"
	case st.State == status.StateOK && time.Since(st.Updated) > staleAfter:
		return "keine aktuelle Meldung"
	case st.State == status.StateOK:
		return "verbunden"
	}
	return "Dienst läuft"
}

func showInfo(st status.Status, svc string) {
	var b strings.Builder
	line := func(k, v string) {
		if v == "" {
			v = "–"
		}
		fmt.Fprintf(&b, "%s:\t%s\n", k, v)
	}
	line("Zustand", summary(svc, st))
	line("Dienst", svc)
	line("Server", st.Server)
	line("Standort", st.Site)
	line("Agent-ID", st.AgentID)
	line("Agent-Version", st.Version)
	line("Tray-Version", version)
	if !st.LastCheckin.IsZero() {
		line("Letzte Meldung", st.LastCheckin.Local().Format("02.01.2006 15:04:05"))
	}
	if st.Message != "" {
		b.WriteString("\nLetzter Fehler:\n" + truncate(st.Message, 400) + "\n")
	}
	text, _ := windows.UTF16PtrFromString(b.String())
	title, _ := windows.UTF16PtrFromString(appTitle)
	const flags = windows.MB_OK | windows.MB_ICONINFORMATION | windows.MB_SETFOREGROUND | windows.MB_TOPMOST
	_, _ = windows.MessageBox(0, text, title, flags)
}

// --- Dienst -------------------------------------------------------------------

const (
	svcRunning = "läuft"
	svcMissing = "nicht installiert"
)

// serviceState fragt den Dienststatus ab — mit den Rechten, die jeder
// Benutzer hat (nicht mgr.Connect, das will Vollzugriff auf den Dienstmanager).
func serviceState() string {
	scm, err := windows.OpenSCManager(nil, nil, windows.SC_MANAGER_CONNECT)
	if err != nil {
		return "unbekannt"
	}
	defer windows.CloseServiceHandle(scm)
	name, _ := windows.UTF16PtrFromString(serviceName)
	svc, err := windows.OpenService(scm, name, windows.SERVICE_QUERY_STATUS)
	if err == windows.ERROR_SERVICE_DOES_NOT_EXIST {
		return svcMissing
	}
	if err != nil {
		return "unbekannt"
	}
	defer windows.CloseServiceHandle(svc)
	var s windows.SERVICE_STATUS
	if err := windows.QueryServiceStatus(svc, &s); err != nil {
		return "unbekannt"
	}
	switch s.CurrentState {
	case windows.SERVICE_RUNNING:
		return svcRunning
	case windows.SERVICE_STOPPED:
		return "angehalten"
	case windows.SERVICE_START_PENDING:
		return "startet"
	case windows.SERVICE_STOP_PENDING:
		return "hält an"
	case windows.SERVICE_PAUSED:
		return "pausiert"
	}
	return "unbekannt"
}

// restartService ruft "rimperio-agent.exe restart" mit Administratorrechten
// (UAC-Abfrage). Abbrechen ist kein Fehler.
func restartService() {
	self, err := os.Executable()
	if err != nil {
		return
	}
	agent := filepath.Join(filepath.Dir(self), "rimperio-agent.exe")
	verb, _ := windows.UTF16PtrFromString("runas")
	file, _ := windows.UTF16PtrFromString(agent)
	args, _ := windows.UTF16PtrFromString("restart")
	dir, _ := windows.UTF16PtrFromString(filepath.Dir(agent))
	_ = windows.ShellExecute(0, verb, file, args, dir, windows.SW_HIDE)
}

// --- Hilfen -------------------------------------------------------------------

// webURL lässt nur http(s) durch — es wird ja per ShellExecute geöffnet.
func webURL(raw string) string {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil || (u.Scheme != "https" && u.Scheme != "http") || u.Host == "" {
		return ""
	}
	u.User = nil
	return u.String()
}

func hostOf(raw string) string {
	if u, err := url.Parse(strings.TrimSpace(raw)); err == nil {
		return u.Host
	}
	return ""
}

func shellOpen(target string) {
	verb, _ := windows.UTF16PtrFromString("open")
	file, _ := windows.UTF16PtrFromString(target)
	_ = windows.ShellExecute(0, verb, file, nil, nil, windows.SW_SHOWNORMAL)
}

func ago(t time.Time) string {
	d := time.Since(t)
	switch {
	case d < time.Minute:
		return "gerade eben"
	case d < time.Hour:
		return fmt.Sprintf("vor %d min", int(d.Minutes()))
	case d < 24*time.Hour:
		return fmt.Sprintf("vor %d h", int(d.Hours()))
	}
	return t.Local().Format("02.01.2006 15:04")
}

func truncate(s string, n int) string {
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n-1]) + "…"
}
