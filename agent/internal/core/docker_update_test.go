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
	"runtime"
	"strings"
	"sync"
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
    sys.exit({"bad": 1, "bad-stateless": 1, "slow": 0 if age > 12 else 1, "stuck": 1}.get(mode, 0))
if sys.argv[1:] == ["read"]:
    print(db().execute("SELECT organization_uuid FROM sends").fetchone()[0]); sys.exit()
signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
open("/tmp/started", "w").close()
if "stateless" not in mode:
    c = db()
    if mode == "v1":
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("CREATE TABLE IF NOT EXISTS sends (id INTEGER, organization_uuid TEXT)")
        if not c.execute("SELECT count(*) FROM sends").fetchone()[0]:
            c.execute("INSERT INTO sends VALUES (1, 'geheim')")
    else:
        c.execute("ALTER TABLE sends DROP COLUMN organization_uuid")
        open("/data/nur-neu", "w").close()
        if os.path.exists("/data/bleibt"): os.unlink("/data/bleibt")
        if os.path.exists("/conf"): open("/conf", "a").write("neu")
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
	trash    [][]string // docker-Befehle, sobald die Container weg sind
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

var dockerLabOnce sync.Once

// eachWay führt einen Fall über Compose und über die Docker-API aus.
func eachWay(t *testing.T, run func(*dockerLab)) {
	if runtime.GOOS != "linux" {
		t.Skip("nur unter Linux")
	}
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
	t.Parallel()
	for _, way := range []string{"compose", "api"} {
		t.Run(way, func(t *testing.T) {
			t.Parallel()
			// Erst hier: Die nicht parallelen Tests sind durch.
			dockerLabOnce.Do(func() {
				home, err := os.MkdirTemp("", "rimperio-docker-test-")
				if err != nil {
					t.Fatal(err)
				}
				_ = os.Setenv("RIMPERIO_HOME", home)
				startingLimit = 25 * time.Second
			})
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
				for _, args := range l.trash {
					_ = exec.Command("docker", args...).Run()
				}
				for _, b := range containerBackups() {
					if b.Container == l.name {
						_ = os.RemoveAll(b.dir())
						_ = exec.Command("docker", "rmi", "-f", rollbackRepo+":"+b.RollbackTag).Run()
					}
				}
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
	case "nocreate": // lässt sich nicht einmal anlegen
		df = strings.Replace(df, `ENTRYPOINT ["python", "/app.py"]`, "ENTRYPOINT []\nCMD []", 1)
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
	l.trash = append(l.trash, []string{"rmi", "-f", local, l.image()})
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
			if vol, _, _ := strings.Cut(mounts[0], ":"); !strings.HasPrefix(vol, "/") {
				y += "volumes:\n  " + vol + ":\n    external: true\n"
			}
		}
		if err := os.WriteFile(filepath.Join(l.dir, "compose.yml"), []byte(y), 0o644); err != nil {
			l.t.Fatal(err)
		}
		l.trash = append(l.trash, []string{"network", "rm", l.name + "_default"})
		l.docker("compose", "-p", l.name, "-f", filepath.Join(l.dir, "compose.yml"), "up", "-d")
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

func (l *dockerLab) id() string { return l.docker("inspect", "-f", "{{.Id}}", l.name) }

func (l *dockerLab) running() bool {
	return l.docker("inspect", "-f", "{{.State.Running}}", l.name) == "true"
}

func (l *dockerLab) want(o DockerUpdateOutcome, status string) {
	l.t.Helper()
	if o.Status != status {
		l.t.Fatalf("Status %s statt %s", o.Status, status)
	}
}

// Der Vorfall: neue Version baut die Daten um und wird dann ungesund.
func TestUpdateRollbackBringsDataBack(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		l.publish("v1")
		l.start(l.data + ":/data")
		l.wantReadable()
		l.publish("bad")
		l.want(l.update(nil), "rolled_back")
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
		l.want(l.update(nil), "updated")
		l.wantVersion("slow")
	})
}

// Bleibt er ganz auf „starting“, ist das unklar: melden, nicht zurückrollen.
func TestUpdateStuckStartIsUnclear(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		l.publish("v1")
		l.start(l.data + ":/data")
		l.publish("stuck")
		l.want(l.update(nil), "unclear")
		l.wantVersion("stuck")
	})
}

// Zurück kommt alles: Eigentümer, Rechte, Verknüpfungen, gelöschte Dateien,
// eine einzeln eingebundene Datei — und was neu dazukam, ist wieder weg.
func TestUpdateRestoresEverything(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		conf, vol := filepath.Join(l.dir, "conf"), l.name+"-vol"
		if err := os.WriteFile(conf, []byte("alt"), 0o640); err != nil {
			t.Fatal(err)
		}
		l.docker("volume", "create", vol)
		l.trash = append(l.trash, []string{"volume", "rm", "-f", vol})
		l.publish("v1")
		l.start(vol+":/data", conf+":/conf", "/etc/localtime:/etc/localtime:ro", "/var/run/docker.sock:/var/run/docker.sock")
		l.docker("exec", l.name, "sh", "-c", `cd /data && echo x > bleibt && chown 1234:4321 bleibt && chmod 0604 bleibt &&
			mkdir -p "tief/leer raum" && chmod 1770 tief && ln -s bleibt link && mkfifo rohr && chown 1000:1000 . && chmod 0750 . &&
			python -c "import socket; socket.socket(socket.AF_UNIX).bind('/data/[*]')"`)
		list := `cd /data && find . ! -name 'db.sqlite3*' ! -type s -exec stat -c '%n %F %u:%g %a %N' {} + | sort; stat -c '%u:%g %a' /conf; cat /conf`
		before := l.docker("exec", l.name, "sh", "-c", list)
		l.publish("bad")
		o := l.update(nil)
		l.want(o, "rolled_back")
		l.wantVersion("v1")
		l.wantReadable()
		if after := l.docker("exec", l.name, "sh", "-c", list); after != before {
			t.Fatalf("vorher:\n%s\nnachher:\n%s", before, after)
		}
		b := lastContainerBackup(l.name)
		if b == nil || b.ID != o.Backup || len(b.Mounts) != 2 {
			t.Fatalf("Sicherung: %+v", b)
		}
		for _, m := range b.Mounts {
			st, err := os.Stat(filepath.Join(b.dir(), m.Archive))
			if err != nil || st.Mode().Perm() != 0o600 {
				t.Fatalf("Archiv nicht nur für den Agent lesbar: %v %v", st, err)
			}
		}
	})
}

// Zu groß: ohne Freigabe passiert nichts, mit Freigabe gibt es keinen Rückweg.
func TestUpdateWithoutBackup(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		l.publish("v1")
		l.start(l.data + ":/data")
		l.docker("exec", l.name, "dd", "if=/dev/urandom", "of=/data/gross", "bs=1M", "count=3")
		l.publish("bad")
		before := l.id()
		o := l.update(func(r *DockerUpdateRequest) { r.BackupMaxMB = 1 })
		l.want(o, "needs_approval")
		if l.id() != before || !l.running() || len(containerBackupsOf(l.name)) != 0 {
			t.Fatal("ohne Freigabe wurde etwas geändert")
		}
		o = l.update(func(r *DockerUpdateRequest) { r.BackupMaxMB, r.NoBackupOK = 1, []string{l.name} })
		l.want(o, "failed")
		l.wantVersion("bad")
		if !strings.Contains(o.Message, "keine Sicherung") {
			t.Fatalf("Grund fehlt: %s", o.Message)
		}
		if !l.compose {
			// Der alte Container darf auch nach einem Neustart des Rechners nicht hochkommen.
			if got := l.docker("inspect", "-f", "{{.HostConfig.RestartPolicy.Name}} {{.State.Running}}", l.name+"-rimperio-old"); got != "no false" {
				t.Fatalf("alter Container: %s", got)
			}
		}
	})
}

func containerBackupsOf(name string) (out []*containerBackup) {
	for _, b := range containerBackups() {
		if b.Container == name {
			out = append(out, b)
		}
	}
	return out
}

// Der neue Container lief nie: alter Container zurück, Daten unberührt.
func TestUpdateNeverStarted(t *testing.T) {
	t.Parallel()
	for _, mode := range []string{"nocreate", "noexec"} {
		t.Run(mode, func(t *testing.T) {
			eachWay(t, func(l *dockerLab) {
				l.publish("v1")
				l.start(l.data + ":/data")
				inode := l.docker("exec", l.name, "stat", "-c", "%i", "/data/db.sqlite3")
				l.publish(mode)
				l.want(l.update(nil), "rolled_back")
				l.wantVersion("v1")
				l.wantReadable()
				if l.docker("exec", l.name, "stat", "-c", "%i", "/data/db.sqlite3") != inode {
					t.Fatal("Daten wurden angefasst")
				}
				if got := l.docker("inspect", "-f", "{{.HostConfig.RestartPolicy.Name}}", l.name); got != "always" {
					t.Fatalf("Neustart-Regel: %s", got)
				}
			})
		})
	}
}

// Lassen sich die Daten nicht zurückspielen, startet der alte Container nicht —
// auch nicht beim nächsten Update.
func TestUpdateRestoreFails(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		l.publish("v1")
		l.start(l.data + ":/data")
		l.publish("bad")
		stop := make(chan struct{})
		defer close(stop)
		go func() { // Archiv beschädigen, sobald die Sicherung fertig ist
			for {
				select {
				case <-stop:
					return
				case <-time.After(50 * time.Millisecond):
				}
				if b := lastContainerBackup(l.name); b != nil && len(b.Mounts) == 1 {
					_ = os.Truncate(filepath.Join(b.dir(), b.Mounts[0].Archive), 100)
				}
			}
		}()
		l.want(l.update(nil), "restore_failed")
		if l.running() {
			t.Fatal("es läuft ein Container auf halben Daten")
		}
		if got := l.docker("inspect", "-f", "{{.HostConfig.RestartPolicy.Name}}", l.name); got != "no" {
			t.Fatalf("Neustart-Regel: %s", got)
		}
		l.want(l.update(nil), "failed")
		if l.running() {
			t.Fatal("das nächste Update hat den Container gestartet")
		}
	})
}

// Ohne beschreibbare Mounts bleibt es beim Zurückrollen des Images.
func TestUpdateStateless(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		l.publish("stateless")
		l.start()
		l.publish("bad-stateless")
		o := l.update(nil)
		l.want(o, "rolled_back")
		l.wantVersion("stateless")
		if o.BackupBytes != 0 {
			t.Fatal("es gab nichts zu sichern")
		}
	})
}

// Schreibt ein anderer laufender Container mit, ist keine Sicherung vollständig.
// Und läuft er schon mit dem neuen Image, behält der Tag das neue.
func TestUpdateOtherContainers(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		l.publish("v1")
		l.start(l.data + ":/data")
		l.publish("bad")
		l.docker("run", "-d", "--name", l.name+"-zwei", "-v", l.data+":/x", "--entrypoint", "sleep", l.image(), "600")
		o := l.update(nil)
		l.want(o, "needs_approval")
		if !strings.Contains(o.Message, l.name+"-zwei") {
			t.Fatal(o.Message)
		}
		l.docker("rm", "-f", l.name+"-zwei")
		l.docker("run", "-d", "--name", l.name+"-zwei", "--entrypoint", "sleep", l.image(), "600")
		o = l.update(nil)
		l.want(o, "rolled_back")
		l.wantVersion("v1")
		l.wantReadable()
		if got := l.docker("image", "inspect", "-f", "{{.Id}}", l.image()); got != o.NewImageID {
			t.Fatal("der Tag zeigt wieder auf das alte Image, obwohl ein Container mit dem neuen läuft")
		}
	})
}

// Archiv und altes Image bleiben, bis der Server sie freigibt und die Frist um ist.
func TestUpdateKeepsBackupUntilReleased(t *testing.T) {
	eachWay(t, func(l *dockerLab) {
		l.publish("v1")
		l.start(l.data + ":/data")
		l.publish("good")
		o := l.update(func(r *DockerUpdateRequest) { r.Managed = true })
		l.want(o, "updated")
		l.wantVersion("good")
		b := lastContainerBackup(l.name)
		if b == nil || b.ID != o.Backup || b.DeleteAfter != nil {
			t.Fatalf("Sicherung: %+v", b)
		}
		there := func() bool {
			return exec.Command("docker", "image", "inspect", rollbackRepo+":"+b.RollbackTag).Run() == nil && fileExists(b.dir())
		}
		if _, err := dockerRelease(DockerReleaseRequest{Backups: []string{o.Backup}, Days: 3}); err != nil || !there() {
			t.Fatalf("vor Ablauf der Frist gelöscht (%v)", err)
		}
		b = lastContainerBackup(l.name)
		past := time.Now().Add(-time.Hour)
		b.DeleteAfter = &past
		if err := b.save(); err != nil {
			t.Fatal(err)
		}
		dc, _ := newDockerClient()
		dc.pruneBackups()
		if there() {
			t.Fatal("abgelaufene Sicherung ist noch da")
		}
	})
}

func TestWritableMounts(t *testing.T) {
	m := func(typ, src string, rw bool) any {
		return map[string]any{"Type": typ, "Source": src, "Name": "v", "Destination": "/x", "RW": rw}
	}
	got, problem := writableMounts([]any{m("bind", "/etc/localtime", true), m("bind", "/var/run/docker.sock", true),
		m("bind", "/srv/medien", false), m("tmpfs", "", true), m("bind", "/srv/app", true), m("volume", "/var/lib/docker/volumes/v/_data", true)})
	if len(got) != 2 || problem != "" || got[0].Source != "/srv/app" || got[1].Volume != "v" {
		t.Fatalf("%+v %q", got, problem)
	}
	for _, src := range []string{"/", "/etc", "/var/lib", "/opt", HomeDir()} {
		if _, problem := writableMounts([]any{m("bind", src, true)}); problem == "" {
			t.Errorf("%s dürfte nicht gesichert werden", src)
		}
	}
	if _, problem := writableMounts([]any{m("cluster", "", true)}); problem == "" {
		t.Error("unbekannte Art von Mount")
	}
}

func TestMountProblem(t *testing.T) {
	mounts := []backupMount{{Source: "/srv/app"}, {Source: "/srv/film"}}
	line := func(at, fs string) string { return "1 2 8:1 / " + at + " rw,relatime - " + fs + " quelle rw\n" }
	for _, c := range []struct {
		info, want string
	}{
		{line("/", "overlay") + line("/rimperio/0", "ext4") + line("/rimperio/10", "nfs4"), ""},
		{line("/rimperio/0", "ext4") + line("/rimperio/1", "nfs4"), "Netzlaufwerk (nfs4) in /srv/film"},
		{line("/rimperio/0/nas", "cifs"), "Netzlaufwerk (cifs) in /srv/app"},
		{line("/rimperio/0/platte", "ext4"), "weiteres Laufwerk"},
		{line("/rimperio/1", "fuse.sshfs"), "Netzlaufwerk"},
	} {
		if got := mountProblem(c.info, mounts); (c.want == "") != (got == "") || !strings.Contains(got, c.want) {
			t.Errorf("%q: %q", c.want, got)
		}
	}
}
