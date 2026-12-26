// ---------------------------------------------------------------------------
// Datei:        docker_backup.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.26.17.00.00
//
// Beschreibung: Sicherung der Daten eines Containers vor dem Update. Ohne sie
//               darf nach dem Start der neuen Version nie das alte Image
//               zurück — die neue Version kann ihre Datenbank schon umgebaut
//               haben.
//
//               Gesichert wird jeder beschreibbare Mount (Ordner, Datei oder
//               Volume) im angehaltenen Zustand, über einen Hilfscontainer:
//               Der Agent selbst ist nicht root. Ablage:
//
//                 <Agent>/var/container-backups/<Container>/<Zeit>/
//                   manifest.json   was wohin gehört, welches alte Image
//                   0.tgz, 1.tgz …  je Mount ein Archiv
//
//               Nicht sicherbar (Update nur nach Freigabe und ohne Rückweg):
//               Netzlaufwerke, Systemordner, Ordner, in die ein anderer
//               laufender Container schreibt, zu groß, zu wenig Platz.
//
//               Archiv und altes Image löscht der Agent erst, wenn der Server
//               sie freigibt (docker_release, nach bestandener Prüfung) und
//               die Aufbewahrung um ist.
// ---------------------------------------------------------------------------

package core

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"time"
)

const (
	backupHelperImage  = "alpine:3"
	backupDefaultMaxMB = 2048
	// Ein Server, der docker_release nicht kennt, gibt nie etwas frei.
	backupUnmanagedDays = 3
	rollbackRepo        = "rimperio-rollback"
)

type backupMount struct {
	Volume  string `json:"volume,omitempty"` // Name des Volumes, sonst Source
	Source  string `json:"source"`
	Target  string `json:"target"` // Pfad im Container
	Archive string `json:"archive"`
}

func (m backupMount) label() string {
	if m.Volume != "" {
		return "Volume " + m.Volume
	}
	return m.Source
}

type containerBackup struct {
	ID          string        `json:"id"` // <Container>/<Zeit>
	Container   string        `json:"container"`
	Image       string        `json:"image"`
	OldImageID  string        `json:"old_image_id"`
	RollbackTag string        `json:"rollback_tag"`
	OldVersion  string        `json:"old_version,omitempty"`
	NewVersion  string        `json:"new_version,omitempty"`
	Helper      string        `json:"helper,omitempty"`
	Mounts      []backupMount `json:"mounts"`
	State       string        `json:"state"` // open oder der Status des Updates
	Created     time.Time     `json:"created"`
	DeleteAfter *time.Time    `json:"delete_after,omitempty"`
	KeepImage   bool          `json:"keep_image,omitempty"`
}

func containerBackupRoot() string {
	if runtime.GOOS == "linux" {
		return filepath.Join(HomeDir(), "var", "container-backups")
	}
	return filepath.Join(ConfigDir(), "container-backups")
}

func (b *containerBackup) dir() string {
	return filepath.Join(containerBackupRoot(), filepath.FromSlash(b.ID))
}

func (b *containerBackup) save() error {
	raw, err := json.MarshalIndent(b, "", "  ")
	if err != nil {
		return err
	}
	tmp := filepath.Join(b.dir(), "manifest.json.tmp")
	if err := os.WriteFile(tmp, raw, 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, filepath.Join(b.dir(), "manifest.json"))
}

var safeContainerName = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_.-]*$`)

func newContainerBackup(name, image string) (*containerBackup, error) {
	if !safeContainerName.MatchString(name) {
		return nil, fmt.Errorf("Containername %q wird nicht unterstützt", name)
	}
	now := time.Now().UTC()
	stamp := now.Format("20060102-150405.000")
	b := &containerBackup{ID: name + "/" + stamp, Container: name, Image: image, State: "open", Created: now,
		Mounts: []backupMount{}, RollbackTag: truncateTag(name) + "-" + stamp}
	if err := os.MkdirAll(b.dir(), 0o700); err != nil {
		return nil, err
	}
	return b, nil
}

func truncateTag(name string) string {
	if len(name) > 90 {
		return name[:90]
	}
	return name
}

// containerBackups liest alle Sicherungen, die älteste zuerst.
func containerBackups() []*containerBackup {
	files, _ := filepath.Glob(filepath.Join(containerBackupRoot(), "*", "*", "manifest.json"))
	out := []*containerBackup{}
	for _, f := range files {
		raw, err := os.ReadFile(f)
		if err != nil {
			continue
		}
		b := &containerBackup{}
		if json.Unmarshal(raw, b) != nil {
			continue
		}
		// Der Ort zählt, nicht was in der Datei steht: danach wird gelöscht.
		dir := filepath.Dir(f)
		b.ID = filepath.Base(filepath.Dir(dir)) + "/" + filepath.Base(dir)
		out = append(out, b)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Created.Before(out[j].Created) })
	return out
}

func lastContainerBackup(name string) *containerBackup {
	var last *containerBackup
	for _, b := range containerBackups() {
		if b.Container == name {
			last = b
		}
	}
	return last
}

// DockerReleaseRequest: Die Prüfung nach dem Update ist bestanden — diese
// Sicherungen (und ältere derselben Container) dürfen nach Days Tagen weg.
type DockerReleaseRequest struct {
	Backups []string `json:"backups"`
	Days    int      `json:"days"`
}

func dockerRelease(req DockerReleaseRequest) (map[string]any, error) {
	if req.Days < 0 {
		req.Days = 0
	}
	until := time.Now().UTC().Add(time.Duration(req.Days) * 24 * time.Hour)
	all := containerBackups()
	released := 0
	for _, id := range req.Backups {
		var ok *containerBackup
		for _, b := range all {
			if b.ID == id {
				ok = b
			}
		}
		if ok == nil {
			continue
		}
		for _, b := range all {
			if b.Container != ok.Container || b.Created.After(ok.Created) || b.DeleteAfter != nil {
				continue
			}
			b.DeleteAfter = &until
			if err := b.save(); err != nil {
				return nil, err
			}
			released++
		}
	}
	if dc, err := newDockerClient(); err == nil {
		dc.pruneBackups()
	}
	return map[string]any{"released": released, "delete_after": until}, nil
}

// pruneBackups löscht freigegebene Sicherungen, deren Aufbewahrung um ist.
func (d *dockerClient) pruneBackups() {
	for _, b := range containerBackups() {
		if b.DeleteAfter != nil && time.Now().After(*b.DeleteAfter) {
			d.discardBackup(b)
			logf("Sicherung %s gelöscht (Aufbewahrung abgelaufen).", b.ID)
		}
	}
}

func (d *dockerClient) discardBackup(b *containerBackup) {
	if !b.KeepImage {
		// Nimmt nur das Etikett weg, solange noch ein Container das Image nutzt.
		d.removeImage(rollbackRepo + ":" + b.RollbackTag)
	}
	if err := os.RemoveAll(b.dir()); err != nil {
		logf("Sicherung %s nicht gelöscht: %v", b.ID, err)
	}
	_ = os.Remove(filepath.Dir(b.dir())) // nur, wenn leer
}

// --- Was gehört gesichert? ---------------------------------------------------------

func within(path, dir string) bool {
	return path == dir || strings.HasPrefix(path, strings.TrimSuffix(dir, "/")+"/")
}

// systemDirs werden nie gesichert: Zurückspielen hieße, sie vorher zu leeren.
var systemDirs = map[string]bool{"/": true, "/bin": true, "/boot": true, "/etc": true, "/home": true, "/lib": true,
	"/lib64": true, "/media": true, "/mnt": true, "/opt": true, "/root": true, "/sbin": true, "/srv": true,
	"/tmp": true, "/usr": true, "/usr/local": true, "/var": true, "/var/lib": true, "/var/log": true}

// notData: Sockets, Zeitzone und Ähnliches vom Host — keine Daten der Anwendung.
func notData(src string) bool {
	switch src {
	case "/etc/localtime", "/etc/timezone", "/etc/hosts", "/etc/hostname", "/etc/resolv.conf", "/etc/machine-id":
		return true
	}
	if strings.HasSuffix(src, ".sock") {
		return true
	}
	for _, d := range []string{"/dev", "/proc", "/sys", "/run", "/var/run"} {
		if within(src, d) && !within(src, "/run/media") {
			return true
		}
	}
	return false
}

// writableMounts liest aus der Docker-Auskunft, was der Container beschreiben
// kann. problem nennt einen Mount, der sich nicht sichern lässt.
func writableMounts(raw []any) (mounts []backupMount, problem string) {
	for _, x := range raw {
		m := asMap(x)
		if rw, ok := m["RW"].(bool); ok && !rw {
			continue
		}
		src, dst := str(m["Source"]), str(m["Destination"])
		switch str(m["Type"]) {
		case "tmpfs", "image":
			continue
		case "volume":
			mounts = append(mounts, backupMount{Volume: str(m["Name"]), Source: src, Target: dst})
		case "bind":
			if notData(src) {
				continue
			}
			bm := backupMount{Source: src, Target: dst}
			mounts = append(mounts, bm)
			if systemDirs[src] || within(containerBackupRoot(), src) || within("/var/lib/docker", src) {
				problem = "Systemordner " + src + " wird nicht gesichert"
			}
		default:
			mounts = append(mounts, backupMount{Source: src, Target: dst})
			problem = "Mount " + dst + " (" + str(m["Type"]) + ") lässt sich nicht sichern"
		}
	}
	for i := range mounts {
		mounts[i].Archive = strconv.Itoa(i) + ".tgz"
	}
	return mounts, problem
}

func overlaps(a, b backupMount) bool {
	if a.Volume != "" && a.Volume == b.Volume {
		return true
	}
	return a.Source != "" && b.Source != "" && (within(a.Source, b.Source) || within(b.Source, a.Source))
}

func networkFS(fs string) bool {
	for _, p := range []string{"nfs", "cifs", "smb", "ceph", "9p", "afs", "lustre", "beegfs", "glusterfs", "fuse."} {
		if strings.HasPrefix(fs, p) {
			return true
		}
	}
	return false
}

// mountProblem prüft anhand von /proc/self/mountinfo des Hilfscontainers, ob
// ein Mount auf einem Netzlaufwerk liegt oder weitere Laufwerke enthält.
func mountProblem(mountinfo string, mounts []backupMount) string {
	for _, line := range strings.Split(mountinfo, "\n") {
		left, right, ok := strings.Cut(line, " - ")
		f, r := strings.Fields(left), strings.Fields(right)
		if !ok || len(f) < 5 || len(r) < 1 {
			continue
		}
		for i, m := range mounts {
			at := helperPath(i)
			if !within(f[4], at) {
				continue
			}
			if networkFS(r[0]) {
				return "Netzlaufwerk (" + r[0] + ") in " + m.label() + " wird nicht gesichert"
			}
			if f[4] != at {
				return "in " + m.label() + " ist ein weiteres Laufwerk eingehängt"
			}
		}
	}
	return ""
}

func helperPath(i int) string { return "/rimperio/" + strconv.Itoa(i) }

// backupPlan: was zu sichern ist und ob das vollständig geht.
type backupPlan struct {
	Mounts  []backupMount
	Problem string // gesetzt = keine vollständige Sicherung möglich
	Bytes   int64
	Helper  string
}

func (d *dockerClient) planBackup(old map[string]any, maxMB int) backupPlan {
	p := backupPlan{}
	p.Mounts, p.Problem = writableMounts(asSlice(old["Mounts"]))
	if len(p.Mounts) == 0 || p.Problem != "" {
		return p
	}
	if maxMB == 0 {
		maxMB = backupDefaultMaxMB
	}
	items, err := d.list(false)
	if err != nil {
		p.Problem = err.Error()
		return p
	}
	for _, it := range items {
		if it.ID == str(old["Id"]) {
			continue
		}
		others, _ := writableMounts(it.Mounts)
		for _, o := range others {
			for _, m := range p.Mounts {
				if overlaps(m, o) {
					p.Problem = m.label() + " wird auch von " + it.name() + " beschrieben"
					return p
				}
			}
		}
	}
	if p.Helper, err = d.backupHelper(str(old["Image"])); err != nil {
		p.Problem = err.Error()
		return p
	}
	root := containerBackupRoot()
	if err := os.MkdirAll(root, 0o700); err != nil {
		p.Problem = "Sicherungsordner: " + err.Error()
		return p
	}
	look := ""
	for i := range p.Mounts {
		look += fmt.Sprintf("[ -S %s ] && echo '@@SOCK=%d'\n", helperPath(i), i)
	}
	out, err := d.runHelper(p.Helper, look+"df -Pk /rimperio-bk | tail -n 1 | awk '{print \"@@FREE=\" $4}'\ncat /proc/self/mountinfo",
		p.Mounts, true, root, true, 2*time.Minute)
	if err != nil {
		p.Problem = "Daten nicht lesbar: " + err.Error()
		return p
	}
	if p.Problem = mountProblem(out, p.Mounts); p.Problem != "" {
		return p
	}
	// Sockets, die nicht auf .sock enden.
	kept := []backupMount{}
	for i, m := range p.Mounts {
		if !strings.Contains(out, fmt.Sprintf("@@SOCK=%d\n", i)) {
			m.Archive = strconv.Itoa(len(kept)) + ".tgz"
			kept = append(kept, m)
		}
	}
	if p.Mounts = kept; len(kept) == 0 {
		return p
	}
	free, ok := markerInt(out, "FREE")
	if !ok {
		p.Problem = "freier Platz unbekannt"
		return p
	}
	size := "s=0\n"
	for i := range p.Mounts {
		size += fmt.Sprintf("k=$(timeout 180 du -sk %s) || { echo '@@SLOW=1'; exit 0; }\nk=${k%%%%[!0-9]*}; s=$((s+k))\n", helperPath(i))
	}
	out, err = d.runHelper(p.Helper, size+"echo \"@@SIZE=$s\"", p.Mounts, true, "", true, 30*time.Minute)
	if err != nil {
		p.Problem = "Größe der Daten nicht ermittelt: " + err.Error()
		return p
	}
	kb, ok := markerInt(out, "SIZE")
	p.Bytes = kb * 1024
	switch {
	case !ok:
		p.Problem = "Größe der Daten nicht in 3 Minuten ermittelt"
	case maxMB > 0 && kb > int64(maxMB)*1024:
		p.Problem = fmt.Sprintf("%d MB Daten, Obergrenze laut Richtlinie %d MB", kb/1024, maxMB)
	case free < kb+kb/10+200*1024:
		p.Problem = fmt.Sprintf("zu wenig Platz für die Sicherung (%d MB Daten, %d MB frei)", kb/1024, free/1024)
	}
	return p
}

func markerInt(out, key string) (int64, bool) {
	_, rest, ok := strings.Cut(out, "@@"+key+"=")
	if !ok {
		return 0, false
	}
	line, _, _ := strings.Cut(rest, "\n")
	n, err := strconv.ParseInt(strings.TrimSpace(line), 10, 64)
	return n, err == nil
}

// --- Hilfscontainer ----------------------------------------------------------------

// backupHelper: alpine — und wenn das nicht zu holen ist, das alte Image selbst
// (die meisten bringen sh und tar mit).
func (d *dockerClient) backupHelper(oldImage string) (string, error) {
	if _, err := d.inspect("images", backupHelperImage); err == nil {
		return backupHelperImage, nil
	}
	if ref, ok := parseImageRef(backupHelperImage); ok && d.pull(ref) == nil {
		return backupHelperImage, nil
	}
	if _, err := d.runHelper(oldImage, "command -v tar gzip find du df awk timeout >/dev/null", nil, true, "", true, time.Minute); err != nil {
		return "", fmt.Errorf("%s für die Sicherung lässt sich nicht holen", backupHelperImage)
	}
	return oldImage, nil
}

// runHelper führt ein Skript als root in einem Wegwerf-Container aus, ohne Netz
// und nur mit den Mounts, um die es geht.
func (d *dockerClient) runHelper(image, script string, mounts []backupMount, readOnly bool, backupDir string,
	backupReadOnly bool, timeout time.Duration) (string, error) {
	list := []any{}
	add := func(m backupMount, target string, ro bool) {
		e := map[string]any{"Type": "bind", "Source": m.Source, "Target": target, "ReadOnly": ro}
		if m.Volume != "" {
			e["Type"], e["Source"], e["VolumeOptions"] = "volume", m.Volume, map[string]any{"NoCopy": true}
		}
		list = append(list, e)
	}
	for i, m := range mounts {
		add(m, helperPath(i), readOnly)
	}
	if backupDir != "" {
		add(backupMount{Source: backupDir}, "/rimperio-bk", backupReadOnly)
	}
	name := fmt.Sprintf("rimperio-helper-%d", time.Now().UnixNano())
	data, err := d.post("/containers/create?name="+name, map[string]any{
		"Image": image, "User": "0:0", "Tty": true, "WorkingDir": "/", "Entrypoint": []string{"sh", "-c", script}, "Cmd": []string{},
		"Env":         []string{"PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL=C"},
		"Healthcheck": map[string]any{"Test": []string{"NONE"}},
		"Labels":      map[string]string{"de.rimperio.update": "off"},
		"HostConfig": map[string]any{"Mounts": list, "NetworkMode": "none",
			"SecurityOpt": []string{"label=disable"}},
	})
	if err != nil {
		return "", err
	}
	var created struct {
		ID string `json:"Id"`
	}
	if err := json.Unmarshal(data, &created); err != nil {
		return "", err
	}
	path := "/containers/" + url.PathEscape(created.ID)
	defer func() { _, _, _ = d.do(http.MethodDelete, path+"?force=1&v=1", nil, nil, time.Minute) }()
	if _, err := d.post(path+"/start", nil); err != nil {
		return "", err
	}
	st, data, err := d.do(http.MethodPost, path+"/wait", nil, nil, timeout)
	if err != nil {
		return "", fmt.Errorf("Hilfscontainer: %w", err)
	}
	if st != http.StatusOK {
		return "", dockerErr(st, data)
	}
	var end struct {
		StatusCode int `json:"StatusCode"`
	}
	if err := json.Unmarshal(data, &end); err != nil {
		return "", err
	}
	_, raw, err := d.do(http.MethodGet, path+"/logs?stdout=1&stderr=1", nil, nil, time.Minute)
	if err != nil {
		return "", err
	}
	out := strings.ReplaceAll(string(raw), "\r\n", "\n")
	if end.StatusCode != 0 {
		tail := strings.TrimSpace(out)
		if len(tail) > 400 {
			tail = strings.ToValidUTF8(tail[len(tail)-400:], "")
		}
		return out, fmt.Errorf("Hilfscontainer endet mit %d: %s", end.StatusCode, tail)
	}
	return out, nil
}

// --- Sichern und zurückspielen -------------------------------------------------------

// store sichert die Mounts. Der Container muss angehalten sein.
func (d *dockerClient) store(b *containerBackup, p backupPlan) error {
	b.Mounts, b.Helper = p.Mounts, p.Helper
	script := "set -e\numask 077\n"
	for i, m := range p.Mounts {
		at, tgz := helperPath(i), "/rimperio-bk/"+m.Archive
		// Sockets kennt tar nicht; ihre Namen gelten dort als Muster.
		script += fmt.Sprintf(`if [ -d %[1]s ]; then
  cd %[1]s
  find . -type s | sed 's/[][*?\\]/\\&/g' > /tmp/skip
  tar --numeric-owner -czf %[2]s -X /tmp/skip .
else
  tar --numeric-owner -czf %[2]s -C /rimperio %[3]d
fi
gzip -t %[2]s
chown %[4]d:%[5]d %[2]s
`, at, tgz, i, max(os.Getuid(), 0), max(os.Getgid(), 0))
	}
	if _, err := d.runHelper(p.Helper, script+"sync", p.Mounts, true, b.dir(), false, 2*time.Hour); err != nil {
		return err
	}
	for _, m := range b.Mounts {
		if st, err := os.Stat(filepath.Join(b.dir(), m.Archive)); err != nil || st.Size() == 0 {
			return fmt.Errorf("Archiv für %s fehlt", m.label())
		}
	}
	return b.save()
}

// restore spielt die Mounts zurück: erst alle Archive prüfen, dann leeren und
// auspacken. Kein Container darf dabei laufen, der sie benutzt.
func (d *dockerClient) restore(b *containerBackup) error {
	script := "set -e\n"
	for _, m := range b.Mounts {
		script += "gzip -t /rimperio-bk/" + m.Archive + "\n"
	}
	for i, m := range b.Mounts {
		// Eine einzelne Datei ist selbst der Mount: Inhalt ersetzen, nicht löschen.
		script += fmt.Sprintf(`if [ -d %[1]s ]; then
  find %[1]s -mindepth 1 -delete
  tar --numeric-owner -xpzf /rimperio-bk/%[2]s -C %[1]s
else
  mkdir /tmp/%[3]d
  tar --numeric-owner -xpzf /rimperio-bk/%[2]s -C /tmp/%[3]d
  f=/tmp/%[3]d/%[3]d
  cat $f > %[1]s
  chown "$(stat -c %%u:%%g $f)" %[1]s
  chmod "$(stat -c %%a $f)" %[1]s
fi
`, helperPath(i), m.Archive, i)
	}
	_, err := d.runHelper(b.Helper, script+"sync", b.Mounts, false, b.dir(), true, 2*time.Hour)
	return err
}
