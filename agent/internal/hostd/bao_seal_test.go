// ---------------------------------------------------------------------------
// Datei:        bao_seal_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.22.18.00.00
//
// Beschreibung: Tests der verschlüsselten Ablage (bao_seal.go) und des
//               Wiederherstellungsschlüssels (bao_recovery.go) ohne OpenBao:
//               ein Ersatz für systemd-creds, der "TPM kaputt" spielen kann.
//               TestBaoSealSwtpm nimmt das echte systemd-creds mit einem
//               virtuellen TPM (swtpm, als root; scripts/check.sh startet ihn).
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

const fakeCreds = `#!/bin/sh
cmd=$1; shift
name=""
for a in "$@"; do case $a in --name=*) name=${a#--name=} ;; esac; done
case $cmd in
  has-tpm2) exit 1 ;;
  encrypt)
    [ -f "$FAKE_DIR/fail-encrypt" ] && { echo "Failed to determine local credential host secret" >&2; exit 1; }
    for a in "$@"; do echo "$a" >> "$FAKE_DIR/args"; done
    printf 'FAKE:%s:' "$name"; base64 -w0 ;;
  decrypt)
    file=""
    for a in "$@"; do case $a in -*) ;; *) [ -z "$file" ] && file=$a ;; esac; done
    [ -f "$FAKE_DIR/fail-$name" ] && { echo "Failed to unseal secret using TPM2: Operation not permitted" >&2; exit 1; }
    c=$(cat "$file") || exit 1
    pre="FAKE:$name:"
    case $c in "$pre"*) printf %s "${c#"$pre"}" | base64 -d ;; *) echo "Embedded credential name does not match" >&2; exit 1 ;; esac ;;
esac
`

func fakeCredsSetup(t *testing.T) (Config, string) {
	t.Helper()
	dir := t.TempDir()
	bin := filepath.Join(dir, "systemd-creds")
	if err := os.WriteFile(bin, []byte(fakeCreds), 0o755); err != nil {
		t.Fatal(err)
	}
	old := credsBin
	credsBin = bin
	t.Cleanup(func() { credsBin = old })
	t.Setenv("FAKE_DIR", dir)
	cfg := DefaultConfig()
	cfg.TokenFile = filepath.Join(dir, "etc", "token")
	cfg.StateDir = filepath.Join(dir, "state")
	cfg.BaoSeal = "host"
	_ = os.MkdirAll(filepath.Dir(cfg.TokenFile), 0o700)
	return cfg, dir
}

func TestBaoSealStoresNoSecretInJSON(t *testing.T) {
	cfg, _ := fakeCredsSetup(t)
	st := &BaoState{Keys: []string{"k1", "k2"}, Token: "s.hostd", Setup: BaoSetupLevel}
	if err := saveBao(cfg, st); err != nil {
		t.Fatal(err)
	}
	raw, _ := os.ReadFile(cfg.baoFile())
	if strings.Contains(string(raw), "k1") || strings.Contains(string(raw), "s.hostd") {
		t.Fatalf("Geheimnis im Klartext: %s", raw)
	}
	var disk map[string]any
	_ = json.Unmarshal(raw, &disk)
	if disk["store"] != "host" || disk["key_id"] == "" {
		t.Fatalf("Angaben fehlen: %s", raw)
	}
	for _, p := range []string{cfg.baoKeysCred(), cfg.baoTokenCred()} {
		fi, err := os.Stat(p)
		if err != nil || fi.Mode().Perm() != 0o600 {
			t.Fatalf("%s: %v %v", p, fi, err)
		}
	}
	got, err := loadBao(cfg)
	if err != nil || got.keysErr != nil {
		t.Fatal(err, got.keysErr)
	}
	if strings.Join(got.Keys, ",") != "k1,k2" || got.Token != "s.hostd" || got.Setup != BaoSetupLevel {
		t.Fatalf("zurückgelesen: %+v", got)
	}
	if !got.hasKeys() {
		t.Fatal("hasKeys")
	}
	meta, _ := loadBaoState(cfg.baoFile())
	if !meta.hasKeys() || len(meta.Keys) != 0 {
		t.Fatalf("Angaben ohne Geheimnis: %+v", meta)
	}
}

func TestBaoSealKeysUnreadableKeepsToken(t *testing.T) {
	cfg, dir := fakeCredsSetup(t)
	if err := saveBao(cfg, &BaoState{Keys: []string{"k1"}, Token: "s.hostd"}); err != nil {
		t.Fatal(err)
	}
	before, _ := os.ReadFile(cfg.baoKeysCred())
	// "TPM getauscht": die Teile lassen sich nicht mehr entschlüsseln.
	_ = os.WriteFile(filepath.Join(dir, "fail-"+credKeysName), nil, 0o600)
	st, err := loadBao(cfg)
	if err != nil {
		t.Fatal(err)
	}
	if st.keysErr == nil || len(st.Keys) != 0 || st.Token != "s.hostd" {
		t.Fatalf("erwartet: Token da, Teile nicht: %+v", st)
	}
	// Speichern (etwa eine Einstellung) darf die Teile nicht zerstören.
	st.Setup = 9
	if err := saveBao(cfg, st); err != nil {
		t.Fatal(err)
	}
	after, _ := os.ReadFile(cfg.baoKeysCred())
	if string(before) != string(after) {
		t.Fatal("verschlüsselte Teile überschrieben")
	}
	if meta, _ := loadBaoState(cfg.baoFile()); meta.Setup != 9 || meta.Store != StoreHost {
		t.Fatalf("Angaben nicht gespeichert: %+v", meta)
	}
	if _, err := BaoSealBind(cfg, "", nil); err == nil || !strings.Contains(err.Error(), "Wiederherstellungsschlüssel") {
		t.Fatalf("neu binden ohne Teile: %v", err)
	}
	if err := baoUnsealHostTry(context.Background(), cfg, nil, st); err == nil || !strings.Contains(err.Error(), "Wiederherstellungsschlüssel") {
		t.Fatalf("Entsperren ohne Teile: %v", err)
	}
}

func TestBaoSealMigratesPlainAndFallsBack(t *testing.T) {
	cfg, dir := fakeCredsSetup(t)
	// Alte Installation: Klartext.
	if err := saveBaoState(cfg.baoFile(), &BaoState{Keys: []string{"alt"}, Token: "s.alt"}); err != nil {
		t.Fatal(err)
	}
	st, err := loadBao(cfg)
	if err != nil || st.Store != StorePlain || st.Keys[0] != "alt" {
		t.Fatalf("%+v %v", st, err)
	}
	if _, err := BaoSealBind(cfg, "", nil); err != nil {
		t.Fatal(err)
	}
	if raw, _ := os.ReadFile(cfg.baoFile()); strings.Contains(string(raw), "s.alt") {
		t.Fatal("nach dem Umzug noch Klartext")
	}
	// Verschlüsseln klappt nicht (kein Host-Schlüssel): nie aussperren -
	// Klartext mit Hinweis.
	_ = os.WriteFile(filepath.Join(dir, "fail-encrypt"), nil, 0o600)
	st, _ = loadBao(cfg)
	st.Keys = []string{"neu"}
	if err := saveBao(cfg, st); err != nil {
		t.Fatal(err)
	}
	meta, _ := loadBaoState(cfg.baoFile())
	if meta.Store != StorePlain || meta.Keys[0] != "neu" || !strings.Contains(meta.StoreError, "host secret") {
		t.Fatalf("Rückfall: %+v", meta)
	}
	if _, err := os.Stat(cfg.baoKeysCred()); err == nil {
		t.Fatal("alte .cred-Datei hätte weg sein müssen (sonst zwei Wahrheiten)")
	}
	if s := BaoSealStatus(cfg); s["store"] != "file" || s["store_error"] == nil {
		t.Fatalf("Zustand: %v", s)
	}
}

func TestBaoSealPCRs(t *testing.T) {
	cfg, dir := fakeCredsSetup(t)
	cfg.BaoSeal, cfg.TPMDevice, cfg.TPMPCRs = "tpm2", "swtpm:host=127.0.0.1,port=2321", "7"
	if err := saveBao(cfg, &BaoState{Keys: []string{"k"}, Token: "t"}); err != nil {
		t.Fatal(err)
	}
	args, _ := os.ReadFile(filepath.Join(dir, "args"))
	for _, want := range []string{"--with-key=host+tpm2", "--tpm2-pcrs=7", "--tpm2-device=swtpm:host=127.0.0.1,port=2321"} {
		if !strings.Contains(string(args), want) {
			t.Fatalf("%s fehlt: %s", want, args)
		}
	}
	meta, _ := loadBaoState(cfg.baoFile())
	if meta.Store != StoreTPM || meta.PCRs != "7" {
		t.Fatalf("%+v", meta)
	}
	// Ohne PCR neu binden; hostd.conf gilt nur beim ersten Mal.
	if _, err := BaoSealBind(cfg, "none", nil); err != nil {
		t.Fatal(err)
	}
	if meta, _ := loadBaoState(cfg.baoFile()); meta.PCRs != "" {
		t.Fatalf("PCRs nicht entfernt: %+v", meta)
	}
	if _, err := BaoSealBind(cfg, "7;rm", nil); err == nil {
		t.Fatal("ungültige PCR-Angabe angenommen")
	}
}

func TestBaoKeyImportWithCreds(t *testing.T) {
	cfg, _ := fakeCredsSetup(t)
	raw, _ := json.Marshal(&BaoState{Keys: []string{"k1"}, Token: "s.h", Setup: 5, Store: "host+tpm2", PCRs: "7"})
	if err := BaoKeyImport(cfg, raw); err != nil {
		t.Fatal(err)
	}
	meta, _ := loadBaoState(cfg.baoFile())
	if meta.Store != StoreHost || meta.PCRs != "" {
		t.Fatalf("Ablage des Leaders übernommen statt eigener: %+v", meta)
	}
	stamp, _ := os.ReadFile(cfg.baoKeysCred())
	// Gleich: nichts neu verschlüsseln.
	if err := BaoKeyImport(cfg, raw); err != nil {
		t.Fatal(err)
	}
	again, _ := os.ReadFile(cfg.baoKeysCred())
	if string(again) != string(stamp) {
		t.Fatal("gleicher Schlüssel neu geschrieben")
	}
	out, err := BaoKeyExport(cfg)
	if err != nil {
		t.Fatal(err)
	}
	var exp BaoState
	_ = json.Unmarshal(out, &exp)
	if exp.Keys[0] != "k1" || exp.Token != "s.h" || exp.Store != "" {
		t.Fatalf("Export: %s", out)
	}
	// Neuer Schlüssel: der alte wandert beiseite, samt .cred.
	raw2, _ := json.Marshal(&BaoState{Keys: []string{"k2"}, Token: "s.h2"})
	if err := BaoKeyImport(cfg, raw2); err != nil {
		t.Fatal(err)
	}
	alts, _ := filepath.Glob(cfg.baoKeysCred() + ".alt-*")
	if len(alts) != 1 {
		t.Fatalf("alter Schlüssel nicht aufgehoben: %v", alts)
	}
	if st, _ := loadBao(cfg); st.Keys[0] != "k2" {
		t.Fatalf("%+v", st)
	}
}

func TestRecoveryShareHelpers(t *testing.T) {
	share := base64.StdEncoding.EncodeToString(make([]byte, 33))
	spaced := groupForTest(share)
	if NormalizeShare(spaced) != share || ShareID(spaced) != ShareID(share) || len(ShareID(share)) != 8 {
		t.Fatalf("%q %q", NormalizeShare(spaced), ShareID(share))
	}
	if checkShare(share) != nil || checkShare(base64.StdEncoding.EncodeToString(make([]byte, 32))) != nil {
		t.Fatal("gültige Teile abgelehnt")
	}
	if checkShare("kein base64!") == nil || checkShare(base64.StdEncoding.EncodeToString(make([]byte, 10))) == nil {
		t.Fatal("ungültige Teile angenommen")
	}
	if _, ok := RecoverySchemes["2of2"]; ok {
		t.Fatal("2 von 2 darf es nicht geben")
	}
	if _, err := BaoRecoverySetup(context.Background(), DefaultConfig(), "2of2", nil); err == nil {
		t.Fatal("2of2 angenommen")
	}
	if err := (Config{BaoSeal: "nope"}).Validate(); err == nil {
		t.Fatal("BAO_SEAL nope angenommen")
	}
}

func groupForTest(s string) string {
	var b strings.Builder
	for i, r := range s {
		if i > 0 && i%4 == 0 {
			b.WriteString(" - ")
		}
		b.WriteRune(r)
	}
	return b.String()
}

// TestBaoSealSwtpm: echtes systemd-creds mit virtuellem TPM. Braucht root
// und RIMPERIO_TPM_TEST_DEVICE (etwa swtpm:host=127.0.0.1,port=2321).
func TestBaoSealSwtpm(t *testing.T) {
	dev := os.Getenv("RIMPERIO_TPM_TEST_DEVICE")
	if dev == "" || os.Geteuid() != 0 {
		t.Skip("RIMPERIO_TPM_TEST_DEVICE nicht gesetzt oder nicht root")
	}
	if _, err := exec.LookPath("systemd-creds"); err != nil {
		t.Skip("systemd-creds fehlt")
	}
	dir := t.TempDir()
	cfg := DefaultConfig()
	cfg.TokenFile = filepath.Join(dir, "token")
	cfg.StateDir = dir
	cfg.BaoSeal, cfg.TPMDevice = "tpm2", dev
	if err := saveBao(cfg, &BaoState{Keys: []string{"QUJD", "REVG"}, Token: "s.tpm"}); err != nil {
		t.Fatal(err)
	}
	meta, _ := loadBaoState(cfg.baoFile())
	if meta.Store != StoreTPM || meta.StoreError != "" {
		t.Fatalf("nicht an den TPM gebunden: %+v", meta)
	}
	st, err := loadBao(cfg)
	if err != nil || st.keysErr != nil || st.Keys[1] != "REVG" || st.Token != "s.tpm" {
		t.Fatalf("%+v %v %v", st, err, st.keysErr)
	}
	// An PCR 16 (zum Testen gedacht, zurücksetzbar) binden, dann ändern:
	// die Teile sind nicht mehr lesbar, das Token schon.
	if _, err := BaoSealBind(cfg, "16", nil); err != nil {
		t.Fatal(err)
	}
	if st, _ := loadBao(cfg); st.keysErr != nil {
		t.Fatalf("nach dem Binden an PCR 16: %v", st.keysErr)
	}
	tcti := strings.Replace(dev, "swtpm:", "swtpm:", 1)
	if out, err := exec.Command("tpm2_pcrextend", "-T", tcti, "16:sha256="+strings.Repeat("ab", 32)).CombinedOutput(); err != nil {
		t.Skipf("tpm2_pcrextend: %v %s", err, out)
	}
	st, err = loadBao(cfg)
	if err != nil {
		t.Fatal(err)
	}
	if st.keysErr == nil || st.Token != "s.tpm" {
		t.Fatalf("PCR geändert, Teile trotzdem lesbar? %+v", st)
	}
	_ = exec.Command("tpm2_pcrreset", "-T", tcti, "16").Run()
}

func TestBaoRecoveryMark(t *testing.T) {
	cfg, _ := fakeCredsSetup(t)
	if _, err := BaoRecoveryMark(cfg, "0011aabb", "Tresor"); err == nil {
		t.Fatal("ohne Wiederherstellungsschlüssel angenommen")
	}
	st := &BaoState{Keys: []string{"k1"}, Token: "s.hostd", Setup: BaoSetupLevel,
		Recovery: &BaoRecovery{Scheme: "2of3", Threshold: 2, Shares: 3, IDs: []string{"0011aabb", "22334455", "66778899"}}}
	if err := saveBao(cfg, st); err != nil {
		t.Fatal(err)
	}
	if _, err := BaoRecoveryMark(cfg, "deadbeef", "Tresor"); err == nil || !strings.Contains(err.Error(), "gehört nicht") {
		t.Fatalf("fremde Kennung: %v", err)
	}
	if _, err := BaoRecoveryMark(cfg, "0011aabb", "zwei\nZeilen"); err == nil {
		t.Fatal("Zeilenumbruch angenommen")
	}
	res, err := BaoRecoveryMark(cfg, "0011AABB", "SharePoint › IT/rimperio-recovery")
	if err != nil {
		t.Fatal(err)
	}
	stored, _ := res["stored"].(map[string]string)
	if !strings.HasPrefix(stored["0011aabb"], "SharePoint › IT/rimperio-recovery (") {
		t.Fatalf("Ort: %v", res)
	}
	back, err := loadBao(cfg)
	if err != nil || back.Recovery.Stored["0011aabb"] == "" || len(back.Keys) != 1 {
		t.Fatalf("nicht gespeichert oder Schlüssel verloren: %+v %v", back, err)
	}
	if _, err := BaoRecoveryMark(cfg, "0011aabb", ""); err != nil {
		t.Fatal(err)
	}
	back, _ = loadBao(cfg)
	if _, ok := back.Recovery.Stored["0011aabb"]; ok {
		t.Fatal("leerer Ort nimmt den Eintrag nicht weg")
	}
}

func TestNeedsRecoveryHint(t *testing.T) {
	for _, m := range []string{"kein Entsperr-Teil auf dem Host", "OpenBao bleibt versiegelt - die Teile passen nicht",
		"entsperren: 400 Unseal failed, invalid key", "Entsperr-Teile des Hosts nicht lesbar (host+tpm2)"} {
		if !needsRecovery(errors.New(m)) {
			t.Errorf("%q: Hinweis fehlt", m)
		}
	}
	for _, m := range []string{"dial tcp 127.0.0.1:18200: connection refused", "OpenBao antwortet nicht"} {
		if needsRecovery(errors.New(m)) {
			t.Errorf("%q: kein Fall für den Wiederherstellungsschlüssel", m)
		}
	}
}
