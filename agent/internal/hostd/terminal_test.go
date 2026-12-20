// ---------------------------------------------------------------------------
// Datei:        terminal_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.20.16.00.00
//
// Beschreibung: Tests für das Terminal über SSH: Prüfung des Terminal-Kontos
//               (nichts, was ohne Passwort root macht), Zertifikat (echtes
//               ssh-keygen, nur Principal rimperio-terminal, ohne
//               Weiterleitungen, kurz gültig), sshd-Werte, PAM-Zeilen für den
//               zweiten Faktor und TOTP nach RFC 6238.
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

// scriptRunner antwortet je nach Programm.
type scriptRunner struct {
	answers map[string]CmdResult
	calls   [][]string
}

func (s *scriptRunner) Run(ctx context.Context, dir, stdin string, argv ...string) CmdResult {
	s.calls = append(s.calls, argv)
	key := strings.Join(argv, " ")
	for prefix, r := range s.answers {
		if strings.HasPrefix(key, prefix) {
			return r
		}
	}
	return CmdResult{ExitCode: 1}
}

func withPasswd(t *testing.T, content string) {
	t.Helper()
	p := filepath.Join(t.TempDir(), "passwd")
	if err := os.WriteFile(p, []byte(content), 0o644); err != nil {
		t.Fatal(err)
	}
	old := passwdFile
	passwdFile = p
	t.Cleanup(func() { passwdFile = old })
}

const testPasswd = "root:x:0:0:root:/root:/bin/bash\n" +
	"rimperio-ops:x:998:998::/var/lib/rimperio-hostd:/usr/sbin/nologin\n" +
	"anna:x:1000:1000:Anna:/home/anna:/bin/bash\n" +
	"svc:x:1001:1001::/home/svc:/usr/sbin/nologin\n" +
	"daemon:x:1:1::/usr/sbin:/usr/sbin/nologin\n"

func TestTerminalUserProblem(t *testing.T) {
	withPasswd(t, testPasswd)
	ok := func(out string) CmdResult { return CmdResult{OK: true, Stdout: out} }
	base := map[string]CmdResult{
		"id -nG anna":        ok("anna sudo adm"),
		"passwd -S anna":     ok("anna P 2026-12-01 0 99999 7 -1"),
		"sudo -n -l -U anna": ok("User anna may run the following commands on h:\n    (ALL : ALL) ALL"),
	}
	clone := func(over map[string]CmdResult) *scriptRunner {
		m := map[string]CmdResult{}
		for k, v := range base {
			m[k] = v
		}
		for k, v := range over {
			m[k] = v
		}
		return &scriptRunner{answers: m}
	}
	ctx := context.Background()
	if p, info := TerminalUserProblem(ctx, clone(nil), "anna"); p != "" || info["sudo"] != "password" || info["password"] != "set" {
		t.Fatalf("anna sollte gehen: %q %v", p, info)
	}
	cases := map[string]struct {
		user string
		over map[string]CmdResult
		want string
	}{
		"leer":      {"", nil, "Kein Terminal-Konto"},
		"unbekannt": {"bert", nil, "gibt es auf dem Server nicht"},
		"system":    {"daemon", nil, "Systemkonto"},
		"nologin":   {"svc", nil, "keine Anmelde-Shell"},
		"docker":    {"anna", map[string]CmdResult{"id -nG anna": ok("anna sudo docker")}, "Gruppe docker"},
		"lxd":       {"anna", map[string]CmdResult{"id -nG anna": ok("anna lxd")}, "Gruppe lxd"},
		"nopasswd":  {"anna", map[string]CmdResult{"sudo -n -l -U anna": ok("User anna may run ...\n (ALL) NOPASSWD: ALL")}, "NOPASSWD"},
		"leerpw":    {"anna", map[string]CmdResult{"passwd -S anna": ok("anna NP 2026-12-01")}, "kein Passwort"},
		"ungueltig": {"Anna;rm", nil, "ungültig"},
	}
	for name, c := range cases {
		if p, _ := TerminalUserProblem(ctx, clone(c.over), c.user); !strings.Contains(p, c.want) {
			t.Errorf("%s: %q enthält nicht %q", name, p, c.want)
		}
	}
}

func TestSSHDTarget(t *testing.T) {
	m := parseSSHDT("port 22\nListenAddress 0.0.0.0:22\nlistenaddress [::]:22\nTrustedUserCAKeys none\n")
	if h, p, prob := sshTarget(m); h != "host-gateway" || p != 22 || prob != "" {
		t.Fatalf("alle Adressen: %s %d %q", h, p, prob)
	}
	m = parseSSHDT("port 2222\nlistenaddress 127.0.0.1:2222\nlistenaddress 192.168.1.5:2222\n")
	if h, p, _ := sshTarget(m); h != "192.168.1.5" || p != 2222 {
		t.Fatalf("feste Adresse: %s %d", h, p)
	}
	m = parseSSHDT("port 22\nlistenaddress 127.0.0.1:22\n")
	if _, _, prob := sshTarget(m); !strings.Contains(prob, "localhost") {
		t.Fatalf("nur localhost: %q", prob)
	}
	if first(m, "trustedusercakeys") != "" || first(parseSSHDT("TrustedUserCAKeys none"), "trustedusercakeys") != "none" {
		t.Fatal("Schlüssel klein")
	}
}

func TestDropIns(t *testing.T) {
	d := SSHDropIn()
	for _, want := range []string{"TrustedUserCAKeys /etc/ssh/rimperio_user_ca.pub", "AuthorizedPrincipalsFile /etc/ssh/rimperio_principals/%u"} {
		if !strings.Contains(d, want) {
			t.Errorf("Drop-in ohne %q", want)
		}
	}
	h := SSHHardenDropIn()
	for _, want := range []string{"PasswordAuthentication no", "KbdInteractiveAuthentication no", "PermitRootLogin no"} {
		if !strings.Contains(h, want) {
			t.Errorf("Härtung ohne %q", want)
		}
	}
	// 09 vor 10 vor 50-cloud-init: bei sshd gilt der erste Wert.
	if !(sshHardenDropIn < sshDropIn && sshDropIn < "50-cloud-init.conf") {
		t.Fatal("Reihenfolge der Drop-ins")
	}
}

func TestCertArgs(t *testing.T) {
	args := strings.Join(CertArgs("/ca", "/k.pub", "rimperio:admin", 7, []string{"172.17.0.0/16", "172.18.0.0/16"}), " ")
	for _, want := range []string{"-n rimperio-terminal", "-O clear", "-O permit-pty", "-V -1m:+3m",
		"-O source-address=172.17.0.0/16,172.18.0.0/16", "-I rimperio:admin", "-z 7"} {
		if !strings.Contains(args, want) {
			t.Errorf("%q fehlt in %s", want, args)
		}
	}
	if strings.Contains(args, "root") {
		t.Fatal("kein root als Principal")
	}
}

// Echtes ssh-keygen: das Zertifikat trägt genau den Principal, keine
// Weiterleitungen und eine kurze Gültigkeit.
func TestCertSignedForReal(t *testing.T) {
	if _, err := exec.LookPath("ssh-keygen"); err != nil {
		t.Skip("ssh-keygen fehlt")
	}
	dir := t.TempDir()
	ca, key := filepath.Join(dir, "ca"), filepath.Join(dir, "key")
	for _, k := range []string{ca, key} {
		if out, err := exec.Command("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", k).CombinedOutput(); err != nil {
			t.Fatalf("%v %s", err, out)
		}
	}
	argv := CertArgs(ca, key+".pub", "rimperio:test", 42, []string{"172.17.0.0/16"})
	if out, err := exec.Command(argv[0], argv[1:]...).CombinedOutput(); err != nil {
		t.Fatalf("%v %s", err, out)
	}
	out, err := exec.Command("ssh-keygen", "-L", "-f", key+"-cert.pub").CombinedOutput()
	if err != nil {
		t.Fatalf("%v %s", err, out)
	}
	text := string(out)
	for _, want := range []string{"rimperio-terminal", "permit-pty", "source-address 172.17.0.0/16", "Serial: 42"} {
		if !strings.Contains(text, want) {
			t.Errorf("%q fehlt:\n%s", want, text)
		}
	}
	for _, bad := range []string{"permit-port-forwarding", "permit-agent-forwarding", "permit-X11-forwarding", "permit-user-rc"} {
		if strings.Contains(text, bad) {
			t.Errorf("%q darf nicht drin sein:\n%s", bad, text)
		}
	}
	// Der öffentliche Schlüssel passt zur Prüfung der Aktion.
	pub, _ := os.ReadFile(key + ".pub")
	if !reSSHKey.MatchString(strings.TrimSpace(string(pub))) {
		t.Fatalf("ed25519-Schlüssel abgelehnt: %s", pub)
	}
}

func TestTerminalActionValidation(t *testing.T) {
	h, _ := testHost(t)
	good := "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"
	if _, err := Lookup(h, "terminal.cert", Params{"public_key": good, "actor": "admin"}, true); err != nil {
		t.Fatalf("gültiger Schlüssel abgelehnt: %v", err)
	}
	bad := []Params{
		{"public_key": "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQ"},
		{"public_key": good + "\nssh-ed25519 AAAA"},
		{"public_key": good, "user": "root"},
		{"public_key": good, "actor": "a;b"},
	}
	for _, p := range bad {
		if _, err := Lookup(h, "terminal.cert", p, true); err == nil {
			t.Errorf("angenommen: %v", p)
		}
	}
	if _, err := Lookup(h, "terminal.harden", Params{"mode": "off"}, true); err == nil {
		t.Error("harden: unbekannter Modus angenommen")
	}
	for _, c := range []string{"12345", "abcdef", "1234567", ""} {
		if _, err := Lookup(h, "totp.confirm", Params{"code": c}, true); err == nil {
			t.Errorf("totp: Code %q angenommen", c)
		}
	}
	for _, name := range []string{"terminal.status", "terminal.cert", "terminal.harden", "totp.setup", "totp.confirm", "totp.disable"} {
		if !Actions[name].Privileged {
			t.Errorf("%s muss im root-Teil laufen", name)
		}
	}
}

func TestTOTP(t *testing.T) {
	secret := []byte("12345678901234567890") // RFC 6238, Anhang B (SHA1)
	for ts, want := range map[int64]string{59: "287082", 1111111109: "081804", 1234567890: "005924", 2000000000: "279037"} {
		if got := TOTP(secret, time.Unix(ts, 0)); got != want {
			t.Errorf("T=%d: %s statt %s", ts, got, want)
		}
	}
	now := time.Unix(1234567890, 0)
	if !totpValid(secret, TOTP(secret, now.Add(-30*time.Second)), now) || totpValid(secret, TOTP(secret, now.Add(-90*time.Second)), now) {
		t.Fatal("Fenster ±1 Schritt")
	}
}

const ubuntuSudoPam = `#%PAM-1.0

# Set up user limits from /etc/security/limits.conf.
session    required   pam_limits.so

session    required   pam_env.so readenv=1 user_readenv=0
session    required   pam_env.so readenv=1 envfile=/etc/default/locale user_readenv=0

@include common-auth
@include common-account
@include common-session-noninteractive
`

func TestPamInsertRemove(t *testing.T) {
	lines := PamLines("anna", "/etc/rimperio-hostd/users.oath")
	out, err := PamInsert(ubuntuSudoPam, lines)
	if err != nil {
		t.Fatal(err)
	}
	auth := strings.Index(out, "@include common-auth")
	oath := strings.Index(out, "pam_oath.so")
	acct := strings.Index(out, "@include common-account")
	if !(auth < oath && oath < acct) {
		t.Fatalf("Reihenfolge falsch:\n%s", out)
	}
	if !strings.Contains(out, "pam_succeed_if.so quiet user notin anna") {
		t.Fatal("andere Konten müssen unberührt bleiben")
	}
	again, _ := PamInsert(out, lines)
	if strings.Count(again, "pam_oath.so") != 1 {
		t.Fatalf("doppelt eingefügt:\n%s", again)
	}
	if strings.TrimRight(PamRemove(out), "\n") != strings.TrimRight(ubuntuSudoPam, "\n") {
		t.Fatalf("nicht sauber entfernt:\n%s", PamRemove(out))
	}
	if _, err := PamInsert("session required pam_env.so\n", lines); err == nil {
		t.Fatal("ohne auth-Zeile muss es abbrechen")
	}
}

func TestOathFileAndTOTPFlow(t *testing.T) {
	h, _ := testHost(t)
	h.Cfg.TokenFile = filepath.Join(t.TempDir(), "token")
	h.Cfg.TerminalUser = "anna"
	oath := h.Cfg.oathFile()
	if err := os.WriteFile(oath, []byte("HOTP/T30/6\tbert\t-\t00ff\nHOTP/T30/6 anna - 3132333435363738393031323334353637383930 3 287082 2026-12-20T10:00:00L\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	s, ok := oathSecret(oath, "anna")
	if !ok || string(s) != "12345678901234567890" {
		t.Fatalf("Schlüssel nicht gelesen: %q %v", s, ok)
	}
	if rest := oathWithout(oath, "anna"); strings.Contains(rest, "anna") || !strings.Contains(rest, "bert") {
		t.Fatalf("falsch entfernt: %q", rest)
	}
	// Abschalten nur mit gültigem Code.
	h.Now = func() time.Time { return time.Unix(1234567890, 0) }
	if _, err := runTOTPDisable(context.Background(), h, Params{"code": "000000"}); err == nil {
		t.Fatal("falscher Code angenommen")
	}
	// Bestätigen: falscher Code ändert nichts.
	pending := h.Cfg.totpPending()
	if err := os.WriteFile(pending, []byte("anna 3132333435363738393031323334353637383930\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	if _, err := runTOTPConfirm(context.Background(), h, Params{"code": "111111"}); err == nil || !strings.Contains(err.Error(), "passt nicht") {
		t.Fatalf("falscher Code: %v", err)
	}
	if !fileExists(pending) {
		t.Fatal("ein falscher Code darf den neuen Schlüssel nicht verwerfen")
	}
}

func TestSetTerminalUser(t *testing.T) {
	p := filepath.Join(t.TempDir(), "hostd.conf")
	if err := os.WriteFile(p, []byte("INSTALL_DIR=/opt/rimperio\nTERMINAL_USER=alt\n"), 0o640); err != nil {
		t.Fatal(err)
	}
	if err := SetTerminalUser(p, "anna"); err != nil {
		t.Fatal(err)
	}
	cfg, err := LoadConfig(p)
	if err != nil || cfg.TerminalUser != "anna" {
		t.Fatalf("%v %q", err, cfg.TerminalUser)
	}
	if st, _ := os.Stat(p); st.Mode().Perm() != 0o640 {
		t.Fatalf("Rechte geändert: %v", st.Mode())
	}
	raw, _ := os.ReadFile(p)
	if strings.Count(string(raw), "TERMINAL_USER=") != 1 {
		t.Fatalf("doppelt:\n%s", raw)
	}
	if err := SetTerminalUser(p, "a b"); err == nil {
		t.Fatal("ungültiger Name angenommen")
	}
	if err := os.WriteFile(p, []byte("TERMINAL_USER=root\n"), 0o640); err != nil {
		t.Fatal(err)
	}
	if _, err := LoadConfig(p); err == nil {
		t.Fatal("root als Terminal-Konto angenommen")
	}
}
