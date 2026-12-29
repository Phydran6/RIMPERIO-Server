// ---------------------------------------------------------------------------
// Datei:        trust.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.29.12.00.00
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
func (h *Host) signingInfo(version string) map[string]any {
	out := map[string]any{"enforced": false}
	raw, err := os.ReadFile(h.signersFile())
	if err != nil {
		// Nur "gibt es nicht" heißt aus. Unlesbar heißt: Pflicht gilt.
		out["enforced"] = !os.IsNotExist(err)
		return out
	}
	out["enforced"] = true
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
