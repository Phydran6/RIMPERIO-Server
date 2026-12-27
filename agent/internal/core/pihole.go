// ---------------------------------------------------------------------------
// Datei:        pihole.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.16.30.00
//
// Beschreibung: Pi-hole als Update im Patchmanagement (ab 0.77.0). Pi-hole
//               kommt nicht über apt, sondern aktualisiert sich mit
//               "pihole -up". Core, FTL und Weboberfläche gehören zusammen und
//               sind darum ein Update mit der Kennung "pi-hole".
//
//               Hier: Versionsdatei lesen und vergleichen, ohne Plattform-
//               Bindung. Die Datei gehört dem Konto "pihole" — was darin
//               steht, gilt nur, wenn es wie eine Version aussieht. Suche und
//               Einspielen: pihole_linux.go.
// ---------------------------------------------------------------------------

package core

import (
	"regexp"
	"strconv"
	"strings"
)

// piholeID ist die Kennung des Updates. Ein Paket dieses Namens gibt es nicht.
const piholeID = "pi-hole"

// piholePart ist ein Bestandteil mit installierter und angebotener Version.
// Ohne angebotene Version (anderer Zweig, GitHub nicht erreicht) ist Remote leer.
type piholePart struct{ Name, Local, Remote string }

var piholeVersion = regexp.MustCompile(`^v?\d{1,6}(\.\d{1,6}){1,3}$`)

// parsePihole liest /etc/pihole/versions (KEY=WERT je Zeile).
func parsePihole(text string) []piholePart {
	values := map[string]string{}
	for _, line := range strings.Split(text, "\n") {
		if k, v, ok := strings.Cut(strings.TrimSpace(line), "="); ok {
			values[k] = strings.Trim(v, `"'`)
		}
	}
	parts := []piholePart{}
	for _, p := range []struct{ key, name string }{{"CORE", "Core"}, {"FTL", "FTL"}, {"WEB", "Web"}} {
		local, remote := values[p.key+"_VERSION"], values["GITHUB_"+p.key+"_VERSION"]
		// Entwicklungszweige haben keine Versionen, die sich vergleichen lassen.
		if values[p.key+"_BRANCH"] != "master" || !piholeVersion.MatchString(local) {
			continue
		}
		if !piholeVersion.MatchString(remote) {
			remote = ""
		}
		parts = append(parts, piholePart{p.name, local, remote})
	}
	return parts
}

// versionLess vergleicht "v6.1" und "v6.1.4" Zahl für Zahl.
func versionLess(a, b string) bool {
	x, y := strings.Split(strings.TrimPrefix(a, "v"), "."), strings.Split(strings.TrimPrefix(b, "v"), ".")
	for i := 0; i < len(x) || i < len(y); i++ {
		var m, n int
		if i < len(x) {
			m, _ = strconv.Atoi(x[i])
		}
		if i < len(y) {
			n, _ = strconv.Atoi(y[i])
		}
		if m != n {
			return m < n
		}
	}
	return false
}

func (p piholePart) outdated() bool { return p.Remote != "" && versionLess(p.Local, p.Remote) }

func piholeOutdated(parts []piholePart) []piholePart {
	out := []piholePart{}
	for _, p := range parts {
		if p.outdated() {
			out = append(out, p)
		}
	}
	return out
}

// piholeUpdate macht daraus höchstens ein Update. Die Version beginnt mit der
// des Cores: Daran erkennt der Server einen Sprung der Hauptversion.
func piholeUpdate(parts []piholePart) *PatchUpdate {
	if len(piholeOutdated(parts)) == 0 {
		return nil
	}
	label := func(remote bool) string {
		head, rest := "", []string{}
		for _, p := range parts {
			v := p.Local
			if remote && p.outdated() {
				v = p.Remote
			}
			if p.Name == "Core" {
				head = v
			} else {
				rest = append(rest, p.Name+" "+v)
			}
		}
		if head == "" {
			return strings.Join(rest, ", ")
		}
		if len(rest) == 0 {
			return head
		}
		return head + " (" + strings.Join(rest, ", ") + ")"
	}
	to := label(true)
	return &PatchUpdate{ID: piholeID, Package: piholeID, Title: "Pi-hole " + to, Current: label(false), Available: to,
		Source: "pi-hole.net", Category: "updates", Kind: "software", URL: "https://github.com/pi-hole/pi-hole/releases"}
}

// piholeMissing nennt, was nach dem Lauf noch nicht auf dem Zielstand ist.
func piholeMissing(wanted, after []piholePart) []string {
	now := map[string]string{}
	for _, p := range after {
		now[p.Name] = p.Local
	}
	missing := []string{}
	for _, w := range wanted {
		if have := now[w.Name]; have == "" || versionLess(have, w.Remote) {
			if have == "" {
				have = "unbekannt"
			}
			missing = append(missing, w.Name+" "+have+" statt "+w.Remote)
		}
	}
	return missing
}

// splitPihole trennt Pi-hole von den Paketen des Paketmanagers.
func splitPihole(ids []string) (packages []string, pihole bool) {
	for _, id := range ids {
		if id == piholeID {
			pihole = true
		} else {
			packages = append(packages, id)
		}
	}
	return packages, pihole
}

var ansiCodes = regexp.MustCompile("\x1b\\[[0-9;?]*[A-Za-z]")
