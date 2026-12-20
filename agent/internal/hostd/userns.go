// ---------------------------------------------------------------------------
// Datei:        userns.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.20.12.00.00
//
// Beschreibung: User-Namespace-Remapping von Docker (userns-remap). Ist es an,
//               ist UID n im Container auf dem Host Versatz+n - das Backend
//               (10020) meldet sich dann z. B. als 175556 am Socket, und
//               Dateien, die root im Container lesen soll, brauchen den
//               Versatz als Besitzer. Quelle: /etc/docker/daemon.json und
//               /etc/subuid (beide für jeden lesbar, kein Docker-Zugriff nötig).
// ---------------------------------------------------------------------------

package hostd

import (
	"bufio"
	"encoding/json"
	"os"
	"strconv"
	"strings"
)

var (
	daemonJSONPath = "/etc/docker/daemon.json"
	subuidPath     = "/etc/subuid"
)

// UsernsBase liefert den Versatz (0 = kein Remapping).
func UsernsBase() int {
	raw, err := os.ReadFile(daemonJSONPath)
	if err != nil {
		return 0
	}
	var d map[string]any
	if json.Unmarshal(raw, &d) != nil {
		return 0
	}
	v, _ := d["userns-remap"].(string)
	if v == "" {
		return 0
	}
	user := strings.SplitN(v, ":", 2)[0]
	if v == "default" {
		user = "dockremap"
	}
	f, err := os.Open(subuidPath)
	if err != nil {
		return 0
	}
	defer f.Close()
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		parts := strings.Split(strings.TrimSpace(sc.Text()), ":")
		if len(parts) == 3 && parts[0] == user {
			if n, err := strconv.Atoi(parts[1]); err == nil && n > 0 {
				return n
			}
		}
	}
	return 0
}

// uidAllowed: steht uid in der Liste - direkt oder als verschobene
// Container-UID? root im Container (Versatz+0) gilt nie: das Backend
// spricht nach dem Wechsel auf sein Konto mit dem Socket.
func uidAllowed(allowed []int, uid int) bool {
	base := -1
	for _, a := range allowed {
		if a == uid {
			return true
		}
		if a > 0 {
			if base < 0 {
				base = UsernsBase()
			}
			if base > 0 && uid == base+a {
				return true
			}
		}
	}
	return false
}
