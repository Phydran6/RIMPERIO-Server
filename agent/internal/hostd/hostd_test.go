// ---------------------------------------------------------------------------
// Datei:        hostd_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.29.12.00.00
//
// Beschreibung: Tests der Aktionsliste: Unbekanntes wird abgelehnt (Aktion,
//               Parameter, Werte), die .env bekommt nichts Gefährliches, die
//               Anpassungsdatei keine neuen Rechte oder Host-Ordner, das
//               Update holt nur das eingestellte Repository, und ohne Token
//               antwortet der Dienst nicht.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

type fakeRunner struct {
	calls [][]string
	reply CmdResult
}

func (f *fakeRunner) Run(ctx context.Context, dir, stdin string, argv ...string) CmdResult {
	f.calls = append(f.calls, argv)
	r := f.reply
	if !r.OK && r.Stdout == "" && r.Error == "" {
		r.OK = true
	}
	return r
}

func testHost(t *testing.T) (*Host, *fakeRunner) {
	t.Helper()
	dir := t.TempDir()
	cfg := DefaultConfig()
	cfg.InstallDir = filepath.Join(dir, "opt", "rimperio")
	cfg.StateDir = filepath.Join(dir, "state")
	cfg.BaoSeal = "off"
	cfg.TrustDir = filepath.Join(dir, "trust")
	if err := os.MkdirAll(filepath.Join(cfg.InstallDir, "server/backend/scripts"), 0o755); err != nil {
		t.Fatal(err)
	}
	r := &fakeRunner{}
	h := &Host{Cfg: cfg, Runner: r, Now: func() time.Time { return time.Unix(1700000000, 0) }}
	h.Privileged = func(ctx context.Context, action string, p Params) (any, error) {
		return ExecutePrivileged(ctx, h, action, p)
	}
	return h, r
}

func TestUnknownActionRejected(t *testing.T) {
	h, r := testHost(t)
	for _, name := range []string{"exec", "shell", "run", "", "../ping", "PING"} {
		if _, err := Execute(context.Background(), h, name, Params{}); !errors.Is(err, ErrUnknownAction) {
			t.Errorf("%q: erwartet unbekannte Aktion, bekam %v", name, err)
		}
		if _, err := ExecutePrivileged(context.Background(), h, name, Params{}); !errors.Is(err, ErrUnknownAction) {
			t.Errorf("root-Teil %q: erwartet unbekannte Aktion, bekam %v", name, err)
		}
	}
	if len(r.calls) != 0 {
		t.Fatalf("es lief etwas: %v", r.calls)
	}
}

func TestInternalActionNotCallable(t *testing.T) {
	h, r := testHost(t)
	if _, err := Execute(context.Background(), h, "reboot.priv", Params{}); !errors.Is(err, ErrUnknownAction) {
		t.Fatalf("reboot.priv direkt: erwartet unbekannte Aktion, bekam %v", err)
	}
	if len(r.calls) != 0 {
		t.Fatalf("es lief etwas: %v", r.calls)
	}
	res, err := Execute(context.Background(), h, "ping", Params{})
	if err != nil {
		t.Fatal(err)
	}
	for _, n := range res.(map[string]any)["actions"].([]string) {
		if Actions[n].Internal {
			t.Errorf("ping nennt die interne Aktion %q", n)
		}
	}
}

func TestUnknownParameterRejected(t *testing.T) {
	h, r := testHost(t)
	cases := []struct {
		action string
		p      Params
	}{
		{"docker.image_prune", Params{"args": "-af --filter x"}},
		{"compose.run", Params{"op": "up", "service": "caddy", "command": "sh"}},
		{"update.start", Params{"mode": "apply", "repo": "https://evil.example/x.git"}},
		{"net.info", Params{"iface": "eth0"}},
	}
	for _, c := range cases {
		if _, err := Execute(context.Background(), h, c.action, c.p); err == nil || !strings.Contains(err.Error(), "unbekannter Parameter") {
			t.Errorf("%s: unbekannter Parameter nicht abgelehnt (%v)", c.action, err)
		}
	}
	if len(r.calls) != 0 {
		t.Fatalf("es lief etwas: %v", r.calls)
	}
}

func TestRootPartOnlyPrivileged(t *testing.T) {
	h, _ := testHost(t)
	for name, a := range Actions {
		if a.Timeout <= 0 {
			t.Errorf("%s hat kein Zeitlimit", name)
		}
		if a.Run == nil {
			t.Errorf("%s hat nichts auszuführen", name)
		}
		if !a.Privileged {
			if _, err := ExecutePrivileged(context.Background(), h, name, Params{}); err == nil {
				t.Errorf("%s läuft im root-Teil, obwohl es kein root braucht", name)
			}
		}
	}
}

func TestComposeRunValidation(t *testing.T) {
	h, r := testHost(t)
	bad := []Params{
		{"op": "exec", "service": "postgres"},
		{"op": "up", "service": "backend"},
		{"op": "up", "service": "postgres; rm -rf /"},
		{"op": "run", "service": "caddy"},
		{"op": "up", "service": "unbekannt"},
	}
	for _, p := range bad {
		if _, err := Execute(context.Background(), h, "compose.run", p); err == nil {
			t.Errorf("%v nicht abgelehnt", p)
		}
	}
	if len(r.calls) != 0 {
		t.Fatalf("es lief etwas: %v", r.calls)
	}
	if _, err := Execute(context.Background(), h, "compose.run", Params{"op": "up", "service": "n8n", "recreate": true}); err != nil {
		t.Fatal(err)
	}
	got := strings.Join(r.calls[0], " ")
	if got != "docker compose --profile n8n up -d --force-recreate n8n" {
		t.Fatalf("falscher Aufruf: %s", got)
	}
}

func TestEnvUpdateRules(t *testing.T) {
	current := map[string]string{"COMPOSE_FILE": "docker-compose.yml:server/deploy/privileged.yml:custom.yml"}
	ok := []map[string]string{
		{"COMPOSE_PROFILES": "portainer,n8n"},
		{"COMPOSE_PROFILES": ""},
		{"COMPOSE_FILE": "docker-compose.yml:server/deploy/optional.yml"},
		{"COMPOSE_FILE": "docker-compose.yml:server/deploy/privileged.yml:custom.yml:docker-compose.override.yml"},
		{"N8N_PASSWORD": "Abcdefgh1234-_xyz"},
		{"RIMPERIO_MODULES": "mdm", "RIMPERIO_SYSLOG_REPLICAS": "0", "RIMPERIO_GUACD_REPLICAS": "0"},
		{"RIMPERIO_MODULES": "rmm,mdm,logs", "RIMPERIO_SYSLOG_REPLICAS": "1", "RIMPERIO_GUACD_REPLICAS": "1"},
	}
	for _, u := range ok {
		if err := ValidateEnvUpdate(current, u); err != nil {
			t.Errorf("%v: %v", u, err)
		}
	}
	bad := []map[string]string{
		{"COMPOSE_FILE": "docker-compose.yml:evil.yml"},
		{"COMPOSE_FILE": "server/deploy/optional.yml"},
		{"COMPOSE_FILE": "docker-compose.yml:/tmp/x.yml"},
		{"RIMPERIO_SECRETS_DIR": "/"},
		{"DB_PASSWORD": "abc"},
		{"COMPOSE_PROFILES": "portainer,root"},
		{"N8N_PASSWORD": "kurz"},
		{"N8N_PASSWORD": "lang-genug-aber\nDB_HOST=evil"},
		{"N8N_PASSWORD": "lang-genug-$(id)-x"},
		{"n8n_password": "Abcdefgh1234"},
		{"RIMPERIO_MODULES": ""},
		{"RIMPERIO_MODULES": "rmm,crm"},
		{"RIMPERIO_SYSLOG_REPLICAS": "2"},
		{"RIMPERIO_SYSLOG_REPLICAS": ""},
		{"RIMPERIO_FRONTEND_REPLICAS": "0"},
	}
	for _, u := range bad {
		if err := ValidateEnvUpdate(map[string]string{"COMPOSE_FILE": "docker-compose.yml"}, u); err == nil {
			t.Errorf("%v nicht abgelehnt", u)
		}
	}
	// Das Notfall-Overlay darf niemand neu eintragen.
	if err := ValidateEnvUpdate(map[string]string{}, map[string]string{"COMPOSE_FILE": "docker-compose.yml:server/deploy/privileged.yml"}); err == nil {
		t.Error("privileged.yml ließ sich eintragen")
	}
}

func TestApplyEnvUpdateKeepsLines(t *testing.T) {
	raw := "# Kommentar\nDB_PASSWORD=geheim\nCOMPOSE_PROFILES=n8n\n"
	out := ApplyEnvUpdate(raw, map[string]string{"COMPOSE_PROFILES": "n8n,portainer", "N8N_PASSWORD": "x"})
	env := ParseEnv(out)
	if env["DB_PASSWORD"] != "geheim" || env["COMPOSE_PROFILES"] != "n8n,portainer" || env["N8N_PASSWORD"] != "x" {
		t.Fatalf("falsch: %q", out)
	}
	if !strings.HasPrefix(out, "# Kommentar\n") {
		t.Fatalf("Kommentar weg: %q", out)
	}
	if got := FilterReadable(env); got["DB_PASSWORD"] != "" {
		t.Fatal("DB_PASSWORD darf das Backend nicht lesen")
	}
}

func TestEnvSetWritesFile(t *testing.T) {
	h, _ := testHost(t)
	path := h.Cfg.Path(".env")
	if err := os.WriteFile(path, []byte("DB_PASSWORD=x\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := Execute(context.Background(), h, "env.set", Params{"values": map[string]any{"COMPOSE_PROFILES": "n8n"}}); err != nil {
		t.Fatal(err)
	}
	raw, _ := os.ReadFile(path)
	if !strings.Contains(string(raw), "COMPOSE_PROFILES=n8n") || !strings.Contains(string(raw), "DB_PASSWORD=x") {
		t.Fatalf("Inhalt: %q", raw)
	}
	if _, err := Execute(context.Background(), h, "env.set", Params{"values": map[string]any{"JWT_SECRET": "abc"}}); err == nil {
		t.Fatal("JWT_SECRET ließ sich setzen")
	}
}

func cfgJSON(t *testing.T, s string) *ComposeConfig {
	t.Helper()
	c, err := ParseComposeConfig(s)
	if err != nil {
		t.Fatal(err)
	}
	return c
}

const baseConfig = `{"services":{
 "postgres":{"image":"postgres:17","volumes":[{"type":"volume","source":"postgres_data","target":"/var/lib/postgresql/data"},{"type":"bind","source":"/opt/rimperio/server/db/init.sql","target":"/docker-entrypoint-initdb.d/init.sql","read_only":true}]},
 "backend":{"image":"rimperio/backend:local","read_only":true}},
 "volumes":{"postgres_data":{"name":"rimperio_postgres_data"}}}`

func TestValidateOverride(t *testing.T) {
	base := cfgJSON(t, baseConfig)
	data := "/opt/rimperio/data"
	ok := []string{
		baseConfig,
		strings.Replace(baseConfig, `"image":"postgres:17"`, `"image":"postgres:17","environment":{"TZ":"Europe/Berlin"},"ports":[{"target":5432,"published":"5433"}]`, 1),
		strings.Replace(baseConfig, `"read_only":true}]}`, `"read_only":true},{"type":"bind","source":"/opt/rimperio/data/pg-extra","target":"/x"}]}`, 1),
	}
	for i, s := range ok {
		if err := ValidateOverride(base, cfgJSON(t, s), data, nil); err != nil {
			t.Errorf("ok[%d]: %v", i, err)
		}
	}
	bad := map[string]string{
		"privileged":  strings.Replace(baseConfig, `"image":"postgres:17"`, `"image":"postgres:17","privileged":true`, 1),
		"cap_add":     strings.Replace(baseConfig, `"image":"postgres:17"`, `"image":"postgres:17","cap_add":["SYS_ADMIN"]`, 1),
		"pid host":    strings.Replace(baseConfig, `"image":"postgres:17"`, `"image":"postgres:17","pid":"host"`, 1),
		"network":     strings.Replace(baseConfig, `"image":"postgres:17"`, `"image":"postgres:17","network_mode":"host"`, 1),
		"devices":     strings.Replace(baseConfig, `"image":"postgres:17"`, `"image":"postgres:17","devices":[{"source":"/dev/sda","target":"/dev/sda"}]`, 1),
		"bind root":   strings.Replace(baseConfig, `"read_only":true}]}`, `"read_only":true},{"type":"bind","source":"/","target":"/host"}]}`, 1),
		"docker sock": strings.Replace(baseConfig, `"read_only":true}]}`, `"read_only":true},{"type":"bind","source":"/var/run/docker.sock","target":"/s"}]}`, 1),
		"data escape": strings.Replace(baseConfig, `"read_only":true}]}`, `"read_only":true},{"type":"bind","source":"/opt/rimperio/data/../.env","target":"/s"}]}`, 1),
		"data itself": strings.Replace(baseConfig, `"read_only":true}]}`, `"read_only":true},{"type":"bind","source":"/opt/rimperio/data","target":"/s"}]}`, 1),
		"new service": strings.Replace(baseConfig, `"backend":`, `"evil":{"image":"alpine","privileged":true},"backend":`, 1),
		"own service": strings.Replace(baseConfig, `"read_only":true}},`, `"read_only":false}},`, 1),
		"volume opts": strings.Replace(baseConfig, `"volumes":{"postgres_data"`, `"volumes":{"hostroot":{"driver":"local","driver_opts":{"type":"none","o":"bind","device":"/"}},"postgres_data"`, 1),
	}
	for name, s := range bad {
		if err := ValidateOverride(base, cfgJSON(t, s), data, nil); err == nil {
			t.Errorf("%s nicht abgelehnt", name)
		}
	}
}

func TestValidateOverrideSymlink(t *testing.T) {
	dir := t.TempDir()
	data := filepath.Join(dir, "data")
	if err := os.MkdirAll(data, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("/", filepath.Join(data, "root")); err != nil {
		t.Fatal(err)
	}
	base := cfgJSON(t, baseConfig)
	cand := strings.Replace(baseConfig, `"read_only":true}]}`, `"read_only":true},{"type":"bind","source":"`+filepath.Join(data, "root")+`","target":"/host"}]}`, 1)
	if err := ValidateOverride(base, cfgJSON(t, cand), data, resolveExisting); err == nil {
		t.Fatal("Verweis auf / unter data/ nicht abgelehnt")
	}
	fresh := strings.Replace(baseConfig, `"read_only":true}]}`, `"read_only":true},{"type":"bind","source":"`+filepath.Join(data, "neu", "x")+`","target":"/x"}]}`, 1)
	if err := ValidateOverride(base, cfgJSON(t, fresh), data, resolveExisting); err != nil {
		t.Fatalf("neuer Ordner unter data/ abgelehnt: %v", err)
	}
}

func TestUpdateStartUsesConfiguredRepo(t *testing.T) {
	h, r := testHost(t)
	script := h.Cfg.Path("server/backend/scripts/rimperio-update.sh")
	if err := os.WriteFile(script, []byte("#!/bin/bash\r\necho hi\r\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	for _, ref := range []string{"main;id", "../../etc", "-x", "v1 v2", "$(id)"} {
		if _, err := Execute(context.Background(), h, "update.start", Params{"mode": "apply", "ref": ref}); err == nil {
			t.Errorf("ref %q nicht abgelehnt", ref)
		}
	}
	if _, err := Execute(context.Background(), h, "update.start", Params{"mode": "reboot"}); err == nil {
		t.Error("mode reboot nicht abgelehnt")
	}
	if len(r.calls) != 0 {
		t.Fatalf("es lief etwas: %v", r.calls)
	}
	res, err := Execute(context.Background(), h, "update.start", Params{"mode": "apply", "ref": "v0.41.0", "db_backup": true})
	if err != nil {
		t.Fatal(err)
	}
	argv := strings.Join(r.calls[0], " ")
	for _, want := range []string{"systemd-run", "--repo " + h.Cfg.Repo, "--ref v0.41.0", "--db-backup", filepath.Join(h.Cfg.StateDir, "rimperio-update.sh")} {
		if !strings.Contains(argv, want) {
			t.Errorf("Aufruf ohne %q: %s", want, argv)
		}
	}
	copied, _ := os.ReadFile(filepath.Join(h.Cfg.StateDir, "rimperio-update.sh"))
	if strings.Contains(string(copied), "\r") {
		t.Error("CRLF nicht entfernt")
	}
	if m, _ := res.(map[string]any); m["unit"] != "rimperio-apply-1700000000" {
		t.Errorf("Unit: %v", res)
	}
}

func TestDBSwitchKeepsPasswordOffCommandLine(t *testing.T) {
	h, r := testHost(t)
	if err := os.WriteFile(h.Cfg.Path("server/backend/scripts/rimperio-dbswitch.sh"), []byte("#!/bin/sh\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	for _, url := range []string{"postgresql://u:p@h/db' ; id", "mysql://x", "postgresql://u:$(id)@h/db"} {
		if _, err := Execute(context.Background(), h, "dbswitch.start", Params{"url": url}); err == nil {
			t.Errorf("%q nicht abgelehnt", url)
		}
	}
	if _, err := Execute(context.Background(), h, "dbswitch.start", Params{"url": "postgresql://u:Geheim99@db.example:5432/rimperio", "sslmode": "require", "migrate": true, "actor": "admin"}); err != nil {
		t.Fatal(err)
	}
	if strings.Contains(strings.Join(r.calls[0], " "), "Geheim99") {
		t.Fatal("Passwort steht in der Befehlszeile")
	}
}

func TestSecretWriteTargets(t *testing.T) {
	h, _ := testHost(t)
	if _, err := Execute(context.Background(), h, "secret.write", Params{"name": "../../etc/shadow", "content": "x"}); err == nil {
		t.Fatal("beliebiges Ziel nicht abgelehnt")
	}
	if _, err := Execute(context.Background(), h, "secret.write", Params{"name": "postfix_env", "content": "A=1\nrm -rf /\n"}); err == nil {
		t.Fatal("Befehl in Postfix-Datei nicht abgelehnt")
	}
	if _, err := Execute(context.Background(), h, "secret.write", Params{"name": "portainer_password", "content": "Sehr-Geheim-123"}); err != nil {
		t.Fatal(err)
	}
	info, err := os.Stat(h.Cfg.Path("data/portainer_password"))
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Fatalf("Datei/Rechte: %v %v", info, err)
	}
}

func TestRetiredOnly(t *testing.T) {
	h, _ := testHost(t)
	for _, n := range []string{"rimperio-ext-postgres", "rimperio-app-backend", "x"} {
		if _, err := Execute(context.Background(), h, "docker.rm_retired", Params{"name": n}); err == nil {
			t.Errorf("%s ließ sich entfernen", n)
		}
	}
	if _, err := Execute(context.Background(), h, "docker.rm_retired", Params{"name": "rimperio-ext-watchtower"}); err != nil {
		t.Fatal(err)
	}
}

func TestServerNeedsToken(t *testing.T) {
	h, _ := testHost(t)
	token := strings.Repeat("a", 40)
	srv := NewServer(h, token, testLogger(t))
	call := func(auth, body string) (int, Response) {
		req := httptest.NewRequest(http.MethodPost, "/v1/call", strings.NewReader(body))
		if auth != "" {
			req.Header.Set("Authorization", "Bearer "+auth)
		}
		rec := httptest.NewRecorder()
		srv.Handler().ServeHTTP(rec, req)
		var resp Response
		_ = json.Unmarshal(rec.Body.Bytes(), &resp)
		return rec.Code, resp
	}
	if code, _ := call("", `{"action":"ping"}`); code != http.StatusUnauthorized {
		t.Errorf("ohne Token: %d", code)
	}
	if code, _ := call(strings.Repeat("b", 40), `{"action":"ping"}`); code != http.StatusUnauthorized {
		t.Errorf("falsches Token: %d", code)
	}
	if code, _ := call(token, `{"action":"shell","params":{"cmd":"id"}}`); code != http.StatusNotFound {
		t.Errorf("unbekannte Aktion: %d", code)
	}
	if code, resp := call(token, `{"action":"ping"}`); code != http.StatusOK || !resp.OK {
		t.Errorf("ping: %d %+v", code, resp)
	}
	h.Cfg.AllowedUIDs = []int{4242}
	if code, _ := call(token, `{"action":"ping"}`); code != http.StatusUnauthorized {
		t.Errorf("fremde UID: %d", code)
	}
}

func TestConfigValidation(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "hostd.conf")
	for _, body := range []string{"INSTALL_DIR=/\n", "REPO=http://github.com/x.git\n", "INSTANCE=../x\n", "BRANCH=a..b\n"} {
		_ = os.WriteFile(path, []byte(body), 0o600)
		if _, err := LoadConfig(path); err == nil {
			t.Errorf("%q nicht abgelehnt", body)
		}
	}
	_ = os.WriteFile(path, []byte("INSTALL_DIR=/srv/rimperio\nINSTANCE=kunde1\nALLOWED_UIDS=10020, 0\n"), 0o600)
	cfg, err := LoadConfig(path)
	if err != nil || cfg.InstallDir != "/srv/rimperio" || cfg.Instance != "kunde1" || len(cfg.AllowedUIDs) != 2 {
		t.Fatalf("%+v %v", cfg, err)
	}
}

func TestUsernsBaseAndAllowedUIDs(t *testing.T) {
	dir := t.TempDir()
	oldD, oldS := daemonJSONPath, subuidPath
	daemonJSONPath, subuidPath = filepath.Join(dir, "daemon.json"), filepath.Join(dir, "subuid")
	defer func() { daemonJSONPath, subuidPath = oldD, oldS }()

	if UsernsBase() != 0 {
		t.Fatal("ohne daemon.json muss der Versatz 0 sein")
	}
	_ = os.WriteFile(daemonJSONPath, []byte(`{"data-root":"/srv/rimperio/docker","userns-remap":"default"}`), 0o644)
	_ = os.WriteFile(subuidPath, []byte("rimperio:100000:65536\ndockremap:165536:65536\n"), 0o644)
	if b := UsernsBase(); b != 165536 {
		t.Fatalf("Versatz %d, erwartet 165536", b)
	}
	allowed := []int{0, 10020}
	for uid, want := range map[int]bool{0: true, 10020: true, 165536 + 10020: true, 165536: false, 4242: false} {
		if got := uidAllowed(allowed, uid); got != want {
			t.Errorf("uid %d: %v, erwartet %v", uid, got, want)
		}
	}
	_ = os.WriteFile(daemonJSONPath, []byte(`{"userns-remap":"rimperio:rimperio"}`), 0o644)
	if b := UsernsBase(); b != 100000 {
		t.Errorf("eigener Benutzer: Versatz %d", b)
	}
	_ = os.WriteFile(daemonJSONPath, []byte(`{"data-root":"/x"}`), 0o644)
	if uidAllowed(allowed, 165536+10020) {
		t.Error("ohne Remapping darf die verschobene UID nicht gelten")
	}
}

// Die Antwort des root-Teils darf so groß sein wie eine Anfrage (bao.snapshot).
func TestCappedBufferLimit(t *testing.T) {
	var small cappedBuffer
	big := cappedBuffer{limit: maxBody + 1<<20}
	chunk := make([]byte, 1<<20)
	for i := 0; i < 34; i++ {
		_, _ = small.Write(chunk)
		_, _ = big.Write(chunk)
	}
	if small.Len() != maxOutput {
		t.Fatalf("Vorgabe: %d", small.Len())
	}
	if big.Len() != 34<<20 {
		t.Fatalf("mit Grenze: %d", big.Len())
	}
}
