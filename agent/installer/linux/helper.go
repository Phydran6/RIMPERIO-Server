// ---------------------------------------------------------------------------
// Datei:        helper.go
// Projekt:      RIMPERIO — Agent
// Paket:        linuxinstaller
// Autor:        Phydran6
// Version:      2026.12.22.02.00.00
//
// Beschreibung: Das Hilfsskript (lib/rimperio-helper) steckt im Programm des
//               Agents - genau so, wie install-agent.sh es schreibt. So kann
//               sich das Hilfsskript beim Agent-Update selbst erneuern (ab
//               0.55): das neue Programm ist gegen die Prüfsumme des Releases
//               geprüft, sein Hilfsskript also ebenso. Vorher brachte nur ein
//               neuer Lauf des Installers neue Aufgaben (etwa ssh-harden).
// ---------------------------------------------------------------------------

package linuxinstaller

import (
	_ "embed"
	"errors"
	"regexp"
	"strings"
)

//go:embed install-agent.sh
var installer string

var (
	reUser    = regexp.MustCompile(`^[a-z_][a-z0-9_-]{0,31}$`)
	reVersion = regexp.MustCompile(`^[0-9A-Za-z.+-]{1,40}$`)
	reRelease = regexp.MustCompile(`^https?://[A-Za-z0-9._~/:-]{1,300}$`)
)

// Body: der Teil zwischen "cat <<'HELPER'" und "HELPER" in install-agent.sh.
func Body() (string, error) {
	start := strings.Index(installer, "cat <<'HELPER'\n")
	if start < 0 {
		return "", errors.New("Hilfsskript nicht gefunden")
	}
	rest := installer[start+len("cat <<'HELPER'\n"):]
	end := strings.Index(rest, "\nHELPER\n")
	if end < 0 {
		return "", errors.New("Ende des Hilfsskripts nicht gefunden")
	}
	return rest[:end+1], nil
}

// Helper: das vollständige Hilfsskript, wie write_helper in install-agent.sh
// es anlegt. Die Werte des Kopfes werden streng geprüft (sie landen in einem
// Skript, das als root läuft).
func Helper(user, version, release string) (string, error) {
	if !reUser.MatchString(user) || user == "root" {
		return "", errors.New("ungültiges Dienstkonto")
	}
	if !reVersion.MatchString(version) {
		return "", errors.New("ungültige Version")
	}
	if !reRelease.MatchString(release) {
		return "", errors.New("ungültige Release-Adresse")
	}
	body, err := Body()
	if err != nil {
		return "", err
	}
	var b strings.Builder
	b.WriteString("#!/bin/bash\n")
	b.WriteString("# RIMPERIO-Agent — Hilfsskript für Aufgaben, die root brauchen.\n")
	b.WriteString("# Angelegt vom Agent " + version + " (Agent-Update). Nicht von Hand ändern —\n")
	b.WriteString("# das nächste Update oder der Installer schreibt es neu.\n")
	b.WriteString("AGENT_USER='" + user + "'\n")
	b.WriteString("HELPER_VERSION='" + version + "'\n")
	b.WriteString("RELEASE_BASE='" + release + "'\n")
	b.WriteString(body)
	return b.String(), nil
}
