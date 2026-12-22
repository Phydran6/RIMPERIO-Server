// ---------------------------------------------------------------------------
// Datei:        bao_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.22.01.00.00
//
// Beschreibung: Tests für bao.go - gegen ein nachgebautes OpenBao (immer)
//               und gegen ein echtes (RIMPERIO_BAO_TEST_ADDR, z. B.
//               http://127.0.0.1:18200 eines frischen Containers). Gegen
//               das echte auch PKI und SSH-CA (4c): Rechte des Backends,
//               Grenzen der Rolle terminal.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"crypto/x509"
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
}

func newFakeBao() *fakeBao {
	return &fakeBao{sealed: true, tokens: map[string]string{}, mounts: map[string]bool{"sys/": true},
		auths: map[string]bool{"token/": true}, policies: map[string]string{}}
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
		reply(200, map[string]any{"initialized": f.initialized, "sealed": f.sealed, "version": "2.7.4"})
		return
	case "sys/health":
		if !f.initialized || f.sealed {
			reply(503, nil)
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
		reply(200, map[string]any{"keys_base64": []string{"S0VZ"}, "root_token": "s.root"})
		return
	case "sys/unseal":
		if body["key"] != "S0VZ" {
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
	cfg.BaoAddr = addr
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
