// ---------------------------------------------------------------------------
// Datei:        config.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.29.12.00.00
//
// Beschreibung: Feste Einstellungen des Host-Helfers. Sie stehen in
//               /etc/rimperio-hostd/hostd.conf (root, vom Installer
//               geschrieben) und kommen NIE vom Aufrufer: welches Repository
//               ein Update holt, wo die Installation liegt und wie die
//               Container heißen, kann das Backend nicht verbiegen.
// ---------------------------------------------------------------------------

package hostd

import (
	"bufio"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
)

// Version des Host-Helfers. Wird beim Bauen über -ldflags gesetzt.
var Version = "dev"

// Feste Orte auf dem Host.
const (
	DefaultConfigFile = "/etc/rimperio-hostd/hostd.conf"
	DefaultSocket     = "/run/rimperio-hostd/hostd.sock"
	DefaultTokenFile  = "/etc/rimperio-hostd/token"
	DefaultStateDir   = "/var/lib/rimperio-hostd"
	DefaultBinary     = "/usr/local/lib/rimperio/rimperio-hostd"
	DefaultBaoAddr    = "http://127.0.0.1:18200"
	// Wessen Unterschrift ein Update braucht (rimperio-trust.sh, siehe trust.go).
	DefaultTrustDir = "/etc/rimperio-release"
	// Rolle der Datenbank im Cluster (rimperio-cluster schreibt sie):
	// primary | standby | fenced | rebuild. Gibt das Entsperren frei.
	DefaultClusterRoleFile = "/var/lib/rimperio-cluster/share/pg-role"
)

// Config sind die festen Einstellungen.
type Config struct {
	InstallDir  string // z. B. /opt/rimperio
	Repo        string // Git-Repository für Updates
	Branch      string // Standard-Zweig
	Instance    string // Vorsilbe der Container (RIMPERIO_NAME)
	Socket      string // Unix-Socket für das Backend
	TokenFile   string // gemeinsames Geheimnis mit dem Backend
	StateDir    string // eigener Arbeitsordner
	Binary      string // eigener Pfad (für sudo)
	AllowedUIDs []int  // leer = jede UID mit gültigem Token
	// TerminalUser: Konto für das Terminal im Browser (SSH, sudo mit
	// Passwort). Leer = kein Terminal. Siehe terminal.go.
	TerminalUser string
	// BaoAddr: OpenBao des Stacks, nur über Loopback (siehe bao.go).
	BaoAddr string
	// ClusterRoleFile: Rolle im Cluster (siehe bao_cluster.go).
	ClusterRoleFile string
	// 5a (bao_seal.go): BaoSeal auto|tpm2|host|off; TPMDevice für
	// systemd-creds --tpm2-device (leer = automatisch); TPMPCRs: PCRs, an die
	// der Schlüssel zusätzlich gebunden wird (leer = keine).
	BaoSeal   string
	TPMDevice string
	TPMPCRs   string
	// TrustDir: vertraute Schlüssel für Releases. Nicht über hostd.conf
	// einstellbar - rimperio-update.sh nimmt denselben festen Ort.
	TrustDir string
}

var (
	reInstance = regexp.MustCompile(`^[a-z0-9][a-z0-9_-]{0,40}$`)
	reRepo     = regexp.MustCompile(`^https://[A-Za-z0-9.-]+(:[0-9]+)?/[A-Za-z0-9._/-]+$`)
	reBranch   = regexp.MustCompile(`^[A-Za-z0-9._/-]{1,100}$`)
	reBaoAddr  = regexp.MustCompile(`^http://(127\.0\.0\.1|\[::1\]|localhost):[0-9]{1,5}$`)
	// /dev/tpmrm0 oder swtpm:host=127.0.0.1,port=2321 (Test)
	reTPMDevice = regexp.MustCompile(`^(/dev/tpm(rm)?[0-9]|swtpm:host=127\.0\.0\.1,port=[0-9]{1,5}|auto)$`)
)

// DefaultConfig: Werte, wenn die Datei etwas nicht nennt.
func DefaultConfig() Config {
	return Config{
		InstallDir: "/opt/rimperio",
		Repo:       "https://github.com/Phydran6/RIMPERIO-Server.git",
		Branch:     "main",
		Instance:   "rimperio",
		Socket:     DefaultSocket,
		TokenFile:  DefaultTokenFile,
		StateDir:   DefaultStateDir,
		Binary:     DefaultBinary,
		BaoAddr:    DefaultBaoAddr,
		// Rolle im Cluster (nur dort vorhanden).
		ClusterRoleFile: DefaultClusterRoleFile,
		BaoSeal:         "auto",
		TrustDir:        DefaultTrustDir,
	}
}

// LoadConfig liest KEY=WERT-Zeilen. Fehlt die Datei, gelten die Vorgaben.
func LoadConfig(path string) (Config, error) {
	cfg := DefaultConfig()
	f, err := os.Open(path)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return cfg, cfg.Validate()
		}
		return cfg, err
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		key, value, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		value = strings.Trim(strings.TrimSpace(value), `"'`)
		switch strings.TrimSpace(key) {
		case "INSTALL_DIR":
			cfg.InstallDir = value
		case "REPO":
			cfg.Repo = value
		case "BRANCH":
			cfg.Branch = value
		case "INSTANCE":
			cfg.Instance = value
		case "SOCKET":
			cfg.Socket = value
		case "TOKEN_FILE":
			cfg.TokenFile = value
		case "STATE_DIR":
			cfg.StateDir = value
		case "BINARY":
			cfg.Binary = value
		case "TERMINAL_USER":
			cfg.TerminalUser = value
		case "BAO_ADDR":
			cfg.BaoAddr = value
		case "CLUSTER_ROLE_FILE":
			cfg.ClusterRoleFile = value
		case "BAO_SEAL":
			cfg.BaoSeal = value
		case "TPM2_DEVICE":
			cfg.TPMDevice = value
		case "BAO_TPM_PCRS":
			cfg.TPMPCRs = value
		case "ALLOWED_UIDS":
			cfg.AllowedUIDs = nil
			for _, part := range strings.FieldsFunc(value, func(r rune) bool { return r == ',' || r == ' ' }) {
				uid, err := strconv.Atoi(part)
				if err != nil || uid < 0 {
					return cfg, fmt.Errorf("ALLOWED_UIDS: %q ist keine UID", part)
				}
				cfg.AllowedUIDs = append(cfg.AllowedUIDs, uid)
			}
		}
	}
	if err := sc.Err(); err != nil {
		return cfg, err
	}
	return cfg, cfg.Validate()
}

// Validate prüft die Einstellungen - auch eine kaputte Datei darf keinen
// Pfad wie "/" als Installationsordner durchreichen.
func (c Config) Validate() error {
	dir := filepath.Clean(c.InstallDir)
	if !filepath.IsAbs(dir) || dir == "/" || strings.Count(dir, "/") < 1 || len(dir) < 4 {
		return fmt.Errorf("INSTALL_DIR %q ist kein brauchbarer Installationsordner", c.InstallDir)
	}
	for _, p := range []string{c.Socket, c.TokenFile, c.StateDir, c.Binary, c.ClusterRoleFile} {
		if !filepath.IsAbs(p) {
			return fmt.Errorf("Pfad %q ist nicht absolut", p)
		}
	}
	if !reInstance.MatchString(c.Instance) {
		return fmt.Errorf("INSTANCE %q ist ungültig", c.Instance)
	}
	if !reRepo.MatchString(c.Repo) || strings.Contains(c.Repo, "..") {
		return fmt.Errorf("REPO %q ist ungültig (nur https)", c.Repo)
	}
	if !reBranch.MatchString(c.Branch) || strings.Contains(c.Branch, "..") {
		return fmt.Errorf("BRANCH %q ist ungültig", c.Branch)
	}
	if c.TerminalUser != "" && (!reTermUser.MatchString(c.TerminalUser) || c.TerminalUser == "root") {
		return fmt.Errorf("TERMINAL_USER %q ist ungültig", c.TerminalUser)
	}
	if !reBaoAddr.MatchString(c.BaoAddr) {
		return fmt.Errorf("BAO_ADDR %q ist ungültig (nur http://127.0.0.1:PORT)", c.BaoAddr)
	}
	switch c.BaoSeal {
	case "", "auto", "tpm2", "host", "off":
	default:
		return fmt.Errorf("BAO_SEAL %q: erlaubt sind auto, tpm2, host, off", c.BaoSeal)
	}
	if c.TPMPCRs != "" && !rePCRs.MatchString(c.TPMPCRs) {
		return fmt.Errorf("BAO_TPM_PCRS %q: erwartet etwa 7 oder 7+14", c.TPMPCRs)
	}
	if c.TPMDevice != "" && !reTPMDevice.MatchString(c.TPMDevice) {
		return fmt.Errorf("TPM2_DEVICE %q ist ungültig", c.TPMDevice)
	}
	return nil
}

// Path: Pfad innerhalb des Installationsordners.
func (c Config) Path(rel string) string {
	return filepath.Join(filepath.Clean(c.InstallDir), rel)
}

// DataDir: <install>/data - Zustand von Update und Datenbank-Umzug.
func (c Config) DataDir() string { return c.Path("data") }

// BackupDir: <install>-backups.
func (c Config) BackupDir() string { return filepath.Clean(c.InstallDir) + "-backups" }

// ReadToken liest das gemeinsame Geheimnis.
func (c Config) ReadToken() (string, error) {
	raw, err := os.ReadFile(c.TokenFile)
	if err != nil {
		return "", err
	}
	token := strings.TrimSpace(string(raw))
	if len(token) < 32 {
		return "", errors.New("Token ist zu kurz (mindestens 32 Zeichen)")
	}
	return token, nil
}
