// ---------------------------------------------------------------------------
// Datei:        disk_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.30.19.30.00
//
// Beschreibung: Docker-Reste wegräumen und Belegung je Ordner.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"reflect"
	"strings"
	"testing"
)

func TestParseDuCountsOnce(t *testing.T) {
	out := "900\t/var/lib/docker/overlay2\n950\t/var/lib/docker\n960\t/var/lib\n1500\t/var/log\n2460\t/var\n" +
		"du: kein Zugriff\n3000\t/\n"
	got := parseDu(out, 100)
	want := []DirUsage{{"/var/log", 1500 * 1024}, {"/var/lib/docker/overlay2", 900 * 1024}, {"/", 600 * 1024}}
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("bekam %v, erwartet %v", got, want)
	}
}

func TestDockerCleanupCommands(t *testing.T) {
	h, r := testHost(t)
	for _, p := range []Params{{"cache_hours": "24h --all"}, {"cache_hours": float64(-1)}, {"volumes": true}} {
		if _, err := ExecutePrivileged(context.Background(), h, "docker.cleanup", p); err == nil {
			t.Errorf("%v nicht abgelehnt", p)
		}
	}
	if len(r.calls) != 0 {
		t.Fatalf("es lief etwas: %v", r.calls)
	}
	if _, err := ExecutePrivileged(context.Background(), h, "docker.cleanup", Params{"cache_hours": float64(24)}); err != nil {
		t.Fatal(err)
	}
	var lines []string
	for _, c := range r.calls {
		lines = append(lines, strings.Join(c, " "))
	}
	want := []string{"docker builder prune -af --filter until=24h", "docker image prune -f"}
	if !reflect.DeepEqual(lines, want) {
		t.Fatalf("bekam %q", lines)
	}
}
