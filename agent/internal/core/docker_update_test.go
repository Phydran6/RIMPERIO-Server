// ---------------------------------------------------------------------------
// Datei:        docker_update_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.26.17.00.00
//
// Beschreibung: Container-Updates gegen einen echten Docker, auf beiden Wegen
//               (Compose und Docker-API). Stellt den Vorfall vom 26.12.2026
//               nach: Die neue Version baut ihre SQLite-Datei um und meldet
//               sich dann ungesund. Danach darf die alte Version nur mit den
//               alten Daten wieder laufen.
//
//               Ohne Docker (oder ohne die Images dafür) werden die Tests
//               übersprungen; mit RIMPERIO_DOCKER_TESTS=1 (CI) scheitern sie.
// ---------------------------------------------------------------------------

package core

import (
	"fmt"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

// Die Anwendung: Version 1 legt eine Tabelle an, Version 2 entfernt eine
// Spalte. Der Healthcheck fragt wie bei Vaultwarden nicht nach den Daten.
const testApp = `
import os, signal, sqlite3, sys, time
mode, path = os.environ["MODE"], "/data/db.sqlite3"
db = lambda: sqlite3.connect(path)
if sys.argv[1:] == ["check"]:
    age = time.time() - os.stat("/tmp/started").st_mtime
    sys.exit({"bad": 1, "slow": 0 if age > 12 else 1, "stuck": 1}.get(mode, 0))
if sys.argv[1:] == ["read"]:
    print(db().execute("SELECT organization_uuid FROM sends").fetchone()[0]); sys.exit()
signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
open("/tmp/started", "w").close()
if mode != "stateless":
    c = db()
    if mode == "v1":
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE IF NOT EXISTS sends (id INTEGER, organization_uuid TEXT)")
        if not c.execute("SELECT count(*) FROM sends").fetchone()[0]:
            c.execute("INSERT INTO sends VALUES (1, 'geheim')")
    else:
        c.execute("ALTER TABLE sends DROP COLUMN organization_uuid")
        open("/data/nur-neu", "w").close()
    c.commit()
while True: time.sleep(1)
`

type dockerLab struct {
	t        *testing.T
	registry string
	name     string
	compose  bool
	dir      string
	data     string
}

func (l *dockerLab) docker(args ...string) string {
	l.t.Helper()
	out, err := exec.Command("docker", args...).CombinedOutput()
	if err != nil {
		l.t.Fatalf("docker %s: %v\n%s", strings.Join(args, " "), err, out)
	}
	return strings.TrimSpace(string(out))
}

func freePort(t *testing.T) int {
	l, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	defer l.Close()
	return l.Addr().(*net.TCPAddr).Port
}

// eachWay führt einen Fall über Compose und über die Docker-API aus.
func eachWay(t *testing.T, run func(*dockerLab)) {
	if err := exec.Command("docker", "info").Run(); err != nil {
		if os.Getenv("RIMPERIO_DOCKER_TESTS") == "1" {
			t.Fatal("Docker fehlt")
		}
		t.Skip("Docker fehlt")
	}
	for _, img := range []string{"registry:2", "python:3-alpine", "alpine:3"} {
		if exec.Command("docker", "image", "inspect", img).Run() == nil {
			continue
		}
		if out, err := exec.Command("docker", "pull", "-q", img).CombinedOutput(); err != nil {
			if os.Getenv("RIMPERIO_DOCKER_TESTS") == "1" {
				t.Fatalf("%s: %s", img, out)
			}
			t.Skipf("%s lässt sich nicht holen: %s", img, out)
		}
	}
	for _, way := range []string{"compose", "api"} {
		t.Run(way, func(t *testing.T) {
			t.Setenv("RIMPERIO_HOME", t.TempDir())
			l := &dockerLab{t: t, compose: way == "compose", dir: t.TempDir(),
				name: fmt.Sprintf("rimperio-test-%s-%d", way, time.Now().UnixNano()%1e9)}
			l.data = filepath.Join(l.dir, "data")
			if err := os.Mkdir(l.data, 0o755); err != nil {
				t.Fatal(err)
			}
			l.registry = fmt.Sprintf("127.0.0.1:%d", freePort(t))
			l.docker("run", "-d", "--name", l.name+"-registry", "-p", l.registry+":5000", "registry:2")
			t.Cleanup(func() {
				ids, _ := exec.Command("docker", "ps", "-aq", "--filter", "name="+l.name).Output()
				_ = exec.Command("docker", append([]string{"rm", "-fv"}, strings.Fields(string(ids))...)...).Run()
				// Root gehörende Dateien wegräumen, sonst scheitert t.TempDir().
				_ = exec.Command("docker", "run", "--rm", "-v", l.dir+":/x", "alpine:3", "rm", "-rf", "/x/data").Run()
			})
			run(l)
		})
	}
}

func (l *dockerLab) image() string { return l.registry + "/app:latest" }

// publish legt eine Version unter dem Tag „latest“ in die Registry.
func (l *dockerLab) publish(mode string) {
	l.t.Helper()
	dir := l.t.TempDir()
	df := "FROM python:3-alpine\nCOPY app.py /app.py\nENV MODE=" + mode +
		"\nLABEL org.opencontainers.image.version=" + mode +
		"\nHEALTHCHECK --interval=1s --timeout=5s --retries=RETRY CMD [\"python\", \"/app.py\", \"check\"]" +
		"\nENTRYPOINT [\"python\", \"/app.py\"]\n"
	retry := "2"
	switch mode {
	case "slow", "stuck": // bleibt lange auf „starting“
		retry = "500"
	case "noexec": // lässt sich anlegen, aber nicht starten
		df = strings.Replace(df, `ENTRYPOINT ["python", "/app.py"]`, `ENTRYPOINT ["/gibt-es-nicht"]`, 1)
	}
	df = strings.Replace(df, "RETRY", retry, 1)
	for f, c := range map[string]string{"Dockerfile": df, "app.py": testApp} {
		if err := os.WriteFile(filepath.Join(dir, f), []byte(c), 0o644); err != nil {
			l.t.Fatal(err)
		}
	}
	local := l.name + ":" + mode
	l.docker("build", "-q", "-t", local, dir)
	l.docker("tag", local, l.registry+"/push:latest")
	l.docker("tag", local, l.image())
	l.docker("push", "-q", l.image())
	l.docker("rmi", l.registry+"/push:latest")
	l.t.Cleanup(func() { _ = exec.Command("docker", "rmi", "-f", local, l.image()).Run() })
}

func (l *dockerLab) start(mounts ...string) {
	l.t.Helper()
	if l.compose {
		y := "services:\n  app:\n    image: " + l.image() + "\n    container_name: " + l.name + "\n    restart: always\n"
		if len(mounts) > 0 {
			y += "    volumes:\n"
			for _, m := range mounts {
				y += "      - \"" + m + "\"\n"
			}
		}
		if err := os.WriteFile(filepath.Join(l.dir, "compose.yml"), []byte(y), 0o644); err != nil {
			l.t.Fatal(err)
		}
		l.docker("compose", "-p", l.name, "-f", filepath.Join(l.dir, "compose.yml"), "up", "-d")
		l.t.Cleanup(func() { _ = exec.Command("docker", "network", "rm", l.name+"_default").Run() })
	} else {
		args := []string{"run", "-d", "--name", l.name, "--restart", "always"}
		for _, m := range mounts {
			args = append(args, "-v", m)
		}
		l.docker(append(args, l.image())...)
	}
	for i := 0; i < 40; i++ {
		if l.docker("inspect", "-f", "{{.State.Health.Status}}", l.name) == "healthy" {
			return
		}
		time.Sleep(500 * time.Millisecond)
	}
	l.t.Fatal("Version 1 wird nicht gesund")
}

func (l *dockerLab) update(change func(*DockerUpdateRequest)) DockerUpdateOutcome {
	l.t.Helper()
	req := DockerUpdateRequest{Containers: []string{l.name}, Cleanup: true, Rollback: true,
		PreferCompose: l.compose, HealthTimeout: 5, StopTimeout: 5}
	if change != nil {
		change(&req)
	}
	res, err := dockerUpdate(req)
	if res == nil {
		l.t.Fatal(err)
	}
	o := res.Results[0]
	l.t.Logf("%s (%s): %s", o.Status, o.Method, o.Message)
	return o
}

// version: welche Version läuft unter dem Namen? Leer = keine.
func (l *dockerLab) version() string {
	out, err := exec.Command("docker", "exec", l.name, "printenv", "MODE").Output()
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(out))
}

func (l *dockerLab) wantVersion(want string) {
	l.t.Helper()
	if got := l.version(); got != want {
		l.t.Fatalf("es läuft %q, erwartet %q", got, want)
	}
}

// wantReadable: Die laufende Version 1 liest ihre Daten — was beim Vorfall
// mit „no such column“ scheiterte.
func (l *dockerLab) wantReadable() {
	l.t.Helper()
	out, err := exec.Command("docker", "exec", l.name, "python", "/app.py", "read").CombinedOutput()
	if err != nil || strings.TrimSpace(string(out)) != "geheim" {
		l.t.Fatalf("Version 1 kann ihre Daten nicht lesen: %s", out)
	}
}

// Der Vorfall: neue Version baut die Daten um und wird dann ungesund.
func TestUpdateRollbackBringsDataBack(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		l.publish("v1")
		l.start(l.data + ":/data")
		l.wantReadable()
		l.publish("bad")
		if o := l.update(nil); o.Status != "rolled_back" {
			t.Fatalf("Status %s", o.Status)
		}
		l.wantVersion("v1")
		l.wantReadable()
	})
}

// Langsam ist nicht kaputt: Der Healthcheck steht länger als die Frist auf
// „starting“ und wird dann grün.
func TestUpdateSlowStartIsNotAFailure(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		l.publish("v1")
		l.start(l.data + ":/data")
		l.publish("slow")
		if o := l.update(nil); o.Status != "updated" {
			t.Fatalf("Status %s", o.Status)
		}
		l.wantVersion("slow")
	})
}
