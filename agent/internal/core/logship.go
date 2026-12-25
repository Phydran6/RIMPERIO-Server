// ---------------------------------------------------------------------------
// Datei:        logship.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.25.07.03.46
//
// Beschreibung: Logs über den RIMPERIO-Agent — ein Agent für alles. Der Agent
//               liest die Logs seines Rechners selbst (Linux: journald, siehe
//               logs_linux.go; Windows: Ereignisprotokoll, logs_windows.go) und
//               schickt sie an /api/rmm/agent/logs. Kein zweiter Dienst, kein
//               zweiter Schlüssel: Angemeldet ist er schon über sein Token.
//
//               Der Check-in sagt, ob und ab welcher Stufe (CheckinResponse.Logs)
//               und was als Rauschen wegbleibt (lognoise.go). Ein älterer Server
//               schickt dazu nichts — dann bleibt alles aus.
//               Läuft auf dem Rechner noch der frühere Log-Agent
//               (rimperio-log-agent bzw. die Aufgabe RIMPERIOAgent), schweigt
//               dieser Teil, damit keine Zeile doppelt ankommt. Die Installer
//               übernehmen den alten Log-Agent samt Leseposition.
//
//               Die Leseposition rückt erst vor, wenn ein Paket angekommen ist.
//               Ein Fehler wiederholt nur dieses eine Paket, mit wachsender
//               Pause — ein angeschlagener Server wird nicht geflutet.
// ---------------------------------------------------------------------------

package core

import (
	"errors"
	"net/http"
	"runtime"
	"sync"
	"time"
)

// LogSettings kommt mit jedem Check-in vom Server.
type LogSettings struct {
	Enabled  bool           `json:"enabled"`
	MinLevel string         `json:"min_level"`
	Noise    *NoiseSettings `json:"noise,omitempty"`
}

// LogEvent ist eine Logzeile, wie sie der Server annimmt (schemas.LogIngestEntry).
type LogEvent struct {
	Level     string     `json:"level"`
	Source    string     `json:"source,omitempty"`
	Message   string     `json:"message"`
	Timestamp *time.Time `json:"timestamp,omitempty"`
	EventID   *int       `json:"event_id,omitempty"`
	Facility  *int       `json:"facility,omitempty"`
}

// logReader ist die plattformabhängige Quelle (journald, Ereignisprotokoll).
type logReader interface {
	// Read liest ab der gemerkten Position, was das Sieb durchlässt. pos ist die
	// Position nach dem letzten GELESENEN Eintrag (auch wenn er herausgefiltert
	// wurde); more = es liegt noch Rückstand an.
	Read(sieve *logSieve, max int) (events []LogEvent, pos string, more bool, err error)
	// Commit merkt sich pos dauerhaft — erst nachdem der Server das Paket hat.
	Commit(pos string) error
	// Reset verwirft die Position (z. B. Cursor ungültig) und setzt "ab jetzt" neu auf.
	Reset() error
	Name() string
}

const (
	logBatchSize  = 500  // Einträge je Paket (wie beim früheren Log-Agent)
	logMessageMax = 2048 // Zeichen je Meldung
	logSourceMax  = 100  // Spaltenbreite logs.source
)

// logTiming sind die Pausen des Versands (je Shipper, damit Tests sie verkürzen).
type logTiming struct {
	poll, catchup, maxBackoff, oldServer, idle time.Duration
}

var defaultLogTiming = logTiming{
	poll:       5 * time.Second,  // zwischen zwei Durchläufen
	catchup:    2 * time.Second,  // solange Rückstand anliegt
	maxBackoff: 5 * time.Minute,  // längste Pause nach Sendefehlern
	oldServer:  30 * time.Minute, // Server ohne /api/rmm/agent/logs
	idle:       time.Minute,      // aus bzw. alter Log-Agent: wieder nachsehen
}

// Syslog-Schweregrad (0 = emergency … 7 = debug) je Stufe; kleiner = ernster.
var logMinPrio = map[string]int{
	"debug": 7, "info": 6, "notice": 5, "warning": 4, "error": 3, "critical": 2,
}

var prioLevel = map[int]string{
	0: "critical", 1: "critical", 2: "critical", 3: "error",
	4: "warning", 5: "notice", 6: "info", 7: "debug",
}

func minPrioFor(level string) int {
	if p, ok := logMinPrio[level]; ok {
		return p
	}
	return 6
}

// logShipper hält den aktuellen Wunsch des Servers und die Sende-Goroutine.
type logShipper struct {
	mu       sync.Mutex
	want     LogSettings
	started  bool
	lastNote string
	skipped  noiseCounter // was der Rauschfilter weglässt — meldet der Check-in

	// Für Tests austauschbar; leer = Plattform-Quelle bzw. -Prüfung.
	newReader func() (logReader, error)
	legacy    func() string
	timing    *logTiming
}

// apply übernimmt die Vorgabe aus dem Check-in und startet beim ersten "an"
// die Sende-Goroutine. nil = älterer Server ohne Logs über den Agent.
func (l *logShipper) apply(client *Client, stop <-chan struct{}, s *LogSettings) {
	if s == nil {
		return
	}
	l.mu.Lock()
	l.want = *s
	start := s.Enabled && !l.started
	if start {
		l.started = true
	}
	l.mu.Unlock()
	if start {
		go l.loop(client, stop)
	}
}

func (l *logShipper) settings() LogSettings {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.want
}

// note schreibt einen Zustandswechsel einmal ins Dienstprotokoll, nicht in jedem Takt.
func (l *logShipper) note(msg string) {
	l.mu.Lock()
	same := l.lastNote == msg
	l.lastNote = msg
	l.mu.Unlock()
	if !same {
		logf("Logs: %s", msg)
	}
}

func sleepOrStop(stop <-chan struct{}, d time.Duration) bool {
	select {
	case <-stop:
		return false
	case <-time.After(d):
		return true
	}
}

func (l *logShipper) loop(client *Client, stop <-chan struct{}) {
	open, legacy := l.newReader, l.legacy
	if open == nil {
		open = newLogReader
	}
	if legacy == nil {
		legacy = legacyLogAgent
	}
	t := defaultLogTiming
	if l.timing != nil {
		t = *l.timing
	}
	noise, err := newNoiseFilter(runtime.GOOS == "windows")
	if err != nil {
		logf("Logs: Rauschfilter nicht verfügbar: %v", err)
	}
	var reader logReader
	failures := 0
	for {
		s := l.settings()
		if !s.Enabled {
			l.note("vom Server abgeschaltet.")
			if !sleepOrStop(stop, t.idle) {
				return
			}
			continue
		}
		if why := legacy(); why != "" {
			l.note("der frühere Log-Agent läuft noch (" + why + ") — er liefert weiter, der Agent schweigt. " +
				"Den Installer des Agents erneut ausführen, dann übernimmt er.")
			if !sleepOrStop(stop, t.idle) {
				return
			}
			continue
		}
		if reader == nil {
			r, err := open()
			if err != nil {
				l.note("nicht verfügbar: " + err.Error())
				if !sleepOrStop(stop, t.oldServer) {
					return
				}
				continue
			}
			reader = r
		}
		l.note("aktiv (" + reader.Name() + ", ab " + s.MinLevel + ").")

		if noise != nil {
			noise.configure(s.Noise)
		}
		sieve := newLogSieve(minPrioFor(s.MinLevel), noise)
		events, pos, more, err := reader.Read(sieve, logBatchSize)
		if err != nil {
			l.note("Lesen fehlgeschlagen: " + err.Error() + " — setze neu auf.")
			_ = reader.Reset()
			if !sleepOrStop(stop, t.poll) {
				return
			}
			continue
		}

		if len(events) > 0 {
			wait, outcome := sendLogs(client, events)
			switch outcome {
			case "retry":
				failures++
				backoff := t.poll << min(failures-1, 10)
				if backoff > t.maxBackoff {
					backoff = t.maxBackoff
				}
				if wait < backoff {
					wait = backoff
				}
				if !sleepOrStop(stop, wait) {
					return
				}
				continue // dasselbe Paket noch einmal (Position unverändert)
			case "oldserver":
				l.note("der Server kennt /api/rmm/agent/logs noch nicht (älterer Server) — neuer Versuch später.")
				if !sleepOrStop(stop, t.oldServer) {
					return
				}
				continue
			}
			// "ok" oder "drop": Paket erledigt.
		}
		failures = 0
		l.skipped.add(sieve.skipped)
		if pos != "" {
			if err := reader.Commit(pos); err != nil {
				l.note("Leseposition nicht gespeichert: " + err.Error())
			}
		}
		pause := t.poll
		if more {
			pause = t.catchup // Rückstand gedrosselt abarbeiten
		}
		if !sleepOrStop(stop, pause) {
			return
		}
	}
}

// sendLogs schickt ein Paket. Ergebnis: "ok", "retry" (später genau dieses
// Paket), "drop" (dauerhaft abgelehnt — weiter, sonst blockiert es alles
// dahinter) oder "oldserver".
func sendLogs(client *Client, events []LogEvent) (time.Duration, string) {
	err := client.SendLogs(events)
	if err == nil {
		return 0, "ok"
	}
	var he *HTTPError
	if errors.As(err, &he) {
		switch {
		case he.Status == http.StatusNotFound || he.Status == http.StatusMethodNotAllowed:
			return 0, "oldserver"
		case he.Status == http.StatusBadRequest || he.Status == http.StatusRequestEntityTooLarge ||
			he.Status == http.StatusUnprocessableEntity:
			logf("Logs: Paket mit %d Einträgen vom Server abgelehnt (HTTP %d) — verworfen: %.300s",
				len(events), he.Status, he.Body)
			return 0, "drop"
		case he.Status == http.StatusServiceUnavailable:
			return he.RetryAfter, "retry"
		}
	}
	logf("Logs senden fehlgeschlagen: %v", err)
	return 0, "retry"
}

// clip kürzt auf n Zeichen (nicht Bytes), ohne ein UTF-8-Zeichen zu zerschneiden.
func clip(s string, n int) string {
	if len(s) <= n {
		return s
	}
	r := []rune(s)
	if len(r) <= n {
		return s
	}
	return string(r[:n])
}
