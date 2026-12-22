// ---------------------------------------------------------------------------
// Datei:        server.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.23.15.00.00
//
// Beschreibung: Der Dienst: HTTP über einen Unix-Socket. Das Backend hängt nur
//               den Ordner des Sockets ein - kein Port im Netz, kein
//               Docker-Socket. Am anderen Ende muss eine erlaubte UID sitzen
//               (SO_PEERCRED).
//
//               Ab 4c (mTLS): Derselbe Socket spricht TLS, sobald OpenBao die
//               Zertifikate geliefert hat (das erste Byte entscheidet). Das
//               Backend weist sich mit einem kurzlebigen Client-Zertifikat aus
//               (CN rimperio-backend, aus der PKI in OpenBao). Hat es das
//               einmal getan, gilt das alte Token nicht mehr; ohne Zertifikat
//               gehen dann nur noch ping, bao.status und bao.login - die
//               braucht das Backend, um an sein Zertifikat zu kommen -, und
//               bao.unseal (versiegelt gibt es kein Zertifikat).
//               Ohne OpenBao bleibt es beim Token (gemeinsames Geheimnis).
//
//               Jede Aktion steht im Journal (Name, UID, Ergebnis - nie die
//               Werte, da können Passwörter drinstehen).
//
//               POST /v1/call   {"action": "...", "params": {...}}
//               GET  /v1/health ohne Token: läuft der Dienst?
// ---------------------------------------------------------------------------

package hostd

import (
	"bufio"
	"context"
	"crypto/subtle"
	"crypto/tls"
	"crypto/x509"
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
	"sync"
	"time"
)

type ctxKey int

const peerKey ctxKey = 1

// maxBody: größere Anfragen werden abgewiesen.
// 40 MiB: bao.restore bringt den Raft-Snapshot mit (bis 24 MiB, als Base64
// gut 32 MiB; bao_snapshot.go). Den Socket erreichen ohnehin nur erlaubte
// Konten (SO_PEERCRED).
const maxBody = 40 << 20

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

	tlsMu      sync.Mutex
	tlsCached  *tls.Config
	tlsStamp   string
	enforcing  bool
	renewAfter time.Time
}

// bootstrapActions: gehen ohne Zertifikat, auch wenn mTLS gilt - damit kommt
// das Backend an OpenBao und damit an sein Zertifikat.
var bootstrapActions = map[string]bool{"ping": true, "bao.status": true, "bao.login": true, "bao.unseal": true}

// NewServer baut den Dienst (höchstens 8 Aufträge gleichzeitig).
func NewServer(h *Host, token string, logger *log.Logger) *Server {
	return &Server{Host: h, Token: token, Log: logger, slots: make(chan struct{}, 8)}
}

// Handler liefert die HTTP-Routen.
func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("/v1/health", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, Response{OK: true, Result: map[string]any{
			"version": Version, "mtls": s.Host.Cfg.MTLSReady(), "mtls_enforced": s.Host.Cfg.MTLSEnforced(),
			"tls": r.TLS != nil, "client_cert": clientCertOK(r),
		}})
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
	var req Request
	dec := json.NewDecoder(io.LimitReader(r.Body, maxBody+1))
	if err := dec.Decode(&req); err != nil {
		writeJSON(w, http.StatusBadRequest, Response{Error: "Anfrage nicht lesbar"})
		return
	}
	mtls := clientCertOK(r)
	if ok, why := s.authorized(r, uid, req.Action, mtls); !ok {
		s.Log.Printf("abgewiesen: aktion=%s uid=%d (%s)", safeName(req.Action), uid, why)
		msg := "nicht berechtigt"
		if why == "mtls" {
			msg = "nicht berechtigt: mTLS nötig (Zertifikat aus OpenBao)"
		}
		writeJSON(w, http.StatusUnauthorized, Response{Error: msg})
		return
	}
	if mtls && !s.Host.Cfg.MTLSEnforced() {
		s.enforce()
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

// authorized: darf diese Anfrage? Der zweite Wert sagt, woran es lag.
func (s *Server) authorized(r *http.Request, uid int, action string, mtls bool) (bool, string) {
	allowed := s.Host.Cfg.AllowedUIDs
	if len(allowed) > 0 && !uidAllowed(allowed, uid) {
		return false, "UID"
	}
	if mtls {
		return true, ""
	}
	got := strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
	tokenOK := s.Token != "" && subtle.ConstantTimeCompare([]byte(got), []byte(s.Token)) == 1
	enforced := s.Host.Cfg.MTLSEnforced()
	if bootstrapActions[action] {
		if tokenOK || (enforced && len(allowed) > 0) {
			return true, ""
		}
		return false, "Token"
	}
	if enforced {
		return false, "mtls"
	}
	if !tokenOK {
		return false, "Token"
	}
	return true, ""
}

// clientCertOK: geprüftes Client-Zertifikat des Backends?
func clientCertOK(r *http.Request) bool {
	if r.TLS == nil || len(r.TLS.VerifiedChains) == 0 || len(r.TLS.VerifiedChains[0]) == 0 {
		return false
	}
	leaf := r.TLS.VerifiedChains[0][0]
	if leaf.Subject.CommonName != BackendCN {
		return false
	}
	for _, u := range leaf.ExtKeyUsage {
		if u == x509.ExtKeyUsageClientAuth {
			return true
		}
	}
	return false
}

// enforce: das Backend kann mTLS - ab jetzt gilt das Token nicht mehr
// (root-Teil: Markierung setzen, Kopie des Tokens löschen).
func (s *Server) enforce() {
	s.tlsMu.Lock()
	if s.enforcing || s.Host.Privileged == nil {
		s.tlsMu.Unlock()
		return
	}
	s.enforcing = true
	s.tlsMu.Unlock()
	go func() {
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		if _, err := s.Host.Privileged(ctx, "tls.enforce", Params{}); err != nil {
			s.Log.Printf("mTLS: Token nicht zurückgezogen: %v", err)
			s.tlsMu.Lock()
			s.enforcing = false
			s.tlsMu.Unlock()
			return
		}
		s.Log.Print("mTLS: das Backend meldet sich per Zertifikat - das Token gilt nicht mehr")
	}()
}

// tlsConfig: liest Zertifikat und CA bei jeder Änderung neu (der root-Teil
// erneuert sie) und stößt die Erneuerung zehn Tage vor Ablauf an.
func (s *Server) tlsConfig() (*tls.Config, error) {
	c := s.Host.Cfg
	stamp := ""
	for _, p := range []string{c.tlsCA(), c.tlsCert(), c.tlsKey()} {
		fi, err := os.Stat(p)
		if err != nil {
			return nil, err
		}
		stamp += fmt.Sprintf("%s:%d:%d;", p, fi.ModTime().UnixNano(), fi.Size())
	}
	s.tlsMu.Lock()
	defer s.tlsMu.Unlock()
	if s.tlsCached == nil || s.tlsStamp != stamp {
		pair, err := tls.LoadX509KeyPair(c.tlsCert(), c.tlsKey())
		if err != nil {
			return nil, err
		}
		raw, err := os.ReadFile(c.tlsCA())
		if err != nil {
			return nil, err
		}
		pool := x509.NewCertPool()
		if !pool.AppendCertsFromPEM(raw) {
			return nil, errors.New("CA unlesbar")
		}
		s.tlsCached = &tls.Config{
			Certificates: []tls.Certificate{pair}, ClientCAs: pool,
			ClientAuth: tls.VerifyClientCertIfGiven, MinVersion: tls.VersionTLS13,
		}
		s.tlsStamp = stamp
	}
	if until, err := certExpiry(c.tlsCert()); err == nil && time.Until(until) < tlsRenewBefore &&
		time.Now().After(s.renewAfter) && s.Host.Privileged != nil {
		s.renewAfter = time.Now().Add(time.Hour)
		go func() {
			ctx, cancel := context.WithTimeout(context.Background(), 90*time.Second)
			defer cancel()
			if _, err := s.Host.Privileged(ctx, "tls.renew", Params{}); err != nil {
				s.Log.Printf("mTLS: Zertifikat nicht erneuert: %v", err)
			}
		}()
	}
	return s.tlsCached, nil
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
	raw, err := listenUnix(path)
	if err != nil {
		return fmt.Errorf("Socket %s: %w", path, err)
	}
	ln := newSniffListener(raw, &tls.Config{
		MinVersion:         tls.VersionTLS13,
		GetConfigForClient: func(*tls.ClientHelloInfo) (*tls.Config, error) { return s.tlsConfig() },
	}, s.Host.Cfg.MTLSReady)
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
			return context.WithValue(c, peerKey, connUID(conn))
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

// ------------------------------------------------------------- TLS-Weiche

// peekConn: Verbindung, deren erstes Byte schon gelesen ist (und die UID am
// anderen Ende, solange noch der Unix-Socket darunter liegt).
type peekConn struct {
	net.Conn
	r   *bufio.Reader
	uid int
}

func (p *peekConn) Read(b []byte) (int, error) { return p.r.Read(b) }

func connUID(c net.Conn) int {
	if tc, ok := c.(*tls.Conn); ok {
		c = tc.NetConn()
	}
	if pc, ok := c.(*peekConn); ok {
		return pc.uid
	}
	return peerUID(c)
}

// sniffListener: TLS (erstes Byte 0x16, Handshake) oder einfaches HTTP auf
// demselben Socket. So sprechen ältere Backends weiter mit dem Token.
type sniffListener struct {
	net.Listener
	cfg   *tls.Config
	ready func() bool
	conns chan net.Conn
	errs  chan error
	done  chan struct{}
	once  sync.Once
}

func newSniffListener(ln net.Listener, cfg *tls.Config, ready func() bool) *sniffListener {
	l := &sniffListener{Listener: ln, cfg: cfg, ready: ready,
		conns: make(chan net.Conn), errs: make(chan error, 1), done: make(chan struct{})}
	go l.loop()
	return l
}

func (l *sniffListener) loop() {
	for {
		c, err := l.Listener.Accept()
		if err != nil {
			select {
			case l.errs <- err:
			case <-l.done:
			}
			return
		}
		go l.classify(c)
	}
}

func (l *sniffListener) classify(c net.Conn) {
	pc := &peekConn{Conn: c, r: bufio.NewReader(c), uid: peerUID(c)}
	_ = c.SetReadDeadline(time.Now().Add(10 * time.Second))
	first, err := pc.r.Peek(1)
	_ = c.SetReadDeadline(time.Time{})
	if err != nil {
		_ = c.Close()
		return
	}
	var out net.Conn = pc
	if first[0] == 0x16 && l.ready() {
		out = tls.Server(pc, l.cfg)
	}
	select {
	case l.conns <- out:
	case <-l.done:
		_ = out.Close()
	}
}

func (l *sniffListener) Accept() (net.Conn, error) {
	select {
	case c := <-l.conns:
		return c, nil
	case err := <-l.errs:
		return nil, err
	case <-l.done:
		return nil, net.ErrClosed
	}
}

func (l *sniffListener) Close() error {
	l.once.Do(func() { close(l.done) })
	return l.Listener.Close()
}
