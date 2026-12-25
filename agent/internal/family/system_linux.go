//go:build linux

// ---------------------------------------------------------------------------
// Datei:        system_linux.go
// Projekt:      RIMPERIO — Agent
// Paket:        family
// Autor:        Phydran6
// Version:      2026.12.25.20.00.00
//
// Beschreibung: Kindersicherung unter Linux über systemd-logind. Lässt sich ein
//               Bildschirm nicht sperren (Konsole, Oberfläche ohne Sperre),
//               wird die Sitzung nach einer Minute beendet. Läuft der Agent als
//               Dienstkonto, geht alles über lib/rimperio-helper (sudo).
// ---------------------------------------------------------------------------

package family

import (
	"bufio"
	"bytes"
	"context"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/shirou/gopsutil/v4/process"
)

const giveUp = 10 // so viele Sperren hintereinander ohne Wirkung, dann beenden

type linuxSystem struct{ helper string }

func system() System { return linuxSystem{helper: Helper} }

// Helper ist der Pfad von lib/rimperio-helper (setzt das Paket core).
var Helper = "/opt/RMM/rimperio/lib/rimperio-helper"

func run(name string, args ...string) (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, name, args...)
	var errs bytes.Buffer
	cmd.Stderr = &errs
	out, err := cmd.Output()
	if err != nil {
		if text := strings.TrimSpace(errs.String()); text != "" {
			if strings.Contains(text, "unbekannte Aufgabe") {
				text = "Das Hilfsskript ist älter als der Agent – bitte den Agent einmal neu installieren."
			}
			err = errors.New(text)
		}
	}
	return string(out), err
}

func (l linuxSystem) root(args ...string) error {
	if os.Geteuid() == 0 {
		_, err := run("bash", append([]string{l.helper, "family"}, args...)...)
		return err
	}
	_, err := run("sudo", append([]string{"-n", l.helper, "family"}, args...)...)
	return err
}

func (linuxSystem) Sessions() ([]Session, error) {
	if _, err := exec.LookPath("loginctl"); err != nil {
		return nil, errors.New("braucht systemd-logind")
	}
	text, err := run("loginctl", "list-sessions", "--no-legend", "--no-pager")
	if err != nil {
		return nil, err
	}
	var out []Session
	for _, line := range strings.Split(text, "\n") {
		if f := strings.Fields(line); len(f) > 0 {
			info, err := run("loginctl", "show-session", f[0], "-p", "Name", "-p", "Active", "-p", "LockedHint", "-p", "Class", "-p", "Remote")
			if err != nil {
				continue // gerade abgemeldet
			}
			if s, ok := parseSession(f[0], info); ok {
				out = append(out, s)
			}
		}
	}
	return out, nil
}

func parseSession(id, text string) (Session, bool) {
	v := map[string]string{}
	for _, line := range strings.Split(text, "\n") {
		if name, value, ok := strings.Cut(line, "="); ok {
			v[name] = value
		}
	}
	if v["Name"] == "" || v["Class"] != "user" {
		return Session{}, false
	}
	return Session{ID: id, User: v["Name"], Active: v["Active"] == "yes" && v["LockedHint"] != "yes"}, true
}

func (linuxSystem) Accounts() []string {
	file, err := os.Open("/etc/passwd")
	if err != nil {
		return nil
	}
	defer file.Close()
	return parseAccounts(bufio.NewScanner(file))
}

func parseAccounts(lines *bufio.Scanner) []string {
	var out []string
	for lines.Scan() {
		f := strings.Split(lines.Text(), ":")
		if len(f) < 7 || strings.HasSuffix(f[6], "nologin") || strings.HasSuffix(f[6], "false") {
			continue
		}
		if uid, err := strconv.Atoi(f[2]); err == nil && uid >= 1000 && uid < 60000 {
			out = append(out, f[0])
		}
	}
	slices.Sort(out)
	return out
}

func (linuxSystem) Processes(user string) []Process {
	all, err := process.Processes()
	if err != nil {
		return nil
	}
	var out []Process
	for _, p := range all {
		if owner, err := p.Username(); err != nil || owner != user {
			continue
		}
		// Als Dienstkonto ist der Pfad fremder Programme nicht lesbar – dann zählt der Name.
		name, err := p.Name()
		if err != nil || name == "" {
			continue
		}
		exe, _ := p.Exe()
		if strings.HasPrefix(exe, "/usr/lib/systemd/") || strings.HasPrefix(exe, "/usr/libexec/") || background(name) {
			continue
		}
		if exe != "" && !strings.HasPrefix(exe, "/usr/bin/python") && !strings.HasSuffix(exe, "sh") {
			name = filepath.Base(exe)
		}
		out = append(out, Process{PID: p.Pid, Name: name})
	}
	return out
}

// background: Dienste der Oberfläche, die niemand als Programm kennt.
func background(name string) bool {
	for _, prefix := range []string{"systemd", "(sd-pam)", "dbus-", "gvfs", "pipewire", "wireplumber", "pulseaudio", "at-spi", "gnome-", "gsd-",
		"gdm-", "sddm", "xdg-", "ibus", "goa-", "evolution-", "tracker-", "localsearch", "kworker", "plasma", "kwin", "kded", "ksmserver",
		"gjs", "dconf", "Xorg", "Xwayland", "mutter", "bash", "zsh", "sh", "fish", "ssh-agent", "gpg-agent"} {
		if name == prefix || strings.HasPrefix(name, prefix) && len(prefix) > 4 {
			return true
		}
	}
	return false
}

func (l linuxSystem) Kill(user string, p Process) error {
	return l.root("kill", strconv.Itoa(int(p.PID)), user)
}

func (l linuxSystem) Notify(s Session, title, text string) { _ = l.root("say", s.User, title, text) }

func (l linuxSystem) Lock(s Session, tries int) error {
	if tries > giveUp {
		return l.root("end", s.ID)
	}
	return l.root("lock", s.ID)
}
