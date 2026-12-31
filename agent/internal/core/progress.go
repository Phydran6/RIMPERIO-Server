// ---------------------------------------------------------------------------
// Datei:        progress.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.31.12.00.00
//
// Beschreibung: Live zusehen: Schickt die Ausgabe eines laufenden Auftrags alle
//               zwei Sekunden zum Server, statt erst am Ende. Nur zum Ansehen –
//               was gilt, steht im Ergebnis. Klappt das Senden nicht oder kennt
//               der Server den Weg nicht (vor 0.98.0), stört das den Auftrag nie.
// ---------------------------------------------------------------------------

package core

import (
	"errors"
	"fmt"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unicode/utf8"
)

const (
	progressMax  = 200_000 // mehr wartet nicht auf den Versand, das Älteste entfällt
	progressPart = 80_000  // Bytes je Anfrage
)

var (
	progressEvery = 2 * time.Second
	// Kennt der Server den Weg nicht, ist bis dahin Ruhe (Unix-Zeit).
	progressPause atomic.Int64
	// Der lange Auftrag, der gerade läuft. Es ist immer nur einer (worker).
	liveJob atomic.Pointer[progress]
)

type progressItem struct {
	ID     int    `json:"id"`
	Offset int    `json:"offset"` // in Zeichen
	Text   string `json:"text"`
}

// progress sammelt Ausgabe und schickt sie weg. Ein nil-Zeiger tut nichts.
type progress struct {
	client *Client
	id     int
	quit   chan struct{}
	done   chan struct{}

	mu     sync.Mutex
	buf    []byte
	offset int
}

func startProgress(client *Client, id int) *progress {
	if client == nil || id <= 0 {
		return nil
	}
	p := &progress{client: client.withTimeout(10 * time.Second), id: id, quit: make(chan struct{}), done: make(chan struct{})}
	go p.loop()
	return p
}

func (p *progress) Write(b []byte) (int, error) {
	if p == nil {
		return len(b), nil
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	p.buf = append(p.buf, b...)
	if over := len(p.buf) - progressMax; over > 0 {
		p.offset += utf8.RuneCountInString(strings.ToValidUTF8(string(p.buf[:over]), "?"))
		p.buf = append([]byte(nil), p.buf[over:]...)
	}
	return len(b), nil
}

func (p *progress) say(format string, args ...any) {
	_, _ = p.Write([]byte(fmt.Sprintf(format, args...) + "\n"))
}

// stop wartet höchstens auf eine laufende Anfrage. Der Rest steht im Ergebnis.
func (p *progress) stop() {
	if p != nil {
		close(p.quit)
		<-p.done
	}
}

func (p *progress) loop() {
	defer close(p.done)
	t := time.NewTicker(progressEvery)
	defer t.Stop()
	for {
		select {
		case <-p.quit:
			return
		case <-t.C:
			p.send()
		}
	}
}

func (p *progress) send() {
	if time.Now().Unix() < progressPause.Load() {
		return
	}
	p.mu.Lock()
	n := min(len(p.buf), progressPart)
	// Nicht mitten in einem Zeichen teilen.
	for i := 0; i < utf8.UTFMax-1 && n > 0 && n >= len(p.buf)-utf8.UTFMax; i++ {
		if r, size := utf8.DecodeLastRune(p.buf[:n]); r != utf8.RuneError || size != 1 {
			break
		}
		n--
	}
	text, offset := strings.ToValidUTF8(string(p.buf[:n]), "?"), p.offset
	p.mu.Unlock()
	if text == "" {
		return
	}
	err := p.client.SendProgress([]progressItem{{ID: p.id, Offset: offset, Text: text}})
	var he *HTTPError
	if errors.As(err, &he) && (he.Status == http.StatusNotFound || he.Status == http.StatusMethodNotAllowed) {
		progressPause.Store(time.Now().Add(10 * time.Minute).Unix())
	}
	if err != nil {
		return
	}
	p.mu.Lock()
	defer p.mu.Unlock()
	if p.offset == offset { // sonst ist inzwischen etwas herausgefallen
		p.buf = append([]byte(nil), p.buf[n:]...)
		p.offset += utf8.RuneCountInString(text)
	}
}

// sayLive schreibt einen Schritt des langen Auftrags ins Live-Protokoll.
func sayLive(format string, args ...any) { liveJob.Load().say(format, args...) }

const liveMark = "@@LIVE "

// markedLines lässt nur Zeilen mit liveMark durch: Skripte, deren Ausgabe ein
// Ergebnis für den Agent ist, melden so nebenher, was sie tun.
type markedLines struct {
	to   *progress
	rest string
}

func (m *markedLines) Write(b []byte) (int, error) {
	lines := strings.Split(m.rest+string(b), "\n")
	m.rest = lines[len(lines)-1]
	for _, l := range lines[:len(lines)-1] {
		if text, ok := strings.CutPrefix(strings.TrimRight(l, "\r"), liveMark); ok {
			m.to.say("%s", text)
		}
	}
	return len(b), nil
}

// withoutMarks entfernt diese Zeilen wieder (für Fehlermeldungen).
func withoutMarks(s string) string {
	var out []string
	for _, l := range strings.Split(s, "\n") {
		if !strings.HasPrefix(l, liveMark) {
			out = append(out, l)
		}
	}
	return strings.Join(out, "\n")
}

// pullSteps fasst den Fortschritt von „docker pull“ zusammen: je Schicht ein
// Zustand, gemeldet höchstens alle zwei Sekunden.
type pullSteps struct {
	layers map[string][2]int64
	last   time.Time
	said   string
}

func (s *pullSteps) see(id, status string, current, total int64) {
	if s.layers == nil {
		s.layers = map[string][2]int64{}
	}
	switch {
	case id == "":
		return
	case status == "Downloading" && total > 0:
		s.layers[id] = [2]int64{current, total}
	case status == "Download complete" || status == "Pull complete":
		if l, ok := s.layers[id]; ok {
			s.layers[id] = [2]int64{l[1], l[1]}
		}
	default:
		return
	}
	if time.Since(s.last) < 2*time.Second {
		return
	}
	var have, all int64
	for _, l := range s.layers {
		have, all = have+l[0], all+l[1]
	}
	text := strconv.FormatInt(have/1_000_000, 10) + " von " + strconv.FormatInt(all/1_000_000, 10) + " MB geladen"
	if all > 0 && text != s.said {
		s.last, s.said = time.Now(), text
		sayLive("  %s", text)
	}
}
