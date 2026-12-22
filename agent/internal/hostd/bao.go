// ---------------------------------------------------------------------------
// Datei:        bao.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.23.11.00.00
//
// Beschreibung: OpenBao des Stacks einrichten, entsperren und dem Backend
//               einen Zugang geben - ohne dass irgendwo ein Passwort oder
//               Token für das Backend liegt.
//
//               Der root-Teil spricht OpenBao über Loopback an (BAO_ADDR,
//               Standard http://127.0.0.1:18200 - der Container veröffentlicht
//               seinen Port nur dort). Beim ersten Mal:
//
//                 1. sys/init (1 Teil; ab 0.59 teilt bao_recovery.go ihn
//                    in Host- und Wiederherstellungsteile, bao_seal.go legt
//                    ihn mit systemd-creds/TPM verschlüsselt ab),
//                 2. entsperren,
//                 3. einrichten: KV v2 unter rimperio/, AppRole "backend"
//                    mit Policy rimperio-backend, eigenes Token für den
//                    Host-Helfer (Policy rimperio-hostd),
//                 4. das Root-Token widerrufen.
//
//               Entsperrschlüssel und Host-Helfer-Token liegen nur in
//               /etc/rimperio-hostd/openbao.json (root, 0600) - außerhalb
//               jedes Containers.
//
//               bao.login: entsperrt bei Bedarf (nach jedem Neustart des
//               Containers ist OpenBao versiegelt) und gibt dem Backend eine
//               verpackte, einmal verwendbare secret_id (120 s). Das Backend
//               packt sie aus und meldet sich per AppRole an; sein Token lebt
//               nur im Speicher.
//
//               Stufe 2 (4b): Datenbank-Engine und kurzlebige Datenbank-Konten
//               (bao_db.go); bao.db stellt um (losgelöster Lauf von bao-setup).
//               Stufe 3 (4c): PKI für mTLS zum Socket und SSH-CA des
//               Terminals (bao_pki.go). 4d-2: im Cluster nie neu
//               initialisieren, nur mit Freigabe entsperren (bao_cluster.go).
// ---------------------------------------------------------------------------

package hostd

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

// BaoSetupLevel: Stand der Einrichtung. Höher = bei bao.login nachziehen.
const BaoSetupLevel = 5

// BaoMount: KV v2 des Backends.
const BaoMount = "rimperio"

// BaoRole: AppRole des Backends.
const BaoRole = "backend"

// Policy des Backends: nur seine Geheimnisse (KV) lesen und schreiben.
const baoBackendPolicy = `# RIMPERIO-Backend (rimperio-hostd legt das an)
path "rimperio/data/*"     { capabilities = ["create", "read", "update", "delete"] }
path "rimperio/metadata/*" { capabilities = ["read", "list", "delete"] }
path "database/creds/backend" { capabilities = ["read"] }
path "database/creds/syslog"  { capabilities = ["read"] }
path "sys/leases/renew"       { capabilities = ["update"] }
path "sys/leases/revoke"      { capabilities = ["update"] }
path "pki/issue/rimperio-backend" { capabilities = ["update"] }
`

// Policy des Host-Helfers: einrichten und warten, aber keine Geheimnisse
// des Backends lesen (rimperio/data ist ausdrücklich verboten).
const baoHostdPolicy = `# rimperio-hostd (Einrichtung und Wartung)
path "sys/mounts"              { capabilities = ["read", "list"] }
path "sys/mounts/*"            { capabilities = ["create", "read", "update", "delete", "sudo"] }
path "sys/auth"                { capabilities = ["read", "list", "sudo"] }
path "sys/auth/*"              { capabilities = ["create", "read", "update", "delete", "sudo"] }
path "sys/policies/acl/*"      { capabilities = ["create", "read", "update", "delete", "list"] }
path "sys/storage/raft/*"      { capabilities = ["create", "read", "update", "sudo"] }
# Cluster (4d-2): abgeben und beim Abschotten versiegeln.
path "sys/step-down"           { capabilities = ["update", "sudo"] }
path "sys/seal"                { capabilities = ["update", "sudo"] }
# 5a: Wiederherstellungsschlüssel (Teile neu erzeugen, mit Prüfschritt).
path "sys/rotate/root/*"       { capabilities = ["create", "read", "update", "delete"] }
path "auth/approle/role/*"     { capabilities = ["create", "read", "update", "delete", "list"] }
path "auth/token/lookup-self"  { capabilities = ["read"] }
path "auth/token/renew-self"   { capabilities = ["update"] }
path "database/config/*"       { capabilities = ["create", "read", "update"] }
path "database/roles/*"        { capabilities = ["create", "read", "update", "delete", "list"] }
path "database/rotate-root/*"  { capabilities = ["update"] }
path "pki/issuers"              { capabilities = ["list"] }
path "pki/root/generate/internal" { capabilities = ["update"] }
path "pki/roles/*"              { capabilities = ["create", "read", "update"] }
path "pki/cert/ca"              { capabilities = ["read"] }
path "pki/issue/rimperio-hostd" { capabilities = ["update"] }
path "ssh/config/ca"            { capabilities = ["create", "read", "update"] }
path "ssh/roles/*"              { capabilities = ["create", "read", "update"] }
path "ssh/sign/terminal"        { capabilities = ["update"] }
path "rimperio/data/*"         { capabilities = ["deny"] }
path "rimperio/metadata/*"     { capabilities = ["deny"] }
# Nur: liegt das JWT-Geheimnis schon in OpenBao? (Metadaten, kein Inhalt)
path "rimperio/metadata/config/jwt" { capabilities = ["read"] }
`

// BaoState: was der Host über OpenBao weiß (openbao.json).
type BaoState struct {
	Keys    []string `json:"unseal_keys_b64,omitempty"`
	Token   string   `json:"token,omitempty"`
	Root    bool     `json:"token_is_root,omitempty"`
	Created string   `json:"created"`
	Setup   int      `json:"setup"`
	// DB: "dynamic", sobald Backend und Syslog kurzlebige Konten nutzen.
	DB      string `json:"db,omitempty"`
	DBSince string `json:"db_since,omitempty"`
	// 4c: interne PKI (mTLS zum Socket) und SSH-CA des Terminals in OpenBao.
	PKI      bool   `json:"pki,omitempty"`
	SSHCAPub string `json:"ssh_ca_pub,omitempty"`
	// 5a: Schlüssel und Token verschlüsselt (bao_seal.go), Wiederherstellungs-
	// schlüssel (bao_recovery.go). Pending: neue Teile eines Schlüsselwechsels,
	// der noch nicht bestätigt ist.
	Pending    []string     `json:"pending_keys,omitempty"`
	Store      string       `json:"store,omitempty"`
	PCRs       string       `json:"tpm2_pcrs,omitempty"`
	KeyID      string       `json:"key_id,omitempty"`
	StoreError string       `json:"store_error,omitempty"`
	Recovery   *BaoRecovery `json:"recovery,omitempty"`
	// 5c: nach dem Zurückspielen eines Snapshots - die Datenbank-Engine kennt
	// das Verwaltungskonto des alten Servers; beim nächsten Einrichten neu.
	DBReset bool `json:"db_reset,omitempty"`

	keysErr error // Teile des Hosts nicht lesbar (loadBao)
}

func (c Config) baoFile() string { return filepath.Join(filepath.Dir(c.TokenFile), "openbao.json") }

func loadBaoState(path string) (*BaoState, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var st BaoState
	if err := json.Unmarshal(raw, &st); err != nil {
		return nil, fmt.Errorf("%s ist kaputt: %w", path, err)
	}
	return &st, nil
}

func saveBaoState(path string, st *BaoState) error {
	raw, err := json.MarshalIndent(st, "", "  ")
	if err != nil {
		return err
	}
	return writeFileAtomic(path, append(raw, '\n'), 0o600)
}

// ------------------------------------------------------------------ HTTP

type baoClient struct {
	addr  string
	token string
	hc    *http.Client
}

func newBao(addr, token string) *baoClient {
	return &baoClient{addr: strings.TrimRight(addr, "/"), token: token, hc: &http.Client{Timeout: 15 * time.Second}}
}

// BaoError: OpenBao hat geantwortet, aber nicht mit Erfolg.
type BaoError struct {
	Status int
	Msg    string
}

func (e *BaoError) Error() string { return fmt.Sprintf("OpenBao %d: %s", e.Status, e.Msg) }

func (b *baoClient) do(ctx context.Context, method, path string, body any, hdr map[string]string) (map[string]any, error) {
	var rd io.Reader
	if body != nil {
		raw, err := json.Marshal(body)
		if err != nil {
			return nil, err
		}
		rd = bytes.NewReader(raw)
	}
	req, err := http.NewRequestWithContext(ctx, method, b.addr+"/v1/"+path, rd)
	if err != nil {
		return nil, err
	}
	if b.token != "" {
		req.Header.Set("X-Vault-Token", b.token)
	}
	for k, v := range hdr {
		req.Header.Set(k, v)
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := b.hc.Do(req)
	if err != nil {
		return nil, fmt.Errorf("OpenBao nicht erreichbar (%s): %w", b.addr, err)
	}
	defer resp.Body.Close()
	raw, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
	out := map[string]any{}
	if len(bytes.TrimSpace(raw)) > 0 {
		_ = json.Unmarshal(raw, &out)
	}
	if resp.StatusCode >= 300 {
		msg := strings.TrimSpace(string(raw))
		if errs, ok := out["errors"].([]any); ok && len(errs) > 0 {
			parts := make([]string, 0, len(errs))
			for _, e := range errs {
				parts = append(parts, fmt.Sprint(e))
			}
			msg = strings.Join(parts, "; ")
		}
		return out, &BaoError{Status: resp.StatusCode, Msg: msg}
	}
	return out, nil
}

func mapOf(v any) map[string]any {
	m, _ := v.(map[string]any)
	return m
}

// SealStatus: initialisiert, versiegelt (ohne Token).
func (b *baoClient) SealStatus(ctx context.Context) (initialized, sealed bool, version string, err error) {
	out, err := b.do(ctx, http.MethodGet, "sys/seal-status", nil, nil)
	if err != nil {
		return false, false, "", err
	}
	init, _ := out["initialized"].(bool)
	s, _ := out["sealed"].(bool)
	v, _ := out["version"].(string)
	return init, s, v, nil
}

// waitActive wartet, bis OpenBao nach dem Entsperren Anfragen annimmt
// (Raft wählt erst einen Leader).
func (b *baoClient) waitActive(ctx context.Context, max time.Duration) error {
	return b.waitHealthy(ctx, max, false)
}

// waitHealthy: mit standby genügt auch ein Nicht-Wähler, der dem Leader folgt.
func (b *baoClient) waitHealthy(ctx context.Context, max time.Duration, standby bool) error {
	end := time.Now().Add(max)
	url := b.addr + "/v1/sys/health"
	if standby {
		url += "?standbyok=true&perfstandbyok=true"
	}
	for {
		req, _ := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
		resp, err := b.hc.Do(req)
		if err == nil {
			resp.Body.Close()
			if resp.StatusCode == http.StatusOK {
				return nil
			}
		}
		if time.Now().After(end) {
			return errors.New("OpenBao ist entsperrt, aber noch nicht bereit (kein Raft-Leader)")
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(500 * time.Millisecond):
		}
	}
}

// ------------------------------------------------------------- Einrichtung

// BaoEnsure: initialisiert, entsperrt und richtet OpenBao ein - jeder Schritt
// nur, wenn er fehlt. Gibt den Zustand mit gültigem Host-Helfer-Token zurück.
func BaoEnsure(ctx context.Context, cfg Config, say func(string)) (*BaoState, error) {
	if say == nil {
		say = func(string) {}
	}
	b := newBao(cfg.BaoAddr, "")
	initialized, sealed, _, err := b.SealStatus(ctx)
	if err != nil {
		return nil, fmt.Errorf("%w - läuft der Container openbao?", err)
	}
	path := cfg.baoFile()
	st, err := loadBao(cfg)
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return nil, err
	}
	// Im Cluster legt nie der Helfer einen Tresor an, und entsperrt wird
	// nur mit Freigabe von rimperio-cluster (bao_cluster.go).
	bc, err := LoadBaoCluster(cfg)
	if err != nil {
		return nil, err
	}
	if bc != nil && !initialized {
		return nil, errors.New("Cluster: OpenBao ist hier noch nicht beigetreten - rimperio-cluster erledigt das")
	}
	if bc != nil && sealed {
		if err := baoUnsealGate(cfg, bc); err != nil {
			return nil, err
		}
	}
	follower := bc != nil && bc.Role == "follower"
	if !initialized {
		if st != nil {
			// Volume leer, alter Schlüssel noch da: OpenBao wurde neu angelegt.
			old := path + ".alt-" + time.Now().UTC().Format("20060102-150405")
			if err := os.Rename(path, old); err != nil {
				return nil, err
			}
			for _, p := range []string{cfg.baoKeysCred(), cfg.baoTokenCred()} {
				_ = os.Rename(p, p+strings.TrimPrefix(old, path))
			}
			say("OpenBao ist leer, der alte Schlüssel liegt jetzt in " + old)
		}
		out, err := b.do(ctx, http.MethodPut, "sys/init", map[string]any{"secret_shares": 1, "secret_threshold": 1}, nil)
		if err != nil {
			return nil, err
		}
		keys := []string{}
		if arr, ok := out["keys_base64"].([]any); ok {
			for _, k := range arr {
				keys = append(keys, fmt.Sprint(k))
			}
		}
		root, _ := out["root_token"].(string)
		if len(keys) == 0 || root == "" {
			return nil, errors.New("OpenBao hat bei der Initialisierung keinen Schlüssel geliefert")
		}
		st = &BaoState{Keys: keys, Token: root, Root: true, Created: time.Now().UTC().Format(time.RFC3339)}
		// Zuerst sichern - ohne den Schlüssel ist OpenBao nach dem nächsten
		// Neustart nicht mehr zu öffnen.
		if err := saveBao(cfg, st); err != nil {
			return nil, fmt.Errorf("Schlüssel nicht gespeichert: %w", err)
		}
		say("OpenBao initialisiert")
		sealed = true
	}
	if st == nil {
		return nil, fmt.Errorf("OpenBao ist schon initialisiert, aber %s fehlt - ohne den Schlüssel kann der Host-Helfer es nicht öffnen", path)
	}
	if sealed {
		if err := baoUnsealHost(ctx, cfg, b, st); err != nil {
			return nil, err
		}
		if _, s, _, err := b.SealStatus(ctx); err != nil || s {
			return nil, errors.New("OpenBao bleibt versiegelt - passt der Schlüssel in " + path + "?")
		}
		say("OpenBao entsperrt")
	}
	if err := b.waitHealthy(ctx, 30*time.Second, follower); err != nil {
		return nil, err
	}
	// Ein Nicht-Wähler richtet nichts ein - das tut der Leader für beide.
	if follower {
		if st.PKI {
			if err := tlsEnsure(ctx, cfg, st, false, say); err != nil {
				say("WARNUNG: " + err.Error())
			}
			sshAdoptBao(cfg, st, say)
		}
		return st, nil
	}
	if st.Setup < BaoSetupLevel || st.Root {
		if err := baoConfigure(ctx, cfg, st, say); err != nil {
			return nil, err
		}
	}
	// 4c: PKI und SSH-CA, Zertifikat des Helfers. Ein Fehler hier lässt
	// OpenBao benutzbar (das Backend spricht dann weiter mit dem Token).
	if !st.PKI || st.SSHCAPub == "" {
		if err := baoPKI(ctx, cfg, st, say); err != nil {
			say("WARNUNG: " + err.Error())
		}
	}
	if st.PKI {
		if err := tlsEnsure(ctx, cfg, st, false, say); err != nil {
			say("WARNUNG: " + err.Error())
		}
		sshAdoptBao(cfg, st, say)
	}
	return st, nil
}

func baoConfigure(ctx context.Context, cfg Config, st *BaoState, say func(string)) error {
	b := newBao(cfg.BaoAddr, st.Token)
	mounts, err := b.do(ctx, http.MethodGet, "sys/mounts", nil, nil)
	if err != nil {
		return fmt.Errorf("Einrichtung: %w", err)
	}
	created := false
	if mapOf(mounts[BaoMount+"/"]) == nil && mapOf(mapOf(mounts["data"])[BaoMount+"/"]) == nil {
		if _, err := b.do(ctx, http.MethodPost, "sys/mounts/"+BaoMount, map[string]any{
			"type": "kv", "description": "RIMPERIO: Zugangsdaten", "options": map[string]any{"version": "2"},
		}, nil); err != nil {
			return fmt.Errorf("KV anlegen: %w", err)
		}
		created = true
	}
	// max_versions nur beim ersten Mal: das Token des Helfers darf rimperio/
	// nicht anfassen (auch nicht config). Beim Nachziehen einer neuen Stufe
	// (Setup < BaoSetupLevel) liefe das sonst in "permission denied".
	if created || st.Root {
		if _, err := b.do(ctx, http.MethodPost, BaoMount+"/config", map[string]any{"max_versions": 3}, nil); err != nil {
			// Gleich nach dem Anlegen kann KV v2 noch kurz umbauen - einmal warten.
			time.Sleep(2 * time.Second)
			if _, err := b.do(ctx, http.MethodPost, BaoMount+"/config", map[string]any{"max_versions": 3}, nil); err != nil {
				return fmt.Errorf("KV einstellen: %w", err)
			}
		}
	}
	auths, err := b.do(ctx, http.MethodGet, "sys/auth", nil, nil)
	if err != nil {
		return fmt.Errorf("Einrichtung: %w", err)
	}
	if mapOf(auths["approle/"]) == nil && mapOf(mapOf(auths["data"])["approle/"]) == nil {
		if _, err := b.do(ctx, http.MethodPost, "sys/auth/approle", map[string]any{"type": "approle"}, nil); err != nil {
			return fmt.Errorf("AppRole anlegen: %w", err)
		}
	}
	for name, policy := range map[string]string{"rimperio-backend": baoBackendPolicy, "rimperio-hostd": baoHostdPolicy} {
		if _, err := b.do(ctx, http.MethodPut, "sys/policies/acl/"+name, map[string]any{"policy": policy}, nil); err != nil {
			return fmt.Errorf("Policy %s: %w", name, err)
		}
	}
	// secret_id: einmal verwendbar, 10 min gültig. Token: alle 60 min
	// verlängern, sonst verfällt es (das Backend verlängert alle 20 min).
	if _, err := b.do(ctx, http.MethodPost, "auth/approle/role/"+BaoRole, map[string]any{
		"token_policies": []string{"rimperio-backend"}, "token_period": "1h",
		"secret_id_ttl": "10m", "secret_id_num_uses": 1, "token_no_default_policy": false,
	}, nil); err != nil {
		return fmt.Errorf("AppRole backend: %w", err)
	}
	if st.Root {
		// Eigenes Token für den Host-Helfer, dann Root widerrufen.
		if _, err := b.do(ctx, http.MethodPost, "sys/auth/token/tune", map[string]any{"max_lease_ttl": "876000h"}, nil); err != nil {
			return fmt.Errorf("Token-Laufzeit: %w", err)
		}
		out, err := b.do(ctx, http.MethodPost, "auth/token/create-orphan", map[string]any{
			"policies": []string{"rimperio-hostd"}, "ttl": "876000h", "display_name": "rimperio-hostd",
			"no_default_policy": true,
		}, nil)
		if err != nil {
			return fmt.Errorf("Token für den Host-Helfer: %w", err)
		}
		tok, _ := mapOf(out["auth"])["client_token"].(string)
		if tok == "" {
			return errors.New("OpenBao hat kein Token für den Host-Helfer geliefert")
		}
		root := st.Token
		st.Token, st.Root = tok, false
		if err := saveBao(cfg, st); err != nil {
			return err
		}
		if _, err := newBao(cfg.BaoAddr, root).do(ctx, http.MethodPost, "auth/token/revoke-self", nil, nil); err != nil {
			say("WARNUNG: Root-Token nicht widerrufen: " + err.Error())
		} else {
			say("Root-Token widerrufen")
		}
	}
	st.Setup = BaoSetupLevel
	if err := saveBao(cfg, st); err != nil {
		return err
	}
	say("OpenBao eingerichtet (KV rimperio/, AppRole backend)")
	return nil
}

// BaoLogin: entsperrt bei Bedarf und gibt eine verpackte secret_id.
func BaoLogin(ctx context.Context, cfg Config) (map[string]any, error) {
	st, err := BaoEnsure(ctx, cfg, nil)
	if err != nil {
		return nil, err
	}
	b := newBao(cfg.BaoAddr, st.Token)
	out, err := b.do(ctx, http.MethodGet, "auth/approle/role/"+BaoRole+"/role-id", nil, nil)
	if err != nil {
		return nil, fmt.Errorf("role_id: %w", err)
	}
	roleID, _ := mapOf(out["data"])["role_id"].(string)
	out, err = b.do(ctx, http.MethodPost, "auth/approle/role/"+BaoRole+"/secret-id",
		map[string]any{"metadata": `{"von":"rimperio-hostd"}`}, map[string]string{"X-Vault-Wrap-TTL": "120s"})
	if err != nil {
		return nil, fmt.Errorf("secret_id: %w", err)
	}
	wrapped, _ := mapOf(out["wrap_info"])["token"].(string)
	if roleID == "" || wrapped == "" {
		return nil, errors.New("OpenBao hat keinen Zugang für das Backend geliefert")
	}
	return map[string]any{"role_id": roleID, "wrapped_secret_id": wrapped, "wrap_ttl": 120}, nil
}

// BaoStatus: Zustand ohne Geheimnisse.
func BaoStatus(ctx context.Context, cfg Config) map[string]any {
	res := map[string]any{"addr": cfg.BaoAddr, "reachable": false}
	st, err := loadBaoState(cfg.baoFile())
	res["key_on_host"] = err == nil && st != nil && st.hasKeys()
	if st != nil {
		res["setup"] = st.Setup
		res["created"] = st.Created
		res["shares"] = len(st.Keys)
		if st.Store != StorePlain {
			res["shares"] = 0 // verschlüsselt - ohne Entschlüsseln unbekannt
		}
		if st.Recovery != nil {
			res["recovery"] = st.Recovery.public()
		}
		res["pki"] = st.PKI
		res["ssh_ca"] = map[bool]string{true: "openbao", false: "host"}[st.SSHCAPub != ""]
	}
	res["mtls"] = map[string]any{"ready": cfg.MTLSReady(), "enforced": cfg.MTLSEnforced()}
	res["seal"] = BaoSealStatus(cfg)
	if bc, err := LoadBaoCluster(cfg); err == nil && bc != nil {
		c := map[string]any{"node_id": bc.NodeID, "peer_id": bc.PeerID, "role": bc.Role, "db_role": cfg.clusterRole()}
		if gate := baoUnsealGate(cfg, bc); gate != nil {
			c["unseal_blocked"] = gate.Error()
		}
		res["cluster"] = c
	}
	if until, err := certExpiry(cfg.tlsCert()); err == nil {
		res["mtls"].(map[string]any)["server_cert_until"] = until.UTC().Format(time.RFC3339)
	}
	initialized, sealed, version, err := newBao(cfg.BaoAddr, "").SealStatus(ctx)
	if err != nil {
		res["error"] = err.Error()
		res["db"] = dbStatus(cfg, st)
		return res
	}
	res["reachable"], res["initialized"], res["sealed"], res["version"] = true, initialized, sealed, version
	res["db"] = dbStatus(cfg, st)
	return res
}

func init() {
	Actions["bao.status"] = Action{Privileged: true, Timeout: 20 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) { return BaoStatus(ctx, h.Cfg), nil }}
	Actions["bao.login"] = Action{Privileged: true, Timeout: 90 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) { return BaoLogin(ctx, h.Cfg) }}
	// bao.db: Datenbank auf kurzlebige Konten umstellen. Startet Backend und
	// Syslog neu - darum als eigene Unit, losgelöst von der Anfrage.
	Actions["bao.db"] = Action{Privileged: true, Timeout: 30 * time.Second,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			env, _, err := h.readEnv()
			if err != nil {
				return nil, err
			}
			if reason := DBStaticReason(env); reason != "" {
				return nil, errors.New("Umstellung nicht möglich: " + reason)
			}
			unit := fmt.Sprintf("rimperio-bao-db-%d", h.Now().Unix())
			logFile := h.Cfg.StateDir + "/bao-db.log"
			r := h.Runner.Run(ctx, "/", "", systemdRunArgs(unit, h.Cfg.InstallDir, logFile, h.Cfg.Binary, "bao-setup")...)
			if !r.OK {
				return nil, fmt.Errorf("Umstellung nicht gestartet: %s", firstLine(r.Output()))
			}
			return map[string]any{"unit": unit, "log": logFile}, nil
		}}
}
