// ---------------------------------------------------------------------------
// Datei:        server.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.18.23.00.00
//
// Beschreibung: Der Dienst: HTTP über einen Unix-Socket. Das Backend hängt nur
//               den Ordner des Sockets ein - kein Port im Netz, kein
//               Docker-Socket. Jede Anfrage braucht das Token (gemeinsames
//               Geheimnis mit dem Backend), optional zusätzlich eine erlaubte
//               UID am anderen Ende (SO_PEERCRED). Jede Aktion steht im
//               Journal (Name, UID, Ergebnis - nie die Werte, da können
//               Passwörter drinstehen).
//
//               POST /v1/call   {"action": "...", "params": {...}}
//               GET  /v1/health ohne Token: läuft der Dienst?
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"
)

type ctxKey int

const peerKey ctxKey = 1

// maxBody: größere Anfragen werden abgewiesen.
const maxBody = 512 << 10

// Request ist eine Anfrage an den Dienst (und an den root-Teil).
type Request struct {
	Action string `json:"action"`
	Params Params `json:"params"`
}

// Response ist die Antwort.
type Response struct {
	OK     bool   `json:"ok"`
	Result any    `json:"result,omitempty"`
	Error  string `json:"error,omitempty"`
}

// Server ist der Socket-Dienst.
type Server struct {
	Host  *Host
	Token string
	Log   *log.Logger
	slots chan struct{}
}

// NewServer baut den Dienst (höchstens 8 Aufträge gleichzeitig).
func NewServer(h *Host, token string, logger *log.Logger) *Server {
	return &Server{Host: h, Token: token, Log: logger, slots: make(chan struct{}, 8)}
}

// Handler liefert die HTTP-Routen.
func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/health", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, Response{OK: true, Result: map[string]any{"version": Version}})
	})
	mux.HandleFunc("/v1/call", s.handleCall)
	return mux
}

func (s *Server) handleCall(w http.ResponseWriter, r *http.Request) {
	uid, _ := r.Context().Value(peerKey).(int)
	if r.Method != http.MethodPost {
		writeJSON(w, http.StatusMethodNotAllowed, Response{Error: "nur POST"})
		return
	}
	if !s.authorized(r, uid) {
		s.Log.Printf("abgewiesen: uid=%d (Token oder UID passt nicht)", uid)
		writeJSON(w, http.StatusUnauthorized, Response{Error: "nicht berechtigt"})
		return
	}
	var req Request
	dec := json.NewDecoder(io.LimitReader(r.Body, maxBody+1))
	if err := dec.Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, Response{Error: "Anfrage nicht lesbar"})
		return
	}
	if req.Params == nil {
		req.Params = Params{}
	}
	select {
	case s.slots <- struct{}{}:
		defer func() { <-s.slots }()
	default:
		writeJSON(w, http.StatusTooManyRequests, Response{Error: "zu viele gleichzeitige Aufträge"})
		return
	}
	started := time.Now()
	result, err := Execute(r.Context(), s.Host, req.Action, req.Params)
	took := time.Since(started).Round(time.Millisecond)
	if err != nil {
		status := http.StatusBadRequest
		if errors.Is(err, ErrUnknownAction) {
			status = http.StatusNotFound
		}
		s.Log.Printf("aktion=%s uid=%d fehler=%q dauer=%s", safeName(req.Action), uid, err.Error(), took)
		writeJSON(w, status, Response{Error: err.Error()})
		return
	}
	s.Log.Printf("aktion=%s uid=%d ok dauer=%s", safeName(req.Action), uid, took)
	writeJSON(w, http.StatusOK, Response{OK: true, Result: result})
}

func (s *Server) authorized(r *http.Request, uid int) bool {
	if allowed := s.Host.Cfg.AllowedUIDs; len(allowed) > 0 {
		match := false
		for _, a := range allowed {
			if a == uid {
				match = true
			}
		}
		if !match {
			return false
		}
	}
	got := strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
	return s.Token != "" && subtle.ConstantTimeCompare([]byte(got), []byte(s.Token)) == 1
}

// safeName: Aktionsnamen fürs Protokoll entschärfen.
func safeName(name string) string {
	if len(name) > 40 {
		name = name[:40]
	}
	return strings.Map(func(r rune) rune {
		if r < 32 || r > 126 {
			return '?'
		}
		return r
	}, name)
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

// Serve lauscht auf dem Unix-Socket, bis ctx endet.
func (s *Server) Serve(ctx context.Context) error {
	path := s.Host.Cfg.Socket
	if err := os.MkdirAll(filepath.Dir(path), 0o755); err != nil {
		return err
	}
	_ = os.Remove(path) // Rest eines vorigen Laufs
	ln, err := listenUnix(path)
	if err != nil {
		return fmt.Errorf("Socket %s: %w", path, err)
	}
	// Jeder darf verbinden - berechtigt ist nur, wer das Token hat. Die UID im
	// Container stimmt je nach Docker-Betriebsart (rootless, userns-remap)
	// nicht mit der auf dem Host überein.
	_ = os.Chmod(path, 0o666)
	srv := &http.Server{
		Handler:           s.Handler(),
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       30 * time.Second,
		IdleTimeout:       60 * time.Second,
		ConnContext: func(c context.Context, conn net.Conn) context.Context {
			return context.WithValue(c, peerKey, peerUID(conn))
		},
	}
	go func() {
		<-ctx.Done()
		shut, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = srv.Shutdown(shut)
	}()
	s.Log.Printf("rimperio-hostd %s lauscht auf %s (Installation %s)", Version, path, s.Host.Cfg.InstallDir)
	err = srv.Serve(ln)
	if errors.Is(err, http.ErrServerClosed) {
		return nil
	}
	return err
}
