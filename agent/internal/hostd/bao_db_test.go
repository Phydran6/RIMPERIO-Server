// ---------------------------------------------------------------------------
// Datei:        bao_db_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.21.21.00.00
//
// Beschreibung: Tests für die Datenbank-Konten aus OpenBao (bao_db.go):
//               Umstellung mit Bestätigung, Rücknahme, wenn sich das Backend
//               nicht anmeldet, JWT aus der .env, Notweg db-static.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

// dbRunner: spielt docker compose und psql im Container nach.
type dbRunner struct {
	mu        sync.Mutex
	sessions  string // Antwort auf pg_stat_activity
	adminRole bool
	sql       []string
	compose   []string
}

func (d *dbRunner) Run(ctx context.Context, dir, stdin string, argv ...string) CmdResult {
	d.mu.Lock()
	defer d.mu.Unlock()
	joined := strings.Join(argv, " ")
	if !strings.Contains(joined, " psql ") {
		d.compose = append(d.compose, joined)
		return CmdResult{OK: true}
	}
	d.sql = append(d.sql, stdin)
	switch {
	case strings.Contains(stdin, "pg_stat_activity"):
		return CmdResult{OK: true, Stdout: d.sessions + "\n"}
	case strings.Contains(stdin, "SELECT count(*) FROM pg_roles"):
		if d.adminRole {
			return CmdResult{OK: true, Stdout: "1\n"}
		}
		return CmdResult{OK: true, Stdout: "0\n"}
	case strings.Contains(stdin, "CREATE ROLE "+dbAdminRole):
		d.adminRole = true
	}
	return CmdResult{OK: true}
}

func (d *dbRunner) ran(part string) bool {
	for _, s := range d.sql {
		if strings.Contains(s, part) {
			return true
		}
	}
	return false
}

func dbTestHost(t *testing.T, env string) (*Host, *dbRunner, *fakeBao, *BaoState) {
	t.Helper()
	oldWait, oldPoll := dbConfirmWait, dbPoll
	dbConfirmWait, dbPoll = 200*time.Millisecond, 10*time.Millisecond
	t.Cleanup(func() { dbConfirmWait, dbPoll = oldWait, oldPoll })
	fb := newFakeBao()
	srv := httptest.NewServer(fb)
	t.Cleanup(srv.Close)
	cfg := baoTestConfig(t, srv.URL)
	cfg.InstallDir = filepath.Join(t.TempDir(), "rimperio")
	if err := os.MkdirAll(cfg.InstallDir, 0o755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(cfg.Path(".env"), []byte(env), 0o600); err != nil {
		t.Fatal(err)
	}
	st, err := BaoEnsure(context.Background(), cfg, nil)
	if err != nil {
		t.Fatal(err)
	}
	r := &dbRunner{sessions: "1"}
	return &Host{Cfg: cfg, Runner: r, Now: time.Now}, r, fb, st
}

func readTestEnv(t *testing.T, h *Host) map[string]string {
	t.Helper()
	env, _, err := h.readEnv()
	if err != nil {
		t.Fatal(err)
	}
	return env
}

func TestDBStaticReason(t *testing.T) {
	for env, want := range map[string]string{
		"":                                 "",
		"DB_HOST=postgres":                 "",
		"DATABASE_URL=postgresql://x@db/y": "externe",
		"DB_HOST=db.example.com":           "externe",
		"COMPOSE_FILE=docker-compose.yml:server/deploy/cluster.yml":     "Cluster",
		"COMPOSE_FILE=docker-compose.yml:server/deploy/external-db.yml": "externe",
		"RIMPERIO_DB_DYNAMIC=off":                                       "abgeschaltet",
	} {
		got := DBStaticReason(ParseEnv(env))
		if (want == "") != (got == "") || !strings.Contains(got, want) {
			t.Errorf("%q: %q", env, got)
		}
	}
}

func TestDBRoles(t *testing.T) {
	roles := DBRoles("rimperio")
	be, sl := roles["backend"], roles["syslog"]
	create := be["creation_statements"].([]string)[0]
	if !strings.Contains(create, `IN ROLE "rimperio"`) || !strings.Contains(create, "VALID UNTIL") {
		t.Fatalf("backend: %s", create)
	}
	if s := sl["creation_statements"].([]string)[0]; strings.Contains(s, `"rimperio"`) || !strings.Contains(s, DBSyslogGroup) {
		t.Fatalf("syslog darf nicht in die Besitzerrolle: %s", s)
	}
	for name, def := range roles {
		for _, key := range []string{"creation_statements", "renew_statements", "revocation_statements"} {
			for _, stmt := range def[key].([]string) {
				// OpenBao trennt an ";" - jede Anweisung muss für sich stehen.
				if strings.Count(stmt, ";") != 1 || !strings.HasSuffix(stmt, ";") {
					t.Errorf("%s/%s: %q", name, key, stmt)
				}
			}
		}
		rev := strings.Join(def["revocation_statements"].([]string), " ")
		if !strings.Contains(rev, "pg_terminate_backend") || !strings.Contains(rev, "DROP ROLE") {
			t.Errorf("%s: Widerruf beendet die Sitzungen nicht: %s", name, rev)
		}
	}
	if !strings.Contains(strings.Join(be["revocation_statements"].([]string), " "), "REASSIGN OWNED") {
		t.Error("backend: Objekte gehen beim Widerruf nicht an die Besitzerrolle")
	}
}

func TestBaoDBSwitch(t *testing.T) {
	h, r, fb, st := dbTestHost(t, "DB_USER=rimperio\nDB_PASSWORD=altes-geheimnis\nJWT_SECRET=jwt-geheim\n")
	fb.jwt = true
	if err := BaoDBSetup(context.Background(), h, st, false, func(string) {}); err != nil {
		t.Fatal(err)
	}
	env := readTestEnv(t, h)
	if env["DB_PASSWORD"] != "" || env[DBSourceKey] != "openbao" || env["JWT_SECRET"] != "" {
		t.Fatalf(".env: %v", env)
	}
	if fb.dbConfig["username"] != dbAdminRole || fb.rotated != 1 || fb.dbConfig["verify_connection"] != true {
		t.Fatalf("Verbindung: %v, rotiert %d", fb.dbConfig, fb.rotated)
	}
	if !strings.Contains(fb.dbConfig["connection_url"].(string), "{{password}}") {
		t.Fatal("Passwort gehört nicht in die Adresse")
	}
	if fb.dbRoles["backend"] == nil || fb.dbRoles["syslog"] == nil {
		t.Fatalf("Rollen: %v", fb.dbRoles)
	}
	if !r.ran(`ALTER ROLE "rimperio" PASSWORD NULL`) {
		t.Fatal("Besitzerrolle behält ihr Passwort")
	}
	if !strings.Contains(fb.policies["rimperio-backend"], "database/creds/syslog") {
		t.Fatal("Backend darf das Syslog-Konto nicht holen")
	}
	for _, s := range r.sql {
		if strings.Contains(s, "altes-geheimnis") {
			t.Fatal("altes Passwort im SQL")
		}
	}
	saved, _ := loadBaoState(h.Cfg.baoFile())
	if saved.DB != "dynamic" {
		t.Fatalf("Zustand: %+v", saved)
	}
	// Zweiter Lauf: nichts mehr umstellen, kein neues Verwaltungspasswort.
	r.compose = nil
	if err := BaoDBSetup(context.Background(), h, saved, false, func(string) {}); err != nil {
		t.Fatal(err)
	}
	if fb.rotated != 1 {
		t.Fatal("Verwaltungskonto ohne Not neu eingerichtet")
	}
	for _, c := range r.compose {
		if strings.Contains(c, "backend") {
			t.Fatalf("Backend ohne Not neu gestartet: %v", r.compose)
		}
	}
}

func TestBaoDBSwitchRollsBack(t *testing.T) {
	h, r, _, st := dbTestHost(t, "DB_PASSWORD=altes-geheimnis\nJWT_SECRET=jwt-geheim\n")
	r.sessions = "0" // das neue Backend meldet sich nicht an
	err := BaoDBSetup(context.Background(), h, st, false, func(string) {})
	if err == nil || !strings.Contains(err.Error(), "zurückgenommen") {
		t.Fatalf("erwartet Rücknahme: %v", err)
	}
	env := readTestEnv(t, h)
	if env["DB_PASSWORD"] != "altes-geheimnis" || env[DBSourceKey] != "" || env["JWT_SECRET"] != "jwt-geheim" {
		t.Fatalf(".env nicht zurück: %v", env)
	}
	if r.ran("PASSWORD NULL") {
		t.Fatal("Passwort entfernt, obwohl das Backend sich nicht angemeldet hat")
	}
	if n := len(r.compose); n < 2 || !strings.Contains(r.compose[n-1], "up -d backend syslog") {
		t.Fatalf("Backend nicht mit altem Stand neu gestartet: %v", r.compose)
	}
}

func TestBaoDBSkipsExternalAndCluster(t *testing.T) {
	for _, env := range []string{"DATABASE_URL=postgresql://u:p@db:5432/x\n", "COMPOSE_FILE=docker-compose.yml:server/deploy/cluster.yml\n"} {
		h, r, fb, st := dbTestHost(t, env+"DB_PASSWORD=x\n")
		if err := BaoDBSetup(context.Background(), h, st, false, func(string) {}); err != nil {
			t.Fatal(err)
		}
		if len(r.sql) != 0 || len(r.compose) != 0 || fb.dbConfig != nil {
			t.Fatalf("%s: angefasst (%v %v)", env, r.sql, r.compose)
		}
		if readTestEnv(t, h)["DB_PASSWORD"] != "x" {
			t.Fatal("Passwort verändert")
		}
	}
}

func TestDBStatic(t *testing.T) {
	h, r, _, st := dbTestHost(t, "DB_PASSWORD=\nRIMPERIO_DB_SOURCE=openbao\nJWT_SECRET=\n")
	st.DB = "dynamic"
	_ = saveBaoState(h.Cfg.baoFile(), st)
	if err := DBStatic(context.Background(), h, func(string) {}); err != nil {
		t.Fatal(err)
	}
	env := readTestEnv(t, h)
	if len(env["DB_PASSWORD"]) < 32 || env[DBSourceKey] != "" || env["RIMPERIO_DB_DYNAMIC"] != "off" || len(env["JWT_SECRET"]) < 32 {
		t.Fatalf(".env: %v", env)
	}
	if !r.ran(`ALTER ROLE "rimperio" WITH LOGIN PASSWORD '` + env["DB_PASSWORD"] + `'`) {
		t.Fatal("Passwort nicht in der Datenbank gesetzt")
	}
	if saved, _ := loadBaoState(h.Cfg.baoFile()); saved.DB != "" {
		t.Fatal("Zustand nicht zurückgesetzt")
	}
	if a, ok := Actions["bao.db"]; !ok || !a.Privileged || len(a.Keys) != 0 {
		t.Fatalf("bao.db: %+v", a)
	}
}
