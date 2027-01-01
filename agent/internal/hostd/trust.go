// ---------------------------------------------------------------------------
// Datei:        trust.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2027.01.01.20.00.00
//
// Beschreibung: Unterschriebene Releases. Der Helfer sagt dem Backend, ob
//               dieser Host nur unterschriebene Releases annimmt und welche
//               Prüfsummen zum installierten Stand gehören, und er prüft eine
//               Unterschrift (für die Handy-App RIMPERIO-MDM). Schlüssel
//               hinterlegen oder die Pflicht abschalten kann er bewusst NICHT -
//               das geht nur als root auf dem Host (rimperio-trust.sh).
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"os"
	"path/filepath"
	"regexp"
	"strings"
)

const signID = "rimperio-release"

var reVersion = regexp.MustCompile(`^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$`)

func str2(v any) string {
	s, _ := v.(string)
	return s
}

func (h *Host) signersFile() string { return filepath.Join(h.Cfg.TrustDir, "allowed_signers") }

// signingInfo: gilt die Pflicht, mit welchen Schlüsseln, und das geprüfte
// Manifest des installierten Standes (von rimperio-update.sh abgelegt).
func (h *Host) signingInfo(ctx context.Context, version string) map[string]any {
	out := map[string]any{"enforced": false}
	raw, err := os.ReadFile(h.signersFile())
	_, pkErr := os.Stat(passkeyFile(h.Cfg.TrustDir))
	// Nur "gibt es nicht" heißt aus. Unlesbar heißt: Pflicht gilt.
	if os.IsNotExist(err) && os.IsNotExist(pkErr) {
		return out
	}
	out["enforced"] = true
	passkeys := []map[string]any{}
	if list, err := LoadPasskeys(h.Cfg.TrustDir); err == nil {
		for _, k := range list {
			passkeys = append(passkeys, map[string]any{"id": k.ID, "name": k.Name, "rp": k.RP, "origin": k.Origin,
				"fingerprint": k.Fingerprint()})
		}
	}
	out["passkeys"] = passkeys
	if len(passkeys) > 0 && h.Privileged != nil {
		// Die Freigaben liegen im Ordner von root.
		if res, err := h.Privileged(ctx, "release.approvals", Params{}); err == nil {
			if m, ok := res.(map[string]any); ok {
				out["approvals"] = m["approvals"]
				// Auch der installierte Stand lässt sich freigeben, ohne neues Update.
				list, _ := m["approvals"].([]any)
				for _, e := range list {
					if a, ok := e.(map[string]any); ok && str2(a["product"]) == "rimperio-server" && str2(a["version"]) == version {
						out["manifest"] = str2(a["manifest"])
					}
				}
			}
		}
	}
	keys := []string{}
	for _, line := range strings.Split(string(raw), "\n") {
		f := strings.Fields(line)
		if len(f) < 4 || f[0] != signID {
			continue
		}
		blob, err := base64.StdEncoding.DecodeString(f[3])
		if err != nil {
			continue
		}
		sum := sha256.Sum256(blob)
		keys = append(keys, "SHA256:"+base64.RawStdEncoding.EncodeToString(sum[:]))
	}
	out["keys"] = keys
	if reVersion.MatchString(version) {
		if m, err := os.ReadFile(filepath.Join(h.Cfg.TrustDir, "manifests", version+".txt")); err == nil && len(m) <= 64<<10 {
			out["manifest"] = string(m)
		}
	}
	return out
}

// runReleaseVerify prüft eine Unterschrift gegen die Schlüssel dieses Hosts.
func runReleaseVerify(ctx context.Context, h *Host, p Params) (any, error) {
	tmp, err := os.CreateTemp("", "rimperio-sig-*")
	if err != nil {
		return nil, err
	}
	defer os.Remove(tmp.Name())
	_, err = tmp.WriteString(str(p, "signature"))
	if cerr := tmp.Close(); err == nil {
		err = cerr
	}
	if err != nil {
		return nil, err
	}
	r := h.Runner.Run(ctx, "/", str(p, "manifest"), "ssh-keygen", "-Y", "verify",
		"-f", h.signersFile(), "-I", signID, "-n", signID, "-s", tmp.Name())
	return map[string]any{"valid": r.OK}, nil
}
