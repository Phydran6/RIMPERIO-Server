// ---------------------------------------------------------------------------
// Datei:        docker.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.31.12.00.00
//
// Beschreibung: Container-Updates auf dem Host — das, was Watchtower und
//               Tugtainer tun, gesteuert vom Server:
//
//                 docker_scan    Alle Container, ihr Image, ob die Registry
//                                für den Tag ein neueres Image führt, und
//                                welche Version es trägt. Nichts wird geholt.
//                 docker_update  Für die genannten Container: neues Image
//                                holen, anhalten, Daten sichern
//                                (docker_backup.go), Container mit derselben
//                                Konfiguration neu erzeugen, auf „gesund“
//                                warten.
//
//               Grundregel: War der neue Container einmal gestartet, kommt das
//               alte Image nur zusammen mit den Daten von vorher zurück. Fehlt
//               die Sicherung, bleibt die neue Version stehen.
//
//               Compose-Container (Labels com.docker.compose.*) werden, wenn
//               „docker compose“ vorhanden ist, über Compose selbst erneuert;
//               alle anderen über die Docker-API (Konfiguration übernehmen wie
//               Watchtower, ohne die Vorgaben des alten Images festzuschreiben).
//
//               Ausgenommen sind Container mit
//                 com.centurylinklabs.watchtower.enable=false
//                 de.rimperio.update=off|none|source
//               und mit ...watchtower.monitor-only=true nur beobachtet.
//
//               Angesprochen wird der Docker-Socket (/var/run/docker.sock)
//               bzw. DOCKER_HOST=unix://… oder tcp://….
// ---------------------------------------------------------------------------

package core

import (
	"bufio"
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"sort"
	"strings"
	"sync"
	"time"
)

// --- Docker-API ------------------------------------------------------------------

type dockerClient struct {
	http *http.Client
	base string
}

func newDockerClient() (*dockerClient, error) {
	host := strings.TrimSpace(os.Getenv("DOCKER_HOST"))
	tr := &http.Transport{}
	base := "http://docker"
	switch {
	case host == "" || strings.HasPrefix(host, "unix://"):
		if host == "" && runtime.GOOS == "windows" {
			return nil, fmt.Errorf("Docker unter Windows wird nur über DOCKER_HOST=tcp://… unterstützt")
		}
		path := "/var/run/docker.sock"
		if host != "" {
			path = strings.TrimPrefix(host, "unix://")
		}
		if _, err := os.Stat(path); err != nil {
			return nil, fmt.Errorf("kein Docker auf diesem Rechner (%s fehlt)", path)
		}
		tr.DialContext = func(ctx context.Context, _, _ string) (net.Conn, error) {
			var d net.Dialer
			return d.DialContext(ctx, "unix", path)
		}
	case strings.HasPrefix(host, "tcp://"):
		base = "http://" + strings.TrimPrefix(host, "tcp://")
		tr.Proxy = nil
	default:
		return nil, fmt.Errorf("DOCKER_HOST %q wird nicht unterstützt", host)
	}
	return &dockerClient{http: &http.Client{Transport: tr}, base: base}, nil
}

func (d *dockerClient) do(method, path string, body any, hdr map[string]string, timeout time.Duration) (int, []byte, error) {
	var reader io.Reader
	if body != nil {
		raw, err := json.Marshal(body)
		if err != nil {
			return 0, nil, err
		}
		reader = bytes.NewReader(raw)
	}
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, method, d.base+path, reader)
	if err != nil {
		return 0, nil, err
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	for k, v := range hdr {
		req.Header.Set(k, v)
	}
	resp, err := d.http.Do(req)
	if err != nil {
		return 0, nil, err
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(io.LimitReader(resp.Body, 32<<20))
	return resp.StatusCode, data, nil
}

func dockerErr(status int, data []byte) error {
	var m struct {
		Message string `json:"message"`
	}
	if json.Unmarshal(data, &m) == nil && m.Message != "" {
		return fmt.Errorf("Docker: %s", m.Message)
	}
	return fmt.Errorf("Docker antwortet HTTP %d", status)
}

type dockerListItem struct {
	ID      string            `json:"Id"`
	Names   []string          `json:"Names"`
	Image   string            `json:"Image"`
	ImageID string            `json:"ImageID"`
	State   string            `json:"State"`
	Status  string            `json:"Status"`
	Labels  map[string]string `json:"Labels"`
	Created int64             `json:"Created"`
	Mounts  []any             `json:"Mounts"`
}

func (c dockerListItem) name() string {
	if len(c.Names) > 0 {
		return strings.TrimPrefix(c.Names[0], "/")
	}
	if len(c.ID) >= 12 {
		return c.ID[:12]
	}
	return c.ID
}

func (d *dockerClient) list(all bool) ([]dockerListItem, error) {
	path := "/containers/json"
	if all {
		path += "?all=1"
	}
	st, data, err := d.do(http.MethodGet, path, nil, nil, 30*time.Second)
	if err != nil {
		return nil, err
	}
	if st != http.StatusOK {
		return nil, dockerErr(st, data)
	}
	var out []dockerListItem
	return out, json.Unmarshal(data, &out)
}

func (d *dockerClient) inspect(kind, id string) (map[string]any, error) {
	st, data, err := d.do(http.MethodGet, "/"+kind+"/"+url.PathEscape(id)+"/json", nil, nil, 30*time.Second)
	if err != nil {
		return nil, err
	}
	if st != http.StatusOK {
		return nil, dockerErr(st, data)
	}
	var out map[string]any
	return out, json.Unmarshal(data, &out)
}

func (d *dockerClient) post(path string, body any, ok ...int) ([]byte, error) {
	st, data, err := d.do(http.MethodPost, path, body, nil, 5*time.Minute)
	if err != nil {
		return nil, err
	}
	if st >= 200 && st < 300 {
		return data, nil
	}
	for _, o := range ok {
		if st == o {
			return data, nil
		}
	}
	return nil, dockerErr(st, data)
}

// pull holt ein Image. Die Antwort ist ein Strom von JSON-Zeilen; ein Fehler
// steht mitten darin, nicht im Statuscode.
func (d *dockerClient) pull(ref imageRef) error {
	q := url.Values{}
	q.Set("fromImage", ref.PullName)
	q.Set("tag", ref.Tag)
	hdr := map[string]string{}
	if a := registryAuthHeader(ref.Registry); a != "" {
		hdr["X-Registry-Auth"] = a
	}
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Minute)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, d.base+"/images/create?"+q.Encode(), nil)
	if err != nil {
		return err
	}
	for k, v := range hdr {
		req.Header.Set(k, v)
	}
	resp, err := d.http.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		data, _ := io.ReadAll(io.LimitReader(resp.Body, 1<<20))
		return dockerErr(resp.StatusCode, data)
	}
	sc := bufio.NewScanner(resp.Body)
	sc.Buffer(make([]byte, 0, 64*1024), 4<<20)
	var steps pullSteps
	for sc.Scan() {
		var line struct {
			Error    string `json:"error"`
			ID       string `json:"id"`
			Status   string `json:"status"`
			Progress struct {
				Current int64 `json:"current"`
				Total   int64 `json:"total"`
			} `json:"progressDetail"`
		}
		if json.Unmarshal(sc.Bytes(), &line) != nil {
			continue
		}
		if line.Error != "" {
			return fmt.Errorf("Image holen: %s", line.Error)
		}
		steps.see(line.ID, line.Status, line.Progress.Current, line.Progress.Total)
	}
	return sc.Err()
}

// --- kleine Helfer für die generischen JSON-Strukturen ----------------------------

func str(v any) string {
	s, _ := v.(string)
	return s
}

func asMap(v any) map[string]any {
	m, _ := v.(map[string]any)
	if m == nil {
		return map[string]any{}
	}
	return m
}

func asSlice(v any) []any {
	s, _ := v.([]any)
	return s
}

func jsonEqual(a, b any) bool {
	x, _ := json.Marshal(a)
	y, _ := json.Marshal(b)
	return bytes.Equal(x, y)
}

func containsAny(s string, subs ...string) bool {
	for _, x := range subs {
		if strings.Contains(s, x) {
			return true
		}
	}
	return false
}

func stringLabels(v any) map[string]string {
	out := map[string]string{}
	for k, x := range asMap(v) {
		out[k] = str(x)
	}
	return out
}

// exclusion sagt, ob ein Container ausgenommen ist bzw. nur beobachtet wird.
func exclusion(labels map[string]string) (excluded bool, reason string, monitorOnly bool) {
	if strings.EqualFold(labels["com.centurylinklabs.watchtower.enable"], "false") {
		return true, "Label com.centurylinklabs.watchtower.enable=false", false
	}
	switch strings.ToLower(labels["de.rimperio.update"]) {
	case "off", "none", "false":
		return true, "Label de.rimperio.update=" + labels["de.rimperio.update"], false
	case "source":
		return true, "RIMPERIO-eigener Container (wird aus dem Quellcode gebaut)", false
	}
	if strings.EqualFold(labels["com.centurylinklabs.watchtower.monitor-only"], "true") ||
		strings.EqualFold(labels["de.rimperio.update"], "monitor") {
		return false, "", true
	}
	return false, "", false
}

// --- Scan ------------------------------------------------------------------------

type DockerContainer struct {
	ID              string            `json:"id"`
	Name            string            `json:"name"`
	Image           string            `json:"image"`
	ImageID         string            `json:"image_id"`
	State           string            `json:"state"`
	Status          string            `json:"status"`
	Health          string            `json:"health,omitempty"`
	ComposeProject  string            `json:"compose_project,omitempty"`
	ComposeService  string            `json:"compose_service,omitempty"`
	LocalDigest     string            `json:"local_digest,omitempty"`
	RemoteDigest    string            `json:"remote_digest,omitempty"`
	LocalVersion    string            `json:"local_version,omitempty"`
	RemoteVersion   string            `json:"remote_version,omitempty"`
	UpdateAvailable bool              `json:"update_available"`
	Pinned          bool              `json:"pinned,omitempty"`
	Excluded        bool              `json:"excluded,omitempty"`
	ExcludeReason   string            `json:"exclude_reason,omitempty"`
	MonitorOnly     bool              `json:"monitor_only,omitempty"`
	Error           string            `json:"error,omitempty"`
	Created         int64             `json:"created"`
	Labels          map[string]string `json:"labels,omitempty"`
}

type DockerScanResult struct {
	Available     bool              `json:"available"`
	EngineVersion string            `json:"engine_version,omitempty"`
	Compose       bool              `json:"compose"`
	Containers    []DockerContainer `json:"containers"`
	Error         string            `json:"error,omitempty"`
}

func relevantLabels(l map[string]string) map[string]string {
	out := map[string]string{}
	for k, v := range l {
		if strings.HasPrefix(k, "de.rimperio.") || strings.HasPrefix(k, "com.centurylinklabs.watchtower.") ||
			k == "org.opencontainers.image.source" || k == "org.opencontainers.image.version" {
			out[k] = v
		}
	}
	return out
}

func composeAvailable() bool {
	if !hasCmd("docker") {
		return false
	}
	return exec.Command("docker", "compose", "version").Run() == nil
}

func dockerScan() (DockerScanResult, error) {
	res := DockerScanResult{Containers: []DockerContainer{}}
	dc, err := newDockerClient()
	if err != nil {
		res.Error = err.Error()
		return res, nil // kein Fehler des Auftrags: der Rechner hat schlicht kein Docker
	}
	if st, data, err := dc.do(http.MethodGet, "/version", nil, nil, 15*time.Second); err == nil && st == 200 {
		var v struct {
			Version string `json:"Version"`
		}
		_ = json.Unmarshal(data, &v)
		res.EngineVersion = v.Version
	} else {
		res.Error = "Docker ist nicht erreichbar"
		if err != nil {
			res.Error += ": " + err.Error()
		}
		return res, nil
	}
	res.Available = true
	res.Compose = composeAvailable()
	dc.pruneBackups()

	items, err := dc.list(true)
	if err != nil {
		return res, err
	}
	rc := newRegistryClient()
	type check struct {
		digest, err string
	}
	cache := map[string]*check{}
	var mu sync.Mutex
	gate := make(chan struct{}, 4)
	var wg sync.WaitGroup

	out := make([]DockerContainer, len(items))
	for i, it := range items {
		c := DockerContainer{ID: it.ID, Name: it.name(), ImageID: it.ImageID, State: it.State,
			Status: it.Status, Created: it.Created, Labels: relevantLabels(it.Labels),
			ComposeProject: it.Labels["com.docker.compose.project"],
			ComposeService: it.Labels["com.docker.compose.service"]}
		c.Excluded, c.ExcludeReason, c.MonitorOnly = exclusion(it.Labels)
		if strings.EqualFold(it.Labels["de.rimperio.origin"], "rimperio") && !c.Excluded {
			c.Excluded, c.ExcludeReason = true, "RIMPERIO-eigener Container (wird aus dem Quellcode gebaut)"
		}
		full, ierr := dc.inspect("containers", it.ID)
		if ierr == nil {
			c.Image = str(asMap(full["Config"])["Image"])
			c.Health = str(asMap(asMap(full["State"])["Health"])["Status"])
		}
		if c.Image == "" {
			c.Image = it.Image
		}
		img, _ := dc.inspect("images", it.ImageID)
		c.LocalVersion = stringLabels(asMap(img["Config"])["Labels"])["org.opencontainers.image.version"]
		ref, ok := parseImageRef(c.Image)
		if !ok {
			c.Error = "Image ohne Namen — nicht prüfbar"
			out[i] = c
			continue
		}
		if ref.Digest != "" {
			c.Pinned = true
			c.Error = "auf einen festen Abdruck genagelt"
			out[i] = c
			continue
		}
		for _, rd := range asSlice(img["RepoDigests"]) {
			s := str(rd)
			if at := strings.Index(s, "@"); at > 0 {
				if c.LocalDigest == "" || strings.HasSuffix(ref.PullName, s[:at]) || strings.HasSuffix(s[:at], ref.Repo) {
					c.LocalDigest = s[at+1:]
				}
			}
		}
		if c.LocalDigest == "" {
			c.Error = "lokal gebautes Image ohne Registry-Abdruck — nicht prüfbar"
			out[i] = c
			continue
		}
		out[i] = c
		wg.Add(1)
		go func(i int, ref imageRef, image string) {
			defer wg.Done()
			gate <- struct{}{}
			defer func() { <-gate }()
			mu.Lock()
			ch, seen := cache[image]
			if !seen {
				ch = &check{}
				cache[image] = ch
			}
			mu.Unlock()
			if !seen {
				if d, err := rc.remoteDigest(ref); err != nil {
					ch.err = err.Error()
				} else {
					ch.digest = d
				}
			}
			mu.Lock()
			defer mu.Unlock()
			c := &out[i]
			c.RemoteDigest, c.Error = ch.digest, ch.err
			if ch.digest == "" {
				return
			}
			repoDigests := []string{}
			if img, err := dc.inspect("images", c.ImageID); err == nil {
				for _, rd := range asSlice(img["RepoDigests"]) {
					repoDigests = append(repoDigests, str(rd))
				}
			}
			found := false
			for _, rd := range repoDigests {
				if strings.HasSuffix(rd, "@"+ch.digest) {
					found = true
				}
			}
			c.UpdateAvailable = !found
		}(i, ref, c.Image)
	}
	wg.Wait()

	// Versionen nur für Container mit Update nachschlagen (kostet 2–3 Abfragen).
	versions := map[string]string{}
	for i := range out {
		c := &out[i]
		if !c.UpdateAvailable {
			continue
		}
		if v, ok := versions[c.Image]; ok {
			c.RemoteVersion = v
			continue
		}
		if ref, ok := parseImageRef(c.Image); ok {
			versions[c.Image] = rc.remoteVersion(ref)
			c.RemoteVersion = versions[c.Image]
		}
	}
	sort.Slice(out, func(a, b int) bool { return out[a].Name < out[b].Name })
	res.Containers = out
	return res, nil
}

// --- Update ----------------------------------------------------------------------

type DockerUpdateRequest struct {
	Containers    []string `json:"containers"`     // Containernamen
	Cleanup       bool     `json:"cleanup"`        // altes Image nach der Aufbewahrung entfernen
	HealthTimeout int      `json:"health_timeout"` // Sekunden
	Rollback      bool     `json:"rollback"`       // bei Fehlschlag alter Stand zurück: Image und Daten
	PreferCompose bool     `json:"prefer_compose"`
	StopTimeout   int      `json:"stop_timeout"`
	BackupMaxMB   int      `json:"backup_max_mb"` // Obergrenze je Container; 0 = Vorgabe, < 0 = keine
	NoBackupOK    []string `json:"no_backup_ok"`  // dürfen ohne Sicherung (und dann ohne Rückweg)
	Managed       bool     `json:"managed"`       // der Server gibt Sicherungen frei (docker_release)
}

type DockerUpdateOutcome struct {
	Name string `json:"name"`
	// updated | unchanged | skipped
	// needs_approval  nichts geändert: keine vollständige Sicherung möglich
	// failed          Message sagt, was jetzt läuft
	// rolled_back     alter Stand läuft wieder, samt Daten
	// unclear         neue Version läuft, wird aber nicht grün
	// restore_failed  Daten nicht zurückgespielt, der Container steht
	Status      string `json:"status"`
	Method      string `json:"method,omitempty"`
	Message     string `json:"message"`
	OldImageID  string `json:"old_image_id,omitempty"`
	NewImageID  string `json:"new_image_id,omitempty"`
	OldVersion  string `json:"old_version,omitempty"`
	NewVersion  string `json:"new_version,omitempty"`
	Backup      string `json:"backup,omitempty"` // Kennung für docker_release
	BackupBytes int64  `json:"backup_bytes,omitempty"`
}

type DockerUpdateResult struct {
	Results []DockerUpdateOutcome `json:"results"`
	Message string                `json:"message"`
}

func dockerUpdate(req DockerUpdateRequest) (*DockerUpdateResult, error) {
	dc, err := newDockerClient()
	if err != nil {
		return nil, err
	}
	if req.HealthTimeout <= 0 {
		req.HealthTimeout = 120
	}
	if req.StopTimeout <= 0 {
		req.StopTimeout = 30
	}
	useCompose := req.PreferCompose && composeAvailable()
	res := &DockerUpdateResult{Results: []DockerUpdateOutcome{}}
	failed := 0
	for _, name := range req.Containers {
		sayLive("== %s", strings.TrimSpace(name))
		o := dc.updateOne(strings.TrimSpace(name), req, useCompose)
		sayLive("%s: %s", o.Status, o.Message)
		switch o.Status {
		case "updated", "unchanged", "skipped", "needs_approval":
		default:
			failed++
		}
		logf("Docker-Update %s: %s — %s", o.Name, o.Status, o.Message)
		res.Results = append(res.Results, o)
	}
	res.Message = fmt.Sprintf("%d Container bearbeitet, %d mit Problem.", len(res.Results), failed)
	if failed > 0 && failed == len(res.Results) {
		return res, fmt.Errorf("kein Container erfolgreich aktualisiert")
	}
	return res, nil
}

// swap ist der Austausch eines Containers.
type swap struct {
	d      *dockerClient
	req    DockerUpdateRequest
	o      DockerUpdateOutcome
	ref    imageRef
	image  string
	old    map[string]any
	oldImg map[string]any
	labels map[string]string
	plan   backupPlan
	backup *containerBackup
	stored bool // Daten vollständig gesichert
}

func (d *dockerClient) updateOne(name string, req DockerUpdateRequest, useCompose bool) DockerUpdateOutcome {
	o := DockerUpdateOutcome{Name: name, Status: "failed"}
	old, err := d.inspect("containers", name)
	if err != nil {
		o.Message = "Container nicht gefunden: " + err.Error()
		return o
	}
	cfg := asMap(old["Config"])
	labels := stringLabels(cfg["Labels"])
	if ex, reason, mon := exclusion(labels); ex || mon || strings.EqualFold(labels["de.rimperio.origin"], "rimperio") {
		o.Status = "skipped"
		o.Message = "ausgenommen"
		if reason != "" {
			o.Message += ": " + reason
		}
		return o
	}
	image := str(cfg["Image"])
	ref, ok := parseImageRef(image)
	if !ok || ref.Digest != "" {
		o.Status, o.Message = "skipped", "Image ist festgenagelt oder ohne Namen"
		return o
	}
	name = strings.TrimPrefix(str(old["Name"]), "/")
	wasRunning, _ := asMap(old["State"])["Running"].(bool)
	if b := lastContainerBackup(name); b != nil && b.State == "restore_failed" && !wasRunning {
		o.Message = "Die Daten vom letzten Update sind noch nicht zurückgespielt (Archiv: " + b.dir() + ") — nichts geändert"
		return o
	}
	compose := useCompose && labels["com.docker.compose.project"] != "" && labels["com.docker.compose.service"] != "" &&
		labels["com.docker.compose.project.working_dir"] != "" &&
		composeReadable(labels, labels["com.docker.compose.project.working_dir"])
	s := &swap{d: d, req: req, o: o, ref: ref, image: image, old: old, labels: labels}
	s.o.OldImageID = str(old["Image"])
	s.oldImg, _ = d.inspect("images", s.o.OldImageID)
	s.o.OldVersion = stringLabels(asMap(s.oldImg["Config"])["Labels"])["org.opencontainers.image.version"]

	// Vor dem Holen klären, ob die Daten zu sichern sind. Über die Docker-API
	// bleibt ein stehender Container stehen — dann kann nichts umgebaut werden.
	if req.Rollback && (compose || wasRunning) {
		s.plan = d.planBackup(old, req.BackupMaxMB)
		if s.plan.Problem != "" && !contains(req.NoBackupOK, s.o.Name) {
			s.o.Status = "needs_approval"
			s.o.Message = "Keine vollständige Sicherung möglich: " + s.plan.Problem +
				". Nach einer Freigabe läuft das Update ohne automatischen Rückweg."
			return s.o
		}
	}

	if s.backup, err = newContainerBackup(name, image); err != nil {
		s.o.Message = "Sicherungsordner: " + err.Error()
		return s.o
	}
	b := s.backup
	b.OldImageID, b.OldVersion, b.KeepImage = s.o.OldImageID, s.o.OldVersion, !req.Cleanup
	// Eigenes Etikett: So räumt niemand das alte Image weg, solange es gebraucht wird.
	if err := d.tag(s.o.OldImageID, rollbackRepo, b.RollbackTag); err != nil {
		d.discardBackup(b)
		s.o.Message = "altes Image nicht gesichert: " + err.Error()
		return s.o
	}
	unchanged := func(status, msg string) DockerUpdateOutcome {
		b.KeepImage = false
		d.discardBackup(b)
		s.o.Status, s.o.Message = status, msg
		return s.o
	}
	sayLive("Image %s wird geholt …", image)
	if err := d.pull(ref); err != nil {
		return unchanged("failed", err.Error())
	}
	newImg, err := d.inspect("images", image)
	if err != nil {
		return unchanged("failed", "neues Image nicht lesbar: "+err.Error())
	}
	s.o.NewImageID = str(newImg["Id"])
	s.o.NewVersion = stringLabels(asMap(newImg["Config"])["Labels"])["org.opencontainers.image.version"]
	if s.o.NewImageID == s.o.OldImageID {
		return unchanged("unchanged", "Image war bereits aktuell")
	}
	b.NewVersion = s.o.NewVersion
	if err := b.save(); err != nil {
		return unchanged("failed", "Sicherungsordner: "+err.Error())
	}

	if len(s.plan.Mounts) > 0 && s.plan.Problem == "" {
		sayLive("Container wird angehalten, seine Daten werden gesichert …")
		// Nur angehalten ist eine SQLite-Datei samt -wal sicher vollständig.
		err := s.stop(str(old["Id"]))
		if err == nil {
			err = d.store(b, s.plan)
		}
		if err != nil {
			msg := "Sicherung fehlgeschlagen, nichts geändert: " + err.Error()
			if wasRunning {
				if serr := d.startContainer(str(old["Id"])); serr != nil {
					msg += " | ACHTUNG: alter Container startet nicht: " + serr.Error()
				}
			}
			s.tagOld()
			return unchanged("failed", msg)
		}
		s.stored = true
		s.o.BackupBytes = s.plan.Bytes
	}

	sayLive("Neuer Container wird erzeugt …")
	if compose {
		s.updateCompose()
	} else {
		s.updateAPI(wasRunning)
	}
	b.State, s.o.Backup = s.o.Status, b.ID
	if !req.Managed && s.o.Status == "updated" {
		until := time.Now().UTC().Add(backupUnmanagedDays * 24 * time.Hour)
		b.DeleteAfter = &until
	}
	if err := b.save(); err != nil {
		logf("Sicherung %s: %v", b.ID, err)
	}
	return s.o
}

func contains(list []string, x string) bool {
	for _, y := range list {
		if y == x {
			return true
		}
	}
	return false
}

func (d *dockerClient) tag(id, repo, tag string) error {
	q := url.Values{}
	q.Set("repo", repo)
	q.Set("tag", tag)
	_, err := d.post("/images/"+url.PathEscape(id)+"/tag?"+q.Encode(), nil)
	return err
}

func (d *dockerClient) startContainer(id string) error {
	_, err := d.post("/containers/"+url.PathEscape(id)+"/start", nil, http.StatusNotModified)
	return err
}

// restartPolicy ändert, ob Docker den Container von selbst startet. Was nicht
// laufen darf, bekommt „no“ — sonst käme es mit dem nächsten Neustart des
// Rechners doch wieder hoch.
func (d *dockerClient) restartPolicy(id string, policy any) error {
	_, err := d.post("/containers/"+url.PathEscape(id)+"/update", map[string]any{"RestartPolicy": policy})
	return err
}

var neverRestart = map[string]any{"Name": "no"}

func (s *swap) stop(id string) error {
	t := s.req.StopTimeout
	if own, ok := asMap(s.old["Config"])["StopTimeout"].(float64); ok && int(own) > t {
		t = min(int(own), 240)
	}
	_, err := s.d.post(fmt.Sprintf("/containers/%s/stop?t=%d", url.PathEscape(id), t), nil, http.StatusNotModified)
	return err
}

// tagOld legt das alte Image wieder unter seinen Namen — außer ein anderer
// Container läuft schon mit dem neuen: Den würde das nächste „docker compose
// up“ sonst auf die alte Version zurückstufen.
func (s *swap) tagOld() {
	items, err := s.d.list(true)
	if err != nil {
		return
	}
	for _, it := range items {
		if it.ImageID == s.o.NewImageID {
			return
		}
	}
	_ = s.d.tag(s.o.OldImageID, s.ref.PullName, s.ref.Tag)
}

// everStarted: Lief der Container schon einmal? Im Zweifel ja.
func (d *dockerClient) everStarted(id string) bool {
	c, err := d.inspect("containers", id)
	if err != nil {
		return true
	}
	at := str(asMap(c["State"])["StartedAt"])
	return at != "" && !strings.HasPrefix(at, "0001-")
}

// mayGoBack: Darf nach einem Fehlschlag das alte Image zurück, obwohl der neue
// Container schon lief? Sonst steht in o, warum die neue Version bleibt.
func (s *swap) mayGoBack() bool {
	switch {
	case !s.req.Rollback:
		s.o.Message += " | neue Version bleibt stehen (Rückweg abgeschaltet oder nicht möglich)"
	case s.stored || len(s.plan.Mounts) == 0:
		return true
	default:
		s.o.Message += " | neue Version bleibt stehen, denn es gibt keine Sicherung der Daten (" + s.plan.Problem + ")"
	}
	return false
}

// dataBack spielt die Daten zurück, nachdem die neuen Container stehen.
// Falsch = der alte Container darf nicht starten.
func (s *swap) dataBack(newIDs []string) bool {
	sayLive("%s", s.o.Message)
	sayLive("Es geht zurück auf den alten Stand …")
	for _, id := range newIDs {
		if err := s.stop(id); err != nil {
			s.o.Message += " | neuer Container lässt sich nicht anhalten, darum kein Rückweg: " + err.Error()
			return false
		}
	}
	if !s.stored {
		return true
	}
	if err := s.d.restore(s.backup); err != nil {
		for _, id := range newIDs {
			_ = s.d.restartPolicy(id, neverRestart)
		}
		s.o.Status = "restore_failed"
		s.o.Message += " | Daten ließen sich nicht zurückspielen, der Container bleibt aus: " + err.Error() +
			" | Archiv: " + s.backup.dir()
		return false
	}
	return true
}

// wentBack: Der alte Container läuft wieder. Kommt er mit seinen Daten klar?
func (s *swap) wentBack(id string) {
	s.o.Status = "rolled_back"
	s.o.Message += " | alter Stand läuft wieder"
	if s.stored {
		s.o.Message += ", mit den Daten von vor dem Update"
	}
	if h, why := s.d.waitHealthy(id, s.req.HealthTimeout, 0); h != healthOK {
		s.o.Message += " | ACHTUNG, auch er wird nicht gesund: " + why
	}
}

// judge wartet auf den neuen Container. Wahr = kaputt, es geht zurück.
func (s *swap) judge(id, done string) (broken bool) {
	sayLive("Warten, bis der neue Container gesund ist …")
	h, why := s.d.waitHealthy(id, s.req.HealthTimeout, startingLimit)
	switch h {
	case healthOK:
		s.o.Status, s.o.Message = "updated", done
	case healthUnclear:
		s.o.Status = "unclear"
		s.o.Message = why + " | neue Version läuft weiter, bitte prüfen"
	default:
		s.o.Message = why
	}
	return h == healthBroken
}

// composeReadable: Kann der Agent das Compose-Projekt lesen (Compose-Dateien,
// .env)? Unter Linux läuft er als Dienstkonto, nicht als root — gehört ein
// Projekt root allein, nimmt er den Weg über die Docker-API, statt an
// "permission denied" zu scheitern.
func composeReadable(labels map[string]string, workdir string) bool {
	if st, err := os.Stat(workdir); err != nil || !st.IsDir() {
		return false
	}
	files := []string{}
	for _, f := range strings.Split(labels["com.docker.compose.project.config_files"], ",") {
		if f = strings.TrimSpace(f); f != "" {
			if !filepath.IsAbs(f) {
				f = filepath.Join(workdir, f)
			}
			files = append(files, f)
		}
	}
	if env := filepath.Join(workdir, ".env"); fileExists(env) {
		files = append(files, env)
	}
	for _, f := range files {
		fh, err := os.Open(f)
		if err != nil {
			logf("Compose-Datei nicht lesbar (%v) — Weg über die Docker-API.", err)
			return false
		}
		fh.Close()
	}
	return true
}

// --- Weg 1: Compose ---------------------------------------------------------------

func composeArgs(labels map[string]string, more ...string) []string {
	args := []string{"compose", "--project-directory", labels["com.docker.compose.project.working_dir"],
		"-p", labels["com.docker.compose.project"]}
	for _, f := range strings.Split(labels["com.docker.compose.project.config_files"], ",") {
		f = strings.TrimSpace(f)
		if f == "" {
			continue
		}
		if _, err := os.Stat(f); err == nil {
			args = append(args, "-f", f)
		}
	}
	return append(args, more...)
}

func runDocker(timeout time.Duration, args ...string) (string, error) {
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, "docker", args...)
	out, err := cmd.CombinedOutput()
	return truncate(string(out), 20_000), err
}

// composeContainers liefert die Container des Dienstes mit derselben laufenden
// Nummer (bei mehreren Kopien), ohne den alten.
func (s *swap) composeContainers() (ids []string, oldThere bool, err error) {
	items, err := s.d.list(true)
	if err != nil {
		return nil, false, err
	}
	for _, it := range items {
		same := !strings.EqualFold(it.Labels["com.docker.compose.oneoff"], "true")
		for _, k := range []string{"project", "service", "container-number"} {
			same = same && it.Labels["com.docker.compose."+k] == s.labels["com.docker.compose."+k]
		}
		if it.ID == str(s.old["Id"]) {
			oldThere = true
		} else if same {
			ids = append(ids, it.ID)
		}
	}
	return ids, oldThere, nil
}

func (s *swap) updateCompose() {
	s.o.Method = "compose"
	out, upErr := runDocker(45*time.Minute, composeArgs(s.labels, "up", "-d", "--no-deps", s.labels["com.docker.compose.service"])...)
	ids, oldThere, err := s.composeContainers()
	switch {
	case upErr != nil:
		s.o.Message = "docker compose up: " + strings.TrimSpace(out)
	case err != nil:
		s.o.Message = err.Error()
	case len(ids) == 0 && oldThere:
		s.o.Message = "Compose hat den Container nicht erneuert — steht in der Compose-Datei ein anderes Image?"
	case len(ids) == 0:
		s.o.Message = "Compose hat keinen Container für den Dienst erzeugt"
	default:
		if !s.judge(ids[0], "über docker compose neu erzeugt") {
			return
		}
	}
	if err != nil {
		s.o.Message += " | nichts zurückgerollt"
		return
	}
	started := len(ids) == 0 && !oldThere
	for _, id := range ids {
		started = started || s.d.everStarted(id)
	}
	if !started && !s.req.Rollback {
		return
	}
	if started && (!s.mayGoBack() || !s.dataBack(ids)) {
		return
	}
	if oldThere {
		// Compose kam nicht bis zum Austausch — der alte Container ist noch da.
		for _, id := range ids {
			_, _, _ = s.d.do(http.MethodDelete, "/containers/"+url.PathEscape(id)+"?force=1", nil, nil, time.Minute)
		}
		s.tagOld()
		if err := s.d.startContainer(str(s.old["Id"])); err != nil {
			s.o.Message += " | alter Container startet nicht: " + err.Error()
			return
		}
		s.wentBack(str(s.old["Id"]))
		return
	}
	// Das alte Image unter seinem Namen ablegen und den Dienst damit neu
	// erzeugen — ohne dass Compose das neue gleich wieder holt.
	if err := s.d.tag(s.o.OldImageID, s.ref.PullName, s.ref.Tag); err != nil {
		s.o.Message += " | Zurückrollen nicht möglich: " + err.Error()
		return
	}
	if out, err := runDocker(30*time.Minute, composeArgs(s.labels, "up", "-d", "--no-deps", "--force-recreate", "--pull", "never",
		s.labels["com.docker.compose.service"])...); err != nil {
		s.o.Message += " | Zurückrollen fehlgeschlagen: " + strings.TrimSpace(out)
		return
	}
	if ids, _, err = s.composeContainers(); err != nil || len(ids) == 0 {
		s.o.Message += " | Zurückrollen fehlgeschlagen: kein Container"
		return
	}
	if c, err := s.d.inspect("containers", ids[0]); err != nil || str(c["Image"]) != s.o.OldImageID {
		s.o.Message += " | Zurückrollen fehlgeschlagen: Die Compose-Datei nennt ein anderes Image"
		return
	}
	s.wentBack(ids[0])
	s.untagOldIfShared()
}

// untagOldIfShared: Läuft ein anderer Container schon mit dem neuen Image,
// gehört der Name wieder dem neuen (siehe tagOld).
func (s *swap) untagOldIfShared() {
	items, err := s.d.list(true)
	if err != nil {
		return
	}
	for _, it := range items {
		if it.ImageID == s.o.NewImageID {
			_ = s.d.tag(s.o.NewImageID, s.ref.PullName, s.ref.Tag)
			return
		}
	}
}

// --- Weg 2: Docker-API -----------------------------------------------------------

func subtractList(have, image any) []any {
	drop := map[string]bool{}
	for _, x := range asSlice(image) {
		drop[str(x)] = true
	}
	out := []any{}
	for _, x := range asSlice(have) {
		if !drop[str(x)] {
			out = append(out, x)
		}
	}
	return out
}

func subtractKeys(have, image any) map[string]any {
	img := asMap(image)
	out := map[string]any{}
	for k, v := range asMap(have) {
		if _, inImage := img[k]; !inImage {
			out[k] = v
		}
	}
	return out
}

// createConfig baut aus der alten Konfiguration die neue — ohne die Vorgaben
// des alten Images festzuschreiben (sonst bliebe etwa VERSION=1.2 aus dem alten
// Image ewig stehen).
func createConfig(old, oldImg map[string]any, image string) (body map[string]any, extraNets map[string]map[string]any) {
	id := str(old["Id"])
	cfg := map[string]any{}
	for k, v := range asMap(old["Config"]) {
		cfg[k] = v
	}
	imgCfg := asMap(oldImg["Config"])
	cfg["Image"] = image
	cfg["Env"] = subtractList(cfg["Env"], imgCfg["Env"])
	for _, k := range []string{"Cmd", "Entrypoint", "WorkingDir", "User", "StopSignal", "Healthcheck", "OnBuild", "Shell"} {
		if v, ok := cfg[k]; ok && jsonEqual(v, imgCfg[k]) {
			delete(cfg, k)
		}
	}
	cfg["ExposedPorts"] = subtractKeys(cfg["ExposedPorts"], imgCfg["ExposedPorts"])
	cfg["Volumes"] = subtractKeys(cfg["Volumes"], imgCfg["Volumes"])
	imgLabels := asMap(imgCfg["Labels"])
	labels := map[string]any{}
	for k, v := range asMap(cfg["Labels"]) {
		if iv, ok := imgLabels[k]; !ok || str(iv) != str(v) {
			labels[k] = v
		}
	}
	cfg["Labels"] = labels
	if len(id) >= 12 && str(cfg["Hostname"]) == id[:12] {
		delete(cfg, "Hostname")
	}

	host := map[string]any{}
	for k, v := range asMap(old["HostConfig"]) {
		host[k] = v
	}
	// Anonyme Volumes mitnehmen — sonst bekäme der neue Container leere.
	covered := map[string]bool{}
	for _, b := range asSlice(host["Binds"]) {
		parts := strings.Split(str(b), ":")
		if len(parts) >= 2 {
			covered[parts[1]] = true
		}
	}
	for _, m := range asSlice(host["Mounts"]) {
		covered[str(asMap(m)["Target"])] = true
	}
	binds := asSlice(host["Binds"])
	for _, m := range asSlice(old["Mounts"]) {
		mm := asMap(m)
		dst := str(mm["Destination"])
		if str(mm["Type"]) == "volume" && str(mm["Name"]) != "" && !covered[dst] {
			b := str(mm["Name"]) + ":" + dst
			if rw, ok := mm["RW"].(bool); ok && !rw {
				b += ":ro"
			}
			binds = append(binds, b)
		}
	}
	if len(binds) > 0 {
		host["Binds"] = binds
	}

	body = cfg
	body["HostConfig"] = host
	extraNets = map[string]map[string]any{}
	mode := str(host["NetworkMode"])
	if mode == "host" || mode == "none" || strings.HasPrefix(mode, "container:") {
		return body, extraNets
	}
	nets := asMap(asMap(old["NetworkSettings"])["Networks"])
	names := make([]string, 0, len(nets))
	for n := range nets {
		names = append(names, n)
	}
	sort.Strings(names)
	first := ""
	if _, ok := nets[mode]; ok {
		first = mode
	} else if len(names) > 0 {
		first = names[0]
	}
	endpoint := func(n string) map[string]any {
		ep := asMap(nets[n])
		out := map[string]any{}
		if v := ep["IPAMConfig"]; v != nil {
			out["IPAMConfig"] = v
		}
		if v := ep["Links"]; v != nil {
			out["Links"] = v
		}
		if v := ep["DriverOpts"]; v != nil {
			out["DriverOpts"] = v
		}
		if n != "bridge" {
			aliases := []any{}
			for _, a := range asSlice(ep["Aliases"]) {
				if len(id) >= 12 && str(a) == id[:12] {
					continue
				}
				aliases = append(aliases, a)
			}
			if len(aliases) > 0 {
				out["Aliases"] = aliases
			}
		}
		return out
	}
	if first != "" {
		body["NetworkingConfig"] = map[string]any{"EndpointsConfig": map[string]any{first: endpoint(first)}}
	}
	for _, n := range names {
		if n != first {
			extraNets[n] = endpoint(n)
		}
	}
	return body, extraNets
}

func (s *swap) updateAPI(wasRunning bool) {
	d := s.d
	s.o.Method = "api"
	id := str(s.old["Id"])
	name := strings.TrimPrefix(str(s.old["Name"]), "/")
	body, extra := createConfig(s.old, s.oldImg, s.image)
	aside := name + "-rimperio-old"
	policy := asMap(s.old["HostConfig"])["RestartPolicy"]

	// Der alte Container kommt zurück — nur, wenn der neue nie lief oder die
	// Daten schon zurückgespielt sind.
	goBack := func() {
		_, _ = d.post("/containers/"+url.PathEscape(id)+"/rename?name="+url.QueryEscape(name), nil)
		if policy != nil {
			_ = d.restartPolicy(id, policy)
		}
		if !wasRunning {
			s.o.Message += " | alter Container unverändert"
			return
		}
		if err := d.startContainer(id); err != nil {
			s.o.Message += " | ACHTUNG: alter Container startet nicht: " + err.Error()
			return
		}
		s.wentBack(id)
	}

	// Ein Überbleibsel eines früheren Laufs zuerst wegräumen.
	if leftover, err := d.inspect("containers", aside); err == nil {
		if running, _ := asMap(leftover["State"])["Running"].(bool); running {
			s.o.Message = "ein laufender Container " + aside + " steht im Weg"
			goBack()
			return
		}
		_, _, _ = d.do(http.MethodDelete, "/containers/"+url.PathEscape(aside)+"?force=1", nil, nil, time.Minute)
	}
	if wasRunning {
		if err := s.stop(id); err != nil {
			s.o.Message = "alter Container lässt sich nicht stoppen: " + err.Error()
			goBack()
			return
		}
	}
	if _, err := d.post("/containers/"+url.PathEscape(id)+"/rename?name="+url.QueryEscape(aside), nil); err != nil {
		s.o.Message = "Umbenennen fehlgeschlagen: " + err.Error()
		goBack()
		return
	}
	// Bleibt er liegen, darf ihn kein Neustart des Rechners auf die neuen Daten loslassen.
	if err := d.restartPolicy(id, neverRestart); err != nil {
		s.o.Message = "alter Container lässt sich nicht stilllegen: " + err.Error()
		goBack()
		return
	}
	data, err := d.post("/containers/create?name="+url.QueryEscape(name), body)
	if err != nil {
		s.o.Message = "neuer Container nicht angelegt: " + err.Error()
		goBack()
		return
	}
	var created struct {
		ID string `json:"Id"`
	}
	_ = json.Unmarshal(data, &created)
	dropNew := func() {
		_, _, _ = d.do(http.MethodDelete, "/containers/"+url.PathEscape(created.ID)+"?force=1", nil, nil, time.Minute)
	}
	for n, ep := range extra {
		if _, err := d.post("/networks/"+url.PathEscape(n)+"/connect", map[string]any{"Container": created.ID, "EndpointConfig": ep}); err != nil {
			dropNew()
			s.o.Message = "Netz " + n + " nicht verbunden: " + err.Error()
			goBack()
			return
		}
	}
	const done = "mit neuem Image neu erzeugt"
	if !wasRunning {
		s.o.Status, s.o.Message = "updated", done
	} else {
		if err := d.startContainer(created.ID); err != nil {
			s.o.Message = "neuer Container startet nicht: " + err.Error()
			if !d.everStarted(created.ID) {
				dropNew()
				goBack()
				return
			}
		} else if !s.judge(created.ID, done) {
			if s.o.Status == "unclear" {
				return // der alte Container bleibt stillgelegt liegen
			}
		}
		if s.o.Status != "updated" {
			if s.mayGoBack() && s.dataBack([]string{created.ID}) {
				dropNew()
				goBack()
			}
			return
		}
	}
	_, _, _ = d.do(http.MethodDelete, "/containers/"+url.PathEscape(id)+"?force=1", nil, nil, time.Minute)
}

func (d *dockerClient) removeImage(id string) {
	if id == "" {
		return
	}
	// 409 = noch von einem anderen Container benutzt — dann bleibt es.
	_, _, _ = d.do(http.MethodDelete, "/images/"+url.PathEscape(id), nil, nil, 2*time.Minute)
}

type health int

const (
	healthOK health = iota
	healthBroken
	healthUnclear
)

// startingLimit: So lange darf ein Healthcheck auf „starting“ stehen. Ein
// großer Umbau der Datenbank dauert — langsam ist nicht kaputt.
var startingLimit = 15 * time.Minute

// waitHealthy wartet, bis der Container gesund ist. Ohne eigenen Healthcheck
// gilt: läuft nach 15 s noch und startet nicht ständig neu. Steht er nach der
// Frist noch auf „starting“, wartet es bis starting und meldet dann „unklar“.
func (d *dockerClient) waitHealthy(id string, timeout int, starting time.Duration) (health, string) {
	begin := time.Now()
	limit := time.Duration(timeout) * time.Second
	restarts, misses := -1.0, 0
	for {
		c, err := d.inspect("containers", id)
		if err != nil {
			if misses++; misses < 5 {
				time.Sleep(3 * time.Second)
				continue
			}
			return healthUnclear, "Container nicht mehr abfragbar: " + err.Error()
		}
		misses = 0
		st := asMap(c["State"])
		running, _ := st["Running"].(bool)
		restarting, _ := st["Restarting"].(bool)
		rc, _ := c["RestartCount"].(float64)
		if restarts < 0 {
			restarts = rc
		}
		h := str(asMap(st["Health"])["Status"])
		if h == "none" {
			h = ""
		}
		waited := time.Since(begin)
		switch {
		case !running && !restarting:
			return healthBroken, fmt.Sprintf("Container beendet sich (Exit %v)", st["ExitCode"])
		case h == "healthy":
			return healthOK, ""
		case h == "unhealthy":
			return healthBroken, "Container meldet „unhealthy“"
		case h == "" && rc > restarts, rc >= restarts+3:
			return healthBroken, "Container startet ständig neu"
		case h == "" && waited > 15*time.Second && running && !restarting:
			return healthOK, ""
		case h == "starting" && waited > max(limit, starting):
			return healthUnclear, fmt.Sprintf("Healthcheck nach %d s noch nicht grün", int(waited.Seconds()))
		case h == "" && waited > max(limit, 30*time.Second):
			return healthBroken, "Container läuft nicht stabil"
		}
		time.Sleep(3 * time.Second)
	}
}
