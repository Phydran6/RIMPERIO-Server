// ---------------------------------------------------------------------------
// Datei:        server_tls_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.22.01.00.00
//
// Beschreibung: mTLS am Socket (4c): auf einem echten Unix-Socket mit selbst
//               erzeugter CA. Geprüft wird: Token geht, solange das Backend
//               noch kein Zertifikat gezeigt hat; danach nur noch mit
//               Zertifikat (CN rimperio-backend, Client-Verwendung, unsere
//               CA) - ohne Zertifikat nur ping/bao.status/bao.login. Fremde
//               CA, falscher Name und Server-Zertifikat als Client werden
//               abgewiesen; ältere Backends (HTTP ohne TLS) bleiben bedienbar.
// ---------------------------------------------------------------------------

//go:build linux

package hostd

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"encoding/json"
	"encoding/pem"
	"math/big"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

type testCA struct {
	cert *x509.Certificate
	key  *ecdsa.PrivateKey
	pem  []byte
}

func newTestCA(t *testing.T, name string) *testCA {
	t.Helper()
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	tpl := &x509.Certificate{SerialNumber: big.NewInt(1), Subject: pkix.Name{CommonName: name},
		NotBefore: time.Now().Add(-time.Hour), NotAfter: time.Now().Add(24 * time.Hour),
		IsCA: true, BasicConstraintsValid: true, KeyUsage: x509.KeyUsageCertSign}
	der, err := x509.CreateCertificate(rand.Reader, tpl, tpl, &key.PublicKey, key)
	if err != nil {
		t.Fatal(err)
	}
	c, _ := x509.ParseCertificate(der)
	return &testCA{cert: c, key: key, pem: pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der})}
}

// issue: Zertifikat und Schlüssel (PEM).
func (ca *testCA) issue(t *testing.T, cn string, usage x509.ExtKeyUsage, notAfter time.Time) ([]byte, []byte) {
	t.Helper()
	key, _ := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	tpl := &x509.Certificate{SerialNumber: big.NewInt(time.Now().UnixNano()), Subject: pkix.Name{CommonName: cn},
		DNSNames: []string{cn}, NotBefore: time.Now().Add(-time.Hour), NotAfter: notAfter,
		ExtKeyUsage: []x509.ExtKeyUsage{usage}, KeyUsage: x509.KeyUsageDigitalSignature}
	der, err := x509.CreateCertificate(rand.Reader, tpl, ca.cert, &key.PublicKey, ca.key)
	if err != nil {
		t.Fatal(err)
	}
	kb, _ := x509.MarshalECPrivateKey(key)
	return pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: der}),
		pem.EncodeToMemory(&pem.Block{Type: "EC PRIVATE KEY", Bytes: kb})
}

type tlsFixture struct {
	h      *Host
	ca     *testCA
	socket string
	token  string
	renews atomic.Int32
}

func startTLSServer(t *testing.T, serverUntil time.Time) *tlsFixture {
	t.Helper()
	h, _ := testHost(t)
	dir := t.TempDir()
	h.Cfg.TokenFile = filepath.Join(dir, "etc", "token")
	h.Cfg.Socket = filepath.Join(dir, "run", "hostd.sock")
	h.Cfg.AllowedUIDs = []int{os.Getuid()}
	f := &tlsFixture{h: h, ca: newTestCA(t, "RIMPERIO intern"), socket: h.Cfg.Socket, token: strings.Repeat("t", 40)}
	if err := os.MkdirAll(h.Cfg.tlsDir(), 0o750); err != nil {
		t.Fatal(err)
	}
	cert, key := f.ca.issue(t, HostdCN, x509.ExtKeyUsageServerAuth, serverUntil)
	for p, c := range map[string][]byte{h.Cfg.tlsCert(): cert, h.Cfg.tlsKey(): key, h.Cfg.tlsCA(): f.ca.pem} {
		if err := os.WriteFile(p, c, 0o640); err != nil {
			t.Fatal(err)
		}
	}
	// Die Kopie des Tokens für das Backend - verschwindet mit tls.enforce.
	_ = os.MkdirAll(h.Cfg.Path("secrets"), 0o710)
	_ = os.WriteFile(h.Cfg.Path("secrets/hostd_token"), []byte(f.token), 0o640)
	priv := h.Privileged
	h.Privileged = func(ctx context.Context, action string, p Params) (any, error) {
		if action == "tls.renew" {
			f.renews.Add(1)
			return nil, nil
		}
		return priv(ctx, action, p)
	}
	ctx, cancel := context.WithCancel(context.Background())
	done := make(chan struct{})
	go func() {
		_ = NewServer(h, f.token, testLogger(t)).Serve(ctx)
		close(done)
	}()
	t.Cleanup(func() { cancel(); <-done })
	for i := 0; i < 100; i++ {
		if _, err := os.Stat(f.socket); err == nil {
			return f
		}
		time.Sleep(20 * time.Millisecond)
	}
	t.Fatal("Socket kommt nicht")
	return nil
}

// call: Aktion über den Socket, mit TLS (cert/key gesetzt oder ohne) oder ohne.
func (f *tlsFixture) call(t *testing.T, useTLS bool, cert, key []byte, token, action string) (int, Response) {
	t.Helper()
	tr := &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, "unix", f.socket)
	}}
	scheme := "http"
	if useTLS {
		pool := x509.NewCertPool()
		pool.AppendCertsFromPEM(f.ca.pem)
		cfg := &tls.Config{RootCAs: pool, ServerName: HostdCN, MinVersion: tls.VersionTLS13}
		if cert != nil {
			pair, err := tls.X509KeyPair(cert, key)
			if err != nil {
				t.Fatal(err)
			}
			cfg.Certificates = []tls.Certificate{pair}
		}
		tr.TLSClientConfig = cfg
		scheme = "https"
	}
	defer tr.CloseIdleConnections()
	req, _ := http.NewRequest(http.MethodPost, scheme+"://"+HostdCN+"/v1/call",
		strings.NewReader(`{"action":"`+action+`"}`))
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := (&http.Client{Transport: tr, Timeout: 10 * time.Second}).Do(req)
	if err != nil {
		return -1, Response{Error: err.Error()}
	}
	defer resp.Body.Close()
	var out Response
	_ = json.NewDecoder(resp.Body).Decode(&out)
	return resp.StatusCode, out
}

func TestMTLSSocket(t *testing.T) {
	f := startTLSServer(t, time.Now().Add(30*24*time.Hour))
	client, ckey := f.ca.issue(t, BackendCN, x509.ExtKeyUsageClientAuth, time.Now().Add(24*time.Hour))
	const action = "install.info" // ohne root, kein Bootstrap

	// Vorher: das Token gilt (ältere Backends), über HTTP und über TLS.
	if code, _ := f.call(t, false, nil, nil, f.token, action); code != http.StatusOK {
		t.Fatalf("HTTP mit Token vor mTLS: %d", code)
	}
	if code, _ := f.call(t, true, nil, nil, f.token, action); code != http.StatusOK {
		t.Fatalf("TLS ohne Zertifikat, mit Token vor mTLS: %d", code)
	}
	if f.h.Cfg.MTLSEnforced() {
		t.Fatal("ohne Zertifikat darf mTLS nicht scharf werden")
	}

	// Falsche Zertifikate: werden nicht als Backend anerkannt.
	other := newTestCA(t, "fremd")
	fc, fk := other.issue(t, BackendCN, x509.ExtKeyUsageClientAuth, time.Now().Add(time.Hour))
	if code, _ := f.call(t, true, fc, fk, "", action); code == http.StatusOK {
		t.Fatal("Zertifikat einer fremden CA angenommen")
	}
	wc, wk := f.ca.issue(t, "rimperio-syslog", x509.ExtKeyUsageClientAuth, time.Now().Add(time.Hour))
	if code, _ := f.call(t, true, wc, wk, "", action); code != http.StatusUnauthorized {
		t.Fatalf("falscher Name: %d", code)
	}
	sc, sk := f.ca.issue(t, BackendCN, x509.ExtKeyUsageServerAuth, time.Now().Add(time.Hour))
	if code, _ := f.call(t, true, sc, sk, "", action); code == http.StatusOK {
		t.Fatal("Server-Zertifikat als Client angenommen")
	}
	if f.h.Cfg.MTLSEnforced() {
		t.Fatal("falsche Zertifikate dürfen mTLS nicht scharf schalten")
	}

	// Das Backend mit Zertifikat: geht, und ab jetzt gilt das Token nicht mehr.
	if code, resp := f.call(t, true, client, ckey, "", action); code != http.StatusOK || !resp.OK {
		t.Fatalf("mTLS: %d %+v", code, resp)
	}
	// tls.enforce läuft im Hintergrund: erst die Markierung, dann die Kopie weg.
	for i := 0; i < 200 && (!f.h.Cfg.MTLSEnforced() || fileExists(f.h.Cfg.Path("secrets/hostd_token"))); i++ {
		time.Sleep(20 * time.Millisecond)
	}
	if !f.h.Cfg.MTLSEnforced() {
		t.Fatal("mTLS nach dem ersten Zertifikat nicht scharf")
	}
	if fileExists(f.h.Cfg.Path("secrets/hostd_token")) {
		t.Fatal("Kopie des Tokens für das Backend noch da")
	}
	if code, resp := f.call(t, false, nil, nil, f.token, action); code != http.StatusUnauthorized ||
		!strings.Contains(resp.Error, "mTLS") {
		t.Fatalf("Token nach mTLS: %d %+v", code, resp)
	}
	if code, _ := f.call(t, true, nil, nil, f.token, action); code != http.StatusUnauthorized {
		t.Fatalf("TLS ohne Zertifikat nach mTLS: %d", code)
	}
	// Ohne Zertifikat bleiben nur die Wege zum Zertifikat.
	if code, _ := f.call(t, false, nil, nil, "", "ping"); code != http.StatusOK {
		t.Fatalf("ping ohne Zertifikat: %d", code)
	}
	if code, _ := f.call(t, true, client, ckey, "", action); code != http.StatusOK {
		t.Fatalf("mTLS danach: %d", code)
	}
	// Fremde UID: auch mit Zertifikat nicht.
	f.h.Cfg.AllowedUIDs = []int{4242}
	if code, _ := f.call(t, true, client, ckey, "", action); code != http.StatusUnauthorized {
		t.Fatalf("fremde UID mit Zertifikat: %d", code)
	}
	if code, _ := f.call(t, false, nil, nil, "", "ping"); code != http.StatusUnauthorized {
		t.Fatalf("fremde UID, ping: %d", code)
	}

	// Rückfall auf einen Stand ohne mTLS: Token gilt wieder, Kopie ist zurück.
	if err := os.WriteFile(f.h.Cfg.TokenFile, []byte(f.token+"\n"), 0o640); err != nil {
		t.Fatal(err)
	}
	f.h.Cfg.AllowedUIDs = []int{os.Getuid()}
	if err := MTLSReset(f.h.Cfg); err != nil && !os.IsPermission(err) && os.Getuid() == 0 {
		t.Fatal(err)
	}
	if f.h.Cfg.MTLSEnforced() || !fileExists(f.h.Cfg.Path("secrets/hostd_token")) {
		t.Fatal("mtls-reset wirkt nicht")
	}
	if code, _ := f.call(t, false, nil, nil, f.token, action); code != http.StatusOK {
		t.Fatalf("Token nach mtls-reset: %d", code)
	}
}

func TestMTLSRenewsServerCert(t *testing.T) {
	f := startTLSServer(t, time.Now().Add(48*time.Hour)) // bald fällig
	client, ckey := f.ca.issue(t, BackendCN, x509.ExtKeyUsageClientAuth, time.Now().Add(24*time.Hour))
	if code, _ := f.call(t, true, client, ckey, "", "ping"); code != http.StatusOK {
		t.Fatalf("mTLS: %d", code)
	}
	for i := 0; i < 100 && f.renews.Load() == 0; i++ {
		time.Sleep(20 * time.Millisecond)
	}
	if n := f.renews.Load(); n != 1 {
		t.Fatalf("Erneuerung angestoßen: %d mal", n)
	}
	// Höchstens einmal je Stunde.
	_, _ = f.call(t, true, client, ckey, "", "ping")
	time.Sleep(100 * time.Millisecond)
	if n := f.renews.Load(); n != 1 {
		t.Fatalf("Erneuerung zu oft: %d", n)
	}
}
