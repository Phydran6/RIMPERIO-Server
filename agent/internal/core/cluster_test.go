// ---------------------------------------------------------------------------
// Datei:        cluster_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.12.15.30.00
//
// Beschreibung: Tests für die Ausweichziele im Cluster (cluster.go).
// ---------------------------------------------------------------------------

package core

import (
	"net"
	"net/http"
	"net/http/httptest"
	"strconv"
	"testing"
)

func resetCluster() {
	SetClusterNodes(nil)
	clusterState.Lock()
	clusterState.active = ""
	clusterState.Unlock()
}

func TestClusterNodesValidated(t *testing.T) {
	defer resetCluster()
	if !SetClusterNodes([]string{"10.0.0.11", "bad host", "x/../y", "10.0.0.11", "rimperio-n2.example.de", "10.0.0.13"}) {
		t.Fatal("Änderung nicht erkannt")
	}
	got := ClusterNodes()
	if len(got) != 2 || got[0] != "10.0.0.11" || got[1] != "rimperio-n2.example.de" {
		t.Fatalf("unerwartet: %v", got)
	}
	if SetClusterNodes([]string{"10.0.0.11", "rimperio-n2.example.de"}) {
		t.Fatal("gleiche Liste gilt als Änderung")
	}
}

func TestNoClusterOnlyPrimary(t *testing.T) {
	defer resetCluster()
	c := NewClient("https://rmm.example.de", "t", false)
	if ts := c.targets(); len(ts) != 1 || ts[0].node != "" {
		t.Fatalf("ohne Cluster nur die Cluster-Adresse: %v", ts)
	}
}

// Die Cluster-Adresse antwortet nicht -> derselbe Aufruf geht an einen Knoten,
// mit dem Host-Kopf der Cluster-Adresse.
func TestFallbackToNode(t *testing.T) {
	defer resetCluster()
	ln, err := net.Listen("tcp", "127.0.0.2:0")
	if err != nil {
		t.Skip("127.0.0.2 nicht verfügbar:", err)
	}
	port := ln.Addr().(*net.TCPAddr).Port
	var gotHost string
	srv := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		gotHost = r.Host
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"interval":60,"cluster":{"nodes":["127.0.0.3","127.0.0.2"]}}`))
	}))
	srv.Listener = ln
	srv.Start()
	defer srv.Close()

	base := "http://127.0.0.3:" + strconv.Itoa(port) // dort lauscht niemand
	SetClusterNodes([]string{"127.0.0.3", "127.0.0.2"})
	c := NewClient(base, "tok", false)
	res, err := c.Checkin(CheckinRequest{Version: "test"})
	if err != nil {
		t.Fatalf("Ausweichen fehlgeschlagen: %v", err)
	}
	if res.Cluster == nil || len(res.Cluster.Nodes) != 2 {
		t.Fatalf("Cluster-Liste fehlt: %+v", res)
	}
	if gotHost != "127.0.0.3:"+strconv.Itoa(port) {
		t.Fatalf("Host-Kopf: %q", gotHost)
	}
	// Danach steht der Knoten eine Weile vorne.
	if ts := c.targets(); ts[0].node != "127.0.0.2" {
		t.Fatalf("Ausweichziel nicht gemerkt: %v", ts)
	}
}

// HTTP-Fehler der Cluster-Adresse sind KEIN Grund auszuweichen.
func TestHTTPErrorNoFallback(t *testing.T) {
	defer resetCluster()
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, "nein", http.StatusForbidden)
	}))
	defer srv.Close()
	SetClusterNodes([]string{"127.0.0.9"})
	c := NewClient(srv.URL, "tok", false)
	_, err := c.Checkin(CheckinRequest{Version: "test"})
	if he, ok := err.(*HTTPError); !ok || he.Status != http.StatusForbidden {
		t.Fatalf("erwartet HTTP 403, bekommen %v", err)
	}
}

// Für Knoten gilt der Name der Cluster-Adresse als TLS-Servername (SNI).
func TestNodeTLSServerName(t *testing.T) {
	defer resetCluster()
	c := NewClient("https://rimperio.example.de:8443", "t", true)
	hc := c.httpFor(target{base: "https://10.0.0.11:8443", node: "10.0.0.11"})
	tr, ok := hc.Transport.(*http.Transport)
	if !ok || tr.TLSClientConfig == nil || tr.TLSClientConfig.ServerName != "rimperio.example.de" {
		t.Fatalf("ServerName falsch: %+v", tr.TLSClientConfig)
	}
	if !tr.TLSClientConfig.InsecureSkipVerify {
		t.Fatal("-insecure muss auch für Knoten gelten")
	}
	if c.hostHeader() != "rimperio.example.de:8443" {
		t.Fatalf("Host-Kopf: %q", c.hostHeader())
	}
	SetClusterNodes([]string{"10.0.0.11", "10.0.0.12"})
	ts := c.targets()
	if len(ts) != 3 || ts[1].base != "https://10.0.0.11:8443" || ts[2].base != "https://10.0.0.12:8443" {
		t.Fatalf("Ziele: %v", ts)
	}
}
