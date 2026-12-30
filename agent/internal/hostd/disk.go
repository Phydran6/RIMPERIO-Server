// ---------------------------------------------------------------------------
// Datei:        disk.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.30.19.30.00
//
// Beschreibung: Plattenplatz: Docker-Reste wegräumen (Build-Cache, Images
//               ohne Namen) und nachsehen, welche Ordner den Platz belegen.
//               Volumes, Container und benannte Images bleiben unberührt.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"errors"
	"fmt"
	"path"
	"sort"
	"strconv"
	"strings"
)

// diskMinKB: kleinere Ordner nennt disk.usage nicht einzeln.
const diskMinKB = 100 << 10

// DirUsage: Belegung eines Ordners ohne die Unterordner, die selbst in der
// Liste stehen - die Zeilen lassen sich also zusammenzählen.
type DirUsage struct {
	Path  string `json:"path"`
	Bytes int64  `json:"bytes"`
}

func validateDockerCleanup(h *Host, p Params) error {
	_, err := integer(p, "cache_hours", 0, 24*365)
	return err
}

// runDockerCleanup: cache_hours = nur Build-Cache, der so lange nicht benutzt
// wurde (0 = ganzer Cache). Er wird beim nächsten Bauen neu angelegt.
func runDockerCleanup(ctx context.Context, h *Host, p Params) (any, error) {
	hours, err := integer(p, "cache_hours", 0, 24*365)
	if err != nil {
		return nil, err
	}
	args := []string{"docker", "builder", "prune", "-af"}
	if hours > 0 {
		args = append(args, "--filter", fmt.Sprintf("until=%dh", hours))
	}
	cache := h.Runner.Run(ctx, "/", "", args...)
	images := h.Runner.Run(ctx, "/", "", "docker", "image", "prune", "-f")
	if !cache.OK && !images.OK {
		return nil, fmt.Errorf("Docker räumt nicht auf: %s", lastChars(cache.Output()+cache.Error, 400))
	}
	return map[string]any{"cache_ok": cache.OK, "images_ok": images.OK}, nil
}

func runDiskUsage(ctx context.Context, h *Host, p Params) (any, error) {
	// -x bleibt auf dem Dateisystem (kein /proc, keine Overlay-Mounts).
	argv := []string{"/usr/bin/nice", "-n", "19", "du", "-xk", "-d", "4", "--threshold=10M", "/"}
	root := h.Runner.Run(ctx, "/", "", "docker", "info", "--format", "{{.DockerRootDir}}")
	// Docker auf eigener Platte: extra zählen (doppelt zählt du nichts).
	if dir := strings.TrimSpace(root.Stdout); root.OK && path.IsAbs(dir) && path.Clean(dir) != "/" {
		argv = append(argv, path.Clean(dir))
	}
	// Eigene Unit: die Sandbox des Dienstes versteckt /home und /tmp.
	unit := fmt.Sprintf("rimperio-disk-usage-%d", h.Now().UnixNano())
	r := h.Runner.Run(ctx, "/", "", systemdRunWaitArgs(unit, argv...)...)
	// du endet mit 1, wenn währenddessen Dateien verschwinden - das Ergebnis gilt trotzdem.
	dirs := parseDu(r.Stdout, diskMinKB)
	if len(dirs) == 0 {
		return nil, errors.New("Belegung nicht lesbar: " + lastChars(r.Output()+r.Error, 400))
	}
	if len(dirs) > 40 {
		dirs = dirs[:40]
	}
	return map[string]any{"dirs": dirs}, nil
}

// parseDu macht aus "KB<Tab>Pfad"-Zeilen eine Liste ohne Doppelzählung,
// größte zuerst.
func parseDu(out string, minKB int64) []DirUsage {
	size := map[string]int64{}
	for _, line := range strings.Split(out, "\n") {
		num, dir, ok := strings.Cut(line, "\t")
		kb, err := strconv.ParseInt(num, 10, 64)
		if !ok || err != nil || !path.IsAbs(dir) {
			continue
		}
		size[path.Clean(dir)] = kb
	}
	order := make([]string, 0, len(size))
	for dir := range size {
		order = append(order, dir)
	}
	depth := func(dir string) int {
		if dir == "/" {
			return 0
		}
		return strings.Count(dir, "/")
	}
	// Tiefste zuerst: was ein Unterordner schon nennt, zieht der Ordner darüber ab.
	sort.Slice(order, func(i, j int) bool {
		if a, b := depth(order[i]), depth(order[j]); a != b {
			return a > b
		}
		return order[i] < order[j]
	})
	named := map[string]int64{}
	rows := []DirUsage{}
	for _, dir := range order {
		total := named[dir]
		if own := size[dir] - total; own >= minKB {
			rows = append(rows, DirUsage{Path: dir, Bytes: own * 1024})
			total = size[dir]
		}
		if dir != "/" {
			named[path.Dir(dir)] += total
		}
	}
	sort.SliceStable(rows, func(i, j int) bool { return rows[i].Bytes > rows[j].Bytes })
	return rows
}
