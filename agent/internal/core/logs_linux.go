// ---------------------------------------------------------------------------
// Datei:        logs_linux.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.25.07.03.46
//
// Beschreibung: Log-Quelle unter Linux: journald über `journalctl -o json
//               --after-cursor`. Der Agent läuft als Dienstkonto; das ganze
//               Journal sieht er über die Gruppe systemd-journal (setzt
//               install-agent.sh als SupplementaryGroups). Die Leseposition
//               (Journal-Cursor) liegt in var/agent-logs.cursor. Beim ersten
//               Start übernimmt er die des früheren Log-Agents
//               (var/log-agent.cursor) — so fehlt beim Umstieg keine Zeile.
//               Ohne beides: ab jetzt, keine Flut alter Meldungen.
// ---------------------------------------------------------------------------

//go:build linux

package core

import (
	"bufio"
	"bytes"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

const journalMaxLines = 5000 // gelesene Zeilen je Durchlauf (auch gefilterte)

type journalReader struct {
	cursor string
	file   string
	fields []string // zusätzliche Angaben für journalctl
}

func logStateDir() string {
	return filepath.Join(HomeDir(), "var")
}

// legacyLogAgent nennt den Grund, falls der frühere Log-Agent noch eingerichtet ist.
func legacyLogAgent() string {
	if fileExists("/etc/systemd/system/rimperio-log-agent.service") {
		return "Dienst rimperio-log-agent"
	}
	for _, old := range []string{"/etc/systemd/system/rimperio-logship.service"} {
		if fileExists(old) {
			return "Dienst " + strings.TrimSuffix(filepath.Base(old), ".service")
		}
	}
	return ""
}

func newLogReader() (logReader, error) {
	if Packaged() == "synology" {
		// DSM führt seine Logs selbst (Protokoll-Center) und schickt sie per
		// Syslog; das Paketkonto sieht das Journal ohnehin nicht.
		return nil, errors.New("auf dem NAS schickt DSM die Logs per Syslog (Protokoll-Center)")
	}
	if _, err := exec.LookPath("journalctl"); err != nil {
		return nil, errors.New("journalctl fehlt — kein journald auf diesem Rechner")
	}
	r := &journalReader{file: filepath.Join(logStateDir(), "agent-logs.cursor")}
	if journalctlVersion() >= 236 {
		r.fields = []string{"--output-fields=" + journalFields} // halb so viel zu lesen
	}
	if data, err := os.ReadFile(r.file); err == nil {
		r.cursor = strings.TrimSpace(string(data))
	} else if data, err := os.ReadFile(filepath.Join(logStateDir(), "log-agent.cursor")); err == nil {
		r.cursor = strings.TrimSpace(string(data)) // Übernahme vom früheren Log-Agent
		if r.cursor != "" {
			logf("Logs: Leseposition des früheren Log-Agents übernommen.")
			_ = r.Commit(r.cursor)
		}
	}
	if r.cursor == "" {
		if err := r.Reset(); err != nil {
			return nil, err
		}
	}
	return r, nil
}

func (r *journalReader) Name() string { return "journald" }

// journalctlVersion liest die Nummer aus "systemd 252 (252.39-1~deb12u1)", 0 = unbekannt.
func journalctlVersion() int {
	out, err := exec.Command("journalctl", "--version").Output()
	if err != nil {
		return 0
	}
	words := strings.Fields(string(out))
	if len(words) < 2 {
		return 0
	}
	n, _ := strconv.Atoi(words[1])
	return n
}

// Reset setzt "ab jetzt" auf: Cursor des neuesten Eintrags.
func (r *journalReader) Reset() error {
	out, err := exec.Command("journalctl", "-o", "json", "-n", "1", "--no-pager").Output()
	if err != nil {
		return fmt.Errorf("journalctl: %w", err)
	}
	for _, line := range bytes.Split(out, []byte("\n")) {
		if _, c := parseJournalLine(line, newLogSieve(-1, nil)); c != "" {
			r.cursor = c
			return r.Commit(c)
		}
	}
	r.cursor = ""
	return errors.New("Journal leer oder nicht lesbar (Gruppe systemd-journal?)")
}

func (r *journalReader) Commit(pos string) error {
	r.cursor = pos
	if err := os.MkdirAll(filepath.Dir(r.file), 0o700); err != nil {
		return err
	}
	tmp := r.file + ".tmp"
	if err := os.WriteFile(tmp, []byte(pos), 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, r.file)
}

func (r *journalReader) Read(sieve *logSieve, max int) ([]LogEvent, string, bool, error) {
	if r.cursor == "" {
		if err := r.Reset(); err != nil {
			return nil, "", false, err
		}
	}
	args := append([]string{"-o", "json", "--no-pager", "--after-cursor", r.cursor}, r.fields...)
	cmd := exec.Command("journalctl", args...)
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		return nil, "", false, err
	}
	cmd.Stderr = nil // verwerfen: ein volles stderr-Rohr würde journalctl blockieren
	if err := cmd.Start(); err != nil {
		return nil, "", false, err
	}
	done := make(chan struct{})
	defer close(done)
	go func() { // Hängt journalctl, nicht ewig warten.
		select {
		case <-done:
		case <-time.After(2 * time.Minute):
			_ = cmd.Process.Kill()
		}
	}()

	events := make([]LogEvent, 0, 64)
	last := ""
	lines := 0
	more := false
	sc := bufio.NewScanner(stdout)
	sc.Buffer(make([]byte, 64*1024), 8<<20)
	for sc.Scan() {
		ev, c := parseJournalLine(sc.Bytes(), sieve)
		if c == "" {
			continue
		}
		last = c
		lines++
		if ev != nil {
			events = append(events, *ev)
		}
		if len(events) >= max || lines >= journalMaxLines {
			more = true
			break
		}
	}
	if more {
		_ = cmd.Process.Kill()
	}
	werr := cmd.Wait()
	if !more && werr != nil && lines == 0 {
		// Cursor ungültig (Journal rotiert/geleert) — neu aufsetzen.
		return nil, "", false, fmt.Errorf("journalctl: %v", werr)
	}
	return events, last, more, nil
}
