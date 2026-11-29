package core

import (
	"errors"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func dsmTestSetup(t *testing.T, auth func(*http.Request) (*DSMSession, error)) (restarts *int) {
	t.Helper()
	home := t.TempDir()
	t.Setenv("RIMPERIO_HOME", home)
	n := 0
	oldAuth, oldRestart := dsmAuthenticate, dsmRestart
	dsmAuthenticate = auth
	dsmRestart = func() error { n++; return nil }
	t.Cleanup(func() { dsmAuthenticate, dsmRestart = oldAuth, oldRestart })
	return &n
}

func admin(*http.Request) (*DSMSession, error) { return &DSMSession{User: "phil", Token: "tok123"}, nil }

func post(values url.Values) *http.Request {
	r := httptest.NewRequest(http.MethodPost, "/webman/3rdparty/RIMPERIOAgent/index.cgi", strings.NewReader(values.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	return r
}

func TestDSMUIDeniedWithoutSession(t *testing.T) {
	dsmTestSetup(t, func(*http.Request) (*DSMSession, error) { return nil, errors.New("keine DSM-Sitzung") })
	w := httptest.NewRecorder()
	dsmUIHandler(w, httptest.NewRequest(http.MethodGet, "/", nil))
	if w.Code != http.StatusForbidden || strings.Contains(w.Body.String(), "Server-Adresse") {
		t.Fatalf("ohne Sitzung: %d %s", w.Code, w.Body.String())
	}
}

func TestDSMUIShowsStateAndEscapes(t *testing.T) {
	dsmTestSetup(t, admin)
	cfg := &Config{ServerURL: "https://rmm.test", AgentUID: "a-1", AgentToken: "t", Site: "<b>Büro</b>", Interval: 60}
	if err := cfg.Save(); err != nil {
		t.Fatal(err)
	}
	_ = os.WriteFile(filepath.Join(HomeDir(), "agent.log"), []byte("eins\nzwei <script>\n"), 0o600)
	w := httptest.NewRecorder()
	dsmUIHandler(w, httptest.NewRequest(http.MethodGet, "/", nil))
	body := w.Body.String()
	for _, want := range []string{"https://rmm.test", "angemeldet", "a-1", "&lt;b&gt;Büro&lt;/b&gt;", "zwei &lt;script&gt;", `value="tok123"`} {
		if !strings.Contains(body, want) {
			t.Errorf("fehlt %q", want)
		}
	}
	if strings.Contains(body, "<script>") || strings.Contains(body, `value="t"`) {
		t.Error("unescaptes HTML oder Token in der Seite")
	}
}

func TestDSMUIRejectsPostWithoutToken(t *testing.T) {
	restarts := dsmTestSetup(t, admin)
	w := httptest.NewRecorder()
	dsmUIHandler(w, post(url.Values{"action": {"restart"}, "token": {"falsch"}}))
	if w.Code != http.StatusForbidden || *restarts != 0 {
		t.Fatalf("ohne Token: %d, Neustarts %d", w.Code, *restarts)
	}
}

func TestDSMUISaveNewInvitation(t *testing.T) {
	restarts := dsmTestSetup(t, admin)
	old := &Config{ServerURL: "https://alt.test", AgentUID: "a-1", AgentToken: "t", Site: "Standard", Interval: 60}
	if err := old.Save(); err != nil {
		t.Fatal(err)
	}
	w := httptest.NewRecorder()
	dsmUIHandler(w, post(url.Values{"action": {"save"}, "token": {"tok123"}, "server": {" https://neu.test/ "},
		"secret": {"geheim"}, "site": {"Lager"}, "insecure": {"on"}}))
	if w.Code != http.StatusOK || *restarts != 1 {
		t.Fatalf("speichern: %d, Neustarts %d: %s", w.Code, *restarts, w.Body.String())
	}
	cfg, err := Load()
	if err != nil {
		t.Fatal(err)
	}
	if cfg.ServerURL != "https://neu.test" || cfg.EnrollSecret != "geheim" || cfg.AgentToken != "" || cfg.AgentUID != "" ||
		cfg.Site != "Lager" || !cfg.Insecure {
		t.Fatalf("Konfiguration: %+v", cfg)
	}
	if !strings.Contains(w.Body.String(), "alten Server") {
		t.Error("Hinweis auf den alten Eintrag fehlt")
	}
}

func TestDSMUISaveKeepsTokenAndValidates(t *testing.T) {
	restarts := dsmTestSetup(t, admin)
	old := &Config{ServerURL: "https://alt.test", AgentUID: "a-1", AgentToken: "t", Interval: 60}
	if err := old.Save(); err != nil {
		t.Fatal(err)
	}
	w := httptest.NewRecorder()
	dsmUIHandler(w, post(url.Values{"action": {"save"}, "token": {"tok123"}, "server": {"rmm.test"}}))
	if w.Code != http.StatusUnprocessableEntity || *restarts != 0 {
		t.Fatalf("ungültige Adresse: %d", w.Code)
	}
	w = httptest.NewRecorder()
	dsmUIHandler(w, post(url.Values{"action": {"save"}, "token": {"tok123"}, "server": {"https://neu.test"}}))
	cfg, _ := Load()
	if w.Code != http.StatusOK || cfg.AgentToken != "t" || cfg.ServerURL != "https://neu.test" || *restarts != 1 {
		t.Fatalf("Adresse ändern: %d %+v", w.Code, cfg)
	}
}

func TestDSMUISaveNeedsInvitationWhenNotEnrolled(t *testing.T) {
	dsmTestSetup(t, admin)
	w := httptest.NewRecorder()
	dsmUIHandler(w, post(url.Values{"action": {"save"}, "token": {"tok123"}, "server": {"https://rmm.test"}}))
	if w.Code != http.StatusUnprocessableEntity || !strings.Contains(w.Body.String(), "Einladung") {
		t.Fatalf("ohne Anmeldung und Einladung: %d", w.Code)
	}
}

func TestDSMIsAdmin(t *testing.T) {
	f := filepath.Join(t.TempDir(), "group")
	_ = os.WriteFile(f, []byte("users:x:100:phil,gast\nadministrators:x:101:admin,phil\n"), 0o644)
	old := dsmGroupFile
	dsmGroupFile = f
	t.Cleanup(func() { dsmGroupFile = old })
	if !dsmIsAdmin("phil") || dsmIsAdmin("gast") || dsmIsAdmin("") {
		t.Fatal("Gruppenprüfung falsch")
	}
}

func TestAuthenticateDSMWithFakeCGIs(t *testing.T) {
	dir := t.TempDir()
	write := func(name, body string) string {
		p := filepath.Join(dir, name)
		if err := os.WriteFile(p, []byte("#!/bin/sh\n"+body), 0o755); err != nil {
			t.Fatal(err)
		}
		return p
	}
	group := filepath.Join(dir, "group")
	_ = os.WriteFile(group, []byte("administrators:x:101:admin,phil\n"), 0o644)
	oldL, oldA, oldG := dsmLoginCGI, dsmAuthCGI, dsmGroupFile
	t.Cleanup(func() { dsmLoginCGI, dsmAuthCGI, dsmGroupFile = oldL, oldA, oldG })
	dsmGroupFile = group
	dsmLoginCGI = write("login.cgi", `printf 'Content-Type: application/json\r\n\r\n{"success":true,"SynoToken" : "abc"}'`)
	dsmAuthCGI = write("auth.cgi", `[ "$QUERY_STRING" = "SynoToken=abc" ] && [ "$HTTP_X_SYNO_TOKEN" = "abc" ] && echo "$FAKE_USER"`)

	t.Setenv("FAKE_USER", "phil")
	s, err := authenticateDSM(httptest.NewRequest(http.MethodGet, "/", nil))
	if err != nil || s.User != "phil" || s.Token != "abc" {
		t.Fatalf("Admin: %+v %v", s, err)
	}
	t.Setenv("FAKE_USER", "gast")
	if _, err := authenticateDSM(httptest.NewRequest(http.MethodGet, "/", nil)); err == nil {
		t.Fatal("Nicht-Admin durchgelassen")
	}
	t.Setenv("FAKE_USER", "")
	if _, err := authenticateDSM(httptest.NewRequest(http.MethodGet, "/", nil)); err == nil {
		t.Fatal("ohne Sitzung durchgelassen")
	}
}
