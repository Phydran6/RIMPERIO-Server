// ---------------------------------------------------------------------------
// Datei:        pihole_test.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.27.16.30.00
//
// Beschreibung: Tests für Pi-hole als Update: Versionsdatei, Vergleich,
//               Ergebnis nach dem Lauf, Trennung von den Paketen.
// ---------------------------------------------------------------------------

package core

import (
	"reflect"
	"testing"
)

const piholeFile = `CORE_VERSION=v6.0.5
CORE_BRANCH=master
CORE_HASH=9fe687bd
GITHUB_CORE_VERSION=v6.1.4
WEB_VERSION=v6.2.1
WEB_BRANCH=master
GITHUB_WEB_VERSION=v6.2.1
FTL_VERSION=v6.9
FTL_BRANCH=master
GITHUB_FTL_VERSION=v6.10
`

func TestPiholeUpdate(t *testing.T) {
	u := piholeUpdate(parsePihole(piholeFile))
	if u == nil {
		t.Fatal("Update erwartet")
	}
	if u.ID != "pi-hole" || u.Current != "v6.0.5 (FTL v6.9, Web v6.2.1)" || u.Available != "v6.1.4 (FTL v6.10, Web v6.2.1)" {
		t.Errorf("falsch zerlegt: %+v", u)
	}
}

func TestPiholeNoUpdate(t *testing.T) {
	for name, text := range map[string]string{
		"leer":               "",
		"aktuell":            "CORE_VERSION=v6.1\nCORE_BRANCH=master\nGITHUB_CORE_VERSION=v6.1\n",
		"lokal neuer":        "CORE_VERSION=v6.2\nCORE_BRANCH=master\nGITHUB_CORE_VERSION=v6.1.4\n",
		"GitHub stumm":       "CORE_VERSION=v6.1\nCORE_BRANCH=master\nGITHUB_CORE_VERSION=null\n",
		"Entwicklungszweig":  "CORE_VERSION=v6.1\nCORE_BRANCH=development\nGITHUB_CORE_VERSION=v6.2\n",
		"keine Version":      "CORE_VERSION=v6.1\nCORE_BRANCH=master\nGITHUB_CORE_VERSION=v9.9;rm -rf\n",
		"zwischen zwei Tags": "CORE_VERSION=v6.1-3-gabc\nCORE_BRANCH=master\nGITHUB_CORE_VERSION=v6.2\n",
	} {
		if u := piholeUpdate(parsePihole(text)); u != nil {
			t.Errorf("%s: kein Update erwartet, bekommen %+v", name, u)
		}
	}
}

func TestPiholeMissing(t *testing.T) {
	wanted := piholeOutdated(parsePihole(piholeFile))
	if got := piholeMissing(wanted, parsePihole(piholeFile)); len(got) != 2 {
		t.Errorf("unverändert heißt: Core und FTL offen, bekommen %v", got)
	}
	after := []piholePart{{"Core", "v6.1.4", ""}, {"FTL", "v6.10.1", ""}, {"Web", "v6.2.1", ""}}
	if got := piholeMissing(wanted, after); len(got) != 0 {
		t.Errorf("alles auf Stand, bekommen %v", got)
	}
	if got := piholeMissing(wanted, nil); len(got) != 2 {
		t.Errorf("ohne Versionen gilt nichts als erledigt, bekommen %v", got)
	}
}

func TestSplitPihole(t *testing.T) {
	packages, pihole := splitPihole([]string{"curl", "pi-hole", "openssl"})
	if !pihole || !reflect.DeepEqual(packages, []string{"curl", "openssl"}) {
		t.Errorf("falsch getrennt: %v %v", packages, pihole)
	}
	if packages, pihole = splitPihole([]string{"pi-hole"}); !pihole || len(packages) != 0 {
		t.Errorf("nur Pi-hole: %v %v", packages, pihole)
	}
}
