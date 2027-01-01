// ---------------------------------------------------------------------------
// Datei:        trust_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2027.01.01.20.00.00
//
// Beschreibung: Tests: Unterschriftspflicht im Installationsstand und Prüfung
//               einer Unterschrift mit echtem ssh-keygen.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestSigningInfo(t *testing.T) {
	h, _ := testHost(t)
	if h.signingInfo(context.Background(), "1.0.0")["enforced"] != false {
		t.Fatal("ohne Datei darf keine Pflicht gelten")
	}
	if err := os.MkdirAll(filepath.Join(h.Cfg.TrustDir, "manifests"), 0o755); err != nil {
		t.Fatal(err)
	}
	// Leere Datei: Pflicht gilt, aber es gibt keinen Schlüssel.
	_ = os.WriteFile(h.signersFile(), nil, 0o644)
	_ = os.WriteFile(filepath.Join(h.Cfg.TrustDir, "manifests", "1.0.0.txt"), []byte("version 1.0.0\n"), 0o644)
	got := h.signingInfo(context.Background(), "1.0.0")
	if got["enforced"] != true || len(got["keys"].([]string)) != 0 || got["manifest"] != "version 1.0.0\n" {
		t.Fatalf("unerwartet: %v", got)
	}
	for _, v := range []string{"1.0.1", "../manifests/1.0.0", ""} {
		if _, ok := h.signingInfo(context.Background(), v)["manifest"]; ok {
			t.Errorf("%q: Manifest einer anderen Version geliefert", v)
		}
	}
}

func TestReleaseVerify(t *testing.T) {
	if _, err := exec.LookPath("ssh-keygen"); err != nil {
		t.Skip("ssh-keygen fehlt")
	}
	h, _ := testHost(t)
	h.Runner = ExecRunner{}
	dir := t.TempDir()
	key := filepath.Join(dir, "key")
	manifest := filepath.Join(dir, "m")
	_ = os.WriteFile(manifest, []byte("version 1.0.0\n"), 0o600)
	for _, argv := range [][]string{
		{"ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key},
		{"ssh-keygen", "-Y", "sign", "-f", key, "-n", signID, manifest},
	} {
		if out, err := exec.Command(argv[0], argv[1:]...).CombinedOutput(); err != nil {
			t.Fatalf("%v: %s", err, out)
		}
	}
	pub, _ := os.ReadFile(key + ".pub")
	sig, _ := os.ReadFile(manifest + ".sig")
	verify := func(m string) any {
		t.Helper()
		res, err := Execute(context.Background(), h, "release.verify", Params{"manifest": m, "signature": string(sig)})
		if err != nil {
			t.Fatal(err)
		}
		return res.(map[string]any)["valid"]
	}
	if verify("version 1.0.0\n") != false {
		t.Fatal("ohne hinterlegten Schlüssel darf nichts gelten")
	}
	_ = os.MkdirAll(h.Cfg.TrustDir, 0o755)
	_ = os.WriteFile(h.signersFile(), []byte(signID+" namespaces=\""+signID+"\" "+string(pub)), 0o644)
	if verify("version 1.0.0\n") != true {
		t.Fatal("gültige Unterschrift abgelehnt")
	}
	if verify("version 6.6.6\n") != false {
		t.Fatal("verändertes Manifest angenommen")
	}
	out, _ := exec.Command("ssh-keygen", "-lf", key+".pub").Output()
	if fp := h.signingInfo(context.Background(), "")["keys"].([]string)[0]; !strings.Contains(string(out), fp) {
		t.Fatalf("Fingerabdruck %s passt nicht zu %s", fp, out)
	}
}
