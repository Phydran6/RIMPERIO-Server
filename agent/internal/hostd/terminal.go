// ---------------------------------------------------------------------------
// Datei:        terminal.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.22.01.00.00
//
// Beschreibung: Terminal im Browser über SSH als normaler Benutzer
//               (Stufe 3 des Sicherheitsumbaus).
//
//               Das Backend erzeugt je Sitzung ein Schlüsselpaar im Speicher
//               und lässt den öffentlichen Schlüssel hier unterschreiben: ein
//               SSH-Zertifikat, wenige Minuten gültig, nur für das
//               Terminal-Konto (TERMINAL_USER in hostd.conf, nie vom
//               Aufrufer), ohne Weiterleitungen, nur aus den Docker-Netzen.
//               sshd vertraut der Zertifizierungsstelle über
//               TrustedUserCAKeys; welches Konto ein Zertifikat öffnen darf,
//               steht in AuthorizedPrincipalsFile - root nie.
//
//               root gibt es im Terminal nur über sudo mit dem Passwort des
//               Kontos, auf Wunsch mit einem zweiten Faktor (TOTP über
//               pam_oath). Ein Konto, das ohne Passwort root wird (NOPASSWD,
//               leeres Passwort, Gruppe docker/lxd/disk ...), lehnt der
//               Helfer ab - sonst wäre die Shell doch wieder root.
//
//               Aktionen (alle root-Teil):
//                 terminal.status   Konto, Zertifizierungsstelle, sshd, TOTP
//                 terminal.cert     Zertifikat für einen Sitzungsschlüssel
//                 terminal.harden   Passwort-Anmeldung und root-Login aus/an
//                 totp.setup        neuen Schlüssel erzeugen (noch inaktiv)
//                 totp.confirm      mit einem Code bestätigen und einschalten
//                 totp.disable      mit einem Code abschalten
//
//               Einrichtung (als root, außerhalb der Sandbox des Dienstes,
//               aus install-hostd.sh): rimperio-hostd ssh-setup,
//               rimperio-hostd terminal-user <konto>.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha1"
	"encoding/base32"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"
)

// Orte (Variablen, damit Tests sie umlenken können).
var (
	sshdConfigDir  = "/etc/ssh/sshd_config.d"
	sshCAPub       = "/etc/ssh/rimperio_user_ca.pub"
	sshPrincipals  = "/etc/ssh/rimperio_principals"
	pamDir         = "/etc/pam.d"
	pamModuleGlobs = []string{
		"/lib/*/security/pam_oath.so", "/usr/lib/*/security/pam_oath.so",
		"/lib/security/pam_oath.so", "/usr/lib/security/pam_oath.so", "/lib64/security/pam_oath.so",
	}
	passwdFile = "/etc/passwd"
)

// Feste Namen.
const (
	TerminalPrincipal = "rimperio-terminal"
	sshDropIn         = "10-rimperio.conf"
	sshHardenDropIn   = "09-rimperio-hardening.conf"
	pamMarker         = "# RIMPERIO: zweiter Faktor für sudo (rimperio-hostd)"
	certMinutes       = 3
)

func (c Config) caKey() string       { return filepath.Join(filepath.Dir(c.TokenFile), "ssh_user_ca") }
func (c Config) oathFile() string    { return filepath.Join(filepath.Dir(c.TokenFile), "users.oath") }
func (c Config) totpPending() string { return filepath.Join(filepath.Dir(c.TokenFile), "totp.pending") }

var (
	reTermUser = regexp.MustCompile(`^[a-z_][a-z0-9_.-]{0,31}$`)
	reSSHKey   = regexp.MustCompile(`^ssh-ed25519 [A-Za-z0-9+/]{60,80}={0,2}( [A-Za-z0-9._@-]{0,60})?$`)
	reCode     = regexp.MustCompile(`^[0-9]{6}$`)
	// Gruppen, die ohne Passwort zu root führen.
	rootGroups = map[string]bool{"docker": true, "lxd": true, "incus-admin": true, "disk": true,
		"libvirt": true, "rimperio-ops": true, "root": true}
)

// ------------------------------------------------------------- Aktionsliste

func init() {
	Actions["terminal.status"] = Action{Privileged: true, Timeout: 20 * time.Second, Run: runTerminalStatus}
	Actions["terminal.cert"] = Action{
		Privileged: true, Timeout: 20 * time.Second, Keys: []string{"public_key", "actor"},
		Validate: func(h *Host, p Params) error {
			if !reSSHKey.MatchString(strings.TrimSpace(str(p, "public_key"))) {
				return errors.New("public_key: nur ein ssh-ed25519-Schlüssel")
			}
			if !reActor.MatchString(str(p, "actor")) {
				return errors.New("actor ist ungültig")
			}
			return nil
		},
		Run: runTerminalCert,
	}
	Actions["terminal.harden"] = Action{
		Privileged: true, Timeout: 60 * time.Second, Keys: []string{"mode", "confirm"},
		Validate: func(h *Host, p Params) error {
			if m := str(p, "mode"); m != "strict" && m != "default" {
				return errors.New("mode: strict oder default")
			}
			return nil
		},
		Run: runTerminalHarden,
	}
	Actions["totp.setup"] = Action{Privileged: true, Timeout: 6 * time.Minute, Run: runTOTPSetup}
	codeOnly := func(h *Host, p Params) error {
		if !reCode.MatchString(str(p, "code")) {
			return errors.New("code: sechs Ziffern")
		}
		return nil
	}
	Actions["totp.confirm"] = Action{Privileged: true, Timeout: 20 * time.Second, Keys: []string{"code"},
		Validate: codeOnly, Run: runTOTPConfirm}
	Actions["totp.disable"] = Action{Privileged: true, Timeout: 20 * time.Second, Keys: []string{"code"},
		Validate: codeOnly, Run: runTOTPDisable}
}

// ------------------------------------------------------------ Terminal-Konto

// passwdEntry: Felder aus /etc/passwd (Konto, UID, Heimat, Shell).
type passwdEntry struct {
	Name  string
	UID   int
	Home  string
	Shell string
}

func readPasswd() []passwdEntry {
	raw, err := os.ReadFile(passwdFile)
	if err != nil {
		return nil
	}
	var out []passwdEntry
	for _, line := range strings.Split(string(raw), "\n") {
		f := strings.Split(line, ":")
		if len(f) < 7 {
			continue
		}
		uid, err := strconv.Atoi(f[2])
		if err != nil {
			continue
		}
		out = append(out, passwdEntry{Name: f[0], UID: uid, Home: f[5], Shell: f[6]})
	}
	return out
}

func lookupPasswd(name string) (passwdEntry, bool) {
	for _, e := range readPasswd() {
		if e.Name == name {
			return e, true
		}
	}
	return passwdEntry{}, false
}

// TerminalUserProblem prüft das Terminal-Konto. Leer = in Ordnung.
// Geprüft wird alles, was aus einer "unprivilegierten" Shell doch root machen
// würde - und was eine Anmeldung unmöglich macht.
func TerminalUserProblem(ctx context.Context, r Runner, name string) (string, map[string]any) {
	info := map[string]any{"user": name}
	if name == "" {
		return "Kein Terminal-Konto eingestellt. Auf dem Server: sudo /usr/local/lib/rimperio/rimperio-hostd terminal-user <konto>", info
	}
	if !reTermUser.MatchString(name) {
		return "Der Kontoname ist ungültig.", info
	}
	e, ok := lookupPasswd(name)
	if !ok {
		return fmt.Sprintf("Das Konto %q gibt es auf dem Server nicht.", name), info
	}
	info["uid"] = e.UID
	if e.UID < 1000 || e.UID == 65534 {
		return fmt.Sprintf("%q ist ein Systemkonto (UID %d) - das Terminal braucht ein persönliches Konto.", name, e.UID), info
	}
	if strings.HasSuffix(e.Shell, "nologin") || strings.HasSuffix(e.Shell, "/false") || e.Shell == "" {
		return fmt.Sprintf("%q hat keine Anmelde-Shell (%s).", name, e.Shell), info
	}
	if res := r.Run(ctx, "/", "", "id", "-nG", name); res.OK {
		groups := strings.Fields(res.Output())
		info["groups"] = groups
		for _, g := range groups {
			if rootGroups[g] {
				return fmt.Sprintf("%q ist in der Gruppe %s - darüber wäre die Shell ohne Passwort root. Bitte aus der Gruppe nehmen (sudo gpasswd -d %s %s).", name, g, name, g), info
			}
		}
	}
	pw := "unbekannt"
	if res := r.Run(ctx, "/", "", "passwd", "-S", name); res.OK {
		if f := strings.Fields(res.Output()); len(f) > 1 {
			switch f[1] {
			case "P", "PS":
				pw = "set"
			case "L", "LK":
				pw = "locked"
			case "NP":
				pw = "none"
			}
		}
	}
	info["password"] = pw
	if pw == "none" {
		return fmt.Sprintf("%q hat kein Passwort - sudo ginge dann ohne Passwort. Bitte eins setzen (sudo passwd %s).", name, name), info
	}
	sudo := "none"
	if res := r.Run(ctx, "/", "", "sudo", "-n", "-l", "-U", name); res.OK {
		out := res.Output()
		switch {
		case strings.Contains(out, "NOPASSWD") || strings.Contains(out, "!authenticate"):
			return fmt.Sprintf("%q darf sudo ohne Passwort (NOPASSWD). Damit wäre die Shell root - bitte die Regel in /etc/sudoers(.d) ändern.", name), info
		case strings.Contains(out, "may run the following") || strings.Contains(out, "darf die folgenden"):
			sudo = "password"
		}
	}
	info["sudo"] = sudo
	return "", info
}

// ------------------------------------------------------------------- sshd

// sshdEffective: die wirksamen Werte (sshd -T), Schlüssel klein geschrieben.
func sshdEffective(ctx context.Context, r Runner) (map[string][]string, error) {
	res := r.Run(ctx, "/", "", "sshd", "-T")
	if !res.OK && strings.Contains(res.Stderr+res.Stdout, "privilege separation directory") {
		// Mit ssh.socket (Ubuntu 24.04) legt erst der Start von ssh.service
		// /run/sshd an. In der Sandbox ist /run schreibgeschützt - dann den
		// Dienst starten (das täte die erste Verbindung ohnehin).
		if os.MkdirAll("/run/sshd", 0o755) != nil {
			r.Run(ctx, "/", "", "systemctl", "start", "ssh.service")
		}
		res = r.Run(ctx, "/", "", "sshd", "-T")
	}
	if !res.OK {
		if res.ExitCode == -1 && strings.Contains(res.Error, "executable file not found") {
			return nil, errors.New("Kein SSH-Server installiert (openssh-server)")
		}
		return nil, fmt.Errorf("sshd -T: %s", lastChars(strings.TrimSpace(res.Stderr+" "+res.Error), 300))
	}
	return parseSSHDT(res.Stdout), nil
}

func parseSSHDT(out string) map[string][]string {
	m := map[string][]string{}
	for _, line := range strings.Split(out, "\n") {
		k, v, ok := strings.Cut(strings.TrimSpace(line), " ")
		if !ok {
			continue
		}
		k = strings.ToLower(k)
		m[k] = append(m[k], strings.TrimSpace(v))
	}
	return m
}

func first(m map[string][]string, k string) string {
	if v := m[k]; len(v) > 0 {
		return v[0]
	}
	return ""
}

// sshTarget: wohin das Backend sich verbindet. "host-gateway" heißt: über
// host.docker.internal (sshd lauscht auf allen Adressen).
func sshTarget(m map[string][]string) (host string, port int, problem string) {
	port = 22
	if p, err := strconv.Atoi(first(m, "port")); err == nil {
		port = p
	}
	var specific []string
	for _, la := range m["listenaddress"] {
		h, p, err := net.SplitHostPort(la)
		if err != nil {
			continue
		}
		pn, _ := strconv.Atoi(p)
		if h == "0.0.0.0" || h == "::" {
			return "host-gateway", pn, ""
		}
		ip := net.ParseIP(h)
		if ip != nil && !ip.IsLoopback() && ip.To4() != nil {
			specific = append(specific, net.JoinHostPort(h, p))
		}
	}
	if len(m["listenaddress"]) == 0 {
		return "host-gateway", port, ""
	}
	if len(specific) == 0 {
		return "", port, "sshd lauscht nur auf localhost - aus dem Container nicht erreichbar (ListenAddress)."
	}
	h, p, _ := net.SplitHostPort(specific[0])
	pn, _ := strconv.Atoi(p)
	return h, pn, ""
}

// SSHDropIn: der Inhalt von sshd_config.d/10-rimperio.conf.
func SSHDropIn() string {
	return "# RIMPERIO - angelegt von rimperio-hostd ssh-setup. Nicht von Hand ändern.\n" +
		"# Terminal im Browser: kurzlebige Zertifikate der RIMPERIO-Zertifizierungsstelle,\n" +
		"# gültig nur für die Konten, die in " + sshPrincipals + "/<konto> stehen.\n" +
		"TrustedUserCAKeys " + sshCAPub + "\n" +
		"AuthorizedPrincipalsFile " + sshPrincipals + "/%u\n"
}

// SSHHardenDropIn: sshd_config.d/09-rimperio-hardening.conf.
func SSHHardenDropIn() string {
	return "# RIMPERIO - SSH-Härtung (terminal.harden). Abschalten in RIMPERIO unter\n" +
		"# Konsole -> SSH-Härtung oder: diese Datei löschen und sshd neu laden.\n" +
		"PasswordAuthentication no\n" +
		"KbdInteractiveAuthentication no\n" +
		"PermitRootLogin no\n"
}

func reloadSSHD(ctx context.Context, r Runner) {
	for _, unit := range []string{"ssh.service", "sshd.service"} {
		if r.Run(ctx, "/", "", "systemctl", "is-active", "--quiet", unit).OK {
			r.Run(ctx, "/", "", "systemctl", "reload", unit)
		}
	}
}

func hostKeys(m map[string][]string) []string {
	var out []string
	paths := m["hostkey"]
	if len(paths) == 0 {
		paths, _ = filepath.Glob("/etc/ssh/ssh_host_*_key")
	}
	for _, p := range paths {
		raw, err := os.ReadFile(p + ".pub")
		if err != nil {
			continue
		}
		f := strings.Fields(string(raw))
		if len(f) >= 2 {
			out = append(out, f[0]+" "+f[1])
		}
	}
	return out
}

// sshProblem: kann das Terminal sich anmelden? Leer = ja.
func sshProblem(m map[string][]string) string {
	if !fileExists(sshCAPub) {
		return "Die Zertifizierungsstelle fehlt - auf dem Server: sudo /usr/local/lib/rimperio/rimperio-hostd ssh-setup"
	}
	if first(m, "trustedusercakeys") != sshCAPub {
		return "sshd vertraut der RIMPERIO-Zertifizierungsstelle nicht (TrustedUserCAKeys = " + first(m, "trustedusercakeys") + ") - sudo /usr/local/lib/rimperio/rimperio-hostd ssh-setup"
	}
	if first(m, "authorizedprincipalsfile") != sshPrincipals+"/%u" {
		return "AuthorizedPrincipalsFile ist anders gesetzt (" + first(m, "authorizedprincipalsfile") + ")"
	}
	if first(m, "pubkeyauthentication") == "no" {
		return "PubkeyAuthentication ist aus"
	}
	return ""
}

func runTerminalStatus(ctx context.Context, h *Host, p Params) (any, error) {
	out := map[string]any{"principal": TerminalPrincipal}
	problem, info := TerminalUserProblem(ctx, h.Runner, h.Cfg.TerminalUser)
	out["account"] = info
	m, err := sshdEffective(ctx, h.Runner)
	if err != nil {
		if problem == "" {
			problem = err.Error()
		}
		out["sshd"] = map[string]any{"error": err.Error()}
	} else {
		host, port, tp := sshTarget(m)
		if problem == "" {
			problem = sshProblem(m)
		}
		if problem == "" {
			problem = tp
		}
		out["sshd"] = map[string]any{
			"host": host, "port": port,
			"password_authentication": first(m, "passwordauthentication"),
			"kbd_interactive":         first(m, "kbdinteractiveauthentication"),
			"permit_root_login":       first(m, "permitrootlogin"),
			"hardened":                fileExists(filepath.Join(sshdConfigDir, sshHardenDropIn)),
			"strict": first(m, "passwordauthentication") == "no" && first(m, "permitrootlogin") == "no" &&
				first(m, "kbdinteractiveauthentication") == "no",
		}
	}
	out["totp"] = totpState(h)
	out["ca"] = map[bool]string{true: "openbao", false: "host"}[sshFromBao(h.Cfg)]
	out["problem"] = problem
	out["available"] = problem == ""
	return out, nil
}

// bridgeNets: die Netze der Docker-Brücken (docker0, br-*) - nur von dort
// darf ein Zertifikat benutzt werden.
func bridgeNets() []string {
	ifs, err := net.Interfaces()
	if err != nil {
		return nil
	}
	seen := map[string]bool{}
	var out []string
	for _, i := range ifs {
		if i.Name != "docker0" && !strings.HasPrefix(i.Name, "br-") {
			continue
		}
		addrs, _ := i.Addrs()
		for _, a := range addrs {
			ipn, ok := a.(*net.IPNet)
			if !ok || ipn.IP.To4() == nil {
				continue
			}
			n := (&net.IPNet{IP: ipn.IP.Mask(ipn.Mask), Mask: ipn.Mask}).String()
			if !seen[n] {
				seen[n] = true
				out = append(out, n)
			}
		}
	}
	sort.Strings(out)
	return out
}

// CertArgs: ssh-keygen-Aufruf zum Unterschreiben.
func CertArgs(caKey, pubFile, keyID string, serial int64, sources []string) []string {
	args := []string{"ssh-keygen", "-q", "-s", caKey, "-I", keyID, "-n", TerminalPrincipal,
		"-V", fmt.Sprintf("-1m:+%dm", certMinutes), "-z", strconv.FormatInt(serial, 10),
		"-O", "clear", "-O", "permit-pty"}
	if len(sources) > 0 {
		args = append(args, "-O", "source-address="+strings.Join(sources, ","))
	}
	return append(args, pubFile)
}

func runTerminalCert(ctx context.Context, h *Host, p Params) (any, error) {
	if problem, _ := TerminalUserProblem(ctx, h.Runner, h.Cfg.TerminalUser); problem != "" {
		return nil, errors.New(problem)
	}
	m, err := sshdEffective(ctx, h.Runner)
	if err != nil {
		return nil, err
	}
	if problem := sshProblem(m); problem != "" {
		return nil, errors.New(problem)
	}
	host, port, tp := sshTarget(m)
	if tp != "" {
		return nil, errors.New(tp)
	}
	dir, err := os.MkdirTemp("", "rimperio-cert-")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(dir)
	pub := filepath.Join(dir, "key.pub")
	if err := os.WriteFile(pub, []byte(strings.TrimSpace(str(p, "public_key"))+"\n"), 0o600); err != nil {
		return nil, err
	}
	now := h.Now()
	actor := str(p, "actor")
	if actor == "" {
		actor = "unbekannt"
	}
	keyID := "rimperio:" + strings.ReplaceAll(actor, " ", "_")
	var cert []byte
	if sshFromBao(h.Cfg) {
		// 4c: die CA liegt in OpenBao - auf dem Host gibt es keinen Schlüssel.
		signed, err := baoSignSSH(ctx, h.Cfg, strings.TrimSpace(str(p, "public_key")), keyID, bridgeNets())
		if err != nil {
			return nil, err
		}
		cert = []byte(signed)
	} else {
		res := h.Runner.Run(ctx, dir, "", CertArgs(h.Cfg.caKey(), pub, keyID, now.UnixNano()/1000, bridgeNets())...)
		if !res.OK {
			return nil, fmt.Errorf("Zertifikat nicht erstellt: %s", lastChars(res.Output()+res.Error, 300))
		}
		if cert, err = os.ReadFile(filepath.Join(dir, "key-cert.pub")); err != nil {
			return nil, errors.New("Zertifikat nicht erstellt")
		}
	}
	return map[string]any{
		"certificate": strings.TrimSpace(string(cert)), "user": h.Cfg.TerminalUser,
		"host": host, "port": port, "host_keys": hostKeys(m),
		"valid_until": now.Add(certMinutes * time.Minute).UTC().Format(time.RFC3339),
	}, nil
}

// --------------------------------------------------------------- Härtung

// SSHKeyAccounts: Konten (root und UID >= 1000) mit hinterlegten Schlüsseln.
// Läuft außerhalb der Sandbox (ProtectHome), siehe "rimperio-hostd ssh-keys".
func SSHKeyAccounts() []map[string]any {
	var out []map[string]any
	for _, e := range readPasswd() {
		if e.UID != 0 && (e.UID < 1000 || e.UID == 65534) {
			continue
		}
		n := 0
		for _, f := range []string{"authorized_keys", "authorized_keys2"} {
			raw, err := os.ReadFile(filepath.Join(e.Home, ".ssh", f))
			if err != nil {
				continue
			}
			for _, line := range strings.Split(string(raw), "\n") {
				line = strings.TrimSpace(line)
				if line != "" && !strings.HasPrefix(line, "#") {
					n++
				}
			}
		}
		if n > 0 {
			out = append(out, map[string]any{"user": e.Name, "uid": e.UID, "keys": n})
		}
	}
	return out
}

func runTerminalHarden(ctx context.Context, h *Host, p Params) (any, error) {
	path := filepath.Join(sshdConfigDir, sshHardenDropIn)
	if _, err := sshdEffective(ctx, h.Runner); err != nil {
		return nil, err
	}
	if str(p, "mode") == "default" {
		if err := os.Remove(path); err != nil && !errors.Is(err, os.ErrNotExist) {
			return nil, err
		}
		reloadSSHD(ctx, h.Runner)
		return runTerminalStatus(ctx, h, Params{})
	}
	// Wer kommt danach noch herein? Schlüssel liest ein Lauf außerhalb der
	// Sandbox (die Heimatordner sind hier unsichtbar).
	var accounts []map[string]any
	unit := fmt.Sprintf("rimperio-ssh-keys-%d", h.Now().UnixNano())
	if res := h.Runner.Run(ctx, "/", "", systemdRunWaitArgs(unit, h.Cfg.Binary, "ssh-keys")...); res.OK {
		_ = json.Unmarshal([]byte(res.Stdout), &accounts)
	}
	personal := 0
	for _, a := range accounts {
		if a["user"] != "root" {
			personal++
		}
	}
	if personal == 0 && !boolean(p, "confirm") {
		return nil, errors.New("Kein persönliches Konto hat einen SSH-Schlüssel. Danach kommt man nur noch über das RIMPERIO-Terminal und die Konsole des Servers herein - zum Bestätigen confirm setzen")
	}
	if err := writeFileAtomic(path, []byte(SSHHardenDropIn()), 0o644); err != nil {
		return nil, fmt.Errorf("%s nicht schreibbar: %w", path, err)
	}
	if res := h.Runner.Run(ctx, "/", "", "sshd", "-t"); !res.OK {
		_ = os.Remove(path)
		return nil, fmt.Errorf("sshd lehnt die Einstellung ab, zurückgenommen: %s", lastChars(res.Output(), 300))
	}
	m, _ := sshdEffective(ctx, h.Runner)
	if first(m, "passwordauthentication") != "no" || first(m, "permitrootlogin") != "no" {
		_ = os.Remove(path)
		return nil, errors.New("Die Werte greifen nicht (sshd_config setzt sie vor dem Include von sshd_config.d) - zurückgenommen")
	}
	reloadSSHD(ctx, h.Runner)
	st, _ := runTerminalStatus(ctx, h, Params{})
	if mm, ok := st.(map[string]any); ok {
		mm["accounts_with_keys"] = accounts
	}
	return st, nil
}

// ------------------------------------------------------------------- TOTP

// TOTP: RFC 6238 (HMAC-SHA1, 30 s, 6 Ziffern) - wie pam_oath HOTP/T30/6.
func TOTP(secret []byte, t time.Time) string {
	var msg [8]byte
	binary.BigEndian.PutUint64(msg[:], uint64(t.Unix()/30))
	mac := hmac.New(sha1.New, secret)
	mac.Write(msg[:])
	sum := mac.Sum(nil)
	off := sum[len(sum)-1] & 0x0f
	v := binary.BigEndian.Uint32(sum[off:off+4]) & 0x7fffffff
	return fmt.Sprintf("%06d", v%1000000)
}

// totpValid: Code im Fenster von ±1 Schritt.
func totpValid(secret []byte, code string, now time.Time) bool {
	for _, d := range []time.Duration{0, -30 * time.Second, 30 * time.Second} {
		if hmac.Equal([]byte(TOTP(secret, now.Add(d))), []byte(code)) {
			return true
		}
	}
	return false
}

func pamModule() string {
	for _, g := range pamModuleGlobs {
		if m, _ := filepath.Glob(g); len(m) > 0 {
			return m[0]
		}
	}
	return ""
}

// PamLines: die beiden Zeilen für /etc/pam.d/sudo - der zweite Faktor gilt
// nur für das Terminal-Konto, alle anderen Konten bleiben unberührt.
func PamLines(user, usersFile string) string {
	return pamMarker + "\n" +
		"auth [success=1 default=ignore] pam_succeed_if.so quiet user notin " + user + "\n" +
		"auth required pam_oath.so usersfile=" + usersFile + " window=2 digits=6\n"
}

// PamInsert setzt die Zeilen hinter die Passwortabfrage (common-auth bzw.
// die letzte auth-Zeile). Vorhandene RIMPERIO-Zeilen werden ersetzt.
func PamInsert(content, lines string) (string, error) {
	base := PamRemove(content)
	rows := strings.Split(strings.TrimRight(base, "\n"), "\n")
	at := -1
	for i, r := range rows {
		t := strings.TrimSpace(r)
		if strings.HasPrefix(t, "@include common-auth") || strings.HasPrefix(t, "auth") {
			at = i
		}
	}
	if at < 0 {
		return "", errors.New("keine auth-Zeile in der PAM-Datei")
	}
	out := append([]string{}, rows[:at+1]...)
	out = append(out, strings.Split(strings.TrimRight(lines, "\n"), "\n")...)
	out = append(out, rows[at+1:]...)
	return strings.Join(out, "\n") + "\n", nil
}

// PamRemove nimmt die RIMPERIO-Zeilen heraus.
func PamRemove(content string) string {
	var out []string
	skip := 0
	for _, r := range strings.Split(content, "\n") {
		if strings.TrimSpace(r) == pamMarker {
			skip = 2
			continue
		}
		if skip > 0 && (strings.Contains(r, "pam_succeed_if.so") || strings.Contains(r, "pam_oath.so")) {
			skip--
			continue
		}
		skip = 0
		out = append(out, r)
	}
	return strings.Join(out, "\n")
}

func pamFiles() []string {
	var out []string
	for _, n := range []string{"sudo", "sudo-i"} {
		if fileExists(filepath.Join(pamDir, n)) {
			out = append(out, filepath.Join(pamDir, n))
		}
	}
	return out
}

func pamActive() bool {
	for _, f := range pamFiles() {
		raw, _ := os.ReadFile(f)
		if strings.Contains(string(raw), pamMarker) {
			return true
		}
	}
	return false
}

// oathSecret: der Schlüssel eines Kontos aus der users.oath (pam_oath
// schreibt nach jeder Anmeldung Zähler und Zeit dahinter).
func oathSecret(file, user string) ([]byte, bool) {
	raw, err := os.ReadFile(file)
	if err != nil {
		return nil, false
	}
	for _, line := range strings.Split(string(raw), "\n") {
		f := strings.Fields(line)
		if len(f) >= 4 && f[1] == user && strings.HasPrefix(f[0], "HOTP/T30") {
			s, err := hex.DecodeString(f[3])
			return s, err == nil
		}
	}
	return nil, false
}

func oathWithout(file, user string) string {
	raw, _ := os.ReadFile(file)
	var out []string
	for _, line := range strings.Split(string(raw), "\n") {
		f := strings.Fields(line)
		if line == "" || (len(f) >= 2 && f[1] == user) {
			continue
		}
		out = append(out, line)
	}
	if len(out) == 0 {
		return ""
	}
	return strings.Join(out, "\n") + "\n"
}

func totpState(h *Host) map[string]any {
	_, has := oathSecret(h.Cfg.oathFile(), h.Cfg.TerminalUser)
	return map[string]any{
		"module":  pamModule() != "",
		"enabled": has && pamActive(),
		"pending": fileExists(h.Cfg.totpPending()),
	}
}

func runTOTPSetup(ctx context.Context, h *Host, p Params) (any, error) {
	if problem, _ := TerminalUserProblem(ctx, h.Runner, h.Cfg.TerminalUser); problem != "" {
		return nil, errors.New(problem)
	}
	if pamModule() == "" {
		// Paket außerhalb der Sandbox installieren (wie die Paketpflege).
		unit := fmt.Sprintf("rimperio-pam-oath-%d", h.Now().Unix())
		res := h.Runner.Run(ctx, "/", "", systemdRunWaitArgs(unit, "/bin/sh", "-c",
			"command -v apt-get >/dev/null && { apt-get update -qq; apt-get install -y -qq libpam-oath; } || "+
				"{ command -v dnf >/dev/null && dnf install -y -q pam_oath; }")...)
		if pamModule() == "" {
			return nil, fmt.Errorf("pam_oath ist nicht installiert und ließ sich nicht installieren: %s", lastChars(res.Output()+res.Error, 300))
		}
	}
	secret := make([]byte, 20)
	if _, err := rand.Read(secret); err != nil {
		return nil, err
	}
	if err := writeFileAtomic(h.Cfg.totpPending(), []byte(h.Cfg.TerminalUser+" "+hex.EncodeToString(secret)+"\n"), 0o600); err != nil {
		return nil, err
	}
	host, _ := os.Hostname()
	b32 := strings.TrimRight(base32.StdEncoding.EncodeToString(secret), "=")
	label := url.PathEscape("RIMPERIO:" + h.Cfg.TerminalUser + "@" + host)
	uri := fmt.Sprintf("otpauth://totp/%s?secret=%s&issuer=RIMPERIO&algorithm=SHA1&digits=6&period=30", label, b32)
	return map[string]any{"uri": uri, "secret": b32, "user": h.Cfg.TerminalUser}, nil
}

func runTOTPConfirm(ctx context.Context, h *Host, p Params) (any, error) {
	raw, err := os.ReadFile(h.Cfg.totpPending())
	if err != nil {
		return nil, errors.New("Erst einen neuen Schlüssel anlegen (totp.setup)")
	}
	f := strings.Fields(string(raw))
	if len(f) != 2 || f[0] != h.Cfg.TerminalUser {
		_ = os.Remove(h.Cfg.totpPending())
		return nil, errors.New("Der angelegte Schlüssel gehört zu einem anderen Konto - bitte neu anlegen")
	}
	secret, err := hex.DecodeString(f[1])
	if err != nil {
		return nil, errors.New("Schlüssel unlesbar - bitte neu anlegen")
	}
	if !totpValid(secret, str(p, "code"), h.Now()) {
		return nil, errors.New("Der Code passt nicht (Uhrzeit des Telefons prüfen)")
	}
	if pamModule() == "" {
		return nil, errors.New("pam_oath fehlt")
	}
	files := pamFiles()
	if len(files) == 0 {
		return nil, errors.New("/etc/pam.d/sudo fehlt")
	}
	content := oathWithout(h.Cfg.oathFile(), h.Cfg.TerminalUser) +
		fmt.Sprintf("HOTP/T30/6\t%s\t-\t%s\n", h.Cfg.TerminalUser, f[1])
	if err := writeFileAtomic(h.Cfg.oathFile(), []byte(content), 0o600); err != nil {
		return nil, err
	}
	lines := PamLines(h.Cfg.TerminalUser, h.Cfg.oathFile())
	for _, pf := range files {
		raw, err := os.ReadFile(pf)
		if err != nil {
			return nil, err
		}
		next, err := PamInsert(string(raw), lines)
		if err != nil {
			return nil, fmt.Errorf("%s: %w", pf, err)
		}
		if err := writeFileAtomic(pf, []byte(next), 0o644); err != nil {
			return nil, fmt.Errorf("%s nicht schreibbar: %w", pf, err)
		}
	}
	_ = os.Remove(h.Cfg.totpPending())
	return map[string]any{"enabled": true, "user": h.Cfg.TerminalUser}, nil
}

func runTOTPDisable(ctx context.Context, h *Host, p Params) (any, error) {
	secret, ok := oathSecret(h.Cfg.oathFile(), h.Cfg.TerminalUser)
	if !ok {
		_ = os.Remove(h.Cfg.totpPending())
		return map[string]any{"enabled": false}, nil
	}
	if !totpValid(secret, str(p, "code"), h.Now()) {
		return nil, errors.New("Der Code passt nicht")
	}
	for _, pf := range pamFiles() {
		raw, err := os.ReadFile(pf)
		if err != nil {
			return nil, err
		}
		if err := writeFileAtomic(pf, []byte(PamRemove(string(raw))), 0o644); err != nil {
			return nil, err
		}
	}
	if err := writeFileAtomic(h.Cfg.oathFile(), []byte(oathWithout(h.Cfg.oathFile(), h.Cfg.TerminalUser)), 0o600); err != nil {
		return nil, err
	}
	return map[string]any{"enabled": false}, nil
}

// ------------------------------------------------- Einrichtung (Kommandozeile)

// SetupSSH richtet Zertifizierungsstelle, Principals und sshd ein. Als root,
// außerhalb der Sandbox (install-hostd.sh). Meldungen gehen an say.
func SetupSSH(ctx context.Context, cfg Config, r Runner, say func(string)) error {
	if _, err := os.Stat(sshdConfigDir); err != nil {
		if !r.Run(ctx, "/", "", "sshd", "-t").OK && !fileExists("/etc/ssh/sshd_config") {
			say("Kein SSH-Server (openssh-server) - das Terminal im Browser bleibt aus.")
			return nil
		}
		if err := os.MkdirAll(sshdConfigDir, 0o755); err != nil {
			return err
		}
	}
	m, err := sshdEffective(ctx, r)
	if err != nil {
		say("SSH: " + err.Error() + " - das Terminal im Browser bleibt aus.")
		return nil
	}
	if v := first(m, "trustedusercakeys"); v != "none" && v != "" && v != sshCAPub {
		say("SSH: TrustedUserCAKeys ist schon gesetzt (" + v + "). RIMPERIO ändert das nicht - das Terminal bleibt aus. Siehe docs/security/terminal.md.")
		return nil
	}
	if v := first(m, "authorizedprincipalsfile"); v != "none" && v != "" && v != sshPrincipals+"/%u" {
		say("SSH: AuthorizedPrincipalsFile ist schon gesetzt (" + v + ") - das Terminal bleibt aus.")
		return nil
	}
	var pub []byte
	if st, err := loadBaoState(cfg.baoFile()); err == nil && st.SSHCAPub != "" {
		// 4c: CA in OpenBao - kein Schlüssel auf dem Host.
		pub = []byte(st.SSHCAPub + "\n")
		_ = os.Remove(cfg.caKey())
		_ = os.Remove(cfg.caKey() + ".pub")
	} else {
		ca := cfg.caKey()
		if !fileExists(ca) {
			res := r.Run(ctx, "/", "", "ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "rimperio-terminal-ca", "-f", ca)
			if !res.OK {
				return fmt.Errorf("Zertifizierungsstelle nicht angelegt: %s", res.Output()+res.Error)
			}
			say("Zertifizierungsstelle für das Terminal angelegt.")
		}
		_ = os.Chmod(ca, 0o600)
		if pub, err = os.ReadFile(ca + ".pub"); err != nil {
			return err
		}
	}
	if err := writeFileAtomic(sshCAPub, pub, 0o644); err != nil {
		return err
	}
	if err := os.MkdirAll(sshPrincipals, 0o755); err != nil {
		return err
	}
	_ = os.Chmod(sshPrincipals, 0o755)
	entries, _ := os.ReadDir(sshPrincipals)
	for _, e := range entries {
		if e.Name() != cfg.TerminalUser {
			_ = os.Remove(filepath.Join(sshPrincipals, e.Name()))
		}
	}
	if cfg.TerminalUser != "" {
		if err := writeFileAtomic(filepath.Join(sshPrincipals, cfg.TerminalUser), []byte(TerminalPrincipal+"\n"), 0o644); err != nil {
			return err
		}
	}
	drop := filepath.Join(sshdConfigDir, sshDropIn)
	old, _ := os.ReadFile(drop)
	if string(old) != SSHDropIn() {
		if err := writeFileAtomic(drop, []byte(SSHDropIn()), 0o644); err != nil {
			return err
		}
		if res := r.Run(ctx, "/", "", "sshd", "-t"); !res.OK {
			if len(old) > 0 {
				_ = writeFileAtomic(drop, old, 0o644)
			} else {
				_ = os.Remove(drop)
			}
			return fmt.Errorf("sshd lehnt die Einstellung ab, zurückgenommen: %s", lastChars(res.Output(), 300))
		}
		reloadSSHD(ctx, r)
	}
	if m, err := sshdEffective(ctx, r); err == nil {
		if p := sshProblem(m); p != "" {
			say("SSH: " + p)
		}
	}
	if problem, _ := TerminalUserProblem(ctx, r, cfg.TerminalUser); problem != "" {
		say("Terminal: " + problem)
	} else {
		say("Terminal im Browser: Konto " + cfg.TerminalUser + ", root nur über sudo mit Passwort.")
	}
	return nil
}

// SetTerminalUser schreibt TERMINAL_USER in die Einstellungsdatei.
func SetTerminalUser(configFile, name string) error {
	if name != "" && !reTermUser.MatchString(name) {
		return errors.New("ungültiger Kontoname")
	}
	raw, err := os.ReadFile(configFile)
	if err != nil {
		return err
	}
	var out []string
	done := false
	for _, line := range strings.Split(strings.TrimRight(string(raw), "\n"), "\n") {
		if strings.HasPrefix(strings.TrimSpace(line), "TERMINAL_USER=") {
			if !done {
				out = append(out, "TERMINAL_USER="+name)
				done = true
			}
			continue
		}
		out = append(out, line)
	}
	if !done {
		out = append(out, "# Konto für das Terminal im Browser (SSH, sudo mit Passwort).", "TERMINAL_USER="+name)
	}
	// Im Ort schreiben: Besitzer und Rechte (root:rimperio-ops 0640) bleiben.
	f, err := os.OpenFile(configFile, os.O_WRONLY|os.O_TRUNC, 0)
	if err != nil {
		return err
	}
	if _, err := f.WriteString(strings.Join(out, "\n") + "\n"); err != nil {
		f.Close()
		return err
	}
	return f.Close()
}
