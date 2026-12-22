// ---------------------------------------------------------------------------
// Datei:        agent/internal/hostd/bao_cluster_test.go
// Projekt:      RIMPERIO
// Autor:        Phydran6
// Version:      2026.12.22.04.00.00
// Beschreibung: Tests für OpenBao im Cluster: Entsperr-Sperre nach Rolle,
//
//	Verbund-Prüfungen (leadsAlone, followsAsNonVoter),
//	Markierung und Schlüssel-Übergabe. Der Ablauf mit zwei echten
//	OpenBao steht in server/cluster/tests/test-openbao-cluster.sh.
//
// ---------------------------------------------------------------------------
package hostd

import (
	"os"
	"path/filepath"
	"sort"
	"strings"
	"testing"
)

func clusterTestConfig(t *testing.T) Config {
	t.Helper()
	dir := t.TempDir()
	cfg := DefaultConfig()
	cfg.TokenFile = filepath.Join(dir, "token")
	cfg.ClusterRoleFile = filepath.Join(dir, "pg-role")
	return cfg
}

func setPGRole(t *testing.T, cfg Config, role string) {
	t.Helper()
	if role == "" {
		_ = os.Remove(cfg.ClusterRoleFile)
		return
	}
	if err := os.WriteFile(cfg.ClusterRoleFile, []byte(role+"\n"), 0o600); err != nil {
		t.Fatal(err)
	}
}

func TestBaoUnsealGate(t *testing.T) {
	cfg := clusterTestConfig(t)
	if err := baoUnsealGate(cfg, nil); err != nil {
		t.Fatalf("ohne Cluster gesperrt: %v", err)
	}
	cases := []struct {
		pg, bao string
		open    bool
	}{
		{"primary", "leader", true},
		{"primary", "follower", true}, // übernimmt gleich (lead)
		{"primary", "", false},
		{"standby", "follower", true},
		{"standby", "leader", false}, // alter Leader: nie aufwecken
		{"standby", "", false},
		{"fenced", "leader", false},
		{"fenced", "follower", false},
		{"rebuild", "follower", false},
		{"", "leader", false},
	}
	for _, c := range cases {
		setPGRole(t, cfg, c.pg)
		err := baoUnsealGate(cfg, &BaoCluster{NodeID: "rimperio-1", PeerID: "rimperio-2", Role: c.bao})
		if (err == nil) != c.open {
			t.Errorf("Datenbank %q, OpenBao %q: offen=%v, erwartet %v (%v)", c.pg, c.bao, err == nil, c.open, err)
		}
	}
}

func TestLeadsAloneAndFollows(t *testing.T) {
	self, peer := "rimperio-1", "rimperio-2"
	leader := raftServer{ID: self, Address: "openbao-1:8201", Leader: true, Voter: true}
	follower := raftServer{ID: peer, Address: "openbao-2:8201"}

	if !leadsAlone([]raftServer{leader}, self, peer, false) {
		t.Error("allein: sollte führen")
	}
	if !leadsAlone([]raftServer{leader, follower}, self, peer, false) {
		t.Error("mit Nicht-Wähler: sollte führen")
	}
	if leadsAlone([]raftServer{leader, follower}, self, peer, true) {
		t.Error("dropPeer: Partner steht noch drin")
	}
	voter := follower
	voter.Voter = true
	if leadsAlone([]raftServer{leader, voter}, self, peer, false) {
		t.Error("Partner ist Wähler - führt nicht allein")
	}
	wrongAddr := leader
	wrongAddr.Address = "openbao:8201"
	if leadsAlone([]raftServer{wrongAddr}, self, peer, false) {
		t.Error("alte Adresse (Einzelserver) zählt nicht")
	}
	notLeader := leader
	notLeader.Leader = false
	if leadsAlone([]raftServer{notLeader}, self, peer, false) {
		t.Error("nicht Leader")
	}

	if !followsAsNonVoter([]raftServer{leader, follower}, peer) {
		t.Error("Partner folgt als Nicht-Wähler")
	}
	if followsAsNonVoter([]raftServer{leader, voter}, peer) {
		t.Error("Wähler folgt nicht als Nicht-Wähler")
	}
	if followsAsNonVoter([]raftServer{leader}, peer) {
		t.Error("nicht im Verbund")
	}
}

func TestBaoNames(t *testing.T) {
	if baoHostOf("rimperio-2") != "openbao-2" || baoAPIOf("rimperio-1") != "http://openbao-1:8200" ||
		baoClusterOf("rimperio-2") != "openbao-2:8201" {
		t.Fatal("Namen")
	}
}

func TestBaoClusterSetUnset(t *testing.T) {
	cfg := clusterTestConfig(t)
	if bc, err := LoadBaoCluster(cfg); bc != nil || err != nil {
		t.Fatalf("ohne Markierung: %v %v", bc, err)
	}
	for _, bad := range [][2]string{{"rimperio-1", "rimperio-1"}, {"rimperio-1", "x"}, {"../a", "rimperio-2"}} {
		if err := BaoClusterSet(cfg, bad[0], bad[1]); err == nil {
			t.Errorf("%v angenommen", bad)
		}
	}
	if err := BaoClusterSet(cfg, "rimperio-2", "rimperio-1"); err != nil {
		t.Fatal(err)
	}
	bc, err := LoadBaoCluster(cfg)
	if err != nil || bc == nil || bc.NodeID != "rimperio-2" || bc.PeerID != "rimperio-1" || bc.Role != "" {
		t.Fatalf("Markierung: %+v %v", bc, err)
	}
	if err := bc.setRole(cfg, "follower"); err != nil {
		t.Fatal(err)
	}
	// set erneut: Rolle bleibt (Knoten unverändert).
	if err := BaoClusterSet(cfg, "rimperio-2", "rimperio-1"); err != nil {
		t.Fatal(err)
	}
	if bc, _ = LoadBaoCluster(cfg); bc.Role != "follower" {
		t.Fatalf("Rolle verloren: %+v", bc)
	}
	if err := BaoClusterUnset(cfg); err != nil {
		t.Fatal(err)
	}
	if bc, _ := LoadBaoCluster(cfg); bc != nil {
		t.Fatal("nicht entfernt")
	}
	if err := BaoClusterUnset(cfg); err != nil {
		t.Fatalf("zweites unset: %v", err)
	}
}

func TestBaoKeyExportImport(t *testing.T) {
	a, b := clusterTestConfig(t), clusterTestConfig(t)
	if _, err := BaoKeyExport(a); err == nil {
		t.Fatal("Export ohne openbao.json")
	}
	if err := saveBaoState(a.baoFile(), &BaoState{Keys: []string{"k1"}, Token: "s.root", Root: true}); err != nil {
		t.Fatal(err)
	}
	if _, err := BaoKeyExport(a); err == nil {
		t.Fatal("Export mit Root-Token")
	}
	if err := saveBaoState(a.baoFile(), &BaoState{Keys: []string{"k1"}, Token: "s.hostd", Setup: BaoSetupLevel}); err != nil {
		t.Fatal(err)
	}
	raw, err := BaoKeyExport(a)
	if err != nil {
		t.Fatal(err)
	}
	if err := BaoKeyImport(b, []byte("{")); err == nil {
		t.Fatal("kaputter Schlüssel angenommen")
	}
	if err := BaoKeyImport(b, []byte(`{"unseal_keys_b64":[],"token":"x"}`)); err == nil {
		t.Fatal("leerer Schlüssel angenommen")
	}
	// b hat einen eigenen alten Tresor: der Schlüssel wandert beiseite.
	if err := saveBaoState(b.baoFile(), &BaoState{Keys: []string{"alt"}, Token: "s.alt"}); err != nil {
		t.Fatal(err)
	}
	if err := BaoKeyImport(b, raw); err != nil {
		t.Fatal(err)
	}
	st, err := loadBaoState(b.baoFile())
	if err != nil || st.Token != "s.hostd" || st.Keys[0] != "k1" {
		t.Fatalf("übernommen: %+v %v", st, err)
	}
	alt, _ := filepath.Glob(b.baoFile() + ".alt-*")
	if len(alt) != 1 {
		t.Fatalf("alter Schlüssel nicht aufgehoben: %v", alt)
	}
	if fi, _ := os.Stat(b.baoFile()); fi.Mode().Perm() != 0o600 {
		t.Fatalf("Rechte %v", fi.Mode().Perm())
	}
	// Gleicher Schlüssel noch einmal: keine weitere Sicherung.
	if err := BaoKeyImport(b, raw); err != nil {
		t.Fatal(err)
	}
	if alt, _ = filepath.Glob(b.baoFile() + ".alt-*"); len(alt) != 1 {
		t.Fatalf("doppelt aufgehoben: %v", alt)
	}
}

func TestStatusKV(t *testing.T) {
	got := StatusKV(map[string]any{"cluster": true, "role": "leader", "nested": map[string]any{"x": 1}, "n": 2})
	want := []string{"cluster=true", "n=2", "role=leader"}
	sort.Strings(want)
	if strings.Join(got, ",") != strings.Join(want, ",") {
		t.Fatalf("%v", got)
	}
}
