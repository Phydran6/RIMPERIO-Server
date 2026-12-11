package core

import (
	"crypto/tls"
	"encoding/base64"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"sync/atomic"
	"testing"
	"time"
)

func TestSpeedtestPolicy(t *testing.T) {
	t.Setenv("RIMPERIO_SPEEDTEST", "")
	if p := SpeedtestPolicy(&Config{}); p != "on" {
		t.Fatalf("Standard: %s", p)
	}
	if p := SpeedtestPolicy(&Config{Speedtest: "OFF"}); p != "off" {
		t.Fatalf("off: %s", p)
	}
	t.Setenv("RIMPERIO_SPEEDTEST", "off")
	if p := SpeedtestPolicy(&Config{}); p != "off" {
		t.Fatalf("Umgebung gewinnt: %s", p)
	}
}

func TestClampSpec(t *testing.T) {
	s, u, err := clampSpec(SpeedtestSpec{Seconds: 999, Streams: 99, Direction: "x"})
	if err != nil || u.Host != "speed.cloudflare.com" {
		t.Fatalf("Standard-Server: %v %v", u, err)
	}
	if s.Seconds != speedtestMaxSecs || s.Streams != speedtestMaxStreams || s.Direction != "both" {
		t.Fatalf("nicht gedeckelt: %+v", s)
	}
	if _, _, err := clampSpec(SpeedtestSpec{URL: "http://example.org"}); err == nil {
		t.Fatal("HTTP ohne TLS darf nicht gehen")
	}
}

func TestRunSpeedtest(t *testing.T) {
	var ups atomic.Int64
	srv := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/__down":
			n, _ := strconv.Atoi(r.URL.Query().Get("bytes"))
			w.Header().Set("Cf-Ray", "8abc-FRA")
			w.Header().Set("Content-Length", strconv.Itoa(n))
			buf := make([]byte, 32<<10)
			for n > 0 {
				k := len(buf)
				if k > n {
					k = n
				}
				if _, err := w.Write(buf[:k]); err != nil {
					return
				}
				n -= k
			}
		case "/__up":
			n, _ := io.Copy(io.Discard, r.Body)
			ups.Add(n)
		default:
			http.NotFound(w, r)
		}
	}))
	defer srv.Close()
	pool := srv.Client().Transport.(*http.Transport).TLSClientConfig.RootCAs
	old := speedClient
	speedClient = func() *http.Client {
		return &http.Client{Transport: &http.Transport{TLSClientConfig: &tls.Config{RootCAs: pool},
			TLSNextProto: map[string]func(string, *tls.Conn) http.RoundTripper{}}}
	}
	defer func() { speedClient = old }()

	started := time.Now()
	res := runSpeedtest(SpeedtestSpec{URL: srv.URL, Seconds: 1, Streams: 2})
	if res.Error != "" {
		t.Fatalf("Fehler: %s", res.Error)
	}
	if res.DownBps <= 0 || res.UpBps <= 0 || res.DownBytes <= 0 || res.UpBytes <= 0 {
		t.Fatalf("keine Werte: %+v", res)
	}
	if res.Colo != "FRA" || res.LocalIP == "" {
		t.Fatalf("Standort/Adresse fehlen: %+v", res)
	}
	if ups.Load() < res.UpBytes {
		t.Fatalf("mehr Upload gezählt (%d) als angekommen (%d)", res.UpBytes, ups.Load())
	}
	if time.Since(started) > 10*time.Second {
		t.Fatalf("Test zu lang: %s", time.Since(started))
	}

	// Über die Weiterleitung: Ergebnis als JSON im Body
	rr := executeSpeedtest("on", RelayRequest{ID: "x", Kind: "speedtest",
		Speedtest: &SpeedtestSpec{URL: srv.URL, Seconds: 1, Streams: 1, Direction: "down"}})
	raw, _ := base64.StdEncoding.DecodeString(rr.Body)
	var out SpeedtestResult
	if err := json.Unmarshal(raw, &out); err != nil || rr.Status != 200 || out.DownBps <= 0 || out.UpBps != 0 {
		t.Fatalf("Antwort: %+v %+v %v", rr, out, err)
	}
	if off := executeSpeedtest("off", RelayRequest{ID: "y"}); off.ErrorKind != "denied" {
		t.Fatalf("speedtest=off: %+v", off)
	}
}

func TestSpeedtestUnreachable(t *testing.T) {
	res := runSpeedtest(SpeedtestSpec{URL: "https://127.0.0.1:1", Seconds: 1})
	if res.Error == "" {
		t.Fatal("unerreichbarer Server muss einen Fehler melden")
	}
}
