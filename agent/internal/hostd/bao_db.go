// ---------------------------------------------------------------------------
// Datei:        bao_db.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.23.15.00.00
//
// Beschreibung: Datenbank-Zugang über OpenBao (Stufe 4b): kein
//               Datenbank-Passwort mehr in der .env.
//
//               OpenBao bekommt ein eigenes Verwaltungskonto (rimperio_bao,
//               Passwort danach nur noch in OpenBao: rotate-root) und vergibt
//               damit kurzlebige Konten:
//
//                 backend  Mitglied der Besitzerrolle (DB_USER, meist
//                          "rimperio"); das Backend wechselt nach dem Anmelden
//                          per SET ROLE in sie - Tabellen gehören weiter ihr.
//                 syslog   nur, was der Syslog-Empfänger braucht (über die
//                          Gruppe rimperio_syslog, deren Rechte das Backend
//                          setzt).
//
//               Beim Widerruf eines Kontos beendet OpenBao seine Sitzungen und
//               löscht es. Die Besitzerrolle verliert ihr Passwort (anmelden
//               nur noch im Container über den lokalen Socket - Sicherungen
//               und Wartung laufen so weiter).
//
//               Die Umstellung prüft sich selbst: erst wenn das neue Backend
//               mit einem kurzlebigen Konto angemeldet ist, verliert die
//               Besitzerrolle ihr Passwort; sonst geht alles zurück.
//
//               Nicht bei externer Datenbank und mit RIMPERIO_DB_DYNAMIC=off.
//               Im Cluster (ab 0.58) nur auf dem Primary, wenn OpenBao auf
//               beiden Knoten im Verbund steht (clusterDBReason); die .env
//               geht mit dem Abgleich zum Partner.
//
//               Rückweg (Notfall, OpenBao verloren): rimperio-hostd db-static.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"os"
	"regexp"
	"strings"
	"time"
)

const (
	// DBSourceKey: steht in der .env auf "openbao", sobald die Datenbank-Konten
	// aus OpenBao kommen (Backend und Syslog lesen es).
	DBSourceKey = "RIMPERIO_DB_SOURCE"
	dbAdminRole = "rimperio_bao"
	// DBSyslogGroup: Gruppe mit den Rechten des Syslog-Empfängers.
	DBSyslogGroup = "rimperio_syslog"
	dbConnection  = "rimperio"
)

var reDBIdent = regexp.MustCompile(`^[a-z_][a-z0-9_]{0,40}$`)

// Wartezeiten (in Tests kürzer).
var (
	dbConfirmWait = 4 * time.Minute
	dbPoll        = 3 * time.Second
)

// DBStaticReason: warum die Datenbank beim Passwort in der .env bleibt
// ("" = Umstellung möglich).
func DBStaticReason(env map[string]string) string {
	switch {
	case strings.EqualFold(strings.TrimSpace(env["RIMPERIO_DB_DYNAMIC"]), "off"):
		return "abgeschaltet (RIMPERIO_DB_DYNAMIC=off)"
	case strings.TrimSpace(env["DATABASE_URL"]) != "":
		return "externe Datenbank (DATABASE_URL)"
	case env["DB_HOST"] != "" && env["DB_HOST"] != "postgres":
		return "externe Datenbank (DB_HOST)"
	case isClusterEnv(env):
		return dbClusterPending
	case strings.Contains(env["COMPOSE_FILE"], "external-db.yml"):
		return "externe Datenbank (external-db.yml)"
	}
	return ""
}

// dbClusterPending: im Cluster entscheidet clusterDBReason (braucht OpenBao).
const dbClusterPending = "Cluster: erst wenn OpenBao auf beiden Knoten im Verbund steht"

func isClusterEnv(env map[string]string) bool {
	return strings.Contains(env["COMPOSE_FILE"], "cluster.yml") || strings.EqualFold(env["RIMPERIO_CLUSTER"], "true")
}

// clusterDBReason: im Cluster (ab 0.58) stellt nur der Primary um, auf dem
// OpenBao als einziger Wähler führt, und nur, wenn der Partner als
// Nicht-Wähler folgt - sonst bekäme dessen Backend kein Konto. Die Konten
// sind Rollen der Datenbank und wandern per Replikation mit; die Verbindung
// "postgres:5432" ist auf jedem Knoten die eigene Datenbank, nach einem
// Failover also wieder der Primary. "" = umstellen.
func clusterDBReason(ctx context.Context, cfg Config, st *BaoState) string {
	bc, err := LoadBaoCluster(cfg)
	if err != nil {
		return "Cluster: " + err.Error()
	}
	if bc == nil {
		return "Cluster: OpenBao noch nicht im Verbund (rimperio-cluster ab 0.57)"
	}
	if cfg.clusterRole() != "primary" || bc.Role != "leader" {
		return "Cluster: umgestellt wird auf dem Primary"
	}
	servers, err := newBao(cfg.BaoAddr, st.Token).raftServers(ctx)
	if err != nil {
		return "Cluster: OpenBao-Verbund nicht lesbar (" + err.Error() + ")"
	}
	if !leadsAlone(servers, bc.NodeID, bc.PeerID, false) {
		return "Cluster: OpenBao führt hier noch nicht allein"
	}
	if !followsAsNonVoter(servers, bc.PeerID) {
		return "Cluster: der Partner steht noch nicht im OpenBao-Verbund"
	}
	return ""
}

func dbNames(env map[string]string) (owner, name string, err error) {
	owner, name = env["DB_USER"], env["DB_NAME"]
	if owner == "" {
		owner = "rimperio"
	}
	if name == "" {
		name = "rimperio"
	}
	if !reDBIdent.MatchString(owner) || !reDBIdent.MatchString(name) {
		return "", "", fmt.Errorf("DB_USER/DB_NAME (%q/%q) sind für die Umstellung zu ungewöhnlich", owner, name)
	}
	return owner, name, nil
}

// DBRoles: die Rollen der Datenbank-Engine (auch für Tests).
func DBRoles(owner string) map[string]map[string]any {
	revoke := func(reassign bool) []string {
		s := []string{`SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = '{{name}}';`}
		if reassign {
			s = append(s, `REASSIGN OWNED BY "{{name}}" TO "`+owner+`";`)
		}
		return append(s, `DROP OWNED BY "{{name}}";`, `DROP ROLE IF EXISTS "{{name}}";`)
	}
	renew := []string{`ALTER ROLE "{{name}}" VALID UNTIL '{{expiration}}';`}
	return map[string]map[string]any{
		"backend": {
			"db_name": dbConnection, "default_ttl": "1h", "max_ttl": "720h",
			"creation_statements": []string{`CREATE ROLE "{{name}}" WITH LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}' IN ROLE "` + owner + `";`},
			"renew_statements":    renew, "revocation_statements": revoke(true),
		},
		// Länger gültig: der Syslog-Empfänger soll auch weiterlaufen, wenn
		// das Backend einen Tag lang nicht verlängert.
		"syslog": {
			"db_name": dbConnection, "default_ttl": "24h", "max_ttl": "720h",
			"creation_statements": []string{`CREATE ROLE "{{name}}" WITH LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}' IN ROLE "` + DBSyslogGroup + `";`},
			"renew_statements":    renew, "revocation_statements": revoke(false),
		},
	}
}

func randomHex(n int) string {
	b := make([]byte, n)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}

// psql: SQL im Container postgres über den lokalen Socket (ohne Passwort).
// Das SQL geht über stdin - Passwörter stehen nie in der Prozessliste.
func (h *Host) psql(ctx context.Context, owner, name, sql string) (string, error) {
	r := h.Runner.Run(ctx, h.Cfg.InstallDir, sql, "docker", "compose", "exec", "-T", "postgres",
		"psql", "-U", owner, "-d", name, "-v", "ON_ERROR_STOP=1", "-tAq", "-f", "-")
	if !r.OK {
		return "", fmt.Errorf("psql: %s", firstLine(r.Output()))
	}
	return strings.TrimSpace(r.Stdout), nil
}

func firstLine(s string) string {
	s = strings.TrimSpace(s)
	if i := strings.IndexByte(s, '\n'); i >= 0 {
		s = s[:i]
	}
	if len(s) > 300 {
		s = s[:300]
	}
	return s
}

func (h *Host) envUpdate(updates map[string]string) error {
	_, raw, err := h.readEnv()
	if err != nil {
		return err
	}
	return writeFileAtomic(h.Cfg.Path(".env"), []byte(ApplyEnvUpdate(raw, updates)), 0o600)
}

func sleepCtx(ctx context.Context, d time.Duration) error {
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-time.After(d):
		return nil
	}
}

// BaoDBSetup richtet die Datenbank-Engine ein und stellt Backend und Syslog
// auf kurzlebige Konten um (nur wenn das noch nicht geschehen ist). Im
// Cluster nur mit cluster=true (bao-setup --cluster): das ruft rimperio-cluster,
// wenn auch der Partner so weit ist - nicht das Update-Skript nebenbei, das
// mitten im rollierenden Update liefe, wenn der Partner noch alt ist.
func BaoDBSetup(ctx context.Context, h *Host, st *BaoState, cluster bool, say func(string)) error {
	env, _, err := h.readEnv()
	if err != nil {
		return err
	}
	reason := DBStaticReason(env)
	if reason == dbClusterPending {
		if cluster {
			reason = clusterDBReason(ctx, h.Cfg, st)
		} else {
			reason = "Cluster: umgestellt wird von rimperio-cluster"
		}
	}
	if reason != "" {
		say("Datenbank: Passwort bleibt in der .env – " + reason)
		return nil
	}
	owner, name, err := dbNames(env)
	if err != nil {
		return err
	}
	// postgres (im Netz von OpenBao) und openbao laufen mit der aktuellen
	// Compose-Datei - nach einem Update steht das sonst erst danach an.
	if r := h.composeIn(ctx, "up", "-d", "postgres", "openbao"); !r.OK {
		return fmt.Errorf("postgres/openbao starten: %s", firstLine(r.Output()))
	}
	var ready error
	for i := 0; i < 30; i++ {
		if _, ready = h.psql(ctx, owner, name, "SELECT 1"); ready == nil {
			break
		}
		if err := sleepCtx(ctx, dbPoll); err != nil {
			return err
		}
	}
	if ready != nil {
		return fmt.Errorf("Datenbank nicht bereit: %w", ready)
	}
	if err := waitBaoActive(ctx, h.Cfg, st); err != nil {
		return err
	}
	if err := dbEngine(ctx, h, st, owner, name, say); err != nil {
		return err
	}
	if env[DBSourceKey] != "openbao" {
		if err := dbSwitch(ctx, h, env, owner, name, say); err != nil {
			return err
		}
	} else if st.DB != "dynamic" {
		// Umgestellt, aber noch nicht bestätigt (etwa abgebrochener Lauf).
		if err := dbConfirm(ctx, h, owner, name, dbConfirmWait); err != nil {
			return err
		}
	}
	if st.DB != "dynamic" {
		st.DB, st.DBSince = "dynamic", time.Now().UTC().Format(time.RFC3339)
		if err := saveBao(h.Cfg, st); err != nil {
			return err
		}
	}
	return dbJWTCleanup(ctx, h, st, say)
}

func waitBaoActive(ctx context.Context, cfg Config, st *BaoState) error {
	return newBao(cfg.BaoAddr, st.Token).waitActive(ctx, 30*time.Second)
}

// dbEngine: Mount, Verbindung (mit eigenem Verwaltungskonto) und Rollen.
func dbEngine(ctx context.Context, h *Host, st *BaoState, owner, name string, say func(string)) error {
	b := newBao(h.Cfg.BaoAddr, st.Token)
	mounts, err := b.do(ctx, http.MethodGet, "sys/mounts", nil, nil)
	if err != nil {
		return fmt.Errorf("Datenbank-Engine: %w", err)
	}
	if mapOf(mounts["database/"]) == nil && mapOf(mapOf(mounts["data"])["database/"]) == nil {
		if _, err := b.do(ctx, http.MethodPost, "sys/mounts/database", map[string]any{
			"type": "database", "description": "RIMPERIO: kurzlebige Datenbank-Konten",
		}, nil); err != nil {
			return fmt.Errorf("Datenbank-Engine anlegen: %w", err)
		}
	}
	// Gruppe des Syslog-Empfängers (Rechte setzt das Backend nach seinen
	// Migrationen) - muss stehen, bevor OpenBao ein Konto darin anlegt.
	have, err := h.psql(ctx, owner, name, `
DO $$BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '`+DBSyslogGroup+`') THEN
    CREATE ROLE `+DBSyslogGroup+` NOLOGIN;
  END IF;
END$$;
SELECT count(*) FROM pg_roles WHERE rolname = '`+dbAdminRole+`';`)
	if err != nil {
		return err
	}
	_, cfgErr := b.do(ctx, http.MethodGet, "database/config/"+dbConnection, nil, nil)
	if have != "1" || cfgErr != nil || st.DBReset {
		pw := randomHex(24)
		if _, err := h.psql(ctx, owner, name, `
DO $$BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '`+dbAdminRole+`') THEN
    CREATE ROLE `+dbAdminRole+`;
  END IF;
END$$;
ALTER ROLE `+dbAdminRole+` WITH LOGIN SUPERUSER PASSWORD '`+pw+`';`); err != nil {
			return err
		}
		if _, err := b.do(ctx, http.MethodPost, "database/config/"+dbConnection, map[string]any{
			"plugin_name":             "postgresql-database-plugin",
			"connection_url":          "postgresql://{{username}}:{{password}}@postgres:5432/" + name + "?sslmode=disable",
			"username":                dbAdminRole,
			"password":                pw,
			"allowed_roles":           []string{"backend", "syslog"},
			"password_authentication": "scram-sha-256",
			"verify_connection":       true,
		}, nil); err != nil {
			return fmt.Errorf("Verbindung zur Datenbank in OpenBao: %w", err)
		}
		// Ab jetzt kennt nur noch OpenBao das Passwort des Verwaltungskontos.
		if _, err := b.do(ctx, http.MethodPost, "database/rotate-root/"+dbConnection, nil, nil); err != nil {
			return fmt.Errorf("Passwort des Verwaltungskontos wechseln: %w", err)
		}
		say("Datenbank-Engine eingerichtet (Verwaltungskonto " + dbAdminRole + ", Passwort nur in OpenBao)")
		if st.DBReset {
			st.DBReset = false
			if err := saveBao(h.Cfg, st); err != nil {
				return err
			}
		}
	}
	for role, def := range DBRoles(owner) {
		if _, err := b.do(ctx, http.MethodPost, "database/roles/"+role, def, nil); err != nil {
			return fmt.Errorf("Rolle %s: %w", role, err)
		}
	}
	return nil
}

// dbSwitch: .env umstellen, Backend und Syslog neu erstellen, warten, bis das
// Backend mit einem kurzlebigen Konto angemeldet ist - sonst zurück.
func dbSwitch(ctx context.Context, h *Host, env map[string]string, owner, name string, say func(string)) error {
	oldPW := env["DB_PASSWORD"]
	say("Datenbank: stelle Backend und Syslog auf kurzlebige Konten aus OpenBao um ...")
	if err := h.envUpdate(map[string]string{"DB_PASSWORD": "", DBSourceKey: "openbao"}); err != nil {
		return err
	}
	rollback := func(cause error) error {
		_ = h.envUpdate(map[string]string{"DB_PASSWORD": oldPW, DBSourceKey: ""})
		h.composeIn(ctx, "up", "-d", "backend", "syslog")
		return fmt.Errorf("Umstellung zurückgenommen, Passwort bleibt in der .env: %w", cause)
	}
	if r := h.composeIn(ctx, "up", "-d", "backend", "syslog"); !r.OK {
		return rollback(errors.New(firstLine(r.Output())))
	}
	if err := dbConfirm(ctx, h, owner, name, dbConfirmWait); err != nil {
		return rollback(err)
	}
	say("Datenbank: Backend meldet sich mit kurzlebigem Konto an, Passwort aus der .env entfernt")
	return nil
}

// dbConfirm: wartet auf eine Sitzung eines kurzlebigen Backend-Kontos und
// nimmt dann der Besitzerrolle ihr Passwort.
func dbConfirm(ctx context.Context, h *Host, owner, name string, max time.Duration) error {
	end := time.Now().Add(max)
	for {
		n, err := h.psql(ctx, owner, name, `SELECT count(*) FROM pg_stat_activity WHERE usename LIKE 'v-%backend%';`)
		if err == nil && n != "" && n != "0" {
			break
		}
		if time.Now().After(end) {
			return errors.New("das Backend hat sich nicht mit einem Konto aus OpenBao angemeldet")
		}
		if err := sleepCtx(ctx, dbPoll); err != nil {
			return err
		}
	}
	_, err := h.psql(ctx, owner, name, `ALTER ROLE "`+owner+`" PASSWORD NULL;`)
	return err
}

// dbJWTCleanup: liegt das JWT-Geheimnis in OpenBao (das Backend legt es dort
// ab), kommt es aus der .env. Der Host-Helfer sieht nur, ob es dort liegt.
func dbJWTCleanup(ctx context.Context, h *Host, st *BaoState, say func(string)) error {
	env, _, err := h.readEnv()
	if err != nil || env["JWT_SECRET"] == "" {
		return err
	}
	b := newBao(h.Cfg.BaoAddr, st.Token)
	var meta map[string]any
	for i := 0; i < 20; i++ {
		if meta, err = b.do(ctx, http.MethodGet, BaoMount+"/metadata/config/jwt", nil, nil); err == nil {
			break
		}
		if err := sleepCtx(ctx, dbPoll); err != nil {
			return err
		}
	}
	if err != nil || mapOf(meta["data"]) == nil {
		say("JWT-Geheimnis: noch nicht in OpenBao – bleibt vorerst in der .env")
		return nil
	}
	if err := h.envUpdate(map[string]string{"JWT_SECRET": ""}); err != nil {
		return err
	}
	say("JWT-Geheimnis liegt in OpenBao, aus der .env entfernt")
	return nil
}

// DBStatic: Notweg zurück zum Passwort in der .env (etwa wenn OpenBao
// verloren ist). Die Besitzerrolle bekommt ein neues Passwort.
func DBStatic(ctx context.Context, h *Host, say func(string)) error {
	env, _, err := h.readEnv()
	if err != nil {
		return err
	}
	owner, name, err := dbNames(env)
	if err != nil {
		return err
	}
	pw := randomHex(24)
	if _, err := h.psql(ctx, owner, name, `ALTER ROLE "`+owner+`" WITH LOGIN PASSWORD '`+pw+`';`); err != nil {
		return err
	}
	updates := map[string]string{"DB_PASSWORD": pw, DBSourceKey: "", "RIMPERIO_DB_DYNAMIC": "off"}
	if env["JWT_SECRET"] == "" {
		updates["JWT_SECRET"] = randomHex(32)
		say("JWT_SECRET neu erzeugt – alle Anmeldungen müssen sich neu anmelden")
	}
	if err := h.envUpdate(updates); err != nil {
		return err
	}
	if st, err := loadBaoState(h.Cfg.baoFile()); err == nil && st.DB != "" {
		st.DB, st.DBSince = "", ""
		_ = saveBaoState(h.Cfg.baoFile(), st)
	}
	if r := h.composeIn(ctx, "up", "-d", "backend", "syslog"); !r.OK {
		return fmt.Errorf("Backend/Syslog neu starten: %s", firstLine(r.Output()))
	}
	say("Datenbank: wieder mit Passwort aus der .env (RIMPERIO_DB_DYNAMIC=off). Zurück zu OpenBao: Zeile entfernen, dann rimperio-hostd bao-setup")
	return nil
}

// dbStatus: für bao.status (ohne Geheimnisse).
func dbStatus(cfg Config, st *BaoState) map[string]any {
	raw, err := os.ReadFile(cfg.Path(".env"))
	if err != nil {
		return map[string]any{"source": "unbekannt"}
	}
	env := ParseEnv(string(raw))
	out := map[string]any{"source": "env", "static_reason": DBStaticReason(env),
		"password_in_env": env["DB_PASSWORD"] != "", "jwt_in_env": env["JWT_SECRET"] != ""}
	if env[DBSourceKey] == "openbao" {
		out["source"] = "openbao"
	}
	if st != nil {
		out["confirmed"] = st.DB == "dynamic"
		out["since"] = st.DBSince
	}
	return out
}
