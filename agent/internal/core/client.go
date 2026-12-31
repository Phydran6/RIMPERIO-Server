// ---------------------------------------------------------------------------
// Datei:        client.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.31.12.00.00
//
// Beschreibung: Der schmale HTTP-Weg zum Server. Anmeldung (enroll), Check-in
//               mit Messwerten, Inventur, Ergebnisse, Abmeldung und der
//               kurze Gruß vor dem Ausschalten (Goodbye). Immer HTTPS mit dem
//               persönlichen Agent-Token im Authorization-Header; -insecure
//               nur fürs Labor mit Selbstzertifikat. Mit dem Check-in gehen
//               RAID, Hardware-Zustand und (auf Hyper-V-Hosts) der
//               Hypervisor-Bericht mit.
// ---------------------------------------------------------------------------

package core

import (
	"bytes"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/Phydran6/RIMPERIO-Server/agent/internal/family"
)

type Client struct {
	BaseURL  string
	Token    string
	http     *http.Client
	insecure bool

	// Ausweichziele im Cluster (siehe cluster.go), je Knoten ein Client.
	nodeMu   sync.Mutex
	nodeHTTP map[string]*http.Client
}

func NewClient(baseURL, token string, insecure bool) *Client {
	tr := &http.Transport{
		Proxy: http.ProxyFromEnvironment,
		// Kurzer Verbindungsaufbau: antwortet die Cluster-Adresse nicht, soll
		// der Agent schnell auf einen Knoten ausweichen können.
		DialContext:         (&net.Dialer{Timeout: 10 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
		TLSHandshakeTimeout: 10 * time.Second,
	}
	if insecure {
		tr.TLSClientConfig = &tls.Config{InsecureSkipVerify: true} // #nosec G402 — bewusst, nur mit -insecure
	}
	return &Client{
		BaseURL:  strings.TrimRight(baseURL, "/"),
		Token:    token,
		http:     &http.Client{Timeout: 60 * time.Second, Transport: tr},
		insecure: insecure,
	}
}

// withTimeout liefert einen Client mit anderer Zeitgrenze (gleiche Ziele).
func (c *Client) withTimeout(d time.Duration) *Client {
	hc := *c.http
	hc.Timeout = d
	return &Client{BaseURL: c.BaseURL, Token: c.Token, http: &hc, insecure: c.insecure}
}

// --- Datenformen (Gegenstück zu backend/app/schemas.py) --------------------
type EnrollRequest struct {
	EnrollSecret string `json:"enroll_secret"`
	Hostname     string `json:"hostname"`
	OS           string `json:"os"`
	Platform     string `json:"platform"`
	Arch         string `json:"arch"`
	Version      string `json:"version"`
	LocalIP      string `json:"local_ip"`
	Site         string `json:"site"`
	Description  string `json:"description"`
}

type EnrollResponse struct {
	AgentUID        string `json:"agent_uid"`
	AgentToken      string `json:"agent_token"`
	CheckinInterval int    `json:"checkin_interval"`
}

type CheckinRequest struct {
	Version   string     `json:"version"`
	LocalIP   string     `json:"local_ip"`
	PublicIP  string     `json:"public_ip,omitempty"`
	Telemetry *Telemetry `json:"telemetry,omitempty"`
	// Erster Check-in nach dem Start: Der Server bricht Aufträge ab, die
	// noch als "läuft" stehen — der alte Prozess meldet sie nicht mehr.
	Restarted bool `json:"restarted,omitempty"`
	// RAID-Zustand (raid.go), alle 5 Minuten; der Server macht Alarme daraus.
	Raid *RaidReport `json:"raid,omitempty"`
	// Hardware-Zustand (SMART, RAM, Treiber, Abstürze) – alle 15 Minuten
	HwHealth *HwHealth `json:"hwhealth,omitempty"`
	// Hypervisor (Hyper-V, hyperv.go) – alle 5 Minuten, nur auf Hypervisoren
	Hypervisor *HvReport `json:"hypervisor,omitempty"`
	// Was der Rauschfilter seit dem letzten Check-in weggelassen hat (Regel → Zeilen)
	LogNoise map[string]int `json:"log_noise,omitempty"`
	// Kindersicherung: Benutzer und Minuten (internal/family)
	Family *family.Report `json:"family,omitempty"`
}

type WaitResponse struct {
	Commands []PendingCommand `json:"commands"`
	Relay    []RelayRequest   `json:"relay"`  // ab Server 0.5.0: weitergeleitete HTTP-Anfragen
	Family   *family.Orders   `json:"family"` // ab Server 0.67.0: neuer Plan der Kindersicherung
}

// waitRequest kündigt an, was der Agent kann (z. B. "relay").
type waitRequest struct {
	Caps []string `json:"caps"`
}

// ErrNoWait: Der Server kennt die Warte-Verbindung nicht (älterer Server).
var ErrNoWait = errors.New("Server ohne Sofort-Zustellung")

type PendingCommand struct {
	ID      int    `json:"id"`
	Shell   string `json:"shell"`
	Command string `json:"command"`
	Timeout int    `json:"timeout"`
	Kind    string `json:"kind"` // shell | patch_scan | patch_apply | docker_scan | docker_update | docker_release | health_snapshot | reboot | software_inventory | uninstall | tunnel

	// Wohin die Ausgabe schon beim Entstehen geht (progress.go).
	out, errOut io.Writer
}

type CheckSpec struct {
	ID       int            `json:"id"`
	Type     string         `json:"type"`
	Params   map[string]any `json:"params"`
	Interval int            `json:"interval"`
}

type CheckinResponse struct {
	Interval     int              `json:"interval"`
	OfflineAfter int              `json:"offline_after"`
	Commands     []PendingCommand `json:"commands"`
	Checks       []CheckSpec      `json:"checks"`
	Snmp         []SnmpTask       `json:"snmp"`
	// Logs über den Agent. Fehlt bei älteren Servern — dann bleibt es aus.
	Logs *LogSettings `json:"logs"`
	// Cluster: Adressen beider Knoten als Ausweichziele. Fehlt ohne Cluster.
	Cluster *ClusterInfo `json:"cluster,omitempty"`
	// Kindersicherung. Fehlt bei älteren Servern — dann gilt der letzte Plan.
	Family *family.Orders `json:"family"`
}

// ClusterInfo kommt mit dem Check-in, wenn der Server ein Cluster ist.
type ClusterInfo struct {
	Nodes []string `json:"nodes"`
}

type CommandResult struct {
	ID       int    `json:"id"`
	Status   string `json:"status"`
	ExitCode *int   `json:"exit_code"`
	Stdout   string `json:"stdout"`
	Stderr   string `json:"stderr"`
}

type CheckResultOut struct {
	CheckID int    `json:"check_id"`
	Status  string `json:"status"` // pass | fail | unknown
	Value   string `json:"value"`
	Output  string `json:"output,omitempty"`
}

// HTTPError ist eine Antwort außerhalb von 2xx. Der Text entspricht der
// früheren Fehlermeldung; dazu Status und Retry-After zum Auswerten.
type HTTPError struct {
	Method     string
	Path       string
	Status     int
	Body       string
	RetryAfter time.Duration
}

func (e *HTTPError) Error() string {
	return fmt.Sprintf("%s %s: HTTP %d: %s", e.Method, e.Path, e.Status, e.Body)
}

// doJSON schickt body als JSON und liest die Antwort in out (falls != nil).
// Im Cluster: antwortet die Cluster-Adresse nicht (Netzfehler, kein
// HTTP-Fehler), geht dieselbe Anfrage der Reihe nach an die Knoten.
func (c *Client) doJSON(method, path, bearer string, body, out any) error {
	var raw []byte
	if body != nil {
		var err error
		if raw, err = json.Marshal(body); err != nil {
			return err
		}
	}
	var resp *http.Response
	var lastErr error
	for _, t := range c.targets() {
		var reader io.Reader
		if body != nil {
			reader = bytes.NewReader(raw)
		}
		req, err := http.NewRequest(method, t.base+path, reader)
		if err != nil {
			return err
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("User-Agent", "rimperio-agent/"+Version)
		if bearer != "" {
			req.Header.Set("Authorization", "Bearer "+bearer)
		}
		if t.node != "" {
			req.Host = c.hostHeader()
		}
		resp, err = c.httpFor(t).Do(req)
		if err != nil {
			lastErr = err
			continue
		}
		rememberTarget(t)
		break
	}
	if resp == nil {
		return lastErr
	}
	defer resp.Body.Close()

	data, _ := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	if (resp.StatusCode == http.StatusNotFound || resp.StatusCode == http.StatusMethodNotAllowed) &&
		path == "/api/rmm/agent/wait" {
		return ErrNoWait
	}
	if resp.StatusCode < 200 || resp.StatusCode >= 300 {
		he := &HTTPError{Method: method, Path: path, Status: resp.StatusCode,
			Body: strings.TrimSpace(string(data))}
		if secs, err := strconv.Atoi(strings.TrimSpace(resp.Header.Get("Retry-After"))); err == nil && secs > 0 {
			he.RetryAfter = time.Duration(secs) * time.Second
		}
		return he
	}
	if out != nil && len(data) > 0 {
		return json.Unmarshal(data, out)
	}
	return nil
}

func (c *Client) Enroll(req EnrollRequest) (*EnrollResponse, error) {
	var res EnrollResponse
	if err := c.doJSON(http.MethodPost, "/api/rmm/agent/enroll", "", req, &res); err != nil {
		return nil, err
	}
	return &res, nil
}

func (c *Client) Checkin(req CheckinRequest) (*CheckinResponse, error) {
	var res CheckinResponse
	if err := c.doJSON(http.MethodPost, "/api/rmm/agent/checkin", c.Token, req, &res); err != nil {
		return nil, err
	}
	return &res, nil
}

// Wait hält eine Verbindung offen, bis der Server einen Auftrag hat (höchstens
// ~25 s, dann leere Liste). So kommt ein Befehl aus der Oberfläche sofort an
// statt erst beim nächsten Check-in.
func (c *Client) Wait(caps []string) (*WaitResponse, error) {
	var res WaitResponse
	if caps == nil {
		caps = []string{}
	}
	if err := c.doJSON(http.MethodPost, "/api/rmm/agent/wait", c.Token, waitRequest{Caps: caps}, &res); err != nil {
		return nil, err
	}
	return &res, nil
}

// SendRelayResults schickt Antworten weitergeleiteter Anfragen zurück. Eigene,
// längere Zeitgrenze: eine Antwort kann einige MB groß sein.
func (c *Client) SendRelayResults(results []RelayResult) error {
	if len(results) == 0 {
		return nil
	}
	return c.withTimeout(5*time.Minute).doJSON(http.MethodPost, "/api/rmm/agent/relay-results", c.Token, results, nil)
}

func (c *Client) SendInventory(inv Inventory) error {
	return c.doJSON(http.MethodPost, "/api/rmm/agent/inventory", c.Token, inv, nil)
}

func (c *Client) SendResults(results []CommandResult) error {
	if len(results) == 0 {
		return nil
	}
	return c.doJSON(http.MethodPost, "/api/rmm/agent/results", c.Token, results, nil)
}

// SendProgress schickt Ausgabe laufender Aufträge (progress.go).
func (c *Client) SendProgress(items []progressItem) error {
	return c.doJSON(http.MethodPost, "/api/rmm/agent/progress", c.Token, items, nil)
}

func (c *Client) SendCheckResults(results []CheckResultOut) error {
	if len(results) == 0 {
		return nil
	}
	return c.doJSON(http.MethodPost, "/api/rmm/agent/check-results", c.Token, results, nil)
}

func (c *Client) SendSnmpResults(results []SnmpResult) error {
	if len(results) == 0 {
		return nil
	}
	return c.doJSON(http.MethodPost, "/api/rmm/agent/snmp-results", c.Token, results, nil)
}

// SendLogs schickt ein Paket Logzeilen (journald bzw. Ereignisprotokoll).
func (c *Client) SendLogs(events []LogEvent) error {
	if len(events) == 0 {
		return nil
	}
	return c.doJSON(http.MethodPost, "/api/rmm/agent/logs", c.Token, struct {
		Events []LogEvent `json:"events"`
	}{events}, nil)
}

// Unregister meldet den Agent beim Server ab. Der Server löscht dann Messwerte,
// Befehle und Patch-Stand; ein Gerät ohne Logs verschwindet ganz.
func (c *Client) Unregister() error {
	return c.doJSON(http.MethodPost, "/api/rmm/agent/unregister", c.Token, struct{}{}, nil)
}

// Goodbye sagt dem Server, dass der Rechner gleich bewusst weg ist
// (reason: "shutdown", "sleep" oder "stop"). Dann gilt ein Arbeitsplatz als
// ausgeschaltet statt als ausgefallen. Kurze Zeitgrenze: Windows wartet beim
// Herunterfahren nicht lange, und ein Fehler hier ist kein Beinbruch.
func (c *Client) Goodbye(reason string) error {
	return c.withTimeout(3*time.Second).doJSON(http.MethodPost, "/api/rmm/agent/goodbye", c.Token,
		struct {
			Reason string `json:"reason"`
		}{reason}, nil)
}
