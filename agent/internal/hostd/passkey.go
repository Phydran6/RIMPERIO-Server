// ---------------------------------------------------------------------------
// Datei:        passkey.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2027.01.01.20.00.00
//
// Beschreibung: Freigabe eines Releases mit einem Passkey (WebAuthn) - die
//               zweite Art der Unterschrift neben rimperio-sign.sh.
//
//               Die Aufgabe (Challenge), die der Passkey unterschreibt, ist die
//               Prüfsumme des Manifests. Damit gilt eine Freigabe für genau
//               diesen Commit und diese Dateien und für nichts sonst. Geprüft
//               wird hier auf dem Host, nicht im Backend: beim Ablegen und noch
//               einmal, bevor rimperio-update.sh etwas einspielt.
//
//               Welche Passkeys gelten, steht in
//               /etc/rimperio-release/passkeys.json. Eintragen kann sie nur
//               root auf der Konsole (rimperio-trust.sh passkey), nie das
//               Backend. Freigaben liegen im Arbeitsordner des Helfers; sie
//               brauchen keinen Schutz, weil jede für sich geprüft wird.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/sha256"
	"crypto/x509"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
)

// Passkey: ein für Freigaben zugelassener öffentlicher Schlüssel.
type Passkey struct {
	ID     string `json:"id"`     // Credential-ID, base64url
	Key    string `json:"key"`    // SubjectPublicKeyInfo (P-256), base64url
	RP     string `json:"rp"`     // Domäne
	Origin string `json:"origin"` // https://domäne[:port]
	Name   string `json:"name"`
}

// Approval: Manifest und die Antwort des Passkeys darauf.
type Approval struct {
	Manifest          string `json:"manifest"`
	ID                string `json:"id"`
	ClientDataJSON    string `json:"client_data"`
	AuthenticatorData string `json:"authenticator_data"`
	Signature         string `json:"signature"`
}

const (
	approvalPrefix = "rimperio-release-approval-1\n"
	maxApprovals   = 20
)

var (
	b64u          = base64.RawURLEncoding
	reRP          = regexp.MustCompile(`^[a-z0-9]([a-z0-9.-]{0,250}[a-z0-9])?$`)
	rePasskeyName = regexp.MustCompile(`[^\p{L}\p{N} ._@()-]`)
	products      = map[string]bool{"rimperio-server": true, "rimperio-mdm": true}
)

// Fingerprint: dieselbe Anzeige in der Oberfläche und auf der Konsole.
func (k Passkey) Fingerprint() string {
	raw, _ := b64u.DecodeString(k.Key)
	sum := sha256.Sum256(raw)
	return "SHA256:" + base64.RawStdEncoding.EncodeToString(sum[:])
}

func (k Passkey) publicKey() (*ecdsa.PublicKey, error) {
	raw, err := b64u.DecodeString(k.Key)
	if err != nil {
		return nil, errors.New("Schlüssel unlesbar")
	}
	pub, err := x509.ParsePKIXPublicKey(raw)
	if err != nil {
		return nil, errors.New("Schlüssel unlesbar")
	}
	ec, ok := pub.(*ecdsa.PublicKey)
	if !ok || ec.Curve != elliptic.P256() {
		return nil, errors.New("nur Passkeys mit ES256 (P-256)")
	}
	return ec, nil
}

func (k Passkey) check() error {
	if _, err := k.publicKey(); err != nil {
		return err
	}
	if id, err := b64u.DecodeString(k.ID); err != nil || len(id) < 16 || len(id) > 1023 {
		return errors.New("Kennung des Passkeys unlesbar")
	}
	u, err := url.Parse(k.Origin)
	if err != nil || u.Scheme != "https" || u.Host == "" || k.Origin != "https://"+u.Host {
		return errors.New("Adresse muss https://… sein")
	}
	if host := u.Hostname(); !reRP.MatchString(k.RP) || (host != k.RP && !strings.HasSuffix(host, "."+k.RP)) {
		return errors.New("Domäne passt nicht zur Adresse")
	}
	return nil
}

// ParsePasskeyCode liest die Zeile aus der Oberfläche (base64url von JSON).
func ParsePasskeyCode(code string) (Passkey, error) {
	var k Passkey
	raw, err := b64u.DecodeString(strings.TrimSpace(code))
	if err != nil || len(raw) > 8<<10 || json.Unmarshal(raw, &k) != nil {
		return k, errors.New("der Code ist unlesbar - bitte vollständig kopieren")
	}
	k.Name = strings.TrimSpace(rePasskeyName.ReplaceAllString(k.Name, ""))
	if r := []rune(k.Name); len(r) > 60 {
		k.Name = string(r[:60])
	}
	return k, k.check()
}

func passkeyFile(trustDir string) string { return filepath.Join(trustDir, "passkeys.json") }

// LoadPasskeys: fehlt die Datei, gibt es keine. Unlesbar ist ein Fehler.
func LoadPasskeys(trustDir string) ([]Passkey, error) {
	raw, err := os.ReadFile(passkeyFile(trustDir))
	if os.IsNotExist(err) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	var keys []Passkey
	if err := json.Unmarshal(raw, &keys); err != nil {
		return nil, fmt.Errorf("%s: %w", passkeyFile(trustDir), err)
	}
	return keys, nil
}

// SavePasskeys schreibt die Liste (nur root, über rimperio-trust.sh).
func SavePasskeys(trustDir string, keys []Passkey) error {
	if err := os.MkdirAll(trustDir, 0o755); err != nil {
		return err
	}
	raw, err := json.MarshalIndent(keys, "", "  ")
	if err != nil {
		return err
	}
	tmp := passkeyFile(trustDir) + ".new"
	if err := os.WriteFile(tmp, append(raw, '\n'), 0o644); err != nil {
		return err
	}
	return os.Rename(tmp, passkeyFile(trustDir))
}

// ApprovalChallenge: was der Passkey unterschreibt.
func ApprovalChallenge(manifest string) string {
	sum := sha256.Sum256([]byte(approvalPrefix + manifest))
	return b64u.EncodeToString(sum[:])
}

// VerifyApproval: hat einer der Passkeys genau dieses Manifest freigegeben?
func VerifyApproval(a Approval, keys []Passkey) error {
	var key *Passkey
	for i := range keys {
		if keys[i].ID == a.ID {
			key = &keys[i]
		}
	}
	if key == nil {
		return errors.New("dieser Passkey ist auf dem Server nicht hinterlegt")
	}
	if err := key.check(); err != nil {
		return err
	}
	pub, err := key.publicKey()
	if err != nil {
		return err
	}
	client, err1 := b64u.DecodeString(a.ClientDataJSON)
	auth, err2 := b64u.DecodeString(a.AuthenticatorData)
	sig, err3 := b64u.DecodeString(a.Signature)
	if err1 != nil || err2 != nil || err3 != nil {
		return errors.New("die Freigabe ist unlesbar")
	}
	var c struct {
		Type        string `json:"type"`
		Challenge   string `json:"challenge"`
		Origin      string `json:"origin"`
		CrossOrigin bool   `json:"crossOrigin"`
	}
	if json.Unmarshal(client, &c) != nil || c.Type != "webauthn.get" {
		return errors.New("das ist keine Passkey-Freigabe")
	}
	if c.Challenge != ApprovalChallenge(a.Manifest) {
		return errors.New("die Freigabe gehört zu einem anderen Release")
	}
	if c.Origin != key.Origin || c.CrossOrigin {
		return errors.New("die Freigabe kommt von einer anderen Adresse")
	}
	rp := sha256.Sum256([]byte(key.RP))
	if len(auth) < 37 || string(auth[:32]) != string(rp[:]) {
		return errors.New("die Freigabe gehört zu einer anderen Domäne")
	}
	// Bit 0: jemand war da. Bit 2: Fingerabdruck, Gesicht, PIN oder Passwort geprüft.
	if auth[32]&0x05 != 0x05 {
		return errors.New("der Passkey hat die Person nicht geprüft (Fingerabdruck, Gesicht, PIN)")
	}
	ch := sha256.Sum256(client)
	digest := sha256.Sum256(append(append([]byte{}, auth...), ch[:]...))
	if !ecdsa.VerifyASN1(pub, digest[:], sig) {
		return errors.New("die Unterschrift des Passkeys stimmt nicht")
	}
	return nil
}

// manifestHead: Produkt und Version. Jede Angabe muss genau einmal dastehen.
func manifestHead(text string) (product, version string, err error) {
	got := map[string]string{}
	for _, line := range strings.Split(text, "\n") {
		k, v, _ := strings.Cut(line, " ")
		if k == "file" || k == "" {
			continue
		}
		if _, dup := got[k]; dup {
			return "", "", errors.New("das Manifest ist doppeldeutig")
		}
		got[k] = v
	}
	if got["rimperio-release"] != "1" || !products[got["product"]] || !reVersion.MatchString(got["version"]) {
		return "", "", errors.New("das Manifest ist unlesbar")
	}
	return got["product"], got["version"], nil
}

func approvalDir(stateDir string) string { return filepath.Join(stateDir, "approvals") }

// LoadApproval liest und prüft die Freigabe; geliefert wird ihr Manifest.
func LoadApproval(cfg Config, product, version string) (string, error) {
	if !products[product] || !reVersion.MatchString(version) {
		return "", errors.New("ungültige Angabe")
	}
	keys, err := LoadPasskeys(cfg.TrustDir)
	if err != nil {
		return "", err
	}
	raw, err := os.ReadFile(filepath.Join(approvalDir(cfg.StateDir), product+"-"+version+".json"))
	if err != nil {
		return "", errors.New("nicht freigegeben")
	}
	var a Approval
	if err := json.Unmarshal(raw, &a); err != nil {
		return "", errors.New("die Freigabe ist unlesbar")
	}
	if p, v, err := manifestHead(a.Manifest); err != nil || p != product || v != version {
		return "", errors.New("die Freigabe gehört zu einem anderen Release")
	}
	return a.Manifest, VerifyApproval(a, keys)
}

// runReleaseApprove legt eine gültige Freigabe ab (root-Teil).
func runReleaseApprove(ctx context.Context, h *Host, p Params) (any, error) {
	a := Approval{Manifest: str(p, "manifest"), ID: str(p, "id"), ClientDataJSON: str(p, "client_data"),
		AuthenticatorData: str(p, "authenticator_data"), Signature: str(p, "signature")}
	product, version, err := manifestHead(a.Manifest)
	if err != nil {
		return nil, err
	}
	keys, err := LoadPasskeys(h.Cfg.TrustDir)
	if err != nil {
		return nil, err
	}
	if err := VerifyApproval(a, keys); err != nil {
		return nil, err
	}
	dir := approvalDir(h.Cfg.StateDir)
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	raw, err := json.Marshal(a)
	if err != nil {
		return nil, err
	}
	dst := filepath.Join(dir, product+"-"+version+".json")
	if err := os.WriteFile(dst+".new", raw, 0o600); err != nil {
		return nil, err
	}
	if err := os.Rename(dst+".new", dst); err != nil {
		return nil, err
	}
	return map[string]any{"product": product, "version": version}, nil
}

// runReleaseApprovals: die gültigen Freigaben mit Manifest, neueste zuerst.
func runReleaseApprovals(ctx context.Context, h *Host, p Params) (any, error) {
	files, _ := filepath.Glob(filepath.Join(approvalDir(h.Cfg.StateDir), "*.json"))
	age := func(f string) int64 {
		if st, err := os.Stat(f); err == nil {
			return st.ModTime().UnixNano()
		}
		return 0
	}
	sort.Slice(files, func(i, j int) bool { return age(files[i]) > age(files[j]) })
	out := []any{}
	for _, f := range files {
		name := strings.TrimSuffix(filepath.Base(f), ".json")
		for product := range products {
			version, ok := strings.CutPrefix(name, product+"-")
			if !ok || len(out) >= maxApprovals {
				continue
			}
			if m, err := LoadApproval(h.Cfg, product, version); err == nil {
				out = append(out, map[string]any{"product": product, "version": version, "manifest": m})
			}
		}
	}
	return map[string]any{"approvals": out}, nil
}
