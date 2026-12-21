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

func admin(*http.Request) (*DSMSession, error) {
	return &DSMSession{User: "phil", Token: "tok123"}, nil
}

func post(values url.Values) *http.Request {
	r := httptest.NewRequest(http.MethodPost, "/webman/3rdparty/RIMPERIOAgent/index.cgi", strings.NewReader(values.Encode()))
	r.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	return r
}

func TestDSMUILoaderWithoutToken(t *testing.T) {
	dsmTestSetup(t, authenticateDSM)
	w := httptest.NewRecorder()
	dsmUIHandler(w, httptest.NewRequest(http.MethodGet, "/", nil))
	body := w.Body.String()
	if w.Code != http.StatusOK || !strings.Contains(body, "/webman/login.cgi") || strings.Contains(body, "Server-Adresse") {
		t.Fatalf("Ladeseite ohne Token: %d %s", w.Code, body)
	}
}

func TestDSMUIDeniedWithBadSession(t *testing.T) {
	dsmTestSetup(t, func(*http.Request) (*DSMSession, error) { return nil, errors.New("keine gültige DSM-Sitzung") })
	w := httptest.NewRecorder()
	dsmUIHandler(w, httptest.NewRequest(http.MethodGet, "/?SynoToken=abcd1234", nil))
	// Immer 200: DSM ersetzt Fehlerseiten durch „Seite nicht gefunden“.
	if w.Code != http.StatusOK || !strings.Contains(w.Body.String(), "Kein Zugang") || strings.Contains(w.Body.String(), "Server-Adresse") {
		t.Fatalf("ohne gültige Sitzung: %d %s", w.Code, w.Body.String())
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
	dsmUIHandler(w, post(url.Values{"action": {"restart"}, "SynoToken": {"falsch"}}))
	if !strings.Contains(w.Body.String(), "Sitzung abgelaufen") || *restarts != 0 {
		t.Fatalf("falscher Token: %d, Neustarts %d", w.Code, *restarts)
	}
}

func TestDSMUISaveNewInvitation(t *testing.T) {
	restarts := dsmTestSetup(t, admin)
	old := &Config{ServerURL: "https://alt.test", AgentUID: "a-1", AgentToken: "t", Site: "Standard", Interval: 60}
	if err := old.Save(); err != nil {
		t.Fatal(err)
	}
	w := httptest.NewRecorder()
	dsmUIHandler(w, post(url.Values{"action": {"save"}, "SynoToken": {"tok123"}, "server": {" https://neu.test/ "},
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
	dsmUIHandler(w, post(url.Values{"action": {"save"}, "SynoToken": {"tok123"}, "server": {"rmm.test"}}))
	if !strings.Contains(w.Body.String(), "vollständig angeben") || *restarts != 0 {
		t.Fatalf("ungültige Adresse: %d", w.Code)
	}
	w = httptest.NewRecorder()
	dsmUIHandler(w, post(url.Values{"action": {"save"}, "SynoToken": {"tok123"}, "server": {"https://neu.test"}}))
	cfg, _ := Load()
	if w.Code != http.StatusOK || cfg.AgentToken != "t" || cfg.ServerURL != "https://neu.test" || *restarts != 1 {
		t.Fatalf("Adresse ändern: %d %+v", w.Code, cfg)
	}
}

func TestDSMUISaveNeedsInvitationWhenNotEnrolled(t *testing.T) {
	dsmTestSetup(t, admin)
	w := httptest.NewRecorder()
	dsmUIHandler(w, post(url.Values{"action": {"save"}, "SynoToken": {"tok123"}, "server": {"https://rmm.test"}}))
	if !strings.Contains(w.Body.String(), "bitte eine Einladung") {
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

func TestAuthenticateDSMWithFakeCGI(t *testing.T) {
	dir := t.TempDir()
	auth := filepath.Join(dir, "auth.cgi")
	// Wie DSM: Benutzer nur mit passendem Token, sonst Rückgabewert 7 ohne Ausgabe.
	_ = os.WriteFile(auth, []byte("#!/bin/sh\n[ \"$QUERY_STRING\" = \"SynoToken=abcd1234\" ] && [ \"$HTTP_X_SYNO_TOKEN\" = \"abcd1234\" ] && echo \"$FAKE_USER\" && exit 0\nexit 7\n"), 0o755)
	group := filepath.Join(dir, "group")
	_ = os.WriteFile(group, []byte("administrators:x:101:admin,phil\n"), 0o644)
	oldA, oldG := dsmAuthCGI, dsmGroupFile
	t.Cleanup(func() { dsmAuthCGI, dsmGroupFile = oldA, oldG })
	dsmAuthCGI, dsmGroupFile = auth, group

	req := func(q string) *http.Request {
		r := httptest.NewRequest(http.MethodGet, "/index.cgi"+q, nil)
		_ = r.ParseForm()
		return r
	}
	t.Setenv("FAKE_USER", "phil")
	if s, err := authenticateDSM(req("?SynoToken=abcd1234")); err != nil || s.User != "phil" || s.Token != "abcd1234" {
		t.Fatalf("Admin: %+v %v", s, err)
	}
	if _, err := authenticateDSM(req("")); !errors.Is(err, errNoToken) {
		t.Fatalf("ohne Token: %v", err)
	}
	if _, err := authenticateDSM(req("?SynoToken=falsch99")); err == nil {
		t.Fatal("falscher Token durchgelassen")
	}
	if _, err := authenticateDSM(req("?SynoToken=%3Cscript%3E")); !errors.Is(err, errNoToken) {
		t.Fatal("ungültige Zeichen im Token angenommen")
	}
	t.Setenv("FAKE_USER", "gast")
	if _, err := authenticateDSM(req("?SynoToken=abcd1234")); err == nil {
		t.Fatal("Nicht-Admin durchgelassen")
	}
}
