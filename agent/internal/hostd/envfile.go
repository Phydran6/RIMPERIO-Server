// ---------------------------------------------------------------------------
// Datei:        envfile.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.28.21.00.00
//
// Beschreibung: Die .env der Installation lesen und ändern - aber nur die
//               Schlüssel, die die Oberfläche wirklich braucht. Über die .env
//               ließe sich sonst alles umbauen: COMPOSE_FILE auf eine Datei mit
//               privileged-Container, RIMPERIO_SECRETS_DIR auf "/" ... Darum
//               gibt es eine feste Liste, und jeder Wert wird geprüft.
//               COMPOSE_FILE darf nur Dateien aus der Liste dazubekommen;
//               was der Betreiber selbst eingetragen hat, darf bleiben
//               (oder gestrichen werden), aber nichts Fremdes kommt dazu.
// ---------------------------------------------------------------------------

package hostd

import (
	"fmt"
	"os"
	"regexp"
	"sort"
	"strings"
)

// Compose-Dateien, die das Backend eintragen darf.
var allowedComposeFiles = map[string]bool{
	"docker-compose.yml":            true,
	"server/deploy/optional.yml":    true,
	"server/deploy/external-db.yml": true,
	"docker-compose.override.yml":   true,
}

// Profile der Zusatzdienste (server/deploy/optional.yml).
var allowedProfiles = map[string]bool{
	"portainer": true, "n8n": true, "openwebui": true, "postfix": true,
	"tugtainer": true, "watchtower": true,
}

// Geheimnisse der Zusatzdienste, die die Oberfläche setzt und anzeigt.
var secretKeys = map[string]bool{
	"PORTAINER_ADMIN_PASSWORD": true,
	"N8N_PASSWORD":             true,
	"OPENWEBUI_SECRET_KEY":     true,
}

// Module (Einstellungen → Module): welche Teile laufen und ob Syslog bzw. guacd
// einen Container bekommen. Nur genau diese Werte sind möglich.
const ModulesKey = "RIMPERIO_MODULES"

var knownModules = map[string]bool{"rmm": true, "mdm": true, "logs": true}

var replicaKeys = map[string]bool{
	"RIMPERIO_SYSLOG_REPLICAS": true,
	"RIMPERIO_GUACD_REPLICAS":  true,
}

var (
	rePortKey   = regexp.MustCompile(`^[A-Z][A-Z0-9_]{0,40}_PORT$`)
	reSecretVal = regexp.MustCompile(`^[A-Za-z0-9._~+/=:@%!,^*()\[\]{}#?-]{12,200}$`)
	reEnvKey    = regexp.MustCompile(`^[A-Z][A-Z0-9_]{0,60}$`)
)

// readableKey: darf das Backend diesen Wert sehen?
func readableKey(key string) bool {
	return key == "COMPOSE_FILE" || key == "COMPOSE_PROFILES" || key == ModulesKey || replicaKeys[key] ||
		secretKeys[key] || rePortKey.MatchString(key)
}

// ParseEnv liest eine .env in eine Zuordnung (ohne Anführungszeichen).
func ParseEnv(raw string) map[string]string {
	out := map[string]string{}
	for _, line := range strings.Split(raw, "\n") {
		line = strings.TrimSpace(strings.TrimSuffix(line, "\r"))
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		key, value, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		value = strings.TrimSpace(value)
		if len(value) >= 2 && (value[0] == '"' || value[0] == '\'') && value[len(value)-1] == value[0] {
			value = value[1 : len(value)-1]
		}
		out[strings.TrimSpace(key)] = value
	}
	return out
}

// FilterReadable gibt nur die Werte zurück, die das Backend sehen darf.
func FilterReadable(env map[string]string) map[string]string {
	out := map[string]string{}
	for k, v := range env {
		if readableKey(k) {
			out[k] = v
		}
	}
	return out
}

// ValidateEnvUpdate prüft gewünschte Änderungen gegen den aktuellen Stand.
func ValidateEnvUpdate(current map[string]string, updates map[string]string) error {
	if len(updates) == 0 {
		return fmt.Errorf("keine Werte angegeben")
	}
	for key, value := range updates {
		if !reEnvKey.MatchString(key) {
			return fmt.Errorf("Schlüssel %q ist ungültig", key)
		}
		if strings.ContainsAny(value, "\r\n\x00") {
			return fmt.Errorf("Wert für %s enthält einen Zeilenumbruch", key)
		}
		switch {
		case key == "COMPOSE_PROFILES":
			for _, p := range splitList(value, ",") {
				if !allowedProfiles[p] {
					return fmt.Errorf("Profil %q ist nicht erlaubt", p)
				}
			}
		case key == "COMPOSE_FILE":
			if err := validateComposeFileList(current["COMPOSE_FILE"], value); err != nil {
				return err
			}
		case key == ModulesKey:
			names := splitList(value, ",")
			if len(names) == 0 {
				return fmt.Errorf("%s: mindestens ein Modul angeben", key)
			}
			for _, m := range names {
				if !knownModules[m] {
					return fmt.Errorf("Modul %q gibt es nicht", m)
				}
			}
		case replicaKeys[key]:
			if value != "0" && value != "1" {
				return fmt.Errorf("Wert für %s: nur 0 oder 1", key)
			}
		case secretKeys[key]:
			if !reSecretVal.MatchString(value) {
				return fmt.Errorf("Wert für %s: 12 bis 200 Zeichen, keine Leerzeichen, Anführungszeichen, $ oder \\", key)
			}
		default:
			return fmt.Errorf("Der Schlüssel %s darf über die Oberfläche nicht geändert werden", key)
		}
	}
	return nil
}

// validateComposeFileList: nur Dateien aus der Liste dürfen dazukommen; was
// schon drinsteht (eigene Dateien des Betreibers, das Notfall-Overlay), darf
// bleiben. docker-compose.yml muss vorne stehen.
func validateComposeFileList(current, wanted string) error {
	have := map[string]bool{}
	for _, f := range splitList(current, ":") {
		have[f] = true
	}
	files := splitList(wanted, ":")
	if len(files) == 0 {
		return nil // leer = Compose nimmt docker-compose.yml (+ override)
	}
	if files[0] != "docker-compose.yml" {
		return fmt.Errorf("COMPOSE_FILE muss mit docker-compose.yml beginnen")
	}
	seen := map[string]bool{}
	for _, f := range files {
		if seen[f] {
			return fmt.Errorf("COMPOSE_FILE nennt %s doppelt", f)
		}
		seen[f] = true
		if allowedComposeFiles[f] || have[f] {
			continue
		}
		return fmt.Errorf("Compose-Datei %q darf über die Oberfläche nicht eingetragen werden", f)
	}
	return nil
}

func splitList(value, sep string) []string {
	var out []string
	for _, part := range strings.Split(value, sep) {
		if p := strings.TrimSpace(part); p != "" {
			out = append(out, p)
		}
	}
	return out
}

// ApplyEnvUpdate setzt Werte zeilenweise: Kommentare und fremde Werte bleiben,
// neue Schlüssel kommen ans Ende.
func ApplyEnvUpdate(raw string, updates map[string]string) string {
	lines := strings.Split(strings.TrimRight(raw, "\n"), "\n")
	if raw == "" {
		lines = nil
	}
	remaining := map[string]string{}
	for k, v := range updates {
		remaining[k] = v
	}
	for i, line := range lines {
		stripped := strings.TrimSpace(line)
		if stripped == "" || strings.HasPrefix(stripped, "#") || !strings.Contains(stripped, "=") {
			continue
		}
		key := strings.TrimSpace(strings.SplitN(stripped, "=", 2)[0])
		if v, ok := remaining[key]; ok {
			lines[i] = key + "=" + v
			delete(remaining, key)
		}
	}
	if len(remaining) > 0 {
		if len(lines) > 0 && strings.TrimSpace(lines[len(lines)-1]) != "" {
			lines = append(lines, "")
		}
		lines = append(lines, "# --- gesetzt über die Oberfläche (rimperio-hostd) ---")
		keys := make([]string, 0, len(remaining))
		for k := range remaining {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			lines = append(lines, k+"="+remaining[k])
		}
	}
	return strings.Join(lines, "\n") + "\n"
}

// writeFileAtomic schreibt über eine Zwischendatei und benennt dann um.
func writeFileAtomic(path string, content []byte, mode os.FileMode) error {
	tmp := path + ".hostd-tmp"
	if err := os.WriteFile(tmp, content, mode); err != nil {
		return err
	}
	if err := os.Chmod(tmp, mode); err != nil {
		os.Remove(tmp)
		return err
	}
	// Besitzer einer vorhandenen Datei behalten: sonst gehoert etwa die .env
	// danach root, und wer docker compose bisher als ihr Besitzer aufrief,
	// kann sie nicht mehr lesen.
	if err := keepOwner(tmp, path); err != nil {
		os.Remove(tmp)
		return err
	}
	if err := os.Rename(tmp, path); err != nil {
		os.Remove(tmp)
		return err
	}
	return nil
}
