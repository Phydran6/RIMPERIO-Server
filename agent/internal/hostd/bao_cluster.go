// ---------------------------------------------------------------------------
// Datei:        bao_cluster.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.22.18.00.00
//
// Beschreibung: OpenBao im Zwei-Knoten-Cluster (Sicherheitsumbau 4d-2). Ein
//               Raft-Verbund über den SSH-Tunnel: der Knoten mit der
//               Primary-Datenbank ist der einzige Wähler (Leader), der andere
//               ein dauerhafter Nicht-Wähler (liest mit, leitet Schreiben
//               weiter). Fällt der Leader aus, macht sich der andere per
//               peers.json zum alleinigen Wähler; kehrt der alte zurück, legt
//               er seine Daten beiseite und tritt neu bei. rimperio-cluster
//               ruft das auf (rimperio-hostd bao-cluster ...) und gibt über
//               die Rolle der Datenbank das Entsperren frei - ein alter Leader
//               mit alten Daten darf nie wieder aufwachen, er risse den neuen
//               mit (Raft folgt der höheren Amtszeit). Siehe
//               docs/security/openbao.md#cluster.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"time"
)

// BaoCluster: was der Host über seinen Platz im Verbund weiß
// (openbao-cluster.json neben openbao.json). Fehlt die Datei, ist es kein
// Cluster.
type BaoCluster struct {
	NodeID string `json:"node_id"` // rimperio-1 | rimperio-2
	PeerID string `json:"peer_id"`
	// Role: leader (einziger Wähler), follower (Nicht-Wähler), leer = noch
	// nicht eingeordnet (dann bleibt OpenBao versiegelt).
	Role  string `json:"role"`
	Since string `json:"since,omitempty"`
}

var reBaoNode = regexp.MustCompile(`^rimperio-[1-9]$`)

func (c Config) baoClusterFile() string {
	return filepath.Join(filepath.Dir(c.TokenFile), "openbao-cluster.json")
}

// LoadBaoCluster: nil ohne Cluster.
func LoadBaoCluster(cfg Config) (*BaoCluster, error) {
	raw, err := os.ReadFile(cfg.baoClusterFile())
	if errors.Is(err, os.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, err
	}
	bc := &BaoCluster{}
	if err := json.Unmarshal(raw, bc); err != nil {
		return nil, fmt.Errorf("%s: %w", cfg.baoClusterFile(), err)
	}
	if !reBaoNode.MatchString(bc.NodeID) || !reBaoNode.MatchString(bc.PeerID) || bc.NodeID == bc.PeerID {
		return nil, fmt.Errorf("%s: Knoten %q/%q ungültig", cfg.baoClusterFile(), bc.NodeID, bc.PeerID)
	}
	return bc, nil
}

func saveBaoCluster(cfg Config, bc *BaoCluster) error {
	raw, _ := json.MarshalIndent(bc, "", "  ")
	return writeFileAtomic(cfg.baoClusterFile(), append(raw, '\n'), 0o600)
}

func (bc *BaoCluster) setRole(cfg Config, role string) error {
	if bc.Role != role {
		bc.Role, bc.Since = role, time.Now().UTC().Format(time.RFC3339)
	}
	return saveBaoCluster(cfg, bc)
}

// Namen im Netz "vault": der eigene Container trägt openbao-<n>, der
// Tunnel-Container den Namen des Partners. So meldet sich jeder Knoten unter
// einer eigenen Adresse (Raft verlangt das), und der Partner erreicht sie
// über seinen Tunnel.
func baoHostOf(id string) string    { return "openbao-" + strings.TrimPrefix(id, "rimperio-") }
func baoAPIOf(id string) string     { return "http://" + baoHostOf(id) + ":8200" }
func baoClusterOf(id string) string { return baoHostOf(id) + ":8201" }

// clusterRole: Rolle der Datenbank (rimperio-cluster), leer ohne Datei.
func (c Config) clusterRole() string {
	raw, err := os.ReadFile(c.ClusterRoleFile)
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(raw))
}

// baoUnsealGate: nil = dieser Knoten darf OpenBao entsperren.
//   - Leader nur, solange die Datenbank hier Primary ist.
//   - Nicht-Wähler, solange die Datenbank Primary oder Standby ist (sie haben
//     frische Daten vom Leader und können nicht selbst Leader werden).
//
// Abgeschottet (fenced) oder im Neuaufbau: versiegelt lassen.
func baoUnsealGate(cfg Config, bc *BaoCluster) error {
	if bc == nil {
		return nil
	}
	role := cfg.clusterRole()
	switch {
	case role == "primary" && (bc.Role == "leader" || bc.Role == "follower"):
		return nil
	case role == "standby" && bc.Role == "follower":
		return nil
	}
	if role == "" {
		role = "unbekannt"
	}
	r := bc.Role
	if r == "" {
		r = "noch nicht eingeordnet"
	}
	return fmt.Errorf("Cluster: OpenBao bleibt versiegelt (Datenbank: %s, OpenBao: %s) - rimperio-cluster gibt es frei", role, r)
}

// ------------------------------------------------------------- Abfragen

type raftServer struct {
	ID      string
	Address string
	Leader  bool
	Voter   bool
}

func (b *baoClient) raftServers(ctx context.Context) ([]raftServer, error) {
	out, err := b.do(ctx, http.MethodGet, "sys/storage/raft/configuration", nil, nil)
	if err != nil {
		return nil, err
	}
	var res []raftServer
	list, _ := mapOf(mapOf(out["data"])["config"])["servers"].([]any)
	for _, item := range list {
		m := mapOf(item)
		id, _ := m["node_id"].(string)
		addr, _ := m["address"].(string)
		leader, _ := m["leader"].(bool)
		voter, _ := m["voter"].(bool)
		res = append(res, raftServer{ID: id, Address: addr, Leader: leader, Voter: voter})
	}
	return res, nil
}

// leaderInfo: sys/leader (ohne Token). active = dieser Knoten führt.
func (b *baoClient) leaderInfo(ctx context.Context) (active bool, leaderAddr string, err error) {
	out, err := b.do(ctx, http.MethodGet, "sys/leader", nil, nil)
	if err != nil {
		return false, "", err
	}
	active, _ = out["is_self"].(bool)
	leaderAddr, _ = out["leader_address"].(string)
	return active, leaderAddr, nil
}

// leadsAlone: dieser Knoten ist aktiv, einziger Wähler, unter der richtigen
// Adresse - und (mit dropPeer) der Partner steht nicht mehr im Verbund.
func leadsAlone(servers []raftServer, self, peer string, dropPeer bool) bool {
	ok := false
	for _, s := range servers {
		switch {
		case s.ID == self:
			ok = s.Voter && s.Leader && s.Address == baoClusterOf(self)
		case s.ID == peer && dropPeer:
			return false
		case s.Voter:
			return false
		}
	}
	return ok
}

// followsAsNonVoter: dieser Knoten steht als Nicht-Wähler im Verbund.
func followsAsNonVoter(servers []raftServer, self string) bool {
	for _, s := range servers {
		if s.ID == self {
			return !s.Voter && !s.Leader && s.Address == baoClusterOf(self)
		}
	}
	return false
}

// peerLeads fragt den OpenBao des Partners durch den Tunnel (aus dem
// eigenen Container heraus): ist er erreichbar, offen und Leader?
func (h *Host) peerLeads(ctx context.Context, bc *BaoCluster) (reachable, leads bool) {
	r := h.composeIn(ctx, "exec", "-T", "openbao", "wget", "-q", "-T", "5", "-O", "-",
		baoAPIOf(bc.PeerID)+"/v1/sys/leader")
	if !r.OK {
		return false, false
	}
	var out map[string]any
	if json.Unmarshal([]byte(r.Stdout), &out) != nil {
		return false, false
	}
	self, _ := out["is_self"].(bool)
	return true, self
}

// BaoClusterStatus: Zustand für rimperio-cluster und die Diagnose.
func BaoClusterStatus(ctx context.Context, h *Host) map[string]any {
	cfg := h.Cfg
	res := map[string]any{"db_role": cfg.clusterRole()}
	bc, err := LoadBaoCluster(cfg)
	if err != nil {
		res["error"] = err.Error()
		return res
	}
	if bc == nil {
		res["cluster"] = false
		return res
	}
	res["cluster"], res["node_id"], res["peer_id"], res["role"], res["since"] = true, bc.NodeID, bc.PeerID, bc.Role, bc.Since
	if gate := baoUnsealGate(cfg, bc); gate != nil {
		res["unseal_blocked"] = gate.Error()
	}
	b := newBao(cfg.BaoAddr, "")
	initialized, sealed, _, err := b.SealStatus(ctx)
	if err != nil {
		res["reachable"], res["error"] = false, err.Error()
		return res
	}
	res["reachable"], res["initialized"], res["sealed"] = true, initialized, sealed
	st0, _ := loadBaoState(cfg.baoFile())
	res["key_on_host"] = st0 != nil && st0.hasKeys()
	if st0 != nil {
		res["key_id"] = st0.KeyID
	}
	res["peer_reachable"], res["peer_leads"] = h.peerLeads(ctx, bc)
	res["peer_follows"] = false
	if active, leader, err := b.leaderInfo(ctx); err == nil {
		res["active"], res["leader_address"] = active, leader
	}
	if st, _ := loadBao(cfg); st != nil && initialized && !sealed {
		if servers, err := newBao(cfg.BaoAddr, st.Token).raftServers(ctx); err == nil {
			list := []map[string]any{}
			for _, s := range servers {
				list = append(list, map[string]any{"id": s.ID, "address": s.Address, "leader": s.Leader, "voter": s.Voter})
			}
			res["servers"] = list
			res["leads_alone"] = leadsAlone(servers, bc.NodeID, bc.PeerID, false)
			res["follows"] = followsAsNonVoter(servers, bc.NodeID)
			res["peer_follows"] = followsAsNonVoter(servers, bc.PeerID)
		}
	}
	return res
}

// StatusKV: einfache Werte als key=value (für rimperio-cluster, ohne jq).
func StatusKV(res map[string]any) []string {
	out := []string{}
	for k, v := range res {
		switch x := v.(type) {
		case bool, string, int, float64:
			out = append(out, fmt.Sprintf("%s=%v", k, x))
		}
	}
	sort.Strings(out)
	return out
}

// ------------------------------------------------------------- Handgriffe

// BaoClusterSet: Platz im Verbund festhalten (rimperio-cluster bei init und
// join). Die Rolle bleibt, bis lead/follow sie setzen.
func BaoClusterSet(cfg Config, self, peer string) error {
	if !reBaoNode.MatchString(self) || !reBaoNode.MatchString(peer) || self == peer {
		return fmt.Errorf("Knoten %q/%q ungültig (rimperio-1, rimperio-2)", self, peer)
	}
	bc, _ := LoadBaoCluster(cfg)
	if bc == nil || bc.NodeID != self || bc.PeerID != peer {
		bc = &BaoCluster{NodeID: self, PeerID: peer}
	}
	return saveBaoCluster(cfg, bc)
}

// BaoClusterUnset: kein Cluster mehr (Auflösen). OpenBao bleibt, wie es ist.
func BaoClusterUnset(cfg Config) error {
	err := os.Remove(cfg.baoClusterFile())
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	return err
}

func needCluster(cfg Config) (*BaoCluster, error) {
	bc, err := LoadBaoCluster(cfg)
	if err != nil {
		return nil, err
	}
	if bc == nil {
		return nil, errors.New("kein Cluster (" + cfg.baoClusterFile() + " fehlt)")
	}
	return bc, nil
}

// waitReachable: bis OpenBao antwortet (nach einem Neustart).
func waitReachable(ctx context.Context, b *baoClient, max time.Duration) (initialized, sealed bool, err error) {
	end := time.Now().Add(max)
	for {
		initialized, sealed, _, err = b.SealStatus(ctx)
		if err == nil || time.Now().After(end) {
			return
		}
		select {
		case <-ctx.Done():
			return false, false, ctx.Err()
		case <-time.After(time.Second):
		}
	}
}

// retry wiederholt f, bis es klappt oder die Zeit um ist.
func retry(ctx context.Context, max time.Duration, f func() error) error {
	end := time.Now().Add(max)
	for {
		err := f()
		if err == nil || time.Now().After(end) {
			return err
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(time.Second):
		}
	}
}

// BaoClusterLead: dieser Knoten wird (oder bleibt) einziger Wähler. Bei
// Bedarf per peers.json - das ist die Übernahme nach einem Ausfall und der
// Umzug der Adresse, wenn ein Einzelserver zum Cluster wird. force: auch ohne
// Primary-Rolle und obwohl der Partner noch führt (nur von Hand).
func BaoClusterLead(ctx context.Context, h *Host, force, dropPeer bool, say func(string)) error {
	cfg := h.Cfg
	bc, err := needCluster(cfg)
	if err != nil {
		return err
	}
	if role := cfg.clusterRole(); role != "primary" && !force {
		return fmt.Errorf("Datenbank ist hier nicht Primary (%s) - OpenBao führt nur mit ihr", role)
	}
	if !force {
		if _, leads := h.peerLeads(ctx, bc); leads {
			return errors.New("OpenBao beim Partner führt noch - erst dort abgeben (handover) oder abschotten")
		}
	}
	st, err := loadBao(cfg)
	if err != nil {
		return fmt.Errorf("Schlüssel: %w", err)
	}
	b := newBao(cfg.BaoAddr, "")
	if r := h.composeIn(ctx, "up", "-d", "--no-deps", "openbao"); !r.OK {
		return fmt.Errorf("OpenBao starten: %s", firstLine(r.Output()))
	}
	initialized, sealed, err := waitReachable(ctx, b, 60*time.Second)
	if err != nil {
		return err
	}
	if !initialized {
		return errors.New("OpenBao ist hier leer - führen kann nur ein Knoten mit Daten")
	}
	// Die Rolle zuerst, sonst sperrt das eigene Tor (Leader + Primary).
	if err := bc.setRole(cfg, "leader"); err != nil {
		return err
	}
	tb := newBao(cfg.BaoAddr, st.Token)
	if sealed {
		if err := baoUnsealHost(ctx, cfg, b, st); err != nil {
			return err
		}
	}
	// Führt er schon richtig? (Neustart, Abgabe durch den Partner)
	if retry(ctx, 15*time.Second, func() error {
		servers, err := tb.raftServers(ctx)
		if err != nil {
			return err
		}
		if !leadsAlone(servers, bc.NodeID, bc.PeerID, false) {
			return errors.New("nicht allein")
		}
		return nil
	}) == nil {
		return baoDropPeer(ctx, tb, bc, dropPeer, say)
	}
	say("OpenBao: Übernahme per peers.json (" + bc.NodeID + " wird einziger Wähler)")
	peers, _ := json.Marshal([]map[string]any{{"id": bc.NodeID, "address": baoClusterOf(bc.NodeID), "non_voter": false}})
	write := "umask 077; cat > /openbao/file/raft/peers.json"
	if r := h.Runner.Run(ctx, cfg.InstallDir, string(peers), "docker", "compose", "exec", "-T", "openbao", "sh", "-c", write); !r.OK {
		return fmt.Errorf("peers.json schreiben: %s", firstLine(r.Output()))
	}
	if r := h.composeIn(ctx, "restart", "openbao"); !r.OK {
		return fmt.Errorf("OpenBao neu starten: %s", firstLine(r.Output()))
	}
	if _, _, err := waitReachable(ctx, b, 60*time.Second); err != nil {
		return err
	}
	if err := baoUnsealHost(ctx, cfg, b, st); err != nil {
		return err
	}
	if err := b.waitActive(ctx, 60*time.Second); err != nil {
		return err
	}
	if err := retry(ctx, 30*time.Second, func() error {
		servers, err := tb.raftServers(ctx)
		if err != nil {
			return err
		}
		if !leadsAlone(servers, bc.NodeID, bc.PeerID, false) {
			return fmt.Errorf("Verbund nach der Übernahme: %+v", servers)
		}
		return nil
	}); err != nil {
		return err
	}
	say("OpenBao: führt allein")
	return baoDropPeer(ctx, tb, bc, dropPeer, say)
}

func baoDropPeer(ctx context.Context, tb *baoClient, bc *BaoCluster, dropPeer bool, say func(string)) error {
	if !dropPeer {
		return nil
	}
	servers, err := tb.raftServers(ctx)
	if err != nil {
		return err
	}
	for _, s := range servers {
		if s.ID == bc.PeerID {
			if _, err := tb.do(ctx, http.MethodPost, "sys/storage/raft/remove-peer", map[string]any{"server_id": bc.PeerID}, nil); err != nil {
				return fmt.Errorf("Partner aus dem Verbund nehmen: %w", err)
			}
			say("OpenBao: " + bc.PeerID + " aus dem Verbund genommen")
		}
	}
	return nil
}

// BaoClusterFollow: dieser Knoten folgt dem Leader beim Partner als
// dauerhafter Nicht-Wähler. Stimmt etwas nicht (eigene, alte Daten), legt er
// sie beiseite (/openbao/file/.alt-<zeit>, die zwei letzten bleiben) und tritt
// neu bei. Den Schlüssel des Verbunds muss rimperio-cluster vorher abgelegt
// haben (key-import).
func BaoClusterFollow(ctx context.Context, h *Host, say func(string)) error {
	cfg := h.Cfg
	bc, err := needCluster(cfg)
	if err != nil {
		return err
	}
	if role := cfg.clusterRole(); role != "standby" {
		return fmt.Errorf("Datenbank ist hier nicht Standby (%s) - folgen nur als Standby", role)
	}
	reachable, leads := h.peerLeads(ctx, bc)
	if !leads {
		if !reachable {
			return errors.New("OpenBao beim Partner nicht erreichbar (Tunnel?)")
		}
		return errors.New("OpenBao beim Partner führt nicht - erst dort lead")
	}
	st, err := loadBao(cfg)
	if err != nil {
		return fmt.Errorf("Schlüssel des Verbunds fehlt (key-import): %w", err)
	}
	b, tb := newBao(cfg.BaoAddr, ""), newBao(cfg.BaoAddr, st.Token)
	if r := h.composeIn(ctx, "up", "-d", "--no-deps", "openbao"); !r.OK {
		return fmt.Errorf("OpenBao starten: %s", firstLine(r.Output()))
	}
	initialized, sealed, err := waitReachable(ctx, b, 60*time.Second)
	if err != nil {
		return err
	}
	// Schon richtig eingereiht? Ein Nicht-Wähler (Rolle follower) darf dafür
	// entsperrt werden - er kann nicht selbst Leader werden. Einen mit
	// anderer Rolle (alter Leader) nie aufwecken: der riss den neuen mit.
	if initialized && bc.Role == "follower" {
		if sealed {
			_ = baoUnsealHost(ctx, cfg, b, st)
			_ = b.waitHealthy(ctx, 20*time.Second, true)
		}
		if retry(ctx, 10*time.Second, func() error {
			servers, err := tb.raftServers(ctx)
			if err != nil {
				return err
			}
			if !followsAsNonVoter(servers, bc.NodeID) {
				return errors.New("nicht eingereiht")
			}
			return nil
		}) == nil {
			say("OpenBao: folgt schon")
			return nil
		}
	}
	if initialized {
		say("OpenBao: eigene Daten beiseite, neu beitreten")
		if r := h.composeIn(ctx, "stop", "openbao"); !r.OK {
			return fmt.Errorf("OpenBao anhalten: %s", firstLine(r.Output()))
		}
		aside := `set -e; cd /openbao/file; d=".alt-$(date -u +%Y%m%d-%H%M%S)"; mkdir "$d"
for f in * ; do [ -e "$f" ] && mv "$f" "$d/"; done
set -- $(ls -d .alt-* | sort); while [ $# -gt 2 ]; do rm -rf "$1"; shift; done`
		if r := h.composeIn(ctx, "run", "--rm", "--no-deps", "-T", "--entrypoint", "sh", "openbao", "-c", aside); !r.OK {
			return fmt.Errorf("Daten beiseite legen: %s", firstLine(r.Output()))
		}
		if r := h.composeIn(ctx, "up", "-d", "--no-deps", "openbao"); !r.OK {
			return fmt.Errorf("OpenBao starten: %s", firstLine(r.Output()))
		}
		if initialized, _, err = waitReachable(ctx, b, 60*time.Second); err != nil {
			return err
		}
		if initialized {
			return errors.New("OpenBao ist nach dem Beiseitelegen nicht leer")
		}
	}
	if err := bc.setRole(cfg, "follower"); err != nil {
		return err
	}
	if err := retry(ctx, 30*time.Second, func() error {
		out, err := b.do(ctx, http.MethodPost, "sys/storage/raft/join", map[string]any{"leader_api_addr": baoAPIOf(bc.PeerID)}, nil)
		if err != nil {
			return err
		}
		if j, _ := out["joined"].(bool); !j {
			return errors.New("Beitritt abgelehnt")
		}
		return nil
	}); err != nil {
		return fmt.Errorf("beitreten: %w", err)
	}
	if err := retry(ctx, 30*time.Second, func() error { return baoUnsealHost(ctx, cfg, b, st) }); err != nil {
		return err
	}
	// Autopilot macht einen Neuen nach ~10 s zum Wähler - mit zwei Wählern
	// legte dann jeder Ausfall den Verbund lahm. Darum dauerhaft zurückstufen.
	if err := retry(ctx, 60*time.Second, func() error {
		if err := demote(ctx, tb, bc.NodeID); err != nil {
			return err
		}
		servers, err := tb.raftServers(ctx)
		if err != nil {
			return err
		}
		if !followsAsNonVoter(servers, bc.NodeID) {
			return fmt.Errorf("noch nicht als Nicht-Wähler eingereiht: %+v", servers)
		}
		return nil
	}); err != nil {
		return fmt.Errorf("zurückstufen: %w", err)
	}
	say("OpenBao: folgt " + bc.PeerID + " als Nicht-Wähler")
	// Zertifikat des Helfers und SSH-CA kommen jetzt aus dem Verbund.
	if st.PKI {
		if err := tlsEnsure(ctx, cfg, st, true, say); err != nil {
			say("WARNUNG: " + err.Error())
		}
		sshAdoptBao(cfg, st, say)
	}
	return nil
}

// demote: dauerhaft Nicht-Wähler. "already a non-voter" ist auch gut - die
// Konfiguration zeigt den Wechsel nur etwas später.
func demote(ctx context.Context, tb *baoClient, id string) error {
	_, err := tb.do(ctx, http.MethodPost, "sys/storage/raft/demote", map[string]any{"server_id": id}, nil)
	if err != nil && strings.Contains(err.Error(), "already a non-voter") {
		return nil
	}
	return err
}

// BaoClusterHandover: geplanter Wechsel - der Leader hier gibt an den
// Partner ab (befördern, abtreten, sich selbst zurückstufen). Danach ruft
// rimperio-cluster beim Partner lead (findet dann alles schon fertig).
func BaoClusterHandover(ctx context.Context, h *Host, say func(string)) error {
	cfg := h.Cfg
	bc, err := needCluster(cfg)
	if err != nil {
		return err
	}
	st, err := loadBao(cfg)
	if err != nil {
		return err
	}
	b, tb := newBao(cfg.BaoAddr, ""), newBao(cfg.BaoAddr, st.Token)
	if active, _, err := b.leaderInfo(ctx); err != nil || !active {
		// Führt hier gar nicht: dann gibt es nichts abzugeben.
		if err == nil {
			say("OpenBao: führt hier nicht - nichts abzugeben")
			return bc.setRole(cfg, "follower")
		}
		return err
	}
	servers, err := tb.raftServers(ctx)
	if err != nil {
		return err
	}
	peerVoter, found := false, false
	for _, s := range servers {
		if s.ID == bc.PeerID {
			found, peerVoter = true, s.Voter
		}
	}
	if !found {
		return errors.New("Partner steht nicht im OpenBao-Verbund - erst dort follow")
	}
	if !peerVoter {
		if _, err := tb.do(ctx, http.MethodPost, "sys/storage/raft/promote", map[string]any{"server_id": bc.PeerID}, nil); err != nil {
			return fmt.Errorf("Partner befördern: %w", err)
		}
		// promote hebt nur die Sperre auf; Wähler wird der Partner erst,
		// wenn Autopilot ihn für stabil hält. Vorher abtreten hieße: es gibt
		// keinen anderen Wähler, die Wahl landet wieder hier.
		if err := retry(ctx, 60*time.Second, func() error {
			servers, err := tb.raftServers(ctx)
			if err != nil {
				return err
			}
			for _, s := range servers {
				if s.ID == bc.PeerID && s.Voter {
					return nil
				}
			}
			return errors.New("Partner ist noch kein Wähler")
		}); err != nil {
			return fmt.Errorf("Partner befördern: %w", err)
		}
	}
	// Abtreten, bis der Partner führt (mit zwei Wählern kann die Wahl auch
	// wieder hier landen - dann noch einmal).
	if err := retry(ctx, 60*time.Second, func() error {
		active, _, err := b.leaderInfo(ctx)
		if err != nil {
			return err
		}
		if active {
			if _, err := tb.do(ctx, http.MethodPut, "sys/step-down", nil, nil); err != nil {
				return err
			}
			time.Sleep(3 * time.Second)
			return errors.New("noch Leader")
		}
		_, leader, _ := b.leaderInfo(ctx)
		if leader != baoAPIOf(bc.PeerID) {
			return fmt.Errorf("Leader ist %q", leader)
		}
		return nil
	}); err != nil {
		return fmt.Errorf("abtreten: %w", err)
	}
	if err := bc.setRole(cfg, "follower"); err != nil {
		return err
	}
	if err := retry(ctx, 60*time.Second, func() error {
		if err := demote(ctx, tb, bc.NodeID); err != nil {
			return err
		}
		servers, err := tb.raftServers(ctx)
		if err != nil {
			return err
		}
		if !followsAsNonVoter(servers, bc.NodeID) {
			return errors.New("noch Wähler")
		}
		return nil
	}); err != nil {
		return fmt.Errorf("zurückstufen: %w", err)
	}
	say("OpenBao: an " + bc.PeerID + " abgegeben")
	return nil
}

// BaoClusterSeal: versiegeln (beim Abschotten). Ohne Freigabe öffnet ihn
// danach niemand.
func BaoClusterSeal(ctx context.Context, cfg Config) error {
	b := newBao(cfg.BaoAddr, "")
	_, sealed, _, err := b.SealStatus(ctx)
	if err != nil || sealed {
		return err
	}
	st, err := loadBao(cfg)
	if err != nil {
		return err
	}
	_, err = newBao(cfg.BaoAddr, st.Token).do(ctx, http.MethodPut, "sys/seal", nil, nil)
	return err
}

// BaoKeyExport: Schlüssel und Token für den Partner (rimperio-cluster, nur
// root; geht durch den SSH-Tunnel). Ab 5a entschlüsselt - der Partner
// verschlüsselt mit seinem eigenen TPM.
func BaoKeyExport(cfg Config) ([]byte, error) {
	st, err := loadBao(cfg)
	if err != nil {
		return nil, err
	}
	if st.keysErr != nil {
		return nil, st.keysErr
	}
	if len(st.Keys) == 0 || st.Token == "" || st.Root {
		return nil, errors.New("openbao.json ist nicht fertig eingerichtet")
	}
	out := *st
	out.Store, out.PCRs, out.StoreError, out.Pending = "", "", "", nil
	return json.Marshal(&out)
}

// BaoKeyImport: Schlüssel vom Leader übernehmen. Ein anderer, alter
// Schlüssel wandert nach openbao.json.alt-<zeit> (samt .cred-Dateien).
func BaoKeyImport(cfg Config, raw []byte) error {
	st := &BaoState{}
	if err := json.Unmarshal(raw, st); err != nil {
		return fmt.Errorf("Schlüssel unlesbar: %w", err)
	}
	if len(st.Keys) == 0 || st.Token == "" || st.Root {
		return errors.New("Schlüssel unvollständig")
	}
	// Wie hier gespeichert wird, entscheidet dieser Knoten (eigener TPM).
	st.Store, st.PCRs, st.StoreError, st.KeyID, st.Pending = "", "", "", "", nil
	path := cfg.baoFile()
	if old, err := loadBao(cfg); err == nil && old != nil {
		if old.keysErr == nil && strings.Join(old.Keys, ",") == strings.Join(st.Keys, ",") && old.Token == st.Token {
			// Gleicher Schlüssel: nur Angaben nachziehen, sonst nichts neu
			// verschlüsseln (rimperio-cluster fragt regelmäßig nach).
			a, _ := json.Marshal(old.Recovery)
			b, _ := json.Marshal(st.Recovery)
			if string(a) == string(b) && old.Setup == st.Setup && old.PKI == st.PKI && old.SSHCAPub == st.SSHCAPub &&
				!(old.Store == StorePlain && cfg.sealMode() != StorePlain) {
				return nil
			}
			old.Recovery, old.Setup, old.PKI, old.SSHCAPub = st.Recovery, st.Setup, st.PKI, st.SSHCAPub
			return saveBao(cfg, old)
		}
		suffix := ".alt-" + time.Now().UTC().Format("20060102-150405")
		if err := os.Rename(path, path+suffix); err != nil {
			return err
		}
		for _, p := range []string{cfg.baoKeysCred(), cfg.baoTokenCred()} {
			_ = os.Rename(p, p+suffix)
		}
	} else if err != nil && !errors.Is(err, os.ErrNotExist) {
		// Unlesbar (Token-Datei kaputt): beiseitelegen, nicht überschreiben.
		suffix := ".alt-" + time.Now().UTC().Format("20060102-150405")
		for _, p := range []string{path, cfg.baoKeysCred(), cfg.baoTokenCred()} {
			_ = os.Rename(p, p+suffix)
		}
	}
	return saveBao(cfg, st)
}
