// ---------------------------------------------------------------------------
// Datei:        cluster.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.12.15.30.00
//
// Beschreibung: Ausweichziele im RIMPERIO-Cluster. Der Agent spricht immer
//               die Cluster-Adresse an (Cluster-IP oder DNS-Name). Antwortet
//               sie nicht (Netzfehler, kein HTTP-Fehler), probiert er die
//               Adressen beider Knoten der Reihe nach - mit dem Namen der
//               Cluster-Adresse für TLS (SNI) und im Host-Kopf, denn beide
//               Knoten haben dasselbe Zertifikat. Die Liste schickt der Server
//               mit jedem Check-in; sie liegt auch in agent.json, damit sie
//               einen Neustart übersteht, wenn die Cluster-Adresse gerade
//               nicht antwortet.
// ---------------------------------------------------------------------------

package core

import (
	"crypto/tls"
	"net"
	"net/http"
	"net/url"
	"slices"
	"strings"
	"sync"
	"time"
)

// Wie lange ein Ausweichziel bevorzugt wird, bevor die Cluster-Adresse
// wieder zuerst probiert wird.
const clusterStickiness = 5 * time.Minute

var clusterState struct {
	sync.Mutex
	nodes      []string  // Adressen der Knoten (IP oder Name, ohne Port)
	active     string    // zuletzt erfolgreiches Ausweichziel, "" = Cluster-Adresse
	activeTill time.Time // bis dahin das Ausweichziel zuerst
}

// SetClusterNodes setzt die Ausweichziele (vom Server oder aus agent.json).
// Liefert true, wenn sich die Liste geändert hat.
func SetClusterNodes(nodes []string) bool {
	clean := make([]string, 0, len(nodes))
	for _, n := range nodes {
		n = strings.TrimSpace(n)
		if validNodeHost(n) && !slices.Contains(clean, n) {
			clean = append(clean, n)
		}
		if len(clean) == 2 { // höchstens zwei Knoten
			break
		}
	}
	clusterState.Lock()
	defer clusterState.Unlock()
	if slices.Equal(clean, clusterState.nodes) {
		return false
	}
	clusterState.nodes = clean
	if !slices.Contains(clean, clusterState.active) {
		clusterState.active = ""
	}
	return true
}

// ClusterNodes liefert die aktuellen Ausweichziele.
func ClusterNodes() []string {
	clusterState.Lock()
	defer clusterState.Unlock()
	return slices.Clone(clusterState.nodes)
}

// validNodeHost lässt nur IP-Adressen und Hostnamen durch - nie Pfade,
// Benutzer oder Ports, die der Server unterschieben könnte.
func validNodeHost(h string) bool {
	if h == "" || len(h) > 253 {
		return false
	}
	if net.ParseIP(h) != nil {
		return true
	}
	for _, label := range strings.Split(h, ".") {
		if label == "" || len(label) > 63 {
			return false
		}
		for _, r := range label {
			if !(r == '-' || (r >= 'a' && r <= 'z') || (r >= 'A' && r <= 'Z') || (r >= '0' && r <= '9')) {
				return false
			}
		}
	}
	return true
}

// target ist ein Ziel für eine Anfrage: die Cluster-Adresse oder ein Knoten.
type target struct {
	base string // Basis-URL, an die der Pfad gehängt wird
	node string // "" = Cluster-Adresse
}

// targets liefert die Reihenfolge der Versuche für diese Anfrage.
func (c *Client) targets() []target {
	primary := target{base: c.BaseURL}
	clusterState.Lock()
	nodes := slices.Clone(clusterState.nodes)
	active, till := clusterState.active, clusterState.activeTill
	clusterState.Unlock()
	if len(nodes) == 0 {
		return []target{primary}
	}
	u, err := url.Parse(c.BaseURL)
	if err != nil || u.Host == "" {
		return []target{primary}
	}
	fallbacks := make([]target, 0, len(nodes))
	for _, n := range nodes {
		if strings.EqualFold(n, u.Hostname()) {
			continue // die Cluster-Adresse ist selbst ein Knoten
		}
		alt := *u
		if port := u.Port(); port != "" {
			alt.Host = net.JoinHostPort(n, port)
		} else {
			alt.Host = net.JoinHostPort(n, defaultPort(u.Scheme))
		}
		fallbacks = append(fallbacks, target{base: strings.TrimRight(alt.String(), "/"), node: n})
	}
	// Zuletzt erfolgreiches Ausweichziel eine Weile zuerst - dann wieder die
	// Cluster-Adresse, damit der Agent zurückkehrt, sobald sie wieder antwortet.
	if active != "" && time.Now().Before(till) {
		for i, f := range fallbacks {
			if f.node == active {
				ordered := append([]target{f}, primary)
				ordered = append(ordered, fallbacks[:i]...)
				return append(ordered, fallbacks[i+1:]...)
			}
		}
	}
	return append([]target{primary}, fallbacks...)
}

func defaultPort(scheme string) string {
	if scheme == "http" {
		return "80"
	}
	return "443"
}

// remember merkt sich, welches Ziel zuletzt geantwortet hat.
func rememberTarget(t target) {
	clusterState.Lock()
	defer clusterState.Unlock()
	if t.node == "" {
		if clusterState.active != "" {
			logf("Cluster-Adresse antwortet wieder.")
		}
		clusterState.active = ""
		return
	}
	if clusterState.active != t.node {
		logf("Cluster-Adresse antwortet nicht — weiche auf Knoten %s aus.", t.node)
	}
	clusterState.active = t.node
	clusterState.activeTill = time.Now().Add(clusterStickiness)
}

// httpFor liefert den HTTP-Client für ein Ziel. Für Knoten mit dem Namen der
// Cluster-Adresse als TLS-Servername (Zertifikat passt auf beide Knoten).
func (c *Client) httpFor(t target) *http.Client {
	if t.node == "" {
		return c.http
	}
	c.nodeMu.Lock()
	defer c.nodeMu.Unlock()
	if c.nodeHTTP == nil {
		c.nodeHTTP = map[string]*http.Client{}
	}
	if hc, ok := c.nodeHTTP[t.node]; ok {
		return hc
	}
	serverName := ""
	if u, err := url.Parse(c.BaseURL); err == nil {
		serverName = u.Hostname()
	}
	tr := &http.Transport{
		Proxy:               http.ProxyFromEnvironment,
		DialContext:         (&net.Dialer{Timeout: 10 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
		TLSHandshakeTimeout: 10 * time.Second,
		TLSClientConfig: &tls.Config{
			ServerName:         serverName,
			InsecureSkipVerify: c.insecure, // #nosec G402 — nur mit -insecure, wie beim Hauptweg
			MinVersion:         tls.VersionTLS12,
		},
	}
	hc := &http.Client{Timeout: c.http.Timeout, Transport: tr}
	c.nodeHTTP[t.node] = hc
	return hc
}

// hostHeader ist der Host-Kopf für Anfragen an einen Knoten: der der
// Cluster-Adresse, damit Caddy die richtige Seite und das Zertifikat wählt.
func (c *Client) hostHeader() string {
	if u, err := url.Parse(c.BaseURL); err == nil {
		return u.Host
	}
	return ""
}
