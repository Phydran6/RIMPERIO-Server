// ---------------------------------------------------------------------------
// Datei:        bao_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.23.13.22.52
//
// Beschreibung: Tests für bao.go - gegen ein nachgebautes OpenBao (immer)
//               und gegen ein echtes (RIMPERIO_BAO_TEST_ADDR, z. B.
//               http://127.0.0.1:18200 eines frischen Containers). Gegen
//               das echte auch PKI und SSH-CA (4c): Rechte des Backends,
//               Grenzen der Rolle terminal.
// ---------------------------------------------------------------------------

package hostd

import (
	"bytes"
	"context"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"encoding/pem"
	"errors"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"
)

// fakeBao: gerade genug OpenBao für den Ablauf.
type fakeBao struct {
	mu          sync.Mutex
	initialized bool
	sealed      bool
	tokens      map[string]string // Token -> Policy
	mounts      map[string]bool
	auths       map[string]bool
	policies    map[string]string
	calls       []string
	inits       int
	dbConfig    map[string]any
	dbRoles     map[string]map[string]any
	rotated     int
	jwt         bool
	// Schlüsselwechsel: standby = so viele Abfragen von sys/health lang noch
	// nicht aktiv; beim Aktivwerden geht ein begonnener Wechsel verloren.
	standby  int
	rot      map[string]any // laufender Wechsel
	rotInits int
	verified int
	rotLose  int    // so viele Wechsel vor der Bestätigung vergessen
	rotCut   bool   // Verbindung beim Bestätigen abbrechen
	key      string // Entsperr-Teil, das "sys/init" ausgibt (leer: "S0VZ")
}

func newFakeBao() *fakeBao {
	return &fakeBao{sealed: true, tokens: map[string]string{}, mounts: map[string]bool{"sys/": true},
		auths: map[string]bool{"token/": true}, policies: map[string]string{}}
}

func (f *fakeBao) unsealKey() string {
	if f.key != "" {
		return f.key
	}
	return "S0VZ"
}

func (f *fakeBao) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	path := strings.TrimPrefix(r.URL.Path, "/v1/")
	f.calls = append(f.calls, r.Method+" "+path)
	var body map[string]any
	_ = json.NewDecoder(r.Body).Decode(&body)
	reply := func(code int, v any) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(code)
		if v != nil {
			_ = json.NewEncoder(w).Encode(v)
		}
	}
	fail := func(code int, msg string) { reply(code, map[string]any{"errors": []string{msg}}) }
	switch path {
	case "sys/seal-status":
		reply(200, map[string]any{"initialized": f.initialized, "sealed": f.sealed, "version": "2.7.4", "t": 1})
		return
	case "sys/health":
		if !f.initialized || f.sealed {
			reply(503, nil)
			return
		}
		if f.standby > 0 {
			f.standby--
			f.rot = nil
			reply(429, nil)
			return
		}
		reply(200, map[string]any{})
		return
	case "sys/init":
		if f.initialized {
			fail(400, "already initialized")
			return
		}
		f.initialized, f.inits = true, f.inits+1
		f.tokens["s.root"] = "root"
		reply(200, map[string]any{"keys_base64": []string{f.unsealKey()}, "root_token": "s.root"})
		return
	case "sys/unseal":
		if body["key"] != f.unsealKey() {
			fail(400, "wrong key")
			return
		}
		f.sealed = false
		reply(200, map[string]any{"sealed": false})
		return
	}
	if f.sealed {
		fail(503, "Vault is sealed")
		return
	}
	pol, ok := f.tokens[r.Header.Get("X-Vault-Token")]
	if !ok {
		fail(403, "permission denied")
		return
	}
	if pol != "root" && strings.HasPrefix(path, "rimperio/data") {
		fail(403, "permission denied")
		return
	}
	switch {
	case path == "sys/rotate/root/init" && r.Method == http.MethodDelete:
		f.rot = nil
		reply(204, nil)
	case path == "sys/rotate/root/init":
		f.rot, f.verified, f.rotInits = body, 0, f.rotInits+1
		reply(200, map[string]any{"data": map[string]any{"nonce": "n"}})
	case strings.HasPrefix(path, "sys/rotate/root/"):
		if strings.HasSuffix(path, "/verify") {
			if f.rotCut {
				panic(http.ErrAbortHandler)
			}
			if f.rotLose > 0 || f.standby > 0 {
				f.rotLose, f.rot = f.rotLose-1, nil
			}
		}
		if f.rot == nil {
			fail(400, "no rotation in progress")
			return
		}
		if strings.HasSuffix(path, "/verify") {
			f.verified++
			reply(200, map[string]any{"data": map[string]any{"complete": f.verified == int(f.rot["secret_threshold"].(float64))}})
			return
		}
		keys := []string{}
		for i := 0; i < int(f.rot["secret_shares"].(float64)); i++ {
			keys = append(keys, base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{byte(f.rotInits), byte(i + 1)}, 17)[:33]))
		}
		reply(200, map[string]any{"data": map[string]any{"complete": true, "keys_base64": keys, "verification_nonce": "v"}})
	case path == "sys/mounts" && r.Method == http.MethodGet:
		out := map[string]any{}
		for m := range f.mounts {
			out[m] = map[string]any{"type": "x"}
		}
		reply(200, out)
	case strings.HasPrefix(path, "sys/mounts/"):
		f.mounts[strings.TrimPrefix(path, "sys/mounts/")+"/"] = true
		reply(204, nil)
	case path == "rimperio/config":
		reply(204, nil)
	case path == "sys/auth" && r.Method == http.MethodGet:
		out := map[string]any{}
		for m := range f.auths {
			out[m] = map[string]any{"type": "x"}
		}
		reply(200, map[string]any{"data": out})
	case path == "sys/auth/token/tune":
		reply(204, nil)
	case strings.HasPrefix(path, "sys/auth/"):
		f.auths[strings.TrimPrefix(path, "sys/auth/")+"/"] = true
		reply(204, nil)
	case strings.HasPrefix(path, "sys/policies/acl/"):
		f.policies[strings.TrimPrefix(path, "sys/policies/acl/")] = body["policy"].(string)
		reply(204, nil)
	case path == "auth/approle/role/backend":
		reply(204, nil)
	case path == "database/config/rimperio" && r.Method == http.MethodGet:
		if f.dbConfig == nil {
			fail(404, "keine Verbindung")
			return
		}
		reply(200, map[string]any{"data": map[string]any{"plugin_name": f.dbConfig["plugin_name"]}})
	case path == "database/config/rimperio":
		f.dbConfig = body
		reply(204, nil)
	case path == "database/rotate-root/rimperio":
		f.rotated++
		reply(204, nil)
	case strings.HasPrefix(path, "database/roles/"):
		if f.dbRoles == nil {
			f.dbRoles = map[string]map[string]any{}
		}
		f.dbRoles[strings.TrimPrefix(path, "database/roles/")] = body
		reply(204, nil)
	case path == "rimperio/metadata/config/jwt":
		if !f.jwt {
			fail(404, "fehlt")
			return
		}
		reply(200, map[string]any{"data": map[string]any{"current_version": 1}})
	case path == "auth/token/create-orphan":
		f.tokens["s.hostd"] = "rimperio-hostd"
		reply(200, map[string]any{"auth": map[string]any{"client_token": "s.hostd"}})
	case path == "auth/token/revoke-self":
		delete(f.tokens, r.Header.Get("X-Vault-Token"))
		reply(204, nil)
	case path == "auth/approle/role/backend/role-id":
		reply(200, map[string]any{"data": map[string]any{"role_id": "rid-1"}})
	case path == "auth/approle/role/backend/secret-id":
		if r.Header.Get("X-Vault-Wrap-TTL") == "" {
			fail(400, "nicht verpackt")
			return
		}
		reply(200, map[string]any{"wrap_info": map[string]any{"token": "s.wrapped", "ttl": 120}})
	default:
		fail(404, "unbekannt: "+path)
	}
}

func baoTestConfig(t *testing.T, addr string) Config {
	t.Helper()
	cfg := DefaultConfig()
	cfg.TokenFile = filepath.Join(t.TempDir(), "token")
	cfg.StateDir = t.TempDir()
	cfg.BaoAddr = addr
	cfg.BaoSeal = "off"
	return cfg
}

func TestBaoFirstLoginInitialisesAndRevokesRoot(t *testing.T) {
	f := newFakeBao()
	srv := httptest.NewServer(f)
	defer srv.Close()
	cfg := baoTestConfig(t, srv.URL)
	ctx := context.Background()

	res, err := BaoLogin(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	if res["role_id"] != "rid-1" || res["wrapped_secret_id"] != "s.wrapped" {
		t.Fatalf("Antwort: %v", res)
	}
	st, err := loadBaoState(cfg.baoFile())
	if err != nil {
		t.Fatal(err)
	}
	if st.Token != "s.hostd" || st.Root || st.Setup != BaoSetupLevel || len(st.Keys) != 1 {
		t.Fatalf("Zustand: %+v", st)
	}
	if _, ok := f.tokens["s.root"]; ok {
		t.Fatal("Root-Token wurde nicht widerrufen")
	}
	if fi, _ := os.Stat(cfg.baoFile()); fi.Mode().Perm() != 0o600 {
		t.Fatalf("Rechte %v", fi.Mode().Perm())
	}
	if !f.mounts["rimperio/"] || !f.auths["approle/"] {
		t.Fatalf("Einrichtung fehlt: %v %v", f.mounts, f.auths)
	}
	if !strings.Contains(f.policies["rimperio-hostd"], `path "rimperio/data/*"         { capabilities = ["deny"] }`) {
		t.Fatal("hostd-Policy verbietet die Geheimnisse des Backends nicht")
	}
	// Unter sys/ nur das Verlängern und Widerrufen der eigenen Konten.
	for _, line := range strings.Split(f.policies["rimperio-backend"], "\n") {
		if strings.Contains(line, `"sys/`) && !strings.Contains(line, `"sys/leases/renew"`) && !strings.Contains(line, `"sys/leases/revoke"`) {
			t.Fatalf("Backend-Policy darf nichts weiter unter sys/: %s", line)
		}
	}
	if strings.Contains(f.policies["rimperio-hostd"], "database/creds") {
		t.Fatal("Host-Helfer darf keine Datenbank-Konten holen")
	}

	// Neustart des Containers: versiegelt. Zweiter Login entsperrt nur.
	f.mu.Lock()
	f.sealed, f.calls = true, nil
	f.mu.Unlock()
	if _, err := BaoLogin(ctx, cfg); err != nil {
		t.Fatal(err)
	}
	joined := strings.Join(f.calls, "\n")
	if f.inits != 1 || !strings.Contains(joined, "PUT sys/unseal") || strings.Contains(joined, "sys/policies") {
		t.Fatalf("zweiter Login: inits=%d\n%s", f.inits, joined)
	}
	stat := BaoStatus(ctx, cfg)
	if stat["sealed"] != false || stat["key_on_host"] != true || stat["initialized"] != true {
		t.Fatalf("Status: %v", stat)
	}
	if b, _ := json.Marshal(stat); strings.Contains(string(b), "S0VZ") || strings.Contains(string(b), "s.hostd") {
		t.Fatal("Status verrät Schlüssel oder Token")
	}
}

// Der Schlüsselwechsel wartet, bis OpenBao aktiv ist, und wird beim
// Zurückspielen wiederholt - aber nur nach einer klaren Ablehnung.
func TestBaoRecoverySetupTiming(t *testing.T) {
	old := recoveryRetryPause
	recoveryRetryPause = time.Millisecond
	t.Cleanup(func() { recoveryRetryPause = old })
	for _, tc := range []struct {
		name  string
		prep  func(*fakeBao)
		inits int
		fails string
	}{
		{"gerade entsperrt", func(f *fakeBao) { f.standby = 2 }, 1, ""},
		{"einmal vergessen", func(f *fakeBao) { f.rotLose = 1 }, 2, ""},
		{"immer abgelehnt", func(f *fakeBao) { f.rotLose = 99 }, 3, "no rotation in progress"},
		{"Verbindung weg", func(f *fakeBao) { f.rotCut = true }, 1, "nicht bestätigt"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := newFakeBao()
			srv := httptest.NewServer(f)
			defer srv.Close()
			cfg := baoTestConfig(t, srv.URL)
			ctx := context.Background()
			if _, err := BaoLogin(ctx, cfg); err != nil {
				t.Fatal(err)
			}
			f.mu.Lock()
			tc.prep(f)
			f.mu.Unlock()
			res, err := baoRecoverySetupRetry(ctx, cfg, "2of3", func(string) {})
			st, _ := loadBao(cfg)
			if f.rotInits != tc.inits {
				t.Errorf("%d Versuche statt %d (%v)", f.rotInits, tc.inits, err)
			}
			if tc.fails == "" {
				if err != nil || len(res["shares"].([]string)) != 3 || len(st.Keys) != 2 || len(st.Pending) != 0 {
					t.Fatalf("%v %v %+v", res, err, st)
				}
				return
			}
			if err == nil || !strings.Contains(err.Error(), tc.fails) {
				t.Fatalf("bekam %v", err)
			}
			if len(st.Keys) != 1 || st.Keys[0] != "S0VZ" {
				t.Fatalf("bisheriger Schlüssel weg: %+v", st)
			}
		})
	}
}

func TestBaoInitializedWithoutKeyRefuses(t *testing.T) {
	f := newFakeBao()
	f.initialized = true
	srv := httptest.NewServer(f)
	defer srv.Close()
	cfg := baoTestConfig(t, srv.URL)
	if _, err := BaoLogin(context.Background(), cfg); err == nil || !strings.Contains(err.Error(), "fehlt") {
		t.Fatalf("erwartet Ablehnung, bekam %v", err)
	}
}

func TestBaoEmptyVolumeMovesOldKeyAside(t *testing.T) {
	f := newFakeBao()
	srv := httptest.NewServer(f)
	defer srv.Close()
	cfg := baoTestConfig(t, srv.URL)
	if err := saveBaoState(cfg.baoFile(), &BaoState{Keys: []string{"QUxU"}, Token: "s.alt", Setup: 1}); err != nil {
		t.Fatal(err)
	}
	if _, err := BaoLogin(context.Background(), cfg); err != nil {
		t.Fatal(err)
	}
	old, _ := filepath.Glob(cfg.baoFile() + ".alt-*")
	if len(old) != 1 {
		t.Fatalf("alter Schlüssel nicht beiseite gelegt: %v", old)
	}
}

func TestBaoUnreachable(t *testing.T) {
	cfg := baoTestConfig(t, "http://127.0.0.1:1")
	_, err := BaoLogin(context.Background(), cfg)
	if err == nil || !strings.Contains(err.Error(), "nicht erreichbar") {
		t.Fatalf("bekam %v", err)
	}
	if st := BaoStatus(context.Background(), cfg); st["reachable"] != false {
		t.Fatalf("Status: %v", st)
	}
}

func TestBaoActionsArePrivileged(t *testing.T) {
	for _, n := range []string{"bao.status", "bao.login"} {
		a, ok := Actions[n]
		if !ok || !a.Privileged || len(a.Keys) != 0 {
			t.Fatalf("%s: %+v", n, a)
		}
	}
	h := &Host{Cfg: DefaultConfig()}
	if _, err := Lookup(h, "bao.login", Params{"token": "x"}, false); err == nil {
		t.Fatal("Parameter müssen abgelehnt werden")
	}
}

func TestBaoAddrOnlyLoopback(t *testing.T) {
	for addr, ok := range map[string]bool{
		"http://127.0.0.1:18200": true, "http://localhost:8200": true, "http://[::1]:8200": true,
		"http://10.0.0.5:8200": false, "https://evil.example:443": false, "http://127.0.0.1:18200/x": false,
	} {
		c := DefaultConfig()
		c.BaoAddr = addr
		if err := c.Validate(); (err == nil) != ok {
			t.Errorf("%s: %v", addr, err)
		}
	}
}

// Gegen ein echtes, frisches OpenBao.
func TestBaoRealServer(t *testing.T) {
	addr := os.Getenv("RIMPERIO_BAO_TEST_ADDR")
	if addr == "" {
		t.Skip("RIMPERIO_BAO_TEST_ADDR nicht gesetzt")
	}
	cfg := baoTestConfig(t, addr)
	ctx := context.Background()
	res, err := BaoLogin(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	b := newBao(addr, res["wrapped_secret_id"].(string))
	out, err := b.do(ctx, http.MethodPost, "sys/wrapping/unwrap", nil, nil)
	if err != nil {
		t.Fatal(err)
	}
	sid := mapOf(out["data"])["secret_id"].(string)
	if _, err := b.do(ctx, http.MethodPost, "sys/wrapping/unwrap", nil, nil); err == nil {
		t.Fatal("verpackte secret_id zweimal auspackbar")
	}
	login, err := newBao(addr, "").do(ctx, http.MethodPost, "auth/approle/login",
		map[string]any{"role_id": res["role_id"], "secret_id": sid}, nil)
	if err != nil {
		t.Fatal(err)
	}
	tok := mapOf(login["auth"])["client_token"].(string)
	be := newBao(addr, tok)
	if _, err := be.do(ctx, http.MethodPost, "rimperio/data/test/x", map[string]any{"data": map[string]any{"a": "b"}}, nil); err != nil {
		t.Fatal(err)
	}
	if _, err := be.do(ctx, http.MethodGet, "sys/mounts", nil, nil); err == nil {
		t.Fatal("Backend darf sys/mounts nicht lesen")
	}
	if _, err := newBao(addr, "").do(ctx, http.MethodPost, "auth/approle/login",
		map[string]any{"role_id": res["role_id"], "secret_id": sid}, nil); err == nil {
		t.Fatal("secret_id zweimal verwendbar")
	}
	st, _ := loadBaoState(cfg.baoFile())
	var be2 *BaoError
	if _, err := newBao(addr, st.Token).do(ctx, http.MethodGet, "rimperio/data/test/x", nil, nil); !errors.As(err, &be2) || be2.Status != 403 {
		t.Fatalf("Host-Helfer darf Geheimnisse des Backends nicht lesen: %v", err)
	}
	// Zweiter Login ohne Neueinrichtung.
	if _, err := BaoLogin(ctx, cfg); err != nil {
		t.Fatal(err)
	}

	// 4c: PKI und SSH-CA.
	st, _ = loadBaoState(cfg.baoFile())
	if !st.PKI || !strings.HasPrefix(st.SSHCAPub, "ssh-ed25519 ") {
		t.Fatalf("PKI/SSH nicht eingerichtet: %+v", st)
	}
	if !cfg.MTLSReady() {
		t.Fatal("kein Zertifikat für den Socket")
	}
	if until, err := certExpiry(cfg.tlsCert()); err != nil || time.Until(until) < 20*24*time.Hour {
		t.Fatalf("Zertifikat des Helfers: %v %v", until, err)
	}
	stamp, _ := os.Stat(cfg.tlsCert())
	if _, err := BaoLogin(ctx, cfg); err != nil {
		t.Fatal(err)
	}
	if again, _ := os.Stat(cfg.tlsCert()); !again.ModTime().Equal(stamp.ModTime()) {
		t.Fatal("Zertifikat ohne Not neu ausgestellt")
	}
	// Das Backend bekommt nur ein Client-Zertifikat auf seinen Namen.
	crt, err := be.do(ctx, http.MethodPost, "pki/issue/"+BackendCN, map[string]any{"common_name": BackendCN, "ttl": "24h"}, nil)
	if err != nil {
		t.Fatal(err)
	}
	blk, _ := pem.Decode([]byte(mapOf(crt["data"])["certificate"].(string)))
	leaf, err := x509.ParseCertificate(blk.Bytes)
	if err != nil || leaf.Subject.CommonName != BackendCN || len(leaf.ExtKeyUsage) != 1 || leaf.ExtKeyUsage[0] != x509.ExtKeyUsageClientAuth {
		t.Fatalf("Client-Zertifikat: %+v %v", leaf, err)
	}
	for _, bad := range []struct{ path, cn string }{
		{"pki/issue/" + BackendCN, HostdCN}, {"pki/issue/" + HostdCN, HostdCN},
	} {
		if _, err := be.do(ctx, http.MethodPost, bad.path, map[string]any{"common_name": bad.cn}, nil); err == nil {
			t.Fatalf("Backend bekommt %s für %s", bad.path, bad.cn)
		}
	}
	if _, err := be.do(ctx, http.MethodPost, "ssh/sign/terminal", map[string]any{"public_key": st.SSHCAPub}, nil); err == nil {
		t.Fatal("Backend darf SSH-Schlüssel unterschreiben")
	}
	// SSH: nur der Prinzipal des Terminals, kurz, mit Quelladresse.
	pub := testSSHPub(t)
	cert, err := baoSignSSH(ctx, cfg, pub, "rimperio:test", []string{"172.20.0.0/16"})
	if err != nil {
		t.Fatal(err)
	}
	if !strings.HasPrefix(cert, "ssh-ed25519-cert-v01@openssh.com ") {
		t.Fatalf("SSH-Zertifikat: %q", cert)
	}
	hb := newBao(addr, st.Token)
	for _, body := range []map[string]any{
		{"public_key": pub, "valid_principals": "root"},
		{"public_key": pub, "valid_principals": TerminalPrincipal, "ttl": "2h"},
		{"public_key": pub, "valid_principals": TerminalPrincipal, "extensions": map[string]string{"permit-port-forwarding": ""}},
		{"public_key": pub, "valid_principals": TerminalPrincipal, "cert_type": "host"},
	} {
		if _, err := hb.do(ctx, http.MethodPost, "ssh/sign/terminal", body, nil); err == nil {
			t.Fatalf("SSH-CA unterschreibt %v", body)
		}
	}

	// 5a: Wiederherstellungsschlüssel - am selben OpenBao.
	testUpgradeLevelReal(t, ctx, cfg)
	testRecoveryReal(t, ctx, cfg)
	if addr2 := os.Getenv("RIMPERIO_BAO_TEST_ADDR2"); addr2 != "" {
		testSnapshotRestoreReal(t, ctx, cfg, addr2)
	}
}

// backendRead: wie das Backend - AppRole mit verpackter secret_id, dann lesen.
func backendRead(t *testing.T, ctx context.Context, cfg Config, path string) map[string]any {
	t.Helper()
	res, err := BaoLogin(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	out, err := newBao(cfg.BaoAddr, res["wrapped_secret_id"].(string)).do(ctx, http.MethodPost, "sys/wrapping/unwrap", nil, nil)
	if err != nil {
		t.Fatal(err)
	}
	login, err := newBao(cfg.BaoAddr, "").do(ctx, http.MethodPost, "auth/approle/login",
		map[string]any{"role_id": res["role_id"], "secret_id": mapOf(out["data"])["secret_id"]}, nil)
	if err != nil {
		t.Fatal(err)
	}
	got, err := newBao(cfg.BaoAddr, mapOf(login["auth"])["client_token"].(string)).do(ctx, http.MethodGet, path, nil, nil)
	if err != nil {
		t.Fatalf("%s lesen: %v", path, err)
	}
	return mapOf(mapOf(got["data"])["data"])
}

// testSnapshotRestoreReal (5c): Server A sichert den ganzen Tresor, Server B
// (frisch eingerichtet) spielt ihn mit dem Wiederherstellungsschlüssel zurück.
func testSnapshotRestoreReal(t *testing.T, ctx context.Context, cfgA Config, addrB string) {
	rec, err := BaoRecoverySetup(ctx, cfgA, "2of3", nil)
	if err != nil {
		t.Fatal(err)
	}
	shares := rec["shares"].([]string)
	if got := backendRead(t, ctx, cfgA, "rimperio/data/test/x"); got["a"] != "b" {
		t.Fatalf("Ausgangslage: %v", got)
	}
	bd, err := BaoSnapshot(ctx, cfgA)
	if err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(bd)
	stA, _ := loadBao(cfgA)
	if strings.Contains(string(raw), stA.Token) || strings.Contains(string(raw), shares[0]) {
		t.Fatal("Token oder Teil im Klartext im Bündel")
	}
	if c := os.Getenv("RIMPERIO_BAO_TEST_CONTAINER2"); c != "" {
		old := baoRestart
		baoRestart = func(ctx context.Context, h *Host) error {
			return exec.CommandContext(ctx, "docker", "restart", c).Run()
		}
		t.Cleanup(func() { baoRestart = old })
	} else {
		t.Log("RIMPERIO_BAO_TEST_CONTAINER2 fehlt - Neustart von OpenBao B nicht möglich")
	}
	cfgB := baoTestConfig(t, addrB)
	if _, err := BaoLogin(ctx, cfgB); err != nil {
		t.Fatal(err)
	}
	h := &Host{Cfg: cfgB}
	if _, err := BaoRestore(ctx, h, raw, shares[:1], nil); err == nil || !strings.Contains(err.Error(), "braucht 2") {
		t.Fatalf("1 Teil: %v", err)
	}
	foreign := base64.StdEncoding.EncodeToString(bytes.Repeat([]byte{9}, 33))
	if _, err := BaoRestore(ctx, h, raw, []string{shares[0], foreign}, nil); err == nil || !strings.Contains(err.Error(), "gehört nicht") {
		t.Fatalf("fremder Teil: %v", err)
	}
	bad := *bd
	bad.TokenBox = bd.TokenBox[:len(bd.TokenBox)-8] + "AAAAAAA="
	rawBad, _ := json.Marshal(&bad)
	if _, err := BaoRestore(ctx, h, rawBad, shares[1:], nil); err == nil || !strings.Contains(err.Error(), "passen nicht") {
		t.Fatalf("kaputtes Token-Kästchen: %v", err)
	}
	// Bis hier ist auf B nichts passiert.
	if _, err := BaoLogin(ctx, cfgB); err != nil {
		t.Fatalf("B nach den Fehlversuchen: %v", err)
	}
	res, err := BaoRestore(ctx, h, raw, []string{shares[2], shares[1]}, nil)
	if err != nil {
		t.Fatal(err)
	}
	newRec := res["recovery"].(map[string]any)
	newShares := newRec["shares"].([]string)
	if len(newShares) != 3 {
		t.Fatalf("neuer Wiederherstellungsschlüssel: %v", newRec)
	}
	if got := backendRead(t, ctx, cfgB, "rimperio/data/test/x"); got["a"] != "b" {
		t.Fatalf("nach dem Zurückspielen: %v", got)
	}
	stB, _ := loadBao(cfgB)
	if stB.Token != stA.Token || !stB.DBReset || !stB.PKI || stB.Setup != BaoSetupLevel {
		t.Fatalf("Zustand auf B: token=%v dbreset=%v pki=%v setup=%d", stB.Token == stA.Token, stB.DBReset, stB.PKI, stB.Setup)
	}
	if _, err := os.Stat(res["kept"].(string)); err != nil {
		t.Fatalf("bisherige Ablage nicht aufgehoben: %v", err)
	}
	// B entsperrt nach einem Neustart allein; der alte Wiederherstellungs-
	// schlüssel gilt nicht mehr, der neue schon.
	baoSealForTest(t, ctx, cfgB)
	if _, err := BaoLogin(ctx, cfgB); err != nil {
		t.Fatalf("B entsperrt nicht allein: %v", err)
	}
	baoSealForTest(t, ctx, cfgB)
	if _, err := BaoUnsealRecovery(ctx, cfgB, shares[:2], nil); err == nil {
		t.Fatal("alter Wiederherstellungsschlüssel öffnet B noch")
	}
	if _, err := BaoUnsealRecovery(ctx, cfgB, newShares[:2], nil); err != nil {
		t.Fatalf("neuer Wiederherstellungsschlüssel: %v", err)
	}
	if got := backendRead(t, ctx, cfgB, "rimperio/data/test/x"); got["a"] != "b" {
		t.Fatalf("nach dem Entsperren: %v", got)
	}
}

// testUpgradeLevelReal: ein bestehender Server mit älterer Einrichtungsstufe
// zieht mit dem Token des Helfers nach (kein Root mehr) - wie beim Update.
func testUpgradeLevelReal(t *testing.T, ctx context.Context, cfg Config) {
	st, err := loadBao(cfg)
	if err != nil || st.Root {
		t.Fatalf("Ausgangslage: root=%v %v", st != nil && st.Root, err)
	}
	st.Setup = BaoSetupLevel - 1
	if err := saveBao(cfg, st); err != nil {
		t.Fatal(err)
	}
	if _, err := BaoLogin(ctx, cfg); err != nil {
		t.Fatalf("Nachziehen der Einrichtung mit dem Token des Helfers: %v", err)
	}
	if st, _ = loadBao(cfg); st.Setup != BaoSetupLevel {
		t.Fatalf("Stufe nach dem Nachziehen: %d", st.Setup)
	}
}

func baoSealForTest(t *testing.T, ctx context.Context, cfg Config) {
	t.Helper()
	st, err := loadBao(cfg)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := newBao(cfg.BaoAddr, st.Token).do(ctx, http.MethodPut, "sys/seal", nil, nil); err != nil {
		t.Fatal(err)
	}
}

func testRecoveryReal(t *testing.T, ctx context.Context, cfg Config) {
	b := newBao(cfg.BaoAddr, "")
	sealed := func() bool { _, s, _, _ := b.SealStatus(ctx); return s }
	// 2 von 3 (Standard).
	res, err := BaoRecoverySetup(ctx, cfg, "2of3", nil)
	if err != nil {
		t.Fatal(err)
	}
	shares := res["shares"].([]string)
	if len(shares) != 3 || res["threshold"] != 2 {
		t.Fatalf("2 von 3: %v", res)
	}
	if t2, _, _ := sealThreshold(ctx, b); t2 != 2 {
		t.Fatalf("Schwelle in OpenBao: %d", t2)
	}
	st, _ := loadBao(cfg)
	if len(st.Keys) != 2 || len(st.Pending) != 0 || st.Recovery == nil || len(st.Recovery.IDs) != 3 {
		t.Fatalf("Zustand nach dem Wechsel: %+v %+v", st, st.Recovery)
	}
	for _, k := range st.Keys {
		for _, r := range shares {
			if k == r {
				t.Fatal("Teil des Hosts ist zugleich Wiederherstellungsteil")
			}
		}
	}
	// Der Host entsperrt nach einem Neustart allein.
	baoSealForTest(t, ctx, cfg)
	if _, err := BaoLogin(ctx, cfg); err != nil || sealed() {
		t.Fatalf("Host entsperrt nicht allein: %v", err)
	}
	// TPM "kaputt": die Teile des Hosts fehlen.
	baoSealForTest(t, ctx, cfg)
	st, _ = loadBao(cfg)
	st.Keys = nil
	if err := saveBaoState(cfg.baoFile(), st); err != nil {
		t.Fatal(err)
	}
	if _, err := BaoLogin(ctx, cfg); err == nil {
		t.Fatal("ohne Teile entsperrt?")
	}
	if u := loadUnsealRecord(cfg); u == nil || u.OK || u.Method != "host" {
		t.Fatalf("Fehlschlag nicht festgehalten: %+v", u)
	}
	// Ein Teil reicht nicht, ein fremder Teil wird erkannt.
	if _, err := BaoUnsealRecovery(ctx, cfg, shares[:1], nil); err == nil || !strings.Contains(err.Error(), "braucht 2") {
		t.Fatalf("1 Teil: %v", err)
	}
	if !sealed() {
		t.Fatal("ein Teil hat entsperrt")
	}
	fremd := base64.StdEncoding.EncodeToString(append([]byte{1}, make([]byte, 32)...))
	if _, err := BaoUnsealRecovery(ctx, cfg, []string{shares[0], fremd}, nil); err == nil || !strings.Contains(err.Error(), "gehört nicht") {
		t.Fatalf("fremder Teil: %v", err)
	}
	// Zwei Teile (mit Leerzeichen, wie abgeschrieben): entsperrt und neu gebunden.
	out, err := BaoUnsealRecovery(ctx, cfg, []string{groupForTest(shares[2]), shares[0]}, nil)
	if err != nil || sealed() || out["rebound"] != true {
		t.Fatalf("2 Teile: %v %v", out, err)
	}
	if _, err := BaoLogin(ctx, cfg); err != nil {
		t.Fatal(err)
	}
	baoSealForTest(t, ctx, cfg)
	if _, err := BaoLogin(ctx, cfg); err != nil || sealed() {
		t.Fatalf("nach dem neu Binden entsperrt der Host nicht allein: %v", err)
	}
	if u := loadUnsealRecord(cfg); u == nil || !u.OK || u.Method != "host" {
		t.Fatalf("%+v", u)
	}
	// Abbruch zwischen Bestätigen und Speichern: die neuen Teile liegen nur
	// als pending - das Entsperren findet sie und übernimmt sie.
	st, _ = loadBao(cfg)
	tb := newBao(cfg.BaoAddr, st.Token)
	init, err := tb.do(ctx, http.MethodPut, "sys/rotate/root/init", map[string]any{"secret_shares": 3, "secret_threshold": 2, "require_verification": true}, nil)
	if err != nil {
		t.Fatal(err)
	}
	nonce := dataOf(init)["nonce"].(string)
	var keys []string
	var vn string
	for _, k := range st.Keys {
		o, err := tb.do(ctx, http.MethodPut, "sys/rotate/root/update", map[string]any{"key": k, "nonce": nonce}, nil)
		if err != nil {
			t.Fatal(err)
		}
		if d := dataOf(o); d["complete"] == true {
			keys, vn = strList(d["keys_base64"]), d["verification_nonce"].(string)
			break
		}
	}
	for _, k := range keys[:2] {
		if _, err := tb.do(ctx, http.MethodPut, "sys/rotate/root/verify", map[string]any{"key": k, "nonce": vn}, nil); err != nil {
			t.Fatal(err)
		}
	}
	st.Pending = keys[:2]
	if err := saveBao(cfg, st); err != nil {
		t.Fatal(err)
	}
	baoSealForTest(t, ctx, cfg)
	if _, err := BaoLogin(ctx, cfg); err != nil || sealed() {
		t.Fatalf("pending nicht gefunden: %v", err)
	}
	if st, _ := loadBao(cfg); len(st.Pending) != 0 || strings.Join(st.Keys, ",") != strings.Join(keys[:2], ",") {
		t.Fatalf("pending nicht übernommen: %+v", st)
	}
	// 1 Teil: ein Schlüssel für Host und Ablage.
	res, err = BaoRecoverySetup(ctx, cfg, "1", nil)
	if err != nil {
		t.Fatal(err)
	}
	one := res["shares"].([]string)
	baoSealForTest(t, ctx, cfg)
	if out, err := BaoUnsealRecovery(ctx, cfg, one, nil); err != nil || sealed() || out["rebound"] != false {
		t.Fatalf("1 Teil: %v %v", out, err)
	}
	// Zurück zu 2 von 3 (für weitere Läufe gegen denselben Server egal).
	if _, err := BaoRecoverySetup(ctx, cfg, "3of5", nil); err != nil {
		t.Fatal(err)
	}
	if t3, _, _ := sealThreshold(ctx, b); t3 != 3 {
		t.Fatalf("3 von 5: Schwelle %d", t3)
	}
}

func testSSHPub(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	if out, err := exec.Command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", filepath.Join(dir, "k")).CombinedOutput(); err != nil {
		t.Skipf("ssh-keygen: %v %s", err, out)
	}
	raw, _ := os.ReadFile(filepath.Join(dir, "k.pub"))
	return strings.TrimSpace(string(raw))
}
