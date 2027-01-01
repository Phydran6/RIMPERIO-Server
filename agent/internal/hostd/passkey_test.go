// ---------------------------------------------------------------------------
// Datei:        passkey_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2027.01.01.20.00.00
//
// Beschreibung: Tests: Freigabe mit Passkey - die gültige und die Angriffe.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/sha256"
	"crypto/x509"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

type testAuth struct {
	priv   *ecdsa.PrivateKey
	key    Passkey
	typ    string
	origin string
	rp     string
	flags  byte
	cross  bool
}

func newTestAuth(t *testing.T, curve elliptic.Curve) *testAuth {
	t.Helper()
	priv, err := ecdsa.GenerateKey(curve, rand.Reader)
	if err != nil {
		t.Fatal(err)
	}
	spki, _ := x509.MarshalPKIXPublicKey(&priv.PublicKey)
	id := make([]byte, 32)
	_, _ = rand.Read(id)
	return &testAuth{priv: priv, typ: "webauthn.get", origin: "https://r.example.org", rp: "r.example.org", flags: 0x05,
		key: Passkey{ID: b64u.EncodeToString(id), Key: b64u.EncodeToString(spki), RP: "r.example.org", Origin: "https://r.example.org", Name: "test"}}
}

func (a *testAuth) code() string {
	raw, _ := json.Marshal(a.key)
	return b64u.EncodeToString(raw)
}

func (a *testAuth) approve(manifest string) Approval {
	client, _ := json.Marshal(map[string]any{"type": a.typ, "challenge": ApprovalChallenge(manifest), "origin": a.origin, "crossOrigin": a.cross})
	rp := sha256.Sum256([]byte(a.rp))
	auth := append(rp[:], a.flags, 0, 0, 0, 0)
	ch := sha256.Sum256(client)
	digest := sha256.Sum256(append(append([]byte{}, auth...), ch[:]...))
	sig, _ := ecdsa.SignASN1(rand.Reader, a.priv, digest[:])
	return Approval{Manifest: manifest, ID: a.key.ID, ClientDataJSON: b64u.EncodeToString(client),
		AuthenticatorData: b64u.EncodeToString(auth), Signature: b64u.EncodeToString(sig)}
}

func testManifest(product, version string) string {
	return fmt.Sprintf("rimperio-release 1\nproduct %s\nversion %s\ncommit %s\ntree %s\n", product, version,
		strings.Repeat("a", 40), strings.Repeat("b", 40))
}

func TestVerifyApproval(t *testing.T) {
	m := testManifest("rimperio-server", "1.2.3")
	a := newTestAuth(t, elliptic.P256())
	keys := []Passkey{a.key}
	if err := VerifyApproval(a.approve(m), keys); err != nil {
		t.Fatalf("gültige Freigabe abgelehnt: %v", err)
	}
	stranger := newTestAuth(t, elliptic.P256())
	for name, build := range map[string]func() Approval{
		"Manifest nachträglich geändert": func() Approval { x := a.approve(m); x.Manifest += "file 00 böse\n"; return x },
		"fremder Passkey":                func() Approval { return stranger.approve(m) },
		"fremder Schlüssel, echte Kennung": func() Approval {
			x := stranger.approve(m)
			x.ID = a.key.ID
			return x
		},
		"Anmeldung statt Freigabe": func() Approval { b := *a; b.typ = "webauthn.create"; return b.approve(m) },
		"andere Adresse":           func() Approval { b := *a; b.origin = "https://böse.example.org"; return b.approve(m) },
		"ohne https":               func() Approval { b := *a; b.origin = "http://r.example.org"; return b.approve(m) },
		"fremde Seite im Rahmen":   func() Approval { b := *a; b.cross = true; return b.approve(m) },
		"andere Domäne":            func() Approval { b := *a; b.rp = "example.org"; return b.approve(m) },
		"Person nicht geprüft":     func() Approval { b := *a; b.flags = 0x01; return b.approve(m) },
		"niemand anwesend":         func() Approval { b := *a; b.flags = 0x04; return b.approve(m) },
		"Flags nachträglich gesetzt": func() Approval {
			b := *a
			b.flags = 0x01
			x := b.approve(m)
			raw, _ := b64u.DecodeString(x.AuthenticatorData)
			raw[32] = 0x05
			x.AuthenticatorData = b64u.EncodeToString(raw)
			return x
		},
		"kurze Daten":  func() Approval { x := a.approve(m); x.AuthenticatorData = "AAAA"; return x },
		"leere Angabe": func() Approval { return Approval{Manifest: m, ID: a.key.ID} },
	} {
		if VerifyApproval(build(), keys) == nil {
			t.Errorf("%s: angenommen", name)
		}
	}
	if VerifyApproval(a.approve(m), nil) == nil {
		t.Error("ohne hinterlegten Passkey angenommen")
	}
}

func TestPasskeyCode(t *testing.T) {
	a := newTestAuth(t, elliptic.P256())
	if _, err := ParsePasskeyCode(a.code()); err != nil {
		t.Fatal(err)
	}
	for name, change := range map[string]func(k *Passkey){
		"http":         func(k *Passkey) { k.Origin = "http://r.example.org" },
		"Pfad":         func(k *Passkey) { k.Origin += "/x" },
		"andere Seite": func(k *Passkey) { k.Origin = "https://example.net" },
		"kurze ID":     func(k *Passkey) { k.ID = "AAAA" },
		"kein Key":     func(k *Passkey) { k.Key = "AAAA" },
		"falsche Kurve": func(k *Passkey) {
			k.Key = newTestAuth(t, elliptic.P384()).key.Key
		},
	} {
		b := *a
		change(&b.key)
		if _, err := ParsePasskeyCode(b.code()); err == nil {
			t.Errorf("%s: angenommen", name)
		}
	}
	a.key.Name = "a\x1b[31m\nb"
	if k, _ := ParsePasskeyCode(a.code()); k.Name != "a31mb" {
		t.Errorf("Name nicht bereinigt: %q", k.Name)
	}
}

func TestReleaseApprove(t *testing.T) {
	h, _ := testHost(t)
	h.Cfg.StateDir = t.TempDir()
	h.Privileged = func(ctx context.Context, action string, p Params) (any, error) {
		return ExecutePrivileged(ctx, h, action, p)
	}
	a := newTestAuth(t, elliptic.P256())
	send := func(x Approval) error {
		_, err := Execute(context.Background(), h, "release.approve", Params{"manifest": x.Manifest, "id": x.ID,
			"client_data": x.ClientDataJSON, "authenticator_data": x.AuthenticatorData, "signature": x.Signature})
		return err
	}
	m := testManifest("rimperio-server", "1.2.3")
	if send(a.approve(m)) == nil {
		t.Fatal("ohne hinterlegten Passkey angenommen")
	}
	if err := SavePasskeys(h.Cfg.TrustDir, []Passkey{a.key}); err != nil {
		t.Fatal(err)
	}
	info := h.signingInfo(context.Background(), "1.2.3")
	if info["enforced"] != true || info["manifest"] != nil {
		t.Fatalf("Passkey hinterlegt: Pflicht ohne Bestätigung erwartet: %v", info)
	}
	for _, bad := range []string{m + "version 9.9.9\n", testManifest("etwas", "1.2.3"), testManifest("rimperio-server", "../1")} {
		if send(a.approve(bad)) == nil {
			t.Errorf("Manifest angenommen: %q", bad)
		}
	}
	if err := send(a.approve(m)); err != nil {
		t.Fatal(err)
	}
	if got, err := LoadApproval(h.Cfg, "rimperio-server", "1.2.3"); err != nil || got != m {
		t.Fatalf("Freigabe nicht lesbar: %v", err)
	}
	if info = h.signingInfo(context.Background(), "1.2.3"); info["manifest"] != m {
		t.Fatalf("installierter Stand nicht bestätigt: %v", info)
	}
	// Untergeschobene Datei: gilt nicht, auch wenn sie im richtigen Ordner liegt.
	dir := approvalDir(h.Cfg.StateDir)
	raw, _ := os.ReadFile(filepath.Join(dir, "rimperio-server-1.2.3.json"))
	_ = os.WriteFile(filepath.Join(dir, "rimperio-server-9.9.9.json"), raw, 0o600)
	_ = os.WriteFile(filepath.Join(dir, "rimperio-mdm-1.2.3.json"), raw, 0o600)
	for _, x := range [][2]string{{"rimperio-server", "9.9.9"}, {"rimperio-mdm", "1.2.3"}, {"rimperio-server", "../x"}} {
		if _, err := LoadApproval(h.Cfg, x[0], x[1]); err == nil {
			t.Errorf("%v angenommen", x)
		}
	}
	res, err := Execute(context.Background(), h, "release.approvals", Params{})
	if err != nil || len(res.(map[string]any)["approvals"].([]any)) != 1 {
		t.Fatalf("Liste: %v %v", res, err)
	}
	// Passkey entfernt: alte Freigaben gelten nicht mehr.
	_ = SavePasskeys(h.Cfg.TrustDir, []Passkey{})
	if _, err := LoadApproval(h.Cfg, "rimperio-server", "1.2.3"); err == nil {
		t.Error("Freigabe eines entfernten Passkeys gilt noch")
	}
	if h.signingInfo(context.Background(), "1.2.3")["enforced"] != true {
		t.Error("leere Liste darf die Pflicht nicht abschalten")
	}
	_ = os.WriteFile(passkeyFile(h.Cfg.TrustDir), []byte("kaputt"), 0o644)
	if info := h.signingInfo(context.Background(), "1.2.3"); info["enforced"] != true || info["manifest"] != nil {
		t.Error("kaputte Datei: Pflicht erwartet")
	}
}
