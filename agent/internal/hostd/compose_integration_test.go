// ---------------------------------------------------------------------------
// Datei:        compose_integration_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.19.10.00.00
//
// Beschreibung: Die Prüfung der Anpassungsdatei gegen das echte docker compose
//               und die echten Compose-Dateien dieses Repositorys. Ohne
//               docker compose wird der Test übersprungen.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func copyTree(t *testing.T, src, dst string) {
	t.Helper()
	out, err := exec.Command("cp", "-a", src, dst).CombinedOutput()
	if err != nil {
		t.Fatalf("cp: %v %s", err, out)
	}
}

func TestCheckOverrideWithCompose(t *testing.T) {
	if exec.Command("docker", "compose", "version").Run() != nil {
		t.Skip("docker compose fehlt")
	}
	repo, _ := filepath.Abs("../../..")
	dir := filepath.Join(t.TempDir(), "rimperio")
	if err := os.MkdirAll(filepath.Join(dir, "server"), 0o755); err != nil {
		t.Fatal(err)
	}
	copyTree(t, filepath.Join(repo, "docker-compose.yml"), dir)
	copyTree(t, filepath.Join(repo, "server", "deploy"), filepath.Join(dir, "server"))
	env := "DB_PASSWORD=x\nJWT_SECRET=y\nCOMPOSE_FILE=docker-compose.yml:server/deploy/optional.yml\nCOMPOSE_PROFILES=portainer\n"
	if err := os.WriteFile(filepath.Join(dir, ".env"), []byte(env), 0o600); err != nil {
		t.Fatal(err)
	}
	cfg := DefaultConfig()
	cfg.InstallDir = dir
	cfg.StateDir = t.TempDir()
	h := &Host{Cfg: cfg, Runner: ExecRunner{}, Now: time.Now}
	ctx := context.Background()

	ok := []string{
		"services:\n  postgres:\n    environment:\n      TZ: Europe/Berlin\n    ports: !override\n      - \"127.0.0.1:5433:5432\"\n",
		"services:\n  n8n:\n    mem_limit: 1g\n    volumes:\n      - ./data/n8n-extra:/extra\n",
		"",
	}
	for _, c := range ok {
		if err := h.checkOverride(ctx, c); err != nil {
			t.Errorf("abgelehnt, sollte gehen:\n%s\n-> %v", c, err)
		}
	}
	bad := map[string]string{
		"privileged":    "services:\n  postgres:\n    privileged: true\n",
		"host root":     "services:\n  caddy:\n    volumes:\n      - /:/host\n",
		"docker socket": "services:\n  portainer:\n    volumes:\n      - /var/run/docker.sock:/var/run/docker.sock\n",
		"pid host":      "services:\n  guacd:\n    pid: host\n",
		"network host":  "services:\n  n8n:\n    network_mode: host\n",
		"cap_add":       "services:\n  postgres:\n    cap_add: [SYS_ADMIN]\n",
		"backend":       "services:\n  backend:\n    environment:\n      X: y\n",
		"docker-proxy":  "services:\n  docker-proxy:\n    environment:\n      POST: \"1\"\n",
		"new service":   "services:\n  evil:\n    image: alpine\n",
		"env path":      "services:\n  caddy:\n    volumes:\n      - ${HOME}:/h\n",
		"volume driver": "volumes:\n  root:\n    driver_opts:\n      type: none\n      o: bind\n      device: /\nservices:\n  caddy:\n    volumes:\n      - root:/r\n",
		"security_opt":  "services:\n  postgres:\n    security_opt: !override\n      - seccomp=unconfined\n",
		"devices":       "services:\n  postgres:\n    devices:\n      - /dev/sda:/dev/sda\n",
		"kaputtes YAML": "services: [\n",
		"bootstrap":     "services:\n  hostd-bootstrap:\n    command: [\"sh\"]\n",
		"bind escape":   "services:\n  postgres:\n    volumes:\n      - ./data/../secrets:/s\n",
	}
	// Mit eingeschaltetem n8n gilt die Prüfung ebenso.
	_ = os.WriteFile(filepath.Join(dir, ".env"), []byte(env+"N8N_PASSWORD=abcdefghijkl12\n"), 0o600)
	if err := h.checkOverride(ctx, ok[1]); err != nil {
		t.Errorf("mit N8N_PASSWORD: %v", err)
	}
	for name, c := range bad {
		if err := h.checkOverride(ctx, c); err == nil {
			t.Errorf("%s: nicht abgelehnt", name)
		} else if testing.Verbose() {
			t.Logf("%s: %v", name, strings.SplitN(err.Error(), "\n", 2)[0])
		}
	}
}
