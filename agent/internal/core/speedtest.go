// ---------------------------------------------------------------------------
// Datei:        speedtest.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.10.12.00.00
//
// Beschreibung: Geschwindigkeitstest der Internetleitung am Standort des
//               Agents (Provider-Check). Der Server schickt den Auftrag über
//               die Warte-Verbindung (wie eine Weiterleitung, Art
//               "speedtest"); der Agent misst Ping, Download und Upload gegen
//               einen Speedtest-Dienst mit der Schnittstelle von
//               speed.cloudflare.com (GET /__down?bytes=N, POST /__up) und
//               schickt die Werte zurück. Was daraus wird (Vergleich mit dem
//               Modem, Störung ja/nein), entscheidet der Server.
//
//               Schutz: nur HTTPS, Dauer und Zahl der Verbindungen gedeckelt,
//               immer nur ein Test zur Zeit. In agent.json "speedtest": "off"
//               (oder RIMPERIO_SPEEDTEST=off) schaltet ihn ab.
// ---------------------------------------------------------------------------

package core

import (
	"context"
	"crypto/tls"
	"encoding/base64"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptrace"
	"net/url"
	"os"
	"sort"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

// SpeedtestSpec kommt vom Server (Feld "speedtest" einer Weiterleitung).
type SpeedtestSpec struct {
	URL       string `json:"url"`       // Basis, z. B. https://speed.cloudflare.com
	Seconds   int    `json:"seconds"`   // Dauer je Richtung
	Streams   int    `json:"streams"`   // parallele Verbindungen
	Direction string `json:"direction"` // both | down | up
	MaxMB     int    `json:"max_mb"`    // Obergrenze je Richtung (0 = keine)
}

// SpeedtestResult geht als JSON (im Body der Antwort) an den Server.
type SpeedtestResult struct {
	DownBps     float64 `json:"down_bps"`
	UpBps       float64 `json:"up_bps"`
	PingMs      float64 `json:"ping_ms"`
	JitterMs    float64 `json:"jitter_ms"`
	DownBytes   int64   `json:"down_bytes"`
	UpBytes     int64   `json:"up_bytes"`
	DownSeconds float64 `json:"down_seconds"`
	UpSeconds   float64 `json:"up_seconds"`
	LocalIP     string  `json:"local_ip,omitempty"`
	Colo        string  `json:"colo,omitempty"` // Standort des Testservers (Cloudflare: cf-ray)
	Error       string  `json:"error,omitempty"`
}

const (
	speedtestDefaultURL  = "https://speed.cloudflare.com"
	speedtestDefaultSecs = 8
	speedtestMaxSecs     = 30
	speedtestMaxStreams  = 8
	speedtestPings       = 6
	speedtestMinChunk    = 256 << 10
	speedtestMaxChunk    = 64 << 20
)

// Immer nur ein Test zur Zeit - zwei gleichzeitige würden sich die Leitung teilen.
var speedtestMu sync.Mutex

// SpeedtestPolicy: "on" (Standard) oder "off".
func SpeedtestPolicy(cfg *Config) string {
	p := strings.ToLower(strings.TrimSpace(os.Getenv("RIMPERIO_SPEEDTEST")))
	if p == "" && cfg != nil {
		p = strings.ToLower(strings.TrimSpace(cfg.Speedtest))
	}
	if p == "off" || p == "false" || p == "0" || p == "aus" {
		return "off"
	}
	return "on"
}

func clampSpec(s SpeedtestSpec) (SpeedtestSpec, *url.URL, error) {
	if strings.TrimSpace(s.URL) == "" {
		s.URL = speedtestDefaultURL
	}
	u, err := url.Parse(strings.TrimRight(strings.TrimSpace(s.URL), "/"))
	if err != nil || u.Host == "" {
		return s, nil, fmt.Errorf("ungültige Adresse des Testservers: %q", s.URL)
	}
	if u.Scheme != "https" {
		return s, nil, errors.New("der Testserver muss per HTTPS erreichbar sein")
	}
	if s.Seconds <= 0 {
		s.Seconds = speedtestDefaultSecs
	}
	if s.Seconds > speedtestMaxSecs {
		s.Seconds = speedtestMaxSecs
	}
	if s.Streams <= 0 {
		s.Streams = 4
	}
	if s.Streams > speedtestMaxStreams {
		s.Streams = speedtestMaxStreams
	}
	switch s.Direction {
	case "down", "up":
	default:
		s.Direction = "both"
	}
	if s.MaxMB < 0 {
		s.MaxMB = 0
	}
	return s, u, nil
}

// speedClient: eigene Verbindung je Strom, HTTP/1.1 (bei HTTP/2 teilten sich
// alle Ströme eine TCP-Verbindung), Proxy wie im System eingestellt.
var speedClient = defaultSpeedClient

func defaultSpeedClient() *http.Client {
	tr := &http.Transport{
		Proxy:               http.ProxyFromEnvironment,
		DialContext:         (&net.Dialer{Timeout: 10 * time.Second, KeepAlive: 30 * time.Second}).DialContext,
		TLSHandshakeTimeout: 10 * time.Second,
		TLSClientConfig:     &tls.Config{MinVersion: tls.VersionTLS12},
		TLSNextProto:        map[string]func(string, *tls.Conn) http.RoundTripper{},
		MaxIdleConnsPerHost: 1,
		DisableCompression:  true,
	}
	return &http.Client{Transport: tr}
}

func endpoint(base *url.URL, path string, bytes int64) string {
	u := *base
	u.Path = strings.TrimRight(u.Path, "/") + path
	q := url.Values{}
	if bytes >= 0 {
		q.Set("bytes", fmt.Sprint(bytes))
	}
	u.RawQuery = q.Encode()
	return u.String()
}

// runSpeedtest misst Ping, Download und Upload.
func runSpeedtest(spec SpeedtestSpec) SpeedtestResult {
	var res SpeedtestResult
	s, base, err := clampSpec(spec)
	if err != nil {
		res.Error = err.Error()
		return res
	}
	speedtestMu.Lock()
	defer speedtestMu.Unlock()

	ping, jitter, local, colo, err := measurePing(base)
	if err != nil {
		res.Error = "Testserver nicht erreichbar: " + err.Error()
		return res
	}
	res.PingMs, res.JitterMs, res.LocalIP, res.Colo = ping, jitter, local, colo
	dur := time.Duration(s.Seconds) * time.Second
	limit := int64(s.MaxMB) << 20
	if s.Direction != "up" {
		r := measure(base, dur, s.Streams, limit, false)
		res.DownBps, res.DownBytes, res.DownSeconds = r.bps, r.bytes, r.seconds
		if r.err != nil && r.bytes == 0 {
			res.Error = "Download: " + r.err.Error()
		}
	}
	if s.Direction != "down" {
		r := measure(base, dur, s.Streams, limit, true)
		res.UpBps, res.UpBytes, res.UpSeconds = r.bps, r.bytes, r.seconds
		if r.err != nil && r.bytes == 0 && res.Error == "" {
			res.Error = "Upload: " + r.err.Error()
		}
	}
	return res
}

// measurePing: Zeit bis zur Antwort auf eine leere Anfrage (bestehende
// Verbindung, die erste baut sie auf und zählt nicht). Median und Schwankung.
func measurePing(base *url.URL) (ping, jitter float64, local, colo string, err error) {
	c := speedClient()
	defer c.CloseIdleConnections()
	var samples []float64
	for i := 0; i <= speedtestPings; i++ {
		ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
		var start, first time.Time
		trace := &httptrace.ClientTrace{
			GotConn: func(info httptrace.GotConnInfo) {
				if a, ok := info.Conn.LocalAddr().(*net.TCPAddr); ok && local == "" {
					local = a.IP.String()
				}
				start = time.Now()
			},
			GotFirstResponseByte: func() { first = time.Now() },
		}
		req, rerr := http.NewRequestWithContext(httptrace.WithClientTrace(ctx, trace), http.MethodGet,
			endpoint(base, "/__down", 0), nil)
		if rerr != nil {
			cancel()
			return 0, 0, "", "", rerr
		}
		req.Header.Set("User-Agent", "rimperio-agent/"+Version)
		resp, derr := c.Do(req)
		if derr != nil {
			cancel()
			if i == 0 {
				return 0, 0, "", "", derr
			}
			continue
		}
		_, _ = io.Copy(io.Discard, resp.Body)
		resp.Body.Close()
		cancel()
		if colo == "" {
			colo = coloOf(resp.Header)
		}
		if resp.StatusCode >= 400 {
			return 0, 0, local, colo, fmt.Errorf("Testserver antwortet mit HTTP %d", resp.StatusCode)
		}
		if i == 0 || start.IsZero() || first.IsZero() {
			continue // Verbindungsaufbau zählt nicht
		}
		samples = append(samples, float64(first.Sub(start).Microseconds())/1000)
	}
	if len(samples) == 0 {
		return 0, 0, local, colo, errors.New("keine Antwort")
	}
	sorted := append([]float64(nil), samples...)
	sort.Float64s(sorted)
	ping = sorted[len(sorted)/2]
	for i := 1; i < len(samples); i++ {
		d := samples[i] - samples[i-1]
		if d < 0 {
			d = -d
		}
		jitter += d
	}
	if len(samples) > 1 {
		jitter /= float64(len(samples) - 1)
	}
	return round2(ping), round2(jitter), local, colo, nil
}

// coloOf: Standort des Testservers - Cloudflare hängt ihn an cf-ray an ("…-FRA").
func coloOf(h http.Header) string {
	if ray := h.Get("Cf-Ray"); ray != "" {
		if i := strings.LastIndex(ray, "-"); i >= 0 && i < len(ray)-1 {
			return ray[i+1:]
		}
	}
	return h.Get("Cf-Meta-Colo")
}

func round2(f float64) float64 { return float64(int64(f*100+0.5)) / 100 }

type phase struct {
	bps     float64
	bytes   int64
	seconds float64
	err     error
}

// measure lässt `streams` Verbindungen `dur` lang laden (oder senden). Gezählt
// wird nach einer Anlaufzeit (TCP-Slow-Start), damit der Wert die Leitung
// zeigt und nicht den Verbindungsaufbau. Beim Upload zählen nur Pakete, die
// der Server vollständig bestätigt hat - sonst zählten die Puffer des
// Betriebssystems mit und der Wert wäre zu hoch.
func measure(base *url.URL, dur time.Duration, streams int, limit int64, upload bool) phase {
	ctx, cancel := context.WithTimeout(context.Background(), dur)
	defer cancel()
	warm := dur / 4
	if warm > 2*time.Second {
		warm = 2 * time.Second
	}
	start := time.Now()
	warmAt := start.Add(warm)
	var total, counted atomic.Int64 // alle Bytes / Bytes nach der Anlaufzeit
	var lastDone atomic.Int64       // Upload: Zeitpunkt der letzten Bestätigung (ns seit start)
	var firstErr error
	var errMu sync.Mutex
	setErr := func(err error) {
		if err == nil || errors.Is(err, context.DeadlineExceeded) || errors.Is(err, context.Canceled) {
			return
		}
		errMu.Lock()
		if firstErr == nil {
			firstErr = err
		}
		errMu.Unlock()
	}
	add := func(n int64) {
		t := total.Add(n)
		if time.Now().After(warmAt) {
			counted.Add(n)
		}
		if limit > 0 && t >= limit {
			cancel()
		}
	}
	var wg sync.WaitGroup
	for i := 0; i < streams; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			c := speedClient()
			defer c.CloseIdleConnections()
			chunk := int64(speedtestMinChunk)
			for ctx.Err() == nil {
				t0 := time.Now()
				var err error
				if upload {
					err = uploadChunk(ctx, c, base, chunk, func(n int64) {
						add(n)
						lastDone.Store(int64(time.Since(start)))
					})
				} else {
					err = downloadChunk(ctx, c, base, chunk, add)
				}
				if err != nil {
					setErr(err)
					if ctx.Err() == nil {
						// Fehler, aber Zeit übrig: kurz warten, nicht im Kreis drehen.
						select {
						case <-ctx.Done():
						case <-time.After(300 * time.Millisecond):
						}
					}
					continue
				}
				// Paketgröße so wählen, dass eine Anfrage etwa eine halbe Sekunde dauert.
				if time.Since(t0) < 250*time.Millisecond && chunk < speedtestMaxChunk {
					chunk *= 2
				}
			}
		}()
	}
	wg.Wait()
	elapsed := time.Since(start)
	p := phase{bytes: total.Load(), err: firstErr}
	end := elapsed
	if upload {
		end = time.Duration(lastDone.Load())
	}
	p.seconds = round2(end.Seconds())
	window := end - warm
	if window > 200*time.Millisecond && counted.Load() > 0 {
		p.bps = float64(counted.Load()) * 8 / window.Seconds()
	} else if end > 0 {
		// Zu kurz für eine Anlaufzeit (Grenze erreicht): alles zählt.
		p.bps = float64(p.bytes) * 8 / end.Seconds()
	}
	p.bps = float64(int64(p.bps))
	return p
}

func downloadChunk(ctx context.Context, c *http.Client, base *url.URL, size int64, add func(int64)) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, endpoint(base, "/__down", size), nil)
	if err != nil {
		return err
	}
	req.Header.Set("User-Agent", "rimperio-agent/"+Version)
	resp, err := c.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 400 {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	buf := make([]byte, 64<<10)
	for {
		n, rerr := resp.Body.Read(buf)
		if n > 0 {
			add(int64(n))
		}
		if rerr == io.EOF {
			return nil
		}
		if rerr != nil {
			return rerr
		}
	}
}

// zeroReader liefert size Nullbytes (Cloudflare komprimiert nicht).
type zeroReader struct{ left int64 }

func (z *zeroReader) Read(p []byte) (int, error) {
	if z.left <= 0 {
		return 0, io.EOF
	}
	n := int64(len(p))
	if n > z.left {
		n = z.left
	}
	clear(p[:n])
	z.left -= n
	return int(n), nil
}

func uploadChunk(ctx context.Context, c *http.Client, base *url.URL, size int64, done func(int64)) error {
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint(base, "/__up", -1), &zeroReader{left: size})
	if err != nil {
		return err
	}
	req.ContentLength = size
	req.Header.Set("Content-Type", "application/octet-stream")
	req.Header.Set("User-Agent", "rimperio-agent/"+Version)
	resp, err := c.Do(req)
	if err != nil {
		return err
	}
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 1<<20))
	resp.Body.Close()
	if resp.StatusCode >= 400 {
		return fmt.Errorf("HTTP %d", resp.StatusCode)
	}
	done(size)
	return nil
}

// executeSpeedtest beantwortet eine Weiterleitung der Art "speedtest".
func executeSpeedtest(policy string, r RelayRequest) RelayResult {
	start := time.Now()
	res := RelayResult{ID: r.ID}
	if policy == "off" {
		res.Error, res.ErrorKind = "Speedtest ist auf diesem Agent abgeschaltet (speedtest=off)", "denied"
		res.Ms = time.Since(start).Milliseconds()
		return res
	}
	spec := SpeedtestSpec{}
	if r.Speedtest != nil {
		spec = *r.Speedtest
	}
	out := runSpeedtest(spec)
	data, _ := json.Marshal(out)
	res.Status = http.StatusOK
	res.Headers = map[string][]string{"Content-Type": {"application/json"}}
	res.Body = base64.StdEncoding.EncodeToString(data)
	res.Ms = time.Since(start).Milliseconds()
	return res
}
