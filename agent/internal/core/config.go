// ---------------------------------------------------------------------------
// Datei:        config.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.12.15.30.00
//
// Beschreibung: Konfiguration des Agents: wo der Server steht, das persönliche
//               Token, der Check-in-Takt. Liegt als JSON an einem festen,
//               geschützten Ort (Windows: ProgramData\RIMPERIO, Linux:
//               /opt/RMM/rimperio/etc — dort gehört sie dem Dienstkonto, unter
//               dem der Agent läuft). Ältere Linux-Installationen lagen unter
//               /etc/rimperio und liefen als root; die werden weiter gefunden.
// ---------------------------------------------------------------------------

package core

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
)

// Version des Agents — wandert in jeden Check-in und in die Inventur.
//
// Kommt beim Bauen aus der Datei VERSION im Wurzelverzeichnis (Semantic
// Versioning, z. B. 0.0.1):
//
//	go build -ldflags "-X github.com/Phydran6/RIMPERIO-Server/agent/internal/core.Version=$(cat ../VERSION)"
//
// So tragen Agent, Release und Server immer dieselbe Nummer. Ein Bau ohne
// diese Angabe (go run, lokale Tests) meldet sich als 0.0.0-dev.
var Version = "0.0.0-dev"

// LinuxHome ist das Installationsverzeichnis unter Linux. Darunter liegt alles:
// bin/ (Programm), lib/ (Hilfsskript für Aufgaben, die root brauchen), etc/
// (Konfiguration) und var/ (Zustand). install-agent.sh legt es so an.
const LinuxHome = "/opt/RMM/rimperio"

// legacyConfigDir ist der Ort älterer Linux-Installationen (bis 2026.11.07).
const legacyConfigDir = "/etc/rimperio"

// HomeDir liefert das Installationsverzeichnis. RIMPERIO_HOME verschiebt es
// (für Tests); sonst gilt LinuxHome.
func HomeDir() string {
	if h := strings.TrimSpace(os.Getenv("RIMPERIO_HOME")); h != "" {
		return filepath.Clean(h)
	}
	return LinuxHome
}

func fileExists(path string) bool {
	_, err := os.Stat(path)
	return err == nil
}

// Config ist der dauerhafte Zustand des Agents auf der Platte.
type Config struct {
	ServerURL   string `json:"server_url"`
	AgentUID    string `json:"agent_uid"`
	AgentToken  string `json:"agent_token"`
	Interval    int    `json:"interval"`
	Site        string `json:"site"`
	Description string `json:"description"`
	Insecure    bool   `json:"insecure"` // TLS-Prüfung aus (nur für Selbstzertifikate im Labor)

	// Weiterleitung für Geräte am Standort (NAS): "lan" (Standard, nur lokale
	// Adressen), "any" oder "off". Siehe relay.go.
	Relay string `json:"relay,omitempty"`

	// Geschwindigkeitstest der Internetleitung für den Provider-Check:
	// "on" (Standard) oder "off". Siehe speedtest.go.
	Speedtest string `json:"speedtest,omitempty"`

	// Nur bis zur ersten erfolgreichen Anmeldung gesetzt: Mit diesem Geheimnis
	// meldet sich der Agent beim ersten Dienststart selbst an (so braucht der
	// MSI-Installer kein Netz zur Installationszeit). Danach wird es gelöscht.
	EnrollSecret string `json:"enroll_secret,omitempty"`

	// Cluster: Adressen beider Knoten (vom Server). Antwortet ServerURL nicht,
	// probiert der Agent sie der Reihe nach (siehe cluster.go).
	ClusterNodes []string `json:"cluster_nodes,omitempty"`
}

// ConfigDir liefert das Verzeichnis, in dem die Konfiguration liegt.
func ConfigDir() string {
	if runtime.GOOS == "windows" {
		base := os.Getenv("ProgramData")
		if base == "" {
			base = `C:\ProgramData`
		}
		return filepath.Join(base, "RIMPERIO")
	}
	if runtime.GOOS != "linux" {
		return legacyConfigDir // macOS & Co.: unverändert
	}
	dir := filepath.Join(HomeDir(), "etc")
	// Eine ältere Installation (root, /etc/rimperio) bleibt lesbar, bis
	// install-agent.sh sie übernimmt. Das Dienstkonto selbst sieht dort nichts
	// (0700 root) und landet immer im neuen Verzeichnis.
	if !fileExists(filepath.Join(dir, "agent.json")) && fileExists(filepath.Join(legacyConfigDir, "agent.json")) {
		return legacyConfigDir
	}
	return dir
}

// ConfigPath ist der volle Pfad zur Konfigurationsdatei.
func ConfigPath() string {
	return filepath.Join(ConfigDir(), "agent.json")
}

// Load liest die Konfiguration von der Platte.
func Load() (*Config, error) {
	data, err := os.ReadFile(ConfigPath())
	if err != nil {
		return nil, fmt.Errorf("Konfiguration nicht lesbar (%s): %w", ConfigPath(), err)
	}
	var c Config
	if err := json.Unmarshal(data, &c); err != nil {
		return nil, fmt.Errorf("Konfiguration unlesbar: %w", err)
	}
	if c.Interval <= 0 {
		c.Interval = 60
	}
	return &c, nil
}

// Save schreibt die Konfiguration an ihren Ort — nur für den Besitzer lesbar.
func (c *Config) Save() error {
	// Erst die Rechte festziehen, dann das Geheimnis hineinschreiben. Unter
	// Windows wäre die Datei sonst für alle Benutzer lesbar (siehe
	// config_windows.go).
	if err := PrepareConfig(); err != nil {
		return err
	}
	data, err := json.MarshalIndent(c, "", "  ")
	if err != nil {
		return err
	}
	// 0600: Das Token darf nur der Dienstbenutzer lesen (unter Linux das
	// Dienstkonto des Agents, unter Windows SYSTEM).
	if err := os.WriteFile(ConfigPath(), data, 0o600); err != nil {
		return fmt.Errorf("Konfiguration schreiben: %w%s", err, permissionHint(err))
	}
	// WriteFile setzt die Rechte nur beim Anlegen, und unter Standard-ACLs
	// gilt umask nicht - also ausdrücklich.
	if err := os.Chmod(ConfigPath(), 0o600); err != nil {
		return fmt.Errorf("Rechte der Konfiguration: %w", err)
	}
	return nil
}

// PrepareConfig legt das Verzeichnis an, zieht seine Rechte fest und prüft,
// dass die Konfiguration geschrieben werden kann. Die Einrichtung ruft das
// vor der Anmeldung am Server auf: Scheitert erst das Speichern, ist das
// Gerät am Server angemeldet, der Rechner kennt sein Token aber nicht - und
// eine Einladung ist dann schon verbraucht.
//
// Ist eine vorhandene agent.json gesperrt (fremder Besitzer, kaputte
// Rechte, schreibgeschützt - etwa von einer früheren Installation), wird sie
// einmal repariert (repairConfigFile) und dann erneut geprüft.
func PrepareConfig() error {
	dir := ConfigDir()
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return fmt.Errorf("Verzeichnis anlegen: %w", err)
	}
	if err := secureConfigDir(dir); err != nil {
		return err
	}
	path := ConfigPath()
	err := probeWritable(path)
	if err == nil || !os.IsPermission(err) || !fileExists(path) {
		if err != nil {
			return fmt.Errorf("Konfiguration nicht beschreibbar: %w%s", err, permissionHint(err))
		}
		return nil
	}
	if rerr := repairConfigFile(path); rerr != nil {
		return fmt.Errorf("Konfiguration nicht beschreibbar: %w; Reparatur: %v%s", err, rerr, permissionHint(err))
	}
	if err := probeWritable(path); err != nil {
		return fmt.Errorf("Konfiguration nicht beschreibbar (auch nach Reparatur): %w%s", err, permissionHint(err))
	}
	return nil
}

// probeWritable prüft, ob path geschrieben werden kann, ohne etwas zu ändern:
// eine vorhandene Datei wird zum Schreiben geöffnet (nicht geleert), sonst
// eine Probedatei im Verzeichnis angelegt und wieder gelöscht.
func probeWritable(path string) error {
	if fileExists(path) {
		f, err := os.OpenFile(path, os.O_WRONLY, 0)
		if err != nil {
			return err
		}
		return f.Close()
	}
	f, err := os.CreateTemp(filepath.Dir(path), ".probe-*")
	if err != nil {
		return err
	}
	name := f.Name()
	_ = f.Close()
	return os.Remove(name)
}
