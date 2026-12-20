// ---------------------------------------------------------------------------
// Datei:        compose.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.18.23.00.00
//
// Beschreibung: docker compose für den RIMPERIO-Stack - nur feste Befehle für
//               bekannte Dienste - und die Prüfung der Anpassungsdatei
//               docker-compose.override.yml. Die Prüfung vergleicht die von
//               Compose aufgelöste Konfiguration mit und ohne Anpassung: kein
//               neuer Dienst, keine Änderung an den eigenen Diensten, keine
//               neuen Rechte (privileged, cap_add, devices, pid/ipc/network
//               des Hosts ...) und keine Host-Ordner außer unter <install>/data.
//               So bleibt die Anpassungsdatei ein Werkzeug für Ports, Umgebung
//               und Image-Tags - und wird kein Weg zu root auf dem Host.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"encoding/json"
	"fmt"
	"path/filepath"
	"reflect"
	"regexp"
	"sort"
	"strings"
)

// OverrideName: die Anpassungsdatei im Installationsordner.
const OverrideName = "docker-compose.override.yml"

// Dienste, die compose-Befehle bekommen dürfen.
var composeServices = map[string]bool{
	"postgres": true, "caddy": true, "guacd": true, "frontend": true, "syslog": true,
	"n8n": true, "portainer": true, "postfix": true, "openwebui": true,
	"tugtainer": true, "watchtower": true, "docker-proxy": true,
}

// Dienste hinter einem Profil.
var profiledServices = map[string]bool{
	"portainer": true, "n8n": true, "openwebui": true, "postfix": true,
	"tugtainer": true, "watchtower": true,
}

// Dienste, deren Einstellungen die Anpassungsdatei ändern darf (fremde Images).
var EditableServices = map[string]bool{
	"postgres": true, "caddy": true, "n8n": true, "portainer": true,
	"postfix": true, "openwebui": true, "guacd": true,
}

// Felder, die eine Anpassung nicht anders setzen darf als die Grundeinstellung.
var lockedServiceFields = []string{
	"privileged", "pid", "ipc", "uts", "network_mode", "userns_mode", "cgroup",
	"cgroup_parent", "cap_add", "devices", "device_cgroup_rules", "security_opt",
	"runtime", "volumes_from", "isolation", "sysctls", "group_add", "container_name",
	"profiles", "build", "configs", "secrets", "external_links", "links", "pull_policy",
}

// composeOps: erlaubte Befehle und ihre Argumente.
func composeArgs(op, service string, recreate, noDeps bool) ([]string, error) {
	if !composeServices[service] {
		return nil, fmt.Errorf("unbekannter Dienst %q", service)
	}
	var args []string
	if profiledServices[service] {
		args = append(args, "--profile", service)
	}
	switch op {
	case "up":
		args = append(args, "up", "-d")
		if recreate {
			args = append(args, "--force-recreate")
		}
		if noDeps {
			args = append(args, "--no-deps")
		}
	case "pull":
		args = append(args, "pull")
	case "rm":
		args = append(args, "rm", "-sf")
	case "start", "stop", "restart":
		args = append(args, op)
	case "ps":
		args = append(args, "ps", "-a", "--format", "json")
	case "config":
		args = append(args, "config", "--no-interpolate", "--format", "json")
	default:
		return nil, fmt.Errorf("unbekannter Compose-Befehl %q", op)
	}
	return append(args, service), nil
}

// allProfiles: --profile für jeden Zusatzdienst (für die volle Konfiguration).
func allProfiles() []string {
	names := make([]string, 0, len(profiledServices))
	for p := range profiledServices {
		names = append(names, p)
	}
	sort.Strings(names)
	var args []string
	for _, p := range names {
		args = append(args, "--profile", p)
	}
	return args
}

// composeFileArgs: die -f-Liste wie Compose sie selbst nähme - wahlweise mit
// einer Prüfdatei an Stelle der Anpassungsdatei oder ganz ohne sie.
func composeFileArgs(env map[string]string, overrideExists bool, candidate string, withoutOverride bool) []string {
	files := splitList(env["COMPOSE_FILE"], ":")
	if len(files) == 0 {
		files = []string{"docker-compose.yml"}
	}
	var kept []string
	for _, f := range files {
		if f != OverrideName {
			kept = append(kept, f)
		}
	}
	switch {
	case candidate != "":
		kept = append(kept, candidate)
	case !withoutOverride && overrideExists:
		kept = append(kept, OverrideName)
	}
	var args []string
	for _, f := range kept {
		args = append(args, "-f", f)
	}
	return args
}

// ComposeConfig ist der Teil von `docker compose config --format json`, den
// die Prüfung braucht.
type ComposeConfig struct {
	Services map[string]map[string]any `json:"services"`
	Volumes  map[string]map[string]any `json:"volumes"`
	Networks map[string]any            `json:"networks"`
	Configs  map[string]any            `json:"configs"`
	Secrets  map[string]any            `json:"secrets"`
}

// ParseComposeConfig liest die JSON-Ausgabe von compose config.
func ParseComposeConfig(raw string) (*ComposeConfig, error) {
	var cfg ComposeConfig
	if err := json.Unmarshal([]byte(raw), &cfg); err != nil {
		return nil, fmt.Errorf("Compose-Konfiguration nicht lesbar: %w", err)
	}
	if cfg.Services == nil {
		cfg.Services = map[string]map[string]any{}
	}
	return &cfg, nil
}

// Resolver löst Symlinks auf (nil = nur bereinigen). Ohne diesen Schritt
// könnte ein Container, der einen Ordner unter data/ beschreiben darf, dort
// einen Verweis auf "/" anlegen und ihn dann einhängen lassen.
type Resolver func(path string) (string, error)

// ValidateOverride vergleicht die Konfiguration mit Anpassung (cand) mit der
// ohne (base). dataDir ist <install>/data - nur darunter sind neue Host-Ordner
// erlaubt.
func ValidateOverride(base, cand *ComposeConfig, dataDir string, resolve Resolver) error {
	for name, svc := range cand.Services {
		baseSvc, known := base.Services[name]
		if !known {
			return fmt.Errorf("Dienst %q gibt es in der Grundeinstellung nicht - neue Dienste sind hier nicht erlaubt", name)
		}
		if !EditableServices[name] {
			if !reflect.DeepEqual(normalize(baseSvc), normalize(svc)) {
				return fmt.Errorf("Dienst %q gehört zu RIMPERIO und lässt sich hier nicht anpassen", name)
			}
			continue
		}
		for _, field := range lockedServiceFields {
			if !reflect.DeepEqual(normalize(baseSvc[field]), normalize(svc[field])) {
				return fmt.Errorf("%s: %q lässt sich über die Anpassung nicht ändern (Sicherheit)", name, field)
			}
		}
		if err := checkVolumes(name, baseSvc, svc, dataDir, resolve, cand.Volumes); err != nil {
			return err
		}
	}
	for name, vol := range cand.Volumes {
		if baseVol, ok := base.Volumes[name]; ok && reflect.DeepEqual(normalize(baseVol), normalize(vol)) {
			continue
		}
		driver, _ := vol["driver"].(string)
		if (driver != "" && driver != "local") || vol["driver_opts"] != nil {
			return fmt.Errorf("Volume %q: eigene Treiber oder driver_opts sind nicht erlaubt", name)
		}
	}
	for label, pair := range map[string][2]any{
		"networks": {base.Networks, cand.Networks},
		"configs":  {base.Configs, cand.Configs},
		"secrets":  {base.Secrets, cand.Secrets},
	} {
		if !reflect.DeepEqual(normalize(pair[0]), normalize(pair[1])) {
			return fmt.Errorf("Abschnitt %q lässt sich über die Anpassung nicht ändern", label)
		}
	}
	return nil
}

// checkVolumes: neue Bind-Mounts nur unterhalb von dataDir.
func checkVolumes(service string, baseSvc, svc map[string]any, dataDir string, resolve Resolver, declared map[string]map[string]any) error {
	known := map[string]bool{}
	for _, v := range asList(baseSvc["volumes"]) {
		if m, ok := v.(map[string]any); ok {
			if src, _ := m["source"].(string); src != "" {
				known[src] = true
			}
		}
	}
	dataDir = filepath.Clean(dataDir)
	for _, v := range asList(svc["volumes"]) {
		m, ok := v.(map[string]any)
		if !ok {
			return fmt.Errorf("%s: Volume-Eintrag nicht lesbar", service)
		}
		typ, _ := m["type"].(string)
		src, _ := m["source"].(string)
		switch typ {
		case "tmpfs":
			continue
		case "volume":
			// Nur echte, deklarierte Volumes mit schlichtem Namen. Ohne
			// Interpolation steht "${HOME}:/x" hier als "Volume" - im echten
			// Lauf wäre es ein Host-Ordner.
			if src == "" {
				continue // anonymes Volume
			}
			if _, ok := declared[src]; ok && reVolumeName.MatchString(src) {
				continue
			}
			return fmt.Errorf("%s: Volume %q ist nicht deklariert oder hat einen unzulässigen Namen", service, src)
		case "bind":
			if known[src] {
				continue
			}
			if insideDir(src, dataDir) {
				if resolve == nil {
					continue
				}
				if real, err := resolve(src); err == nil && insideDir(real, dataDir) {
					continue
				}
			}
			return fmt.Errorf("%s: Host-Ordner %q darf nicht eingehängt werden - erlaubt sind benannte Volumes und Ordner unter data/", service, src)
		default:
			return fmt.Errorf("%s: Volume-Art %q ist nicht erlaubt", service, typ)
		}
	}
	return nil
}

var reVolumeName = regexp.MustCompile(`^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,100}$`)

// insideDir: liegt path echt unterhalb von dir (nicht dir selbst)?
func insideDir(path, dir string) bool {
	clean := filepath.Clean(path)
	return filepath.IsAbs(clean) && !strings.Contains(path, "..") &&
		strings.HasPrefix(clean+"/", dir+"/") && clean != dir
}

func asList(v any) []any {
	if l, ok := v.([]any); ok {
		return l
	}
	return nil
}

// normalize: leere Werte gleich behandeln (nil, [], {}, "", false).
func normalize(v any) any {
	switch t := v.(type) {
	case nil:
		return nil
	case string:
		if t == "" {
			return nil
		}
	case bool:
		if !t {
			return nil
		}
	case []any:
		if len(t) == 0 {
			return nil
		}
		out := make([]any, len(t))
		for i, x := range t {
			out[i] = normalize(x)
		}
		return out
	case map[string]any:
		if len(t) == 0 {
			return nil
		}
		out := map[string]any{}
		for k, x := range t {
			if n := normalize(x); n != nil {
				out[k] = n
			}
		}
		if len(out) == 0 {
			return nil
		}
		return out
	case map[string]map[string]any:
		if len(t) == 0 {
			return nil
		}
		out := map[string]any{}
		for k, x := range t {
			out[k] = normalize(x)
		}
		return out
	}
	return v
}

// composeIn führt docker compose im Installationsordner aus.
func (h *Host) composeIn(ctx context.Context, args ...string) CmdResult {
	return h.Runner.Run(ctx, h.Cfg.InstallDir, "", append([]string{"docker", "compose"}, args...)...)
}
