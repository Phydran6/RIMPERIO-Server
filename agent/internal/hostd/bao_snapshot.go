// ---------------------------------------------------------------------------
// Datei:        bao_snapshot.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.27.20.30.00
//
// Beschreibung: Stufe 5c - der ganze Tresor in der Sicherung und zurück.
//
//               bao.snapshot (Sicherung): Raft-Snapshot von OpenBao. Er ist
//               von OpenBao selbst verschlüsselt (Barriere) - ohne den
//               Schlüssel nutzlos. Dazu das Token des Helfers, verschlüsselt
//               mit einem Schlüssel, der aus dem Tresorschlüssel abgeleitet
//               ist (die t Teile des Hosts ergeben ihn, shamir.go). Ohne
//               dieses Token ginge nach dem Zurückspielen nichts: OpenBao
//               kennt dann nur die Konten des alten Servers, und ein
//               generate-root ohne Anmeldung gibt es nicht.
//
//               bao.restore / bao-restore (neuer Server, Einzelserver):
//                 1. t Teile des Wiederherstellungsschlüssels prüfen und
//                    zusammensetzen, Token entschlüsseln - passt das nicht,
//                    bleibt alles, wie es ist,
//                 2. bisherige Ablage beiseite (openbao.json.alt-<Zeit>),
//                 3. Snapshot zurückspielen (snapshot-force), mit den Teilen
//                    entsperren,
//                 4. neue Teile: Host (TPM) und neuer Wiederherstellungs-
//                    schlüssel - der alte gilt danach nicht mehr,
//                 5. Einrichtung nachziehen (Richtlinien, AppRole, Zertifikat
//                    des Helfers aus der zurückgespielten PKI, Datenbank-
//                    Engine mit neuem Verwaltungskonto).
// ---------------------------------------------------------------------------

package hostd

import (
	"bytes"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/rand"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"strings"
	"time"
)

// SnapshotKind kennzeichnet das Bündel in der Sicherung.
const SnapshotKind = "rimperio-openbao-snapshot"

// maxSnapshot: größer passt nicht mehr sinnvoll durch den Socket.
const maxSnapshot = 24 << 20

// BaoSnapshotBundle: was in der Sicherung liegt (openbao/raft.json).
type BaoSnapshotBundle struct {
	V         int      `json:"v"`
	Kind      string   `json:"kind"`
	Created   string   `json:"created"`
	Server    string   `json:"server"`
	Scheme    string   `json:"scheme"`
	Threshold int      `json:"threshold"`
	Shares    int      `json:"shares"`
	IDs       []string `json:"ids"`
	Snapshot  string   `json:"snapshot"` // base64, von OpenBao verschlüsselt
	SHA256    string   `json:"snapshot_sha256"`
	TokenBox  string   `json:"token_box"` // base64(nonce|AES-GCM)
}

func (b *baoClient) raw(ctx context.Context, method, path string, body []byte) ([]byte, error) {
	var rd io.Reader
	if body != nil {
		rd = bytes.NewReader(body)
	}
	req, err := http.NewRequestWithContext(ctx, method, b.addr+"/v1/"+path, rd)
	if err != nil {
		return nil, err
	}
	req.Header.Set("X-Vault-Token", b.token)
	resp, err := (&http.Client{Timeout: 5 * time.Minute}).Do(req)
	if err != nil {
		return nil, fmt.Errorf("OpenBao nicht erreichbar: %w", err)
	}
	defer resp.Body.Close()
	out, err := io.ReadAll(io.LimitReader(resp.Body, maxSnapshot+1))
	if err != nil {
		return nil, err
	}
	if resp.StatusCode >= 300 {
		return nil, &BaoError{Status: resp.StatusCode, Msg: strings.TrimSpace(string(out))}
	}
	if len(out) > maxSnapshot {
		return nil, errors.New("Snapshot größer als 24 MiB")
	}
	return out, nil
}

func sealBox(key, plain []byte) (string, error) {
	blk, err := aes.NewCipher(key)
	if err != nil {
		return "", err
	}
	gcm, err := cipher.NewGCM(blk)
	if err != nil {
		return "", err
	}
	nonce := make([]byte, gcm.NonceSize())
	if _, err := rand.Read(nonce); err != nil {
		return "", err
	}
	return base64.StdEncoding.EncodeToString(gcm.Seal(nonce, nonce, plain, []byte(SnapshotKind))), nil
}

func openBox(key []byte, box string) ([]byte, error) {
	raw, err := base64.StdEncoding.DecodeString(box)
	if err != nil {
		return nil, err
	}
	blk, err := aes.NewCipher(key)
	if err != nil {
		return nil, err
	}
	gcm, err := cipher.NewGCM(blk)
	if err != nil {
		return nil, err
	}
	if len(raw) < gcm.NonceSize() {
		return nil, errors.New("zu kurz")
	}
	return gcm.Open(nil, raw[:gcm.NonceSize()], raw[gcm.NonceSize():], []byte(SnapshotKind))
}

var snapshotPause = time.Second

// takeSnapshot holt den Raft-Snapshot. Direkt nach einem Neustart lehnt Raft ab
// ("nothing new to snapshot"), bis der erste neue Eintrag angekommen ist. Dann
// die eigene Policy unverändert zurückschreiben - das ist so ein Eintrag - und
// noch einmal. Alle anderen Fehler gehen sofort zurück.
func takeSnapshot(ctx context.Context, b *baoClient) ([]byte, error) {
	for try := 1; ; try++ {
		snap, err := b.raw(ctx, http.MethodGet, "sys/storage/raft/snapshot", nil)
		var be *BaoError
		if err == nil || try == 5 || !errors.As(err, &be) || !strings.Contains(be.Msg, "nothing new to snapshot") {
			return snap, err
		}
		const policy = "sys/policies/acl/rimperio-hostd"
		if out, e := b.do(ctx, http.MethodGet, policy, nil, nil); e == nil {
			if text, _ := dataOf(out)["policy"].(string); text != "" {
				_, _ = b.do(ctx, http.MethodPut, policy, map[string]any{"policy": text}, nil)
			}
		}
		if sleepCtx(ctx, snapshotPause) != nil {
			return nil, err
		}
	}
}

// BaoSnapshot: Bündel für die Sicherung. Nur mit Wiederherstellungsschlüssel
// (ohne ihn ließe sich der Snapshot nie wieder öffnen) und nicht im Cluster
// (dort hat jeder Knoten die Daten; Zurückspielen geht nur am Einzelserver).
func BaoSnapshot(ctx context.Context, cfg Config) (*BaoSnapshotBundle, error) {
	st, err := loadBao(cfg)
	if err != nil {
		return nil, err
	}
	if st.keysErr != nil {
		return nil, st.keysErr
	}
	if st.Recovery == nil || st.Recovery.Scheme == "" {
		return nil, errors.New("noch kein Wiederherstellungsschlüssel - ohne ihn ließe sich der Tresor aus der Sicherung nie öffnen")
	}
	if bc, _ := LoadBaoCluster(cfg); bc != nil {
		return nil, errors.New("im Cluster nicht (der Partner hat die Daten)")
	}
	if len(st.Keys) < st.Recovery.Threshold {
		return nil, errors.New("Teile des Hosts unvollständig")
	}
	root, err := combineShares(st.Keys[:st.Recovery.Threshold])
	if err != nil {
		return nil, fmt.Errorf("Teile des Hosts: %w", err)
	}
	snap, err := takeSnapshot(ctx, newBao(cfg.BaoAddr, st.Token))
	if err != nil {
		return nil, fmt.Errorf("Snapshot: %w", err)
	}
	box, err := sealBox(boxKey(root), []byte(st.Token))
	if err != nil {
		return nil, err
	}
	host, _ := os.Hostname()
	sum := sha256.Sum256(snap)
	r := st.Recovery
	return &BaoSnapshotBundle{V: 1, Kind: SnapshotKind, Created: time.Now().UTC().Format(time.RFC3339), Server: host,
		Scheme: r.Scheme, Threshold: r.Threshold, Shares: r.Shares, IDs: r.IDs,
		Snapshot: base64.StdEncoding.EncodeToString(snap), SHA256: hex.EncodeToString(sum[:]), TokenBox: box}, nil
}

// parseBundle: Bündel prüfen und die Teile dazu.
func parseBundle(raw []byte, shares []string) (*BaoSnapshotBundle, []byte, string, []string, error) {
	var bd BaoSnapshotBundle
	if err := json.Unmarshal(raw, &bd); err != nil || bd.Kind != SnapshotKind || bd.V != 1 {
		return nil, nil, "", nil, errors.New("kein OpenBao-Bündel aus einer RIMPERIO-Sicherung")
	}
	snap, err := base64.StdEncoding.DecodeString(bd.Snapshot)
	sum := sha256.Sum256(snap)
	if err != nil || hex.EncodeToString(sum[:]) != bd.SHA256 {
		return nil, nil, "", nil, errors.New("Snapshot beschädigt (Prüfsumme)")
	}
	clean := []string{}
	seen := map[string]bool{}
	for _, s := range shares {
		s = NormalizeShare(s)
		if s == "" {
			continue
		}
		if err := checkShare(s); err != nil {
			return nil, nil, "", nil, err
		}
		id := ShareID(s)
		ok := false
		for _, x := range bd.IDs {
			ok = ok || x == id
		}
		if !ok {
			return nil, nil, "", nil, fmt.Errorf("Teil %s gehört nicht zu dieser Sicherung (dort: %s)", id, strings.Join(bd.IDs, ", "))
		}
		if !seen[id] {
			seen[id] = true
			clean = append(clean, s)
		}
	}
	if len(clean) < bd.Threshold {
		return nil, nil, "", nil, fmt.Errorf("es braucht %d Teile, angegeben: %d", bd.Threshold, len(clean))
	}
	clean = clean[:bd.Threshold]
	root, err := combineShares(clean)
	if err != nil {
		return nil, nil, "", nil, err
	}
	tok, err := openBox(boxKey(root), bd.TokenBox)
	if err != nil {
		return nil, nil, "", nil, errors.New("die Teile passen nicht zu dieser Sicherung")
	}
	return &bd, snap, string(tok), clean, nil
}

// BaoRestore: Tresor aus der Sicherung auf diesen (Einzel-)Server.
func BaoRestore(ctx context.Context, h *Host, raw []byte, shares []string, say func(string)) (map[string]any, error) {
	if say == nil {
		say = func(string) {}
	}
	cfg := h.Cfg
	if bc, _ := LoadBaoCluster(cfg); bc != nil {
		return nil, errors.New("im Cluster nicht - erst den Cluster auflösen, am Einzelserver zurückspielen, dann neu verbinden")
	}
	bd, snap, oldToken, clean, err := parseBundle(raw, shares)
	if err != nil {
		return nil, err
	}
	cur, err := BaoEnsure(ctx, cfg, say)
	if err != nil {
		return nil, fmt.Errorf("OpenBao dieses Servers: %w", err)
	}
	// 2. Bisherige Ablage beiseite - zurück geht es damit nicht mehr (die
	// Daten sind ersetzt), aber nichts verschwindet ungefragt.
	path := cfg.baoFile()
	stamp := ".alt-" + time.Now().UTC().Format("20060102-150405")
	b := newBao(cfg.BaoAddr, cur.Token)
	say("Snapshot vom " + bd.Created + " (" + bd.Server + ") zurückspielen")
	if _, err := b.raw(ctx, http.MethodPost, "sys/storage/raft/snapshot-force", snap); err != nil {
		return nil, fmt.Errorf("Zurückspielen: %w", err)
	}
	for _, p := range []string{path, cfg.baoKeysCred(), cfg.baoTokenCred()} {
		_ = os.Rename(p, p+stamp)
	}
	// 3. Ab jetzt gilt der alte Schlüssel. OpenBao versiegelt sich nach dem
	// Einspielen selbst (der Schlüssel passt nicht mehr), merkt sich aber
	// das bisherige Modell der Teile - erst ein Neustart liest das aus dem
	// Snapshot. Darum: warten, bis versiegelt, neu starten, entsperren.
	probe := newBao(cfg.BaoAddr, "")
	for i := 0; i < 30; i++ {
		if _, sealed, _, err := probe.SealStatus(ctx); err == nil && sealed {
			break
		}
		if err := sleepCtx(ctx, time.Second); err != nil {
			return nil, err
		}
	}
	say("OpenBao neu starten (liest das Modell der Teile aus dem Snapshot)")
	if err := baoRestart(ctx, h); err != nil {
		return nil, fmt.Errorf("OpenBao neu starten: %w - danach: rimperio-hostd bao-unseal mit dem Wiederherstellungsschlüssel der Sicherung", err)
	}
	for i := 0; i < 60; i++ {
		if _, _, _, err := probe.SealStatus(ctx); err == nil {
			break
		}
		if err := sleepCtx(ctx, time.Second); err != nil {
			return nil, err
		}
	}
	nb := newBao(cfg.BaoAddr, oldToken)
	unsealed := false
	var last error
	for i := 0; i < 30 && !unsealed; i++ {
		_, _ = nb.do(ctx, http.MethodPut, "sys/unseal", map[string]any{"reset": true}, nil)
		// Nicht auf "sealed" im Ergebnis schauen: direkt nach dem Zurückspielen
		// meldet OpenBao "entsperrt", obwohl es noch die alten Teile braucht.
		for _, k := range clean {
			if _, err := nb.do(ctx, http.MethodPut, "sys/unseal", map[string]any{"key": k}, nil); err != nil {
				last = err
				break
			}
		}
		if _, err := nb.do(ctx, http.MethodGet, "auth/token/lookup-self", nil, nil); err == nil {
			unsealed = true
			break
		} else {
			last = err
		}
		if err := sleepCtx(ctx, 2*time.Second); err != nil {
			return nil, err
		}
	}
	if !unsealed {
		return nil, fmt.Errorf("nach dem Zurückspielen nicht entsperrt (%v) - mit dem Wiederherstellungsschlüssel der Sicherung: rimperio-hostd bao-unseal", last)
	}
	// 4. Neuer Stand: Token des alten Servers, die eingegebenen Teile als
	// vorläufige Host-Teile - gleich danach neu aufgeteilt.
	st := &BaoState{Keys: clean, Token: oldToken, Created: time.Now().UTC().Format(time.RFC3339), Setup: 0,
		DBReset: true, Recovery: &BaoRecovery{Scheme: bd.Scheme, Threshold: bd.Threshold, Shares: bd.Shares, IDs: bd.IDs},
		// Die Datenbank dieses Servers ist schon umgestellt - das gehört zum
		// Server, nicht zum Tresor (sonst wartete BaoDBSetup auf eine Bestätigung).
		DB: cur.DB, DBSince: cur.DBSince}
	if err := saveBao(cfg, st); err != nil {
		return nil, err
	}
	rec, err := baoRecoverySetupRetry(ctx, cfg, bd.Scheme, say)
	if err != nil {
		return nil, fmt.Errorf("zurückgespielt und entsperrt, aber neue Teile fehlen (%w) - der Wiederherstellungsschlüssel der Sicherung gilt weiter", err)
	}
	// 5. Einrichtung nachziehen. Zertifikat des Helfers: die PKI ist jetzt die
	// des alten Servers - neu ausstellen.
	if _, err := BaoEnsure(ctx, cfg, say); err != nil {
		rec["warning"] = "Einrichtung: " + err.Error()
	}
	if st2, err := loadBao(cfg); err == nil {
		if err := tlsEnsure(ctx, cfg, st2, true, say); err != nil {
			say("WARNUNG: Zertifikat des Helfers: " + err.Error())
		}
		if env, _, err := h.readEnv(); err == nil && env[DBSourceKey] == "openbao" {
			if err := BaoDBSetup(ctx, h, st2, false, say); err != nil {
				rec["warning"] = "Datenbank-Engine: " + err.Error()
			}
		}
	}
	say("Tresor zurückgespielt - neuer Wiederherstellungsschlüssel, der aus der Sicherung gilt nicht mehr")
	return map[string]any{"restored": true, "from": bd.Server, "snapshot_created": bd.Created, "recovery": rec,
		"kept": path + stamp}, nil
}

// baoRestart: Container von OpenBao neu starten (Tests setzen das um).
var baoRestart = func(ctx context.Context, h *Host) error {
	if r := h.composeIn(ctx, "restart", "openbao"); !r.OK {
		return errors.New(firstLine(r.Output()))
	}
	return nil
}

func init() {
	// bao.snapshot: für die Sicherung (Backend). Gibt das Bündel zurück.
	Actions["bao.snapshot"] = Action{Privileged: true, Timeout: 5 * time.Minute,
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			return BaoSnapshot(ctx, h.Cfg)
		}}
	// bao.restore: Bündel aus der Sicherung und t Teile.
	Actions["bao.restore"] = Action{Privileged: true, Timeout: 10 * time.Minute, Keys: []string{"bundle", "keys"},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			bundle := str(p, "bundle")
			arr, ok := p["keys"].([]any)
			if bundle == "" || !ok || len(arr) == 0 || len(arr) > 5 {
				return nil, errors.New("bundle und keys (1 bis 5 Teile) erwartet")
			}
			shares := []string{}
			for _, v := range arr {
				s, ok := v.(string)
				if !ok || len(s) > 200 {
					return nil, errors.New("keys: Teile als Text erwartet")
				}
				shares = append(shares, s)
			}
			return BaoRestore(ctx, h, []byte(bundle), shares, nil)
		}}
}
