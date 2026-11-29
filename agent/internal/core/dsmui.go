// ---------------------------------------------------------------------------
// Datei:        dsmui.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.11.29.03.00.00
//
// Beschreibung: Oberfläche des Synology-Pakets „RIMPERIO Agent“ im DSM-
//               Hauptmenü. DSM ruft ui/index.cgi auf, das startet
//               "rimperio-agent dsm-ui" als CGI. Die Seite zeigt, ob der
//               Agent läuft und mit welchem Server er verbunden ist, und lässt
//               Server-Adresse, Einladung (Zugangsschlüssel), Standort und
//               Zertifikatsprüfung ändern sowie den Agent neu starten.
//
//               Zugang nur für DSM-Administratoren. DSM 7 lässt Pakete
//               login.cgi nicht ausführen; den SynoToken der Sitzung holt
//               deshalb der Browser (/webman/login.cgi, wie die DSM-Oberfläche)
//               und schickt ihn mit. Geprüft wird er mit authenticate.cgi
//               (Cookie der Sitzung + Token), die Gruppe "administrators" über
//               /etc/group. Ohne gültigen Token zeigt die Seite nichts (fail
//               closed); Formulare tragen den Token, fremde Seiten kennen ihn
//               nicht. Antworten immer mit 200: Fehlerseiten (403/404/...)
//               ersetzt DSM durch seine eigene „Seite nicht gefunden“.
// ---------------------------------------------------------------------------

package core

import (
	"bytes"
	"context"
	"crypto/subtle"
	"errors"
	"fmt"
	"html/template"
	"net/http"
	"net/http/cgi"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// Pfade auf dem NAS (für Tests austauschbar).
var (
	dsmAuthCGI   = "/usr/syno/synoman/webman/modules/authenticate.cgi"
	dsmGroupFile = "/etc/group"
	dsmScript    = "/var/packages/RIMPERIOAgent/scripts/start-stop-status"
)

// DSMSession ist die geprüfte DSM-Sitzung des Browsers.
type DSMSession struct {
	User  string
	Token string // SynoToken der Sitzung
}

// dsmAuthenticate prüft die DSM-Sitzung (austauschbar für Tests).
var dsmAuthenticate = authenticateDSM

// dsmRestart startet den Agent über das Paketskript neu (austauschbar für Tests).
var dsmRestart = func() error {
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Second)
	defer cancel()
	out, err := exec.CommandContext(ctx, "/bin/sh", dsmScript, "restart").CombinedOutput()
	if err != nil {
		return fmt.Errorf("Neustart fehlgeschlagen: %v %s", err, strings.TrimSpace(string(out)))
	}
	return nil
}

// SynoToken: nur Zeichen, die DSM dafür verwendet.
var synoTokenRe = regexp.MustCompile(`^[A-Za-z0-9._~-]{4,128}$`)

// dsmToken liest den SynoToken aus Kopfzeile, Adresse oder Formular.
func dsmToken(r *http.Request) string {
	for _, t := range []string{r.Header.Get("X-SYNO-TOKEN"), r.FormValue("SynoToken")} {
		if t = strings.TrimSpace(t); synoTokenRe.MatchString(t) {
			return t
		}
	}
	return ""
}

// runCGI ruft ein DSM-CGI mit der Umgebung dieses Aufrufs (Cookie der
// Sitzung) und den angegebenen Zusätzen auf und liefert den Rumpf ohne Kopf.
func runCGI(path string, extra ...string) (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, path)
	cmd.Env = append(os.Environ(), extra...)
	out, err := cmd.Output()
	if err != nil {
		return "", err
	}
	body := string(out)
	if i := strings.Index(body, "\r\n\r\n"); i >= 0 {
		body = body[i+4:]
	} else if i := strings.Index(body, "\n\n"); i >= 0 {
		body = body[i+2:]
	}
	return strings.TrimSpace(body), nil
}

func authenticateDSM(r *http.Request) (*DSMSession, error) {
	token := dsmToken(r)
	if token == "" {
		return nil, errNoToken
	}
	user, err := runCGI(dsmAuthCGI, "QUERY_STRING=SynoToken="+url.QueryEscape(token), "HTTP_X_SYNO_TOKEN="+token,
		"REQUEST_METHOD=GET")
	if err != nil {
		return nil, errors.New("keine gültige DSM-Sitzung (abgemeldet oder abgelaufen)")
	}
	user = strings.TrimSpace(strings.SplitN(user, "\n", 2)[0])
	if user == "" || strings.ContainsAny(user, " <>\"{}") {
		return nil, errors.New("keine gültige DSM-Sitzung (abgemeldet oder abgelaufen)")
	}
	if !dsmIsAdmin(user) {
		return nil, fmt.Errorf("%s ist kein DSM-Administrator", user)
	}
	return &DSMSession{User: user, Token: token}, nil
}

// errNoToken: Der Browser hat (noch) keinen SynoToken geschickt - Ladeseite zeigen.
var errNoToken = errors.New("kein SynoToken")

// dsmIsAdmin: Ist der Benutzer Mitglied der DSM-Gruppe "administrators"?
func dsmIsAdmin(user string) bool {
	data, err := os.ReadFile(dsmGroupFile)
	if err != nil {
		return false
	}
	for _, line := range strings.Split(string(data), "\n") {
		f := strings.Split(strings.TrimSpace(line), ":")
		if len(f) < 4 || f[0] != "administrators" {
			continue
		}
		for _, m := range strings.Split(f[3], ",") {
			if strings.TrimSpace(m) == user {
				return true
			}
		}
	}
	return false
}

// ServeDSMUI beantwortet einen CGI-Aufruf von DSM.
func ServeDSMUI() error {
	return cgi.Serve(http.HandlerFunc(dsmUIHandler))
}

type dsmView struct {
	User, Token           string
	Running               bool
	PID                   int
	Version               string
	State                 string // angemeldet | wartet | leer
	Server, Site, AgentID string
	Insecure              bool
	Log                   string
	Message, Error        string
	ConfigPath            string
}

func dsmUIHandler(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Frame-Options", "SAMEORIGIN")
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Referrer-Policy", "no-referrer")
	_ = r.ParseForm()
	sess, err := dsmAuthenticate(r)
	if errors.Is(err, errNoToken) && r.Method == http.MethodGet {
		_ = dsmLoaderTpl.Execute(w, nil)
		return
	}
	if err != nil {
		_ = dsmDeniedTpl.Execute(w, err.Error())
		return
	}
	v := dsmView{User: sess.User, Token: sess.Token}
	if r.Method == http.MethodPost {
		// Der Token im Formular ist zugleich der Schutz gegen fremde Seiten:
		// dsmAuthenticate hat ihn eben mit der Sitzung abgeglichen.
		if subtle.ConstantTimeCompare([]byte(r.PostFormValue("SynoToken")), []byte(sess.Token)) != 1 {
			v.Error = "Sitzung abgelaufen – Seite neu laden und noch einmal versuchen."
		} else if v.Message, err = dsmAction(r); err != nil {
			v.Message, v.Error = "", err.Error()
		}
	}
	dsmFill(&v)
	_ = dsmPageTpl.Execute(w, v)
}

func dsmAction(r *http.Request) (string, error) {
	switch r.PostFormValue("action") {
	case "restart":
		if err := dsmRestart(); err != nil {
			return "", err
		}
		return "Agent neu gestartet.", nil
	case "save":
		msg, err := dsmSave(r.PostFormValue("server"), r.PostFormValue("secret"), r.PostFormValue("site"),
			r.PostFormValue("insecure") == "on")
		if err != nil {
			return "", err
		}
		if err := dsmRestart(); err != nil {
			return "", fmt.Errorf("%s Aber: %v", msg, err)
		}
		return msg, nil
	}
	return "", errors.New("Unbekannte Aktion.")
}

// dsmSave übernimmt die Angaben aus dem Formular in die Konfiguration.
func dsmSave(server, secret, site string, insecure bool) (string, error) {
	server = strings.TrimRight(strings.TrimSpace(server), "/")
	secret = strings.TrimSpace(secret)
	site = strings.TrimSpace(site)
	u, err := url.Parse(server)
	if err != nil || (u.Scheme != "https" && u.Scheme != "http") || u.Host == "" {
		return "", errors.New("Server-Adresse bitte vollständig angeben, z. B. https://rimperio.example.de")
	}
	if site == "" {
		site = "Standard"
	}
	cfg, err := Load()
	if err != nil {
		cfg = &Config{Interval: 60, Description: "Synology DSM (Paket RIMPERIO Agent)"}
	}
	oldServer := cfg.ServerURL
	cfg.ServerURL, cfg.Site, cfg.Insecure = server, site, insecure
	msg := "Gespeichert."
	switch {
	case secret != "":
		// Neue Einladung: beim (neuen) Server neu anmelden.
		cfg.EnrollSecret, cfg.AgentUID, cfg.AgentToken = secret, "", ""
		msg = "Gespeichert – der Agent meldet sich mit der neuen Einladung an."
		if oldServer != "" && oldServer != server {
			msg += " Der Eintrag auf dem alten Server bleibt dort stehen."
		}
	case cfg.AgentToken == "" && cfg.EnrollSecret == "":
		return "", errors.New("Noch nicht angemeldet – bitte eine Einladung (Zugangsschlüssel) aus RIMPERIO eintragen.")
	case oldServer != server:
		msg = "Neue Server-Adresse gespeichert. Kennt der Server dieses NAS unter der neuen Adresse nicht, " +
			"eine neue Einladung eintragen."
	}
	if err := cfg.Save(); err != nil {
		return "", err
	}
	return msg, nil
}

func dsmFill(v *dsmView) {
	v.Version = Version
	v.ConfigPath = ConfigPath()
	v.PID, v.Running = dsmAgentPID()
	if cfg, err := Load(); err == nil {
		v.Server, v.Site, v.AgentID, v.Insecure = cfg.ServerURL, cfg.Site, cfg.AgentUID, cfg.Insecure
		switch {
		case cfg.AgentToken != "":
			v.State = "angemeldet"
		case cfg.EnrollSecret != "":
			v.State = "wartet"
		}
	}
	v.Log = tailFile(filepath.Join(HomeDir(), "agent.log"), 40)
}

// dsmAgentPID liest die PID-Datei des Paketskripts und prüft den Prozess.
func dsmAgentPID() (int, bool) {
	data, err := os.ReadFile(filepath.Join(HomeDir(), "agent.pid"))
	if err != nil {
		return 0, false
	}
	pid, err := strconv.Atoi(strings.TrimSpace(string(data)))
	if err != nil || pid <= 0 {
		return 0, false
	}
	p, err := os.FindProcess(pid)
	if err != nil {
		return pid, false
	}
	err = p.Signal(syscall.Signal(0))
	return pid, err == nil || errors.Is(err, syscall.EPERM)
}

// tailFile liefert die letzten n Zeilen einer Datei (höchstens 32 KB).
func tailFile(path string, n int) string {
	f, err := os.Open(path)
	if err != nil {
		return ""
	}
	defer f.Close()
	const max = 32 << 10
	st, err := f.Stat()
	if err != nil {
		return ""
	}
	off := int64(0)
	if st.Size() > max {
		off = st.Size() - max
	}
	buf := make([]byte, st.Size()-off)
	if _, err := f.ReadAt(buf, off); err != nil && len(buf) == 0 {
		return ""
	}
	lines := strings.Split(strings.TrimRight(string(bytes.ToValidUTF8(buf, []byte("?"))), "\n"), "\n")
	if off > 0 && len(lines) > 1 {
		lines = lines[1:] // angeschnittene erste Zeile weglassen
	}
	if len(lines) > n {
		lines = lines[len(lines)-n:]
	}
	return strings.Join(lines, "\n")
}

const dsmStyle = `<style>
:root{color-scheme:light dark;--bg:#f5f7fa;--card:#fff;--text:#1f2933;--muted:#616e7c;--line:#d9e2ec;--ok:#1a7f37;--bad:#b42318;--accent:#0b5cad}
@media (prefers-color-scheme:dark){:root{--bg:#14181f;--card:#1d232c;--text:#e4e7eb;--muted:#9aa5b1;--line:#323a46;--ok:#4ac26b;--bad:#ff8a80;--accent:#5aa9ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:820px;margin:0 auto;padding:20px 16px 40px}h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:0 0 12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px;margin-top:16px}
.muted{color:var(--muted)}.ok{color:var(--ok);font-weight:600}.bad{color:var(--bad);font-weight:600}
dl{display:grid;grid-template-columns:max-content 1fr;gap:6px 16px;margin:0}dt{color:var(--muted)}dd{margin:0;overflow-wrap:anywhere}
label{display:block;margin:0 0 12px}label span{display:block;color:var(--muted);margin-bottom:4px}
input[type=text],input[type=password],input[type=url]{width:100%;padding:8px 10px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:var(--text);font:inherit}
.check{display:flex;gap:8px;align-items:center}.check span{display:inline;margin:0;color:var(--text)}
button{padding:8px 14px;border-radius:6px;border:1px solid var(--accent);background:var(--accent);color:#fff;font:inherit;cursor:pointer}
button.secondary{background:transparent;color:var(--accent)}.row{display:flex;gap:8px;flex-wrap:wrap}
.note{padding:10px 12px;border-radius:6px;margin-top:16px;border:1px solid var(--line)}.note.ok{border-color:var(--ok)}.note.bad{border-color:var(--bad)}
pre{margin:0;max-height:320px;overflow:auto;font:12px/1.45 ui-monospace,Menlo,Consolas,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
a{color:var(--accent)}
</style>`

var dsmDeniedTpl = template.Must(template.New("denied").Parse(`<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RIMPERIO Agent</title>` + dsmStyle + `</head>
<body><main><h1>RIMPERIO Agent</h1><div class="card"><p class="bad">Kein Zugang.</p>
<p>Diese Seite ist nur für DSM-Administratoren. Bitte in DSM mit einem Konto der Gruppe „administrators“ anmelden
und die App „RIMPERIO Agent“ aus dem Hauptmenü öffnen.</p><p class="muted">{{.}}</p><p><a href="index.cgi">Neu laden</a></p></div></main></body></html>`))

// Ladeseite: holt den SynoToken der DSM-Sitzung im Browser (wie die DSM-Oberfläche)
// und lädt die Seite damit neu.
var dsmLoaderTpl = template.Must(template.New("loader").Parse(`<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RIMPERIO Agent</title>` + dsmStyle + `</head>
<body><main><h1>RIMPERIO Agent</h1><div class="card"><p id="msg" class="muted">Anmeldung wird geprüft …</p></div></main>
<script>
fetch("/webman/login.cgi", {credentials: "same-origin", cache: "no-store"})
  .then(function (r) { return r.text(); })
  .then(function (t) {
    var m = t.match(/"SynoToken"\s*:\s*"([^"]+)"/);
    if (m) { location.replace("index.cgi?SynoToken=" + encodeURIComponent(m[1])); return; }
    document.getElementById("msg").textContent = "Bitte in DSM als Administrator anmelden und die App aus dem Hauptmenü öffnen.";
  })
  .catch(function () { document.getElementById("msg").textContent = "DSM-Anmeldung nicht erreichbar."; });
</script></body></html>`))

var dsmPageTpl = template.Must(template.New("page").Parse(`<!doctype html><html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>RIMPERIO Agent</title>` + dsmStyle + `</head>
<body><main>
<h1>RIMPERIO Agent</h1>
<div class="muted">Verbindet dieses NAS mit RIMPERIO · angemeldet in DSM als {{.User}}</div>
{{if .Message}}<div class="note ok">{{.Message}}</div>{{end}}
{{if .Error}}<div class="note bad">{{.Error}}</div>{{end}}

<section class="card"><h2>Zustand</h2><dl>
<dt>Agent</dt><dd>{{if .Running}}<span class="ok">läuft</span> <span class="muted">(PID {{.PID}})</span>{{else}}<span class="bad">angehalten</span>{{end}}</dd>
<dt>Verbindung</dt><dd>{{if eq .State "angemeldet"}}<span class="ok">angemeldet</span>{{else if eq .State "wartet"}}wartet auf die Anmeldung mit der Einladung{{else}}<span class="bad">nicht eingerichtet</span>{{end}}</dd>
<dt>Server</dt><dd>{{if .Server}}{{.Server}}{{else}}–{{end}}</dd>
<dt>Agent-ID</dt><dd>{{if .AgentID}}{{.AgentID}}{{else}}–{{end}}</dd>
<dt>Standort</dt><dd>{{if .Site}}{{.Site}}{{else}}–{{end}}</dd>
<dt>Version</dt><dd>{{.Version}}</dd>
</dl>
<form method="post" class="row" style="margin-top:14px"><input type="hidden" name="SynoToken" value="{{.Token}}">
<button name="action" value="restart" class="secondary">Agent neu starten</button></form>
</section>

<section class="card"><h2>Verbindung zu RIMPERIO ändern</h2>
<form method="post"><input type="hidden" name="SynoToken" value="{{.Token}}">
<label><span>Server-Adresse</span><input type="url" name="server" value="{{.Server}}" placeholder="https://rimperio.example.de" required></label>
<label><span>Einladung (Zugangsschlüssel) – leer lassen, um die bestehende Anmeldung zu behalten</span>
<input type="password" name="secret" value="" autocomplete="off" placeholder="nur für eine neue Anmeldung"></label>
<label><span>Standort</span><input type="text" name="site" value="{{.Site}}" placeholder="Standard"></label>
<label class="check"><input type="checkbox" name="insecure"{{if .Insecure}} checked{{end}}><span>Zertifikat des Servers nicht prüfen (selbst signiert)</span></label>
<div class="row"><button name="action" value="save">Speichern und neu verbinden</button></div>
<p class="muted">Eine neue Einladung erzeugen Sie in RIMPERIO unter Geräte → Rechner → Agent hinzufügen oder auf der Seite des NAS
(„Paket herunterladen“). Mit einer neuen Einladung meldet sich das NAS neu an.</p>
</form></section>

<section class="card"><h2>Deinstallieren</h2>
<p>Im <a href="/?launchApp=SYNO.SDS.PkgManApp.Instance" target="_top">Paket-Zentrum</a> unter „Installiert“ → „RIMPERIO Agent“ →
„Deinstallieren“. Dabei meldet sich der Agent beim Server ab; das NAS bleibt unter Geräte → NAS in RIMPERIO erhalten.
Anhalten und Starten geht dort ebenfalls.</p></section>

<section class="card"><h2>Protokoll <span class="muted">(letzte Zeilen)</span></h2>
{{if .Log}}<pre>{{.Log}}</pre>{{else}}<p class="muted">Noch keine Einträge.</p>{{end}}
<p class="muted">Konfiguration: {{.ConfigPath}}</p></section>
<p class="muted" style="margin-top:16px">RIMPERIO von <a href="https://github.com/Phydran6" target="_blank" rel="noopener">Phydran6</a> ·
<a href="https://github.com/Phydran6/RIMPERIO-Server" target="_blank" rel="noopener">github.com/Phydran6/RIMPERIO-Server</a></p>
</main></body></html>`))
