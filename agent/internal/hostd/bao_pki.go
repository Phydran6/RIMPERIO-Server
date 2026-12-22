// ---------------------------------------------------------------------------
// Datei:        bao_pki.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.22.01.00.00
//
// Beschreibung: Stufe 4c: Zertifizierungsstellen in OpenBao statt auf dem Host.
//
//               PKI (pki/): eine interne Wurzel (EC P-256, 10 Jahre). Daraus
//                 - rimperio-backend: Client-Zertifikat des Backends (24 h,
//                   holt das Backend selbst über seine AppRole),
//                 - rimperio-hostd: Server-Zertifikat des Host-Helfers
//                   (30 Tage, legt der root-Teil unter /etc/rimperio-hostd/tls
//                   ab und erneuert es zehn Tage vor Ablauf).
//               Der Socket spricht damit mTLS (server.go). Sobald das Backend
//               sich einmal per Zertifikat gemeldet hat, nimmt der Helfer das
//               alte Token nicht mehr an, und die Kopie für das Backend
//               verschwindet (tls.enforce).
//
//               SSH (ssh/): die CA des Terminals. Der private Schlüssel liegt
//               nur in OpenBao; terminal.cert lässt dort unterschreiben (Rolle
//               terminal: nur der Prinzipal rimperio-terminal, höchstens 10
//               Minuten, nur permit-pty und source-address). Der alte
//               Schlüssel auf dem Host wird gelöscht.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"fmt"
	"net/http"
	"os"
	"os/user"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

const (
	PKIMount  = "pki"
	SSHMount  = "ssh"
	BackendCN = "rimperio-backend"
	HostdCN   = "rimperio-hostd"
	// Rolle der SSH-CA für das Terminal.
	sshRole = "terminal"
	// Konto des Backends im Container (server/backend/entrypoint.sh).
	backendUID = 10020
)

// tlsRenewBefore: so lange vor Ablauf bekommt der Helfer ein neues Zertifikat.
var tlsRenewBefore = 10 * 24 * time.Hour

func (c Config) tlsDir() string      { return filepath.Join(filepath.Dir(c.TokenFile), "tls") }
func (c Config) tlsCA() string       { return filepath.Join(c.tlsDir(), "ca.pem") }
func (c Config) tlsCert() string     { return filepath.Join(c.tlsDir(), "server.pem") }
func (c Config) tlsKey() string      { return filepath.Join(c.tlsDir(), "server.key") }
func (c Config) tlsEnforced() string { return filepath.Join(c.tlsDir(), "enforced") }

// MTLSReady: gibt es Zertifikat und CA für den Socket?
func (c Config) MTLSReady() bool {
	return fileExists(c.tlsCA()) && fileExists(c.tlsCert()) && fileExists(c.tlsKey())
}

// MTLSEnforced: hat sich das Backend schon einmal per Zertifikat gemeldet?
// Dann gilt das Token nicht mehr.
func (c Config) MTLSEnforced() bool { return c.MTLSReady() && fileExists(c.tlsEnforced()) }

// ------------------------------------------------------------ Einrichtung

func baoHasMount(mounts map[string]any, name string) bool {
	return mapOf(mounts[name+"/"]) != nil || mapOf(mapOf(mounts["data"])[name+"/"]) != nil
}

// baoPKI richtet PKI und SSH-CA ein (idempotent).
func baoPKI(ctx context.Context, cfg Config, st *BaoState, say func(string)) error {
	b := newBao(cfg.BaoAddr, st.Token)
	mounts, err := b.do(ctx, http.MethodGet, "sys/mounts", nil, nil)
	if err != nil {
		return fmt.Errorf("PKI: %w", err)
	}
	if !baoHasMount(mounts, PKIMount) {
		if _, err := b.do(ctx, http.MethodPost, "sys/mounts/"+PKIMount, map[string]any{
			"type": "pki", "description": "RIMPERIO: interne Zertifikate (mTLS)",
			"config": map[string]any{"max_lease_ttl": "87600h"},
		}, nil); err != nil {
			return fmt.Errorf("PKI anlegen: %w", err)
		}
	}
	// Eine Wurzel nur anlegen, wenn sicher keine da ist - eine zweite würde
	// alle ausgestellten Zertifikate ungültig machen.
	issuers, err := b.do(ctx, http.MethodGet, PKIMount+"/issuers?list=true", nil, nil)
	var be *BaoError
	if err != nil && !(errors.As(err, &be) && be.Status == http.StatusNotFound) {
		return fmt.Errorf("PKI: %w", err)
	}
	if keys, _ := mapOf(issuers["data"])["keys"].([]any); len(keys) == 0 {
		if _, err := b.do(ctx, http.MethodPost, PKIMount+"/root/generate/internal", map[string]any{
			"common_name": "RIMPERIO intern (" + instanceName(cfg) + ")", "issuer_name": "rimperio",
			"ttl": "87600h", "key_type": "ec", "key_bits": 256,
		}, nil); err != nil {
			return fmt.Errorf("PKI-Wurzel: %w", err)
		}
		say("Interne Zertifizierungsstelle in OpenBao angelegt")
	}
	role := func(cn string, client bool, ttl, maxTTL string) map[string]any {
		return map[string]any{
			"allowed_domains": []string{cn}, "allow_bare_domains": true, "allow_subdomains": false,
			"allow_localhost": false, "allow_ip_sans": false, "allow_wildcard_certificates": false,
			"enforce_hostnames": true, "server_flag": !client, "client_flag": client,
			"key_type": "ec", "key_bits": 256, "ttl": ttl, "max_ttl": maxTTL, "no_store": true,
		}
	}
	for name, body := range map[string]map[string]any{
		BackendCN: role(BackendCN, true, "24h", "72h"),
		HostdCN:   role(HostdCN, false, "720h", "1440h"),
	} {
		if _, err := b.do(ctx, http.MethodPost, PKIMount+"/roles/"+name, body, nil); err != nil {
			return fmt.Errorf("PKI-Rolle %s: %w", name, err)
		}
	}

	if !baoHasMount(mounts, SSHMount) {
		if _, err := b.do(ctx, http.MethodPost, "sys/mounts/"+SSHMount, map[string]any{
			"type": "ssh", "description": "RIMPERIO: SSH-CA des Terminals",
		}, nil); err != nil {
			return fmt.Errorf("SSH-CA anlegen: %w", err)
		}
	}
	pub := ""
	if out, err := b.do(ctx, http.MethodGet, SSHMount+"/config/ca", nil, nil); err == nil {
		pub, _ = mapOf(out["data"])["public_key"].(string)
	}
	if strings.TrimSpace(pub) == "" {
		out, err := b.do(ctx, http.MethodPost, SSHMount+"/config/ca", map[string]any{
			"generate_signing_key": true, "key_type": "ssh-ed25519",
		}, nil)
		if err != nil {
			return fmt.Errorf("SSH-CA: %w", err)
		}
		pub, _ = mapOf(out["data"])["public_key"].(string)
		say("SSH-CA des Terminals in OpenBao angelegt")
	}
	if _, err := b.do(ctx, http.MethodPost, SSHMount+"/roles/"+sshRole, SSHRole(), nil); err != nil {
		return fmt.Errorf("SSH-Rolle: %w", err)
	}
	pub = strings.TrimSpace(pub)
	if !reSSHKey.MatchString(pub) {
		return errors.New("SSH-CA: OpenBao liefert keinen ed25519-Schlüssel")
	}
	st.PKI, st.SSHCAPub = true, pub
	return saveBaoState(cfg.baoFile(), st)
}

// SSHRole: Rolle der SSH-CA (nur der Prinzipal des Terminals, kurz gültig).
func SSHRole() map[string]any {
	return map[string]any{
		"key_type": "ca", "allow_user_certificates": true, "allow_host_certificates": false,
		"allowed_users": TerminalPrincipal, "default_user": TerminalPrincipal,
		"ttl": strconv.Itoa(certMinutes) + "m", "max_ttl": "10m", "not_before_duration": "60s",
		"allowed_extensions": "permit-pty", "default_extensions": map[string]string{"permit-pty": ""},
		"allowed_critical_options": "source-address", "allow_user_key_ids": true,
		"allowed_user_key_lengths": map[string][]int{"ed25519": {0}},
	}
}

func instanceName(cfg Config) string {
	if cfg.Instance != "" {
		return cfg.Instance
	}
	return "Server"
}

// ------------------------------------------------- Zertifikat des Helfers

// certExpiry: Ablauf des ersten Zertifikats in der Datei.
func certExpiry(path string) (time.Time, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return time.Time{}, err
	}
	blk, _ := pem.Decode(raw)
	if blk == nil {
		return time.Time{}, errors.New("kein Zertifikat")
	}
	c, err := x509.ParseCertificate(blk.Bytes)
	if err != nil {
		return time.Time{}, err
	}
	return c.NotAfter, nil
}

// tlsEnsure: Server-Zertifikat für den Socket ausstellen, wenn es fehlt,
// bald abläuft oder nicht zur CA in OpenBao passt.
func tlsEnsure(ctx context.Context, cfg Config, st *BaoState, force bool, say func(string)) error {
	if !st.PKI {
		return nil
	}
	b := newBao(cfg.BaoAddr, st.Token)
	caOut, err := b.do(ctx, http.MethodGet, PKIMount+"/cert/ca", nil, nil)
	if err != nil {
		return fmt.Errorf("CA lesen: %w", err)
	}
	caPEM, _ := mapOf(caOut["data"])["certificate"].(string)
	if strings.TrimSpace(caPEM) == "" {
		return errors.New("OpenBao liefert keine CA")
	}
	if !force && cfg.MTLSReady() {
		old, _ := os.ReadFile(cfg.tlsCA())
		if until, err := certExpiry(cfg.tlsCert()); err == nil && time.Until(until) > tlsRenewBefore &&
			strings.TrimSpace(string(old)) == strings.TrimSpace(caPEM) {
			return nil
		}
	}
	out, err := b.do(ctx, http.MethodPost, PKIMount+"/issue/"+HostdCN, map[string]any{
		"common_name": HostdCN, "ttl": "720h",
	}, nil)
	if err != nil {
		return fmt.Errorf("Zertifikat des Host-Helfers: %w", err)
	}
	d := mapOf(out["data"])
	cert, _ := d["certificate"].(string)
	key, _ := d["private_key"].(string)
	if cert == "" || key == "" {
		return errors.New("OpenBao hat kein Zertifikat geliefert")
	}
	gid := -1
	if g, err := user.LookupGroup(ServiceUser); err == nil {
		gid, _ = strconv.Atoi(g.Gid)
	}
	dir := cfg.tlsDir()
	if err := os.MkdirAll(dir, 0o750); err != nil {
		return err
	}
	_ = os.Chmod(dir, 0o750)
	if gid >= 0 {
		_ = os.Chown(dir, 0, gid)
	}
	// Schlüssel zuerst, CA zuletzt: MTLSReady() gilt erst, wenn alles da ist.
	for _, f := range []struct {
		path, content string
	}{{cfg.tlsKey(), key}, {cfg.tlsCert(), cert}, {cfg.tlsCA(), caPEM}} {
		if err := writeFileAtomic(f.path, []byte(strings.TrimSpace(f.content)+"\n"), 0o640); err != nil {
			return err
		}
		if gid >= 0 {
			_ = os.Chown(f.path, 0, gid)
		}
	}
	say("Zertifikat des Host-Helfers aus OpenBao (30 Tage)")
	return nil
}

// ------------------------------------------------------------------ SSH

// sshAdoptBao: das Terminal vertraut nur noch der CA in OpenBao; der alte
// Schlüssel auf dem Host verschwindet.
func sshAdoptBao(cfg Config, st *BaoState, say func(string)) {
	if st.SSHCAPub == "" || !fileExists(sshCAPub) {
		return
	}
	old, _ := os.ReadFile(sshCAPub)
	if strings.TrimSpace(string(old)) != st.SSHCAPub {
		if err := writeFileAtomic(sshCAPub, []byte(st.SSHCAPub+"\n"), 0o644); err != nil {
			say("SSH-CA nicht übernommen: " + err.Error())
			return
		}
		say("Terminal: SSH vertraut jetzt der CA in OpenBao")
	}
	for _, p := range []string{cfg.caKey(), cfg.caKey() + ".pub"} {
		if fileExists(p) {
			_ = os.Remove(p)
			say("Alter CA-Schlüssel des Terminals auf dem Host gelöscht")
		}
	}
}

// baoSignSSH: OpenBao unterschreibt den Schlüssel des Terminals.
func baoSignSSH(ctx context.Context, cfg Config, pub, keyID string, sources []string) (string, error) {
	st, err := BaoEnsure(ctx, cfg, nil)
	if err != nil {
		return "", err
	}
	body := map[string]any{
		"public_key": pub, "valid_principals": TerminalPrincipal, "cert_type": "user",
		"key_id": keyID, "ttl": strconv.Itoa(certMinutes) + "m",
		"extensions": map[string]string{"permit-pty": ""},
	}
	if len(sources) > 0 {
		body["critical_options"] = map[string]string{"source-address": strings.Join(sources, ",")}
	}
	out, err := newBao(cfg.BaoAddr, st.Token).do(ctx, http.MethodPost, SSHMount+"/sign/"+sshRole, body, nil)
	if err != nil {
		return "", fmt.Errorf("OpenBao unterschreibt nicht: %w", err)
	}
	signed, _ := mapOf(out["data"])["signed_key"].(string)
	if !strings.HasPrefix(signed, "ssh-ed25519-cert-v01@openssh.com ") {
		return "", errors.New("OpenBao hat kein SSH-Zertifikat geliefert")
	}
	return strings.TrimSpace(signed), nil
}

// sshFromBao: vertraut sshd der CA in OpenBao? Entscheidend ist, was in
// TrustedUserCAKeys steht - nicht, ob OpenBao eine CA hat: solange die Datei
// (noch) den alten Schlüssel nennt, unterschreibt der Host selbst. Der
// Dienst kann /etc/ssh nicht schreiben (ProtectSystem); umgestellt wird
// durch bao-setup bzw. ssh-setup (Installer, Update).
func sshFromBao(cfg Config) bool {
	st, err := loadBaoState(cfg.baoFile())
	if err != nil || st == nil || st.SSHCAPub == "" {
		return false
	}
	cur, err := os.ReadFile(sshCAPub)
	return err == nil && strings.TrimSpace(string(cur)) == st.SSHCAPub
}

// ---------------------------------------------------- Token zurückziehen

// mtlsEnforce: das Backend spricht mTLS - das Token gilt nicht mehr, die
// Kopie für das Backend wird gelöscht.
func mtlsEnforce(cfg Config) error {
	if !cfg.MTLSReady() {
		return errors.New("mTLS ist nicht eingerichtet")
	}
	if !fileExists(cfg.tlsEnforced()) {
		if err := writeFileAtomic(cfg.tlsEnforced(), []byte(time.Now().UTC().Format(time.RFC3339)+"\n"), 0o640); err != nil {
			return err
		}
		if g, err := user.LookupGroup(ServiceUser); err == nil {
			if gid, err := strconv.Atoi(g.Gid); err == nil {
				_ = os.Chown(cfg.tlsEnforced(), 0, gid)
			}
		}
	}
	if p := cfg.Path("secrets/hostd_token"); fileExists(p) {
		return os.Remove(p)
	}
	return nil
}

// MTLSReset: Token wieder annehmen (Rückfall auf einen Stand vor 0.54, der
// kein mTLS kennt) und die Kopie für das Backend neu anlegen.
func MTLSReset(cfg Config) error {
	_ = os.Remove(cfg.tlsEnforced())
	token, err := cfg.ReadToken()
	if err != nil {
		return err
	}
	base := UsernsBase()
	dir := cfg.Path("secrets")
	if err := os.MkdirAll(dir, 0o710); err != nil {
		return err
	}
	p := filepath.Join(dir, "hostd_token")
	if err := writeFileAtomic(p, []byte(token+"\n"), 0o640); err != nil {
		return err
	}
	return os.Chown(p, base, base+backendUID)
}

func init() {
	// Vom Dienst selbst gerufen (nie über den Socket): erste Anfrage mit
	// Zertifikat bzw. Zertifikat läuft bald ab.
	Actions["tls.enforce"] = Action{Privileged: true, Internal: true, Timeout: 10 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) { return nil, mtlsEnforce(h.Cfg) }}
	Actions["tls.renew"] = Action{Privileged: true, Internal: true, Timeout: 60 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			st, err := BaoEnsure(ctx, h.Cfg, nil)
			if err != nil {
				return nil, err
			}
			return nil, tlsEnsure(ctx, h.Cfg, st, false, func(string) {})
		}}
}
