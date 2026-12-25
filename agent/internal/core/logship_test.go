// ---------------------------------------------------------------------------
// Datei:        logship_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.25.07.03.46
//
// Beschreibung: Tests für den Log-Versand: journald-JSON und Windows-XML
//               zerlegen, Senden mit Wiederholung/Verwerfen, Leseposition
//               rückt erst nach Erfolg vor.
// ---------------------------------------------------------------------------

package core

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"
)

func TestParseJournalLine(t *testing.T) {
	line := []byte(`{"__CURSOR":"s=abc;i=1","__REALTIME_TIMESTAMP":"1764374400000000","PRIORITY":"3",` +
		`"SYSLOG_FACILITY":"3","SYSLOG_IDENTIFIER":"pvedaemon","_SYSTEMD_UNIT":"pvedaemon.service",` +
		`"MESSAGE":"authentication  failure;\n rhost=::ffff:10.0.0.5 user=root@pam"}`)
	ev, cur := parseJournalLine(line, newLogSieve(6, nil))
	if cur != "s=abc;i=1" {
		t.Fatalf("cursor = %q", cur)
	}
	if ev == nil {
		t.Fatal("kein Ereignis")
	}
	if ev.Level != "error" || ev.Source != "pvedaemon.service/pvedaemon" {
		t.Fatalf("level/source = %q/%q", ev.Level, ev.Source)
	}
	if ev.Message != "authentication failure; rhost=::ffff:10.0.0.5 user=root@pam" {
		t.Fatalf("message = %q", ev.Message)
	}
	if ev.Timestamp == nil || ev.Timestamp.Unix() != 1764374400 {
		t.Fatalf("timestamp = %v", ev.Timestamp)
	}
	if ev.Facility == nil || *ev.Facility != 3 {
		t.Fatalf("facility = %v", ev.Facility)
	}
}

func TestParseJournalLineFilteredKeepsCursor(t *testing.T) {
	sieve := newLogSieve(6, nil)
	ev, cur := parseJournalLine([]byte(`{"__CURSOR":"c2","PRIORITY":"7","MESSAGE":"debug"}`), sieve)
	if ev != nil || cur != "c2" {
		t.Fatalf("gefiltert: ev=%v cur=%q", ev, cur)
	}
	// Binäre Meldung als Bytefolge
	ev, _ = parseJournalLine([]byte(`{"__CURSOR":"c3","PRIORITY":"6","_COMM":"kernel","MESSAGE":[104,105]}`), sieve)
	if ev == nil || ev.Message != "hi" || ev.Source != "kernel" {
		t.Fatalf("bytes: %+v", ev)
	}
	if ev, cur := parseJournalLine([]byte(`kein json`), sieve); ev != nil || cur != "" {
		t.Fatal("Müll muss ignoriert werden")
	}
}

func testSieve(t *testing.T, windows bool, minLevel string) *logSieve {
	t.Helper()
	return newLogSieve(minPrioFor(minLevel), noiseFilters(t, NoiseSettings{Mode: "standard"})[windows])
}

func TestJournalNoise(t *testing.T) {
	sieve := testSieve(t, false, "info")
	line := func(prio, unit, ident, uptime, msg string) []byte {
		return []byte(`{"__CURSOR":"c","PRIORITY":"` + prio + `","_SYSTEMD_UNIT":"` + unit + `","SYSLOG_IDENTIFIER":"` + ident +
			`","__MONOTONIC_TIMESTAMP":"99000000000","_SOURCE_MONOTONIC_TIMESTAMP":"` + uptime + `","MESSAGE":"` + msg + `"}`)
	}
	if ev, cur := parseJournalLine(line("6", "cron.service", "CRON", "", "(root) CMD (true)"), sieve); ev != nil || cur != "c" {
		t.Fatalf("Cron-Aufruf muss wegfallen, die Position aber vorrücken: %v %q", ev, cur)
	}
	// Bekannter Fehlalarm: kommt an, aber nur noch als Info …
	scan := line("3", "ssh.service", "sshd", "", "error: kex_exchange_identification: Connection closed by remote host")
	if ev, _ := parseJournalLine(scan, sieve); ev == nil || ev.Level != "info" {
		t.Fatalf("Portscan muss als Info ankommen: %+v", ev)
	}
	// … und gar nicht, wenn erst ab Warnung gewünscht ist.
	if ev, _ := parseJournalLine(scan, testSieve(t, false, "warning")); ev != nil {
		t.Fatalf("Portscan ab Warnung: %+v", ev)
	}
	// Beim Hochfahren zählt die Uhr des Kernels, nicht die von journald.
	if ev, _ := parseJournalLine(line("6", "", "kernel", "1234567", "usb 1-1: new high-speed USB device"), sieve); ev != nil {
		t.Fatalf("Meldung vom Hochfahren muss wegfallen: %+v", ev)
	}
	if ev, _ := parseJournalLine(line("6", "", "kernel", "86400000000", "usb 1-1: new high-speed USB device"), sieve); ev == nil {
		t.Fatal("später angestecktes USB-Gerät muss ankommen")
	}
	if len(sieve.skipped) != 2 || sieve.skipped["cron"] != 1 || sieve.skipped["kernel.boot"] != 1 {
		t.Fatalf("gezählt = %v", sieve.skipped)
	}
}

func TestWinEventNoise(t *testing.T) {
	event := func(channel, provider, id, level, data string) *winEvent {
		we, err := parseWinEventXML([]byte(`<Event><System><Provider Name='`+provider+`'/><EventID>`+id+`</EventID><Level>`+level+
			`</Level><EventRecordID>1</EventRecordID><Channel>`+channel+`</Channel></System><EventData>`+data+`</EventData></Event>`), channel)
		if err != nil {
			t.Fatal(err)
		}
		return we
	}
	sieve := testSieve(t, true, "info")
	audit := "Microsoft-Windows-Security-Auditing"
	service := event("Security", audit, "4624", "0", `<Data Name='TargetUserName'>PC02$</Data><Data Name='LogonType'>3</Data>`)
	if sieve.passEvent(service) || service.Prio <= 7 {
		t.Fatalf("Netzwerkanmeldung muss wegfallen: %+v", service)
	}
	remote := event("Security", audit, "4624", "0", `<Data Name='TargetUserName'>anna</Data><Data Name='LogonType'>10</Data>`)
	if !sieve.passEvent(remote) || remote.Event.Level != "info" {
		t.Fatalf("Remotedesktop-Anmeldung muss bleiben: %+v", remote)
	}
	dcom := event("System", "Microsoft-Windows-DistributedCOM", "10010", "2", "")
	if !sieve.passEvent(dcom) || dcom.Event.Level != "info" || dcom.Prio != 6 {
		t.Fatalf("DCOM-Zeitüberschreitung gilt als Info: %+v", dcom)
	}
	crash := event("System", "Service Control Manager", "7034", "2", "")
	if !sieve.passEvent(crash) || crash.Event.Level != "error" {
		t.Fatalf("abgestürzter Dienst muss Fehler bleiben: %+v", crash)
	}
	if len(sieve.skipped) != 1 || sieve.skipped["win.logon"] != 1 {
		t.Fatalf("gezählt = %v", sieve.skipped)
	}
}

func TestParseWinEventXML(t *testing.T) {
	raw := `<Event xmlns='http://schemas.microsoft.com/win/2004/08/events/event'><System>` +
		`<Provider Name='Service Control Manager'/><EventID Qualifiers='16384'>7036</EventID>` +
		`<Level>2</Level><Keywords>0x8080000000000000</Keywords>` +
		`<TimeCreated SystemTime='2026-11-29T10:00:00.1234567Z'/><EventRecordID>4711</EventRecordID>` +
		`<Channel>System</Channel></System><EventData><Data Name='param1'>Druckwarteschlange</Data>` +
		`<Data Name='param2'>beendet</Data></EventData></Event>`
	we, err := parseWinEventXML([]byte(raw), "System")
	if err != nil {
		t.Fatal(err)
	}
	if we.Record != 4711 || we.Event.Level != "error" || we.Event.Source != "System/Service Control Manager" {
		t.Fatalf("%+v", we)
	}
	if we.Event.EventID == nil || *we.Event.EventID != 7036 {
		t.Fatal("event_id fehlt")
	}
	if we.Event.Message != "param1=Druckwarteschlange param2=beendet" {
		t.Fatalf("message = %q", we.Event.Message)
	}
	we.setMessage("")
	if we.Event.Message != "param1=Druckwarteschlange param2=beendet" {
		t.Fatalf("ohne Text von Windows bleiben die Daten: %q", we.Event.Message)
	}
	we.setMessage("Der Dienst \"Druckwarteschlange\"\r\n wurde beendet.")
	if we.Event.Message != `Der Dienst "Druckwarteschlange" wurde beendet.` {
		t.Fatalf("formatiert = %q", we.Event.Message)
	}
	// Sicherheitsprotokoll: Stufe 0, Überwachung fehlgeschlagen → Warnung
	sec := `<Event><System><Provider Name='Microsoft-Windows-Security-Auditing'/><EventID>4625</EventID>` +
		`<Level>0</Level><Keywords>0x8010000000000000</Keywords><EventRecordID>9</EventRecordID>` +
		`<Channel>Security</Channel></System></Event>`
	we, _ = parseWinEventXML([]byte(sec), "Security")
	if we.Event.Level != "warning" || we.Event.Message != "(ohne Text)" {
		t.Fatalf("Audit Failure = %+v", we.Event)
	}
}

var fastTiming = logTiming{poll: 10 * time.Millisecond, catchup: 10 * time.Millisecond,
	maxBackoff: 20 * time.Millisecond, oldServer: 20 * time.Millisecond, idle: 10 * time.Millisecond}

// fakeReader liefert vorgegebene Pakete und zählt Commits.
type fakeReader struct {
	mu        sync.Mutex
	batches   [][]LogEvent
	committed []string
	reads     int
	skip      string // Regel, die bei jedem Lesen eine Zeile weglässt
}

func (f *fakeReader) Read(sieve *logSieve, max int) ([]LogEvent, string, bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.reads++
	if f.skip != "" {
		sieve.skipped[f.skip]++
	}
	n := len(f.committed)
	if n >= len(f.batches) {
		return nil, "", false, nil
	}
	return f.batches[n], "pos" + string(rune('A'+n)), false, nil
}
func (f *fakeReader) Commit(pos string) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.committed = append(f.committed, pos)
	return nil
}
func (f *fakeReader) Reset() error { return nil }
func (f *fakeReader) Name() string { return "fake" }

func TestSendLogsOutcomes(t *testing.T) {
	status := http.StatusOK
	var got []LogEvent
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/rmm/agent/logs" || r.Header.Get("Authorization") != "Bearer tok" {
			t.Errorf("falscher Aufruf %s %s", r.URL.Path, r.Header.Get("Authorization"))
		}
		var body struct {
			Events []LogEvent `json:"events"`
		}
		_ = json.NewDecoder(r.Body).Decode(&body)
		got = body.Events
		if status == http.StatusServiceUnavailable {
			w.Header().Set("Retry-After", "7")
		}
		w.WriteHeader(status)
		_, _ = w.Write([]byte(`{"accepted":1}`))
	}))
	defer srv.Close()
	c := NewClient(srv.URL, "tok", false)
	evs := []LogEvent{{Level: "info", Message: "hallo"}}

	if _, out := sendLogs(c, evs); out != "ok" || len(got) != 1 || got[0].Message != "hallo" {
		t.Fatalf("ok: %s %+v", out, got)
	}
	status = http.StatusUnprocessableEntity
	if _, out := sendLogs(c, evs); out != "drop" {
		t.Fatalf("422 → %s", out)
	}
	status = http.StatusNotFound
	if _, out := sendLogs(c, evs); out != "oldserver" {
		t.Fatalf("404 → %s", out)
	}
	status = http.StatusServiceUnavailable
	if wait, out := sendLogs(c, evs); out != "retry" || wait != 7*time.Second {
		t.Fatalf("503 → %s %v", out, wait)
	}
	status = http.StatusInternalServerError
	if _, out := sendLogs(c, evs); out != "retry" {
		t.Fatalf("500 → %s", out)
	}
}

func TestHTTPErrorText(t *testing.T) {
	e := &HTTPError{Method: "POST", Path: "/x", Status: 500, Body: "kaputt"}
	if !strings.Contains(e.Error(), "HTTP 500: kaputt") {
		t.Fatal(e.Error())
	}
}

// Die Leseposition rückt erst vor, wenn der Server das Paket angenommen hat;
// nach einem Fehler kommt GENAU DIESES Paket noch einmal.
func TestShipperLoopCommitsAfterSuccess(t *testing.T) {

	var mu sync.Mutex
	calls := 0
	var seen []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		var body struct {
			Events []LogEvent `json:"events"`
		}
		_ = json.NewDecoder(r.Body).Decode(&body)
		mu.Lock()
		calls++
		n := calls
		seen = append(seen, body.Events[0].Message)
		mu.Unlock()
		if n == 1 {
			w.WriteHeader(http.StatusInternalServerError)
			return
		}
		_, _ = w.Write([]byte(`{}`))
	}))
	defer srv.Close()

	fr := &fakeReader{skip: "cron", batches: [][]LogEvent{
		{{Level: "error", Message: "eins"}},
		{{Level: "info", Message: "zwei"}},
	}}
	l := &logShipper{newReader: func() (logReader, error) { return fr, nil }, legacy: func() string { return "" },
		timing: &fastTiming}
	stop := make(chan struct{})
	l.apply(NewClient(srv.URL, "tok", false), stop, &LogSettings{Enabled: true, MinLevel: "info"})

	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		fr.mu.Lock()
		done := len(fr.committed) >= 2
		fr.mu.Unlock()
		if done {
			break
		}
		time.Sleep(5 * time.Millisecond)
	}
	close(stop)
	fr.mu.Lock()
	defer fr.mu.Unlock()
	mu.Lock()
	defer mu.Unlock()
	if len(fr.committed) < 2 || fr.committed[0] != "posA" || fr.committed[1] != "posB" {
		t.Fatalf("commits = %v", fr.committed)
	}
	if len(seen) < 3 || seen[0] != "eins" || seen[1] != "eins" || seen[2] != "zwei" {
		t.Fatalf("Lieferungen = %v (erst eins scheitert, dann eins, dann zwei)", seen)
	}
	// Das gescheiterte Paket wurde zweimal gelesen, sein Rauschen zählt einmal.
	if n := l.skipped.pending()["cron"]; n < 2 || n >= fr.reads {
		t.Fatalf("Rauschen gezählt: %d bei %d Lesevorgängen", n, fr.reads)
	}
}

// Läuft der frühere Log-Agent noch, schickt der Agent nichts.
func TestShipperSilentWithLegacyAgent(t *testing.T) {
	opened := make(chan struct{}, 1)
	l := &logShipper{
		newReader: func() (logReader, error) { opened <- struct{}{}; return &fakeReader{}, nil },
		legacy:    func() string { return "Dienst rimperio-log-agent" },
		timing:    &fastTiming,
	}
	stop := make(chan struct{})
	l.apply(NewClient("http://127.0.0.1:1", "tok", false), stop, &LogSettings{Enabled: true, MinLevel: "info"})
	select {
	case <-opened:
		t.Fatal("trotz altem Log-Agent geöffnet")
	case <-time.After(80 * time.Millisecond):
	}
	close(stop)
}

func TestShipperApplyIgnoresOldServer(t *testing.T) {
	var l logShipper
	l.apply(nil, nil, nil) // älterer Server: nichts
	if l.started {
		t.Fatal("ohne Vorgabe darf nichts starten")
	}
}

func TestMinPrio(t *testing.T) {
	if minPrioFor("warning") != 4 || minPrioFor("quatsch") != 6 {
		t.Fatal("minPrioFor")
	}
	if clip("äöü", 2) != "äö" {
		t.Fatal("clip schneidet Zeichen, nicht Bytes")
	}
}
