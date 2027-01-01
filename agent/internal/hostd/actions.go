// ---------------------------------------------------------------------------
// Datei:        actions.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2027.01.01.20.00.00
//
// Beschreibung: Die feste Aktionsliste. Es gibt keinen Befehl "führe das hier
//               aus" - nur benannte Aktionen mit geprüften Werten. Eine
//               unbekannte Aktion, ein unbekannter Parameter oder ein Wert
//               außerhalb der Regeln wird abgelehnt, bevor irgendetwas läuft.
//
//               privileged=true: die Aktion braucht root. Dann prüft der
//               Dienst (Konto rimperio-ops) die Anfrage, reicht sie per sudo
//               an sich selbst weiter ("rimperio-hostd privileged"), und der
//               root-Teil prüft sie ein zweites Mal gegen dieselbe Liste.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Params: die Werte einer Anfrage.
type Params map[string]any

// Host bündelt, was eine Aktion braucht.
type Host struct {
	Cfg    Config
	Runner Runner
	Now    func() time.Time
	// Privileged führt eine privilegierte Aktion aus (sudo). Nur im Dienst
	// gesetzt; im root-Teil leer, dort läuft die Aktion direkt.
	Privileged func(ctx context.Context, action string, p Params) (any, error)
}

// Action ist ein Eintrag der Aktionsliste.
type Action struct {
	Privileged bool
	// Internal: nur von einer anderen Aktion aus (z. B. reboot -> reboot.priv),
	// nie direkt über den Socket.
	Internal bool
	Timeout  time.Duration
	Keys     []string // erlaubte Parameter
	Validate func(h *Host, p Params) error
	Run      func(ctx context.Context, h *Host, p Params) (any, error)
}

// ErrUnknownAction: die Aktion steht nicht in der Liste.
var ErrUnknownAction = errors.New("unbekannte Aktion")

var (
	reRef      = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$`)
	reBackup   = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,79}$`)
	reTime     = regexp.MustCompile(`^([01][0-9]|2[0-3]):[0-5][0-9]$`)
	reDBURL    = regexp.MustCompile(`^postgresql://[^\s'"\\` + "`" + `$]{3,500}$`)
	reActor    = regexp.MustCompile(`^[A-Za-z0-9 ._@-]{0,80}$`)
	sslModes   = map[string]bool{"": true, "disable": true, "require": true, "verify-ca": true, "verify-full": true}
	updateMode = map[string]bool{"apply": true, "rollback": true, "refresh": true}
)

// Actions ist die Aktionsliste.
var Actions = map[string]Action{
	// ---------------------------------------------------------------- ohne root
	"host.facts": {
		Timeout: 15 * time.Second,
		Run:     runHostFacts,
	},
	"net.info": {
		Timeout: 20 * time.Second,
		Run:     runNetInfo,
	},
	"install.info": {
		Timeout: 20 * time.Second,
		Run:     runInstallInfo,
	},
	"release.approve": {
		Privileged: true, Timeout: 20 * time.Second,
		Keys: []string{"manifest", "id", "client_data", "authenticator_data", "signature"},
		Validate: func(h *Host, p Params) error {
			if m := str(p, "manifest"); m == "" || len(m) > 64<<10 {
				return errors.New("Manifest fehlt oder ist zu groß")
			}
			for _, k := range []string{"id", "client_data", "authenticator_data", "signature"} {
				if v := str(p, k); v == "" || len(v) > 8<<10 {
					return fmt.Errorf("%s fehlt oder ist zu groß", k)
				}
			}
			return nil
		},
		Run: runReleaseApprove,
	},
	"release.approvals": {
		Privileged: true, Timeout: 20 * time.Second,
		Run: runReleaseApprovals,
	},
	"release.verify": {
		Timeout: 20 * time.Second, Keys: []string{"manifest", "signature"},
		Validate: func(h *Host, p Params) error {
			if m := str(p, "manifest"); m == "" || len(m) > 64<<10 {
				return errors.New("Manifest fehlt oder ist zu groß")
			}
			if s := str(p, "signature"); s == "" || len(s) > 16<<10 {
				return errors.New("Unterschrift fehlt oder ist zu groß")
			}
			return nil
		},
		Run: runReleaseVerify,
	},
	"reboot": {
		Timeout: 20 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			// Erst über polkit (Regel für rimperio-ops), sonst über den root-Teil.
			if r := h.Runner.Run(ctx, "/", "", "systemctl", "reboot"); r.OK {
				return map[string]any{"method": "polkit"}, nil
			}
			if h.Privileged == nil {
				return nil, errors.New("Neustart nicht möglich")
			}
			return h.Privileged(ctx, "reboot.priv", Params{})
		},
	},

	// ----------------------------------------------------------------- mit root
	"reboot.priv": {
		Privileged: true, Internal: true, Timeout: 20 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			r := h.Runner.Run(ctx, "/", "", "systemctl", "reboot")
			if !r.OK {
				return nil, fmt.Errorf("Neustart fehlgeschlagen: %s", r.Output()+r.Error)
			}
			return map[string]any{"method": "systemctl"}, nil
		},
	},
	"docker.version": {
		Privileged: true, Timeout: 15 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			r := h.Runner.Run(ctx, "/", "", "docker", "version", "--format", "{{.Server.Version}}")
			if !r.OK {
				return nil, fmt.Errorf("Docker nicht ansprechbar: %s", r.Output()+r.Error)
			}
			return map[string]any{"version": r.Output(), "systemd_run": h.Runner.Run(ctx, "/", "", "systemd-run", "--version").OK}, nil
		},
	},
	"env.read": {
		Privileged: true, Timeout: 10 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			env, _, err := h.readEnv()
			if err != nil {
				return nil, err
			}
			return map[string]any{"values": FilterReadable(env)}, nil
		},
	},
	"env.set": {
		Privileged: true, Timeout: 10 * time.Second, Keys: []string{"values"},
		Validate: func(h *Host, p Params) error {
			_, err := stringMap(p, "values")
			return err
		},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			updates, _ := stringMap(p, "values")
			env, raw, err := h.readEnv()
			if err != nil {
				return nil, err
			}
			if err := ValidateEnvUpdate(env, updates); err != nil {
				return nil, err
			}
			if err := writeFileAtomic(h.Cfg.Path(".env"), []byte(ApplyEnvUpdate(raw, updates)), 0o600); err != nil {
				return nil, fmt.Errorf(".env nicht schreibbar: %w", err)
			}
			return map[string]any{"written": len(updates)}, nil
		},
	},
	"secret.write": {
		Privileged: true, Timeout: 10 * time.Second, Keys: []string{"name", "content"},
		Validate: func(h *Host, p Params) error {
			_, err := secretTarget(str(p, "name"), str(p, "content"))
			return err
		},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			rel, _ := secretTarget(str(p, "name"), str(p, "content"))
			path := h.Cfg.Path(rel)
			if err := os.MkdirAll(filepath.Dir(path), 0o750); err != nil {
				return nil, err
			}
			if err := writeFileAtomic(path, []byte(str(p, "content")), 0o600); err != nil {
				return nil, err
			}
			// Das Portainer-Passwort liest root im Container: bei userns-remap
			// ist das auf dem Host der Versatz, nicht root.
			if str(p, "name") == "portainer_password" {
				if b := UsernsBase(); b > 0 {
					if err := os.Chown(path, b, b); err != nil {
						return nil, err
					}
				}
			}
			return map[string]any{"path": rel}, nil
		},
	},
	"compose.run": {
		Privileged: true, Timeout: 15 * time.Minute, Keys: []string{"op", "service", "recreate", "no_deps"},
		Validate: func(h *Host, p Params) error {
			if p["service"] == "backend" {
				return errors.New("das Backend steuert sich nicht selbst")
			}
			_, err := composeArgs(str(p, "op"), str(p, "service"), boolean(p, "recreate"), boolean(p, "no_deps"))
			return err
		},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			args, _ := composeArgs(str(p, "op"), str(p, "service"), boolean(p, "recreate"), boolean(p, "no_deps"))
			return h.composeIn(ctx, args...), nil
		},
	},
	"docker.rm_retired": {
		Privileged: true, Timeout: 2 * time.Minute, Keys: []string{"name"},
		Validate: func(h *Host, p Params) error {
			if !h.retiredName(str(p, "name")) {
				return errors.New("nur abgelöste Dienste (Watchtower, Tugtainer) lassen sich so entfernen")
			}
			return nil
		},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			return h.Runner.Run(ctx, "/", "", "docker", "rm", "-f", str(p, "name")), nil
		},
	},
	"docker.image_prune": {
		Privileged: true, Timeout: 10 * time.Minute,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			return h.Runner.Run(ctx, "/", "", "docker", "image", "prune", "-af"), nil
		},
	},
	"docker.cleanup": {
		Privileged: true, Timeout: 15 * time.Minute, Keys: []string{"cache_hours"},
		Validate: validateDockerCleanup,
		Run:      runDockerCleanup,
	},
	"disk.usage": {
		Privileged: true, Timeout: 5 * time.Minute,
		Run: runDiskUsage,
	},
	"override.read": {
		Privileged: true, Timeout: 10 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			raw, err := os.ReadFile(h.Cfg.Path(OverrideName))
			if errors.Is(err, os.ErrNotExist) {
				return map[string]any{"exists": false, "content": nil}, nil
			}
			if err != nil {
				return nil, err
			}
			return map[string]any{"exists": true, "content": string(raw)}, nil
		},
	},
	"override.check": {
		Privileged: true, Timeout: 2 * time.Minute, Keys: []string{"content"},
		Validate: validateOverrideText,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			if err := h.checkOverride(ctx, str(p, "content")); err != nil {
				return nil, err
			}
			return map[string]any{"ok": true}, nil
		},
	},
	"override.write": {
		Privileged: true, Timeout: 2 * time.Minute, Keys: []string{"content"},
		Validate: validateOverrideText,
		Run:      runOverrideWrite,
	},
	"override.effective": {
		Privileged: true, Timeout: time.Minute, Keys: []string{"service"},
		Validate: func(h *Host, p Params) error {
			if !EditableServices[str(p, "service")] {
				return errors.New("unbekannter Dienst")
			}
			return nil
		},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			args, _ := composeArgs("config", str(p, "service"), false, false)
			return h.composeIn(ctx, args...), nil
		},
	},
	"update.start": {
		Privileged: true, Timeout: time.Minute, Keys: []string{"mode", "ref", "db_backup", "backup"},
		Validate: func(h *Host, p Params) error {
			if !updateMode[str(p, "mode")] {
				return errors.New("mode: apply, rollback oder refresh")
			}
			if ref := str(p, "ref"); ref != "" && (!reRef.MatchString(ref) || strings.Contains(ref, "..")) {
				return errors.New("ungültige Versionsangabe")
			}
			if b := str(p, "backup"); b != "" && !reBackup.MatchString(b) {
				return errors.New("ungültiger Name der Sicherung")
			}
			return nil
		},
		Run: runUpdateStart,
	},
	"update.state": {
		Privileged: true, Timeout: 20 * time.Second, Keys: []string{"offset", "limit", "lines"},
		Validate: func(h *Host, p Params) error {
			for _, k := range []string{"offset", "limit", "lines"} {
				if _, err := integer(p, k, 0, 1<<40); err != nil {
					return err
				}
			}
			return nil
		},
		Run: runUpdateState,
	},
	"update.backups": {
		Privileged: true, Timeout: 30 * time.Second,
		Run: runUpdateBackups,
	},
	"dbswitch.start": {
		Privileged: true, Timeout: time.Minute, Keys: []string{"url", "sslmode", "migrate", "actor"},
		Validate: func(h *Host, p Params) error {
			if url := str(p, "url"); url != "" && !reDBURL.MatchString(url) {
				return errors.New("ungültige Datenbank-Adresse")
			}
			if !sslModes[str(p, "sslmode")] {
				return errors.New("ungültiger sslmode")
			}
			if !reActor.MatchString(str(p, "actor")) {
				return errors.New("ungültiger Name")
			}
			return nil
		},
		Run: runDBSwitchStart,
	},
	"dbswitch.state": {
		Privileged: true, Timeout: 10 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			state, _ := os.ReadFile(filepath.Join(h.Cfg.DataDir(), "db-switch-state.jsonl"))
			log, _ := os.ReadFile(filepath.Join(h.Cfg.DataDir(), "db-switch.log"))
			return map[string]any{"state": string(state), "log": tail(string(log), 60)}, nil
		},
	},
	"host.security": {
		Privileged: true, Timeout: 15 * time.Minute, Keys: []string{"reboot", "time"},
		Validate: func(h *Host, p Params) error {
			if !reTime.MatchString(str(p, "time")) {
				return errors.New("Uhrzeit im Format HH:MM")
			}
			return nil
		},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			script := h.Cfg.Path("server/backend/scripts/rimperio-host-security.sh")
			if !fileExists(script) {
				return nil, errors.New("rimperio-host-security.sh fehlt in der Installation")
			}
			reboot := "false"
			if boolean(p, "reboot") {
				reboot = "true"
			}
			unit := fmt.Sprintf("rimperio-host-security-%d", h.Now().Unix())
			return h.Runner.Run(ctx, "/", "", systemdRunWaitArgs(unit, "/bin/sh", script, reboot, str(p, "time"))...), nil
		},
	},
}

// ping steht erst nach dem Aufbau der Liste darin (sie nennt die Liste selbst).
func init() {
	Actions["ping"] = Action{
		Timeout: 5 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			names := make([]string, 0, len(Actions))
			for n, a := range Actions {
				if !a.Internal {
					names = append(names, n)
				}
			}
			sort.Strings(names)
			return map[string]any{"version": Version, "actions": names, "install_dir": h.Cfg.InstallDir,
				"instance": h.Cfg.Instance}, nil
		},
	}
}

// Lookup sucht eine Aktion und prüft die Parameter. privileged: Aufruf im
// root-Teil - dort sind nur privilegierte Aktionen erlaubt.
func Lookup(h *Host, name string, p Params, privileged bool) (Action, error) {
	a, ok := Actions[name]
	if !ok {
		return a, fmt.Errorf("%w: %q", ErrUnknownAction, name)
	}
	if privileged && !a.Privileged {
		return a, fmt.Errorf("%q läuft nicht mit root", name)
	}
	allowed := map[string]bool{}
	for _, k := range a.Keys {
		allowed[k] = true
	}
	for k := range p {
		if !allowed[k] {
			return a, fmt.Errorf("%s: unbekannter Parameter %q", name, k)
		}
	}
	if a.Validate != nil {
		if err := a.Validate(h, p); err != nil {
			return a, err
		}
	}
	return a, nil
}

// Execute prüft und führt eine Aktion aus (privilegierte über h.Privileged).
func Execute(ctx context.Context, h *Host, name string, p Params) (any, error) {
	a, err := Lookup(h, name, p, false)
	if err != nil {
		return nil, err
	}
	if a.Internal {
		return nil, fmt.Errorf("%w: %q", ErrUnknownAction, name)
	}
	ctx, cancel := context.WithTimeout(ctx, a.Timeout)
	defer cancel()
	if a.Privileged {
		if h.Privileged == nil {
			return nil, errors.New("root-Teil nicht erreichbar")
		}
		return h.Privileged(ctx, name, p)
	}
	return a.Run(ctx, h, p)
}

// ExecutePrivileged: im root-Teil (zweite Prüfung, dann direkt).
func ExecutePrivileged(ctx context.Context, h *Host, name string, p Params) (any, error) {
	a, err := Lookup(h, name, p, true)
	if err != nil {
		return nil, err
	}
	ctx, cancel := context.WithTimeout(ctx, a.Timeout)
	defer cancel()
	return a.Run(ctx, h, p)
}

// ------------------------------------------------------------------ Parameter

func str(p Params, key string) string {
	s, _ := p[key].(string)
	return s
}

func boolean(p Params, key string) bool {
	b, _ := p[key].(bool)
	return b
}

func integer(p Params, key string, lo, hi int64) (int64, error) {
	v, ok := p[key]
	if !ok || v == nil {
		return 0, nil
	}
	var n int64
	switch t := v.(type) {
	case float64:
		n = int64(t)
	case int:
		n = int64(t)
	case int64:
		n = t
	case json.Number:
		var err error
		if n, err = t.Int64(); err != nil {
			return 0, fmt.Errorf("%s ist keine Zahl", key)
		}
	default:
		return 0, fmt.Errorf("%s ist keine Zahl", key)
	}
	if n < lo || n > hi {
		return 0, fmt.Errorf("%s außerhalb des Bereichs", key)
	}
	return n, nil
}

func stringMap(p Params, key string) (map[string]string, error) {
	raw, ok := p[key].(map[string]any)
	if !ok {
		return nil, fmt.Errorf("%s fehlt", key)
	}
	out := map[string]string{}
	for k, v := range raw {
		s, ok := v.(string)
		if !ok {
			return nil, fmt.Errorf("%s.%s ist kein Text", key, k)
		}
		out[k] = s
	}
	return out, nil
}

// --------------------------------------------------------------------- Helfer

func (h *Host) readEnv() (map[string]string, string, error) {
	raw, err := os.ReadFile(h.Cfg.Path(".env"))
	if errors.Is(err, os.ErrNotExist) {
		return map[string]string{}, "", nil
	}
	if err != nil {
		return nil, "", fmt.Errorf(".env nicht lesbar: %w", err)
	}
	return ParseEnv(string(raw)), string(raw), nil
}

func (h *Host) retiredName(name string) bool {
	for _, svc := range []string{"watchtower", "tugtainer"} {
		if name == h.Cfg.Instance+"-ext-"+svc || name == "rimperio-"+svc {
			return true
		}
	}
	return false
}

var rePostfixLine = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]{0,60}=[^\x00]*$`)

// secretTarget: feste Ziele für secret.write.
func secretTarget(name, content string) (string, error) {
	switch name {
	case "portainer_password":
		if !reSecretVal.MatchString(content) {
			return "", errors.New("Passwort: 12 bis 200 Zeichen, ohne Leerzeichen und Anführungszeichen")
		}
		return "data/portainer_password", nil
	case "postfix_env":
		if len(content) > 16<<10 {
			return "", errors.New("Postfix-Einstellungen zu groß")
		}
		for _, line := range strings.Split(strings.TrimRight(content, "\n"), "\n") {
			if t := strings.TrimSpace(line); t != "" && !strings.HasPrefix(t, "#") && !rePostfixLine.MatchString(t) {
				return "", fmt.Errorf("Postfix-Einstellungen: Zeile %q ist keine Zuweisung", t)
			}
		}
		return "data/postfix/settings.env", nil
	}
	return "", fmt.Errorf("unbekanntes Ziel %q", name)
}

func tail(text string, lines int) []string {
	var out []string
	for _, l := range strings.Split(text, "\n") {
		if strings.TrimSpace(l) != "" {
			out = append(out, strings.TrimRight(l, "\r "))
		}
	}
	if len(out) > lines {
		out = out[len(out)-lines:]
	}
	return out
}

// ------------------------------------------------------------------- Aktionen

func runHostFacts(ctx context.Context, h *Host, p Params) (any, error) {
	facts := map[string]any{"systemd": fileExists("/run/systemd/system")}
	if raw, err := os.ReadFile("/proc/meminfo"); err == nil {
		for _, line := range strings.Split(string(raw), "\n") {
			if strings.HasPrefix(line, "MemTotal:") {
				if f := strings.Fields(line); len(f) >= 2 {
					if kb, err := strconv.ParseInt(f[1], 10, 64); err == nil {
						facts["ram_mb"] = kb / 1024
					}
				}
			}
		}
	}
	if mb, ok := diskFreeMB("/"); ok {
		facts["disk_free_mb"] = mb
	}
	facts["cpus"] = runtime.NumCPU()
	if name, err := os.Hostname(); err == nil {
		facts["hostname"] = name
	}
	return facts, nil
}

func runNetInfo(ctx context.Context, h *Host, p Params) (any, error) {
	out := map[string]any{}
	if r := h.Runner.Run(ctx, "/", "", "ip", "-j", "-4", "addr", "show"); r.OK {
		out["addr"] = json.RawMessage(validJSON(r.Stdout))
	}
	if r := h.Runner.Run(ctx, "/", "", "ip", "-j", "-4", "route", "show"); r.OK {
		out["route"] = json.RawMessage(validJSON(r.Stdout))
	}
	resolv := map[string]string{}
	for _, path := range []string{"/run/systemd/resolve/resolv.conf", "/etc/resolv.conf"} {
		if raw, err := os.ReadFile(path); err == nil && len(raw) < 64<<10 {
			resolv[path] = string(raw)
		}
	}
	out["resolv"] = resolv
	// ARP-Tabelle des Hosts (die Netzwerksuche erkennt daran Geräte ohne Ping).
	if raw, err := os.ReadFile("/proc/net/arp"); err == nil && len(raw) < 1<<20 {
		out["arp"] = string(raw)
	}
	return out, nil
}

func validJSON(s string) string {
	if json.Valid([]byte(s)) {
		return s
	}
	return "[]"
}

func runInstallInfo(ctx context.Context, h *Host, p Params) (any, error) {
	dir := h.Cfg.InstallDir
	out := map[string]any{"install_dir": dir}
	if raw, err := os.ReadFile(filepath.Join(dir, "VERSION")); err == nil {
		out["version"] = strings.TrimSpace(strings.SplitN(string(raw), "\n", 2)[0])
	}
	git := []string{"git", "-c", "safe.directory=" + dir, "-C", dir}
	if r := h.Runner.Run(ctx, dir, "", append(git, "rev-parse", "HEAD")...); r.OK {
		out["commit"] = r.Output()
	}
	if r := h.Runner.Run(ctx, dir, "", append(git, "log", "-1", "--format=%cI")...); r.OK {
		out["commit_date"] = r.Output()
	}
	out["signing"] = h.signingInfo(ctx, str2(out["version"]))
	return out, nil
}

func validateOverrideText(h *Host, p Params) error {
	if len(str(p, "content")) > 64<<10 {
		return errors.New("Anpassungsdatei zu groß (höchstens 64 KB)")
	}
	if strings.ContainsRune(str(p, "content"), 0) {
		return errors.New("Anpassungsdatei enthält Nullbytes")
	}
	return nil
}

// resolveExisting löst Symlinks des vorhandenen Teils eines Pfades auf.
func resolveExisting(path string) (string, error) {
	path = filepath.Clean(path)
	rest := ""
	for cur := path; ; cur = filepath.Dir(cur) {
		if real, err := filepath.EvalSymlinks(cur); err == nil {
			return filepath.Join(real, rest), nil
		}
		if cur == "/" || cur == "." {
			return "", fmt.Errorf("%s nicht auflösbar", path)
		}
		rest = filepath.Join(filepath.Base(cur), rest)
	}
}

// checkOverride prüft einen neuen Inhalt der Anpassungsdatei (leer = ohne).
//
// Zwei Durchgänge: die Sicherheitsprüfung über ALLE Profile und ohne
// Interpolation (ein ${...} in einem Pfad bleibt wörtlich stehen und wird
// damit abgelehnt), dann die Gültigkeit so, wie Compose sie später wirklich
// liest (mit .env, nur die eingeschalteten Profile).
func (h *Host) checkOverride(ctx context.Context, content string) error {
	env, _, err := h.readEnv()
	if err != nil {
		return err
	}
	raw := []string{"config", "--no-interpolate", "--format", "json"}
	baseArgs := append(composeFileArgs(env, false, "", true), allProfiles()...)
	baseRes := h.composeIn(ctx, append(baseArgs, raw...)...)
	if !baseRes.OK {
		return fmt.Errorf("Compose lehnt schon die Grundeinstellung ab: %s", lastChars(baseRes.Stderr+baseRes.Error, 1500))
	}
	if strings.TrimSpace(content) == "" {
		return nil
	}
	candidate := filepath.Join(h.Cfg.DataDir(), "compose-override.candidate.yml")
	if err := os.MkdirAll(h.Cfg.DataDir(), 0o755); err != nil {
		return err
	}
	if err := writeFileAtomic(candidate, []byte(content), 0o600); err != nil {
		return err
	}
	defer os.Remove(candidate)
	files := composeFileArgs(env, false, "data/compose-override.candidate.yml", false)
	candRes := h.composeIn(ctx, append(append(append([]string{}, files...), allProfiles()...), raw...)...)
	if !candRes.OK {
		msg := strings.ReplaceAll(candRes.Stderr+candRes.Stdout+candRes.Error, candidate, OverrideName)
		return fmt.Errorf("Compose lehnt die Einstellung ab: %s", lastChars(msg, 1500))
	}
	base, err := ParseComposeConfig(baseRes.Stdout)
	if err != nil {
		return err
	}
	cand, err := ParseComposeConfig(candRes.Stdout)
	if err != nil {
		return err
	}
	if err := ValidateOverride(base, cand, h.Cfg.DataDir(), resolveExisting); err != nil {
		return err
	}
	var active []string
	for _, p := range splitList(env["COMPOSE_PROFILES"], ",") {
		if profiledServices[p] {
			active = append(active, "--profile", p)
		}
	}
	// Compose verlangt die Geheimnisse ausgeschalteter Zusatzdienste trotzdem
	// (${N8N_PASSWORD:?...}). Fehlen sie, gibt es für diese Prüfung Platzhalter.
	envArgs := []string{}
	var dummy []string
	for key := range secretKeys {
		if env[key] == "" {
			dummy = append(dummy, key+"=platzhalter-nur-zur-pruefung")
		}
	}
	if len(dummy) > 0 {
		sort.Strings(dummy)
		extra := filepath.Join(h.Cfg.DataDir(), "compose-check.env")
		if err := writeFileAtomic(extra, []byte(strings.Join(dummy, "\n")+"\n"), 0o600); err != nil {
			return err
		}
		defer os.Remove(extra)
		envArgs = []string{"--env-file", ".env", "--env-file", "data/compose-check.env"}
		if !fileExists(h.Cfg.Path(".env")) {
			envArgs = []string{"--env-file", "data/compose-check.env"}
		}
	}
	quiet := h.composeIn(ctx, append(append(append(envArgs, files...), active...), "config", "--quiet")...)
	if !quiet.OK {
		msg := strings.ReplaceAll(quiet.Stderr+quiet.Stdout+quiet.Error, candidate, OverrideName)
		return fmt.Errorf("Compose lehnt die Einstellung ab: %s", lastChars(msg, 1500))
	}
	return nil
}

func lastChars(s string, n int) string {
	s = strings.TrimSpace(s)
	if len(s) > n {
		return s[len(s)-n:]
	}
	return s
}

func runOverrideWrite(ctx context.Context, h *Host, p Params) (any, error) {
	content := str(p, "content")
	if err := h.checkOverride(ctx, content); err != nil {
		return nil, err
	}
	path := h.Cfg.Path(OverrideName)
	previous, prevErr := os.ReadFile(path)
	backup := ""
	if prevErr == nil {
		dir := filepath.Join(h.Cfg.DataDir(), "compose-overrides")
		if err := os.MkdirAll(dir, 0o700); err != nil {
			return nil, err
		}
		backup = filepath.Join(dir, h.Now().Format("20060102-150405.000")+".yml")
		if err := writeFileAtomic(backup, previous, 0o600); err != nil {
			return nil, fmt.Errorf("bisheriger Stand nicht sicherbar - nichts geändert: %w", err)
		}
		pruneBackups(dir, 20)
	}
	listed := strings.TrimSpace(content) != ""
	if listed {
		if err := writeFileAtomic(path, []byte(content), 0o600); err != nil {
			return nil, err
		}
	} else if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
		return nil, err
	}
	// Steht COMPOSE_FILE in der .env, muss die Datei dort auftauchen (bzw. weg).
	env, raw, err := h.readEnv()
	if err != nil {
		return nil, err
	}
	if cf := env["COMPOSE_FILE"]; strings.TrimSpace(cf) != "" {
		var files []string
		for _, f := range splitList(cf, ":") {
			if f != OverrideName {
				files = append(files, f)
			}
		}
		if listed {
			files = append(files, OverrideName)
		}
		if joined := strings.Join(files, ":"); joined != cf {
			if err := writeFileAtomic(h.Cfg.Path(".env"), []byte(ApplyEnvUpdate(raw, map[string]string{"COMPOSE_FILE": joined})), 0o600); err != nil {
				return nil, err
			}
		}
	}
	var prev any
	if prevErr == nil {
		prev = string(previous)
	}
	return map[string]any{"previous": prev, "backup": backup, "exists": listed}, nil
}

func pruneBackups(dir string, keep int) {
	entries, err := os.ReadDir(dir)
	if err != nil {
		return
	}
	var names []string
	for _, e := range entries {
		if strings.HasSuffix(e.Name(), ".yml") {
			names = append(names, e.Name())
		}
	}
	sort.Sort(sort.Reverse(sort.StringSlice(names)))
	for i, n := range names {
		if i >= keep {
			os.Remove(filepath.Join(dir, n))
		}
	}
}

// installScript kopiert ein Skript aus der Installation in den eigenen
// Arbeitsordner. Ein Update tauscht die Dateien im Installationsordner aus,
// während das Skript noch läuft - bash liest Skripte stückweise.
func (h *Host) installScript(rel, name string) (string, error) {
	src := h.Cfg.Path(rel)
	raw, err := os.ReadFile(src)
	if err != nil {
		return "", fmt.Errorf("%s fehlt in der Installation", rel)
	}
	if err := os.MkdirAll(h.Cfg.StateDir, 0o750); err != nil {
		return "", err
	}
	dst := filepath.Join(h.Cfg.StateDir, name)
	content := strings.ReplaceAll(string(raw), "\r\n", "\n")
	if err := writeFileAtomic(dst, []byte(content), 0o750); err != nil {
		return "", err
	}
	return dst, nil
}

func (h *Host) readUpdateState() map[string]any {
	raw, err := os.ReadFile(filepath.Join(h.Cfg.DataDir(), "update-state.json"))
	if err != nil {
		return nil
	}
	var state map[string]any
	if json.Unmarshal(raw, &state) != nil {
		return map[string]any{"status": "unknown", "message": "Zustandsdatei ist unlesbar."}
	}
	return state
}

func runUpdateStart(ctx context.Context, h *Host, p Params) (any, error) {
	if st := h.readUpdateState(); st != nil && st["status"] == "running" {
		return nil, errors.New("es läuft bereits ein Wartungsvorgang")
	}
	script, err := h.installScript("server/backend/scripts/rimperio-update.sh", "rimperio-update.sh")
	if err != nil {
		return nil, err
	}
	mode := str(p, "mode")
	argv := []string{"/bin/bash", script, mode,
		"--dir", h.Cfg.InstallDir, "--repo", h.Cfg.Repo, "--branch", h.Cfg.Branch}
	if mode == "apply" {
		if boolean(p, "db_backup") {
			argv = append(argv, "--db-backup")
		} else {
			argv = append(argv, "--no-db-backup")
		}
		if ref := str(p, "ref"); ref != "" && ref != h.Cfg.Branch {
			argv = append(argv, "--ref", ref)
		}
	}
	if b := str(p, "backup"); mode == "rollback" && b != "" {
		argv = append(argv, "--backup", b)
	}
	data := h.Cfg.DataDir()
	if err := os.MkdirAll(data, 0o755); err != nil {
		return nil, err
	}
	logFile := filepath.Join(data, "update.log")
	if fileExists(logFile) {
		_ = os.Rename(logFile, logFile+".1")
	}
	if err := os.WriteFile(logFile, nil, 0o640); err != nil {
		return nil, err
	}
	unit := fmt.Sprintf("rimperio-%s-%d", mode, h.Now().Unix())
	r := h.Runner.Run(ctx, "/", "", systemdRunArgs(unit, h.Cfg.InstallDir, logFile, argv...)...)
	if !r.OK {
		return nil, fmt.Errorf("Start fehlgeschlagen: %s", lastChars(r.Stderr+r.Error, 800))
	}
	return map[string]any{"unit": unit, "command": strings.Join(argv, " ")}, nil
}

func runUpdateState(ctx context.Context, h *Host, p Params) (any, error) {
	offset, _ := integer(p, "offset", 0, 1<<40)
	limit, _ := integer(p, "limit", 0, 1<<20)
	lines, _ := integer(p, "lines", 0, 2000)
	if limit == 0 {
		limit = 64 << 10
	}
	out := map[string]any{"state": h.readUpdateState()}
	logFile := filepath.Join(h.Cfg.DataDir(), "update.log")
	f, err := os.Open(logFile)
	if err != nil {
		out["log_size"] = 0
		return out, nil
	}
	defer f.Close()
	info, _ := f.Stat()
	size := info.Size()
	out["log_size"] = size
	if offset > size {
		offset = 0
	}
	if offset < size && p["offset"] != nil {
		buf := make([]byte, minInt(limit, size-offset))
		n, _ := f.ReadAt(buf, offset)
		out["chunk"] = string(buf[:n])
		out["next_offset"] = offset + int64(n)
	}
	if lines > 0 {
		start := size - 512<<10
		if start < 0 {
			start = 0
		}
		buf := make([]byte, size-start)
		n, _ := f.ReadAt(buf, start)
		out["tail"] = tail(string(buf[:n]), int(lines))
	}
	return out, nil
}

func minInt(a, b int64) int64 {
	if a < b {
		return a
	}
	return b
}

func runUpdateBackups(ctx context.Context, h *Host, p Params) (any, error) {
	root := h.Cfg.BackupDir()
	entries, err := os.ReadDir(root)
	if err != nil {
		return map[string]any{"backups": []any{}}, nil
	}
	var names []string
	for _, e := range entries {
		if e.IsDir() && reBackup.MatchString(e.Name()) {
			names = append(names, e.Name())
		}
	}
	sort.Sort(sort.Reverse(sort.StringSlice(names)))
	if len(names) > 20 {
		names = names[:20]
	}
	var list []map[string]any
	for _, name := range names {
		entry := map[string]any{"name": name}
		if r := h.Runner.Run(ctx, "/", "", "du", "-sh", filepath.Join(root, name)); r.OK {
			if f := strings.Fields(r.Stdout); len(f) > 0 {
				entry["size"] = f[0]
			}
		}
		if raw, err := os.ReadFile(filepath.Join(root, name, "backup.json")); err == nil {
			var meta map[string]any
			if json.Unmarshal(raw, &meta) == nil {
				entry["meta"] = meta
			}
		}
		list = append(list, entry)
	}
	return map[string]any{"backups": list}, nil
}

func runDBSwitchStart(ctx context.Context, h *Host, p Params) (any, error) {
	script, err := h.installScript("server/backend/scripts/rimperio-dbswitch.sh", "rimperio-dbswitch.sh")
	if err != nil {
		return nil, err
	}
	data := h.Cfg.DataDir()
	if err := os.MkdirAll(data, 0o755); err != nil {
		return nil, err
	}
	stamp := h.Now().UTC().Format("20060102150405")
	// Die Adresse enthält das Passwort - sie geht über eine Datei (0600), nicht
	// über die Kommandozeile (die sieht jeder mit ps).
	params := strings.Join([]string{
		"TARGET_URL=" + str(p, "url"),
		"SSLMODE=" + str(p, "sslmode"),
		"MIGRATE=" + strconv.FormatBool(boolean(p, "migrate")),
		"INSTANCE=" + h.Cfg.Instance,
		"",
	}, "\n")
	paramFile := filepath.Join(h.Cfg.StateDir, "db-switch-"+stamp+".params")
	if err := writeFileAtomic(paramFile, []byte(params), 0o600); err != nil {
		return nil, err
	}
	logFile := filepath.Join(data, "db-switch.log")
	header := fmt.Sprintf("--- Datenbank umstellen (%s, %s) ---\n", str(p, "actor"), stamp)
	if err := os.WriteFile(logFile, []byte(header), 0o600); err != nil {
		return nil, err
	}
	unit := "rimperio-dbswitch-" + stamp
	r := h.Runner.Run(ctx, "/", "", systemdRunArgs(unit, h.Cfg.InstallDir, logFile,
		"/bin/sh", script, paramFile, filepath.Join(data, "db-switch-state.jsonl"))...)
	if !r.OK {
		os.Remove(paramFile)
		return nil, fmt.Errorf("Umzug konnte nicht gestartet werden: %s", lastChars(r.Stderr+r.Error, 800))
	}
	return map[string]any{"started": true, "unit": unit}, nil
}
