// ---------------------------------------------------------------------------
// Datei:        plan.go
// Projekt:      RIMPERIO — Agent
// Paket:        family
// Autor:        Phydran6
// Version:      2026.12.25.20.00.00
//
// Beschreibung: Kindersicherung: „Darf das Kind jetzt?“ – dieselbe Rechnung wie
//               auf dem Server (app/family/plan.py) und in der Verwaltungs-App
//               für Android. family_cases.json prüft alle drei.
// ---------------------------------------------------------------------------

// Package family setzt die Kindersicherung auf einem PC durch: Zeiten, Minuten
// am Tag und gesperrte Programme für einzelne Benutzerkonten — auch ohne Netz.
package family

const (
	forever = 32503680000
	week    = 7 * 86400
)

// Day ist ein Tag im Plan. Zeiten sind Unix-Sekunden.
type Day struct {
	Day   string     `json:"day"`
	Start int64      `json:"start"`
	End   int64      `json:"end"`
	Open  [][2]int64 `json:"open"`
	Limit *int       `json:"limit"` // Minuten; nil = keine Grenze
}

type Plan struct {
	Days     []Day `json:"days"`
	Pause    int64 `json:"pause"`
	Free     int64 `json:"free"`
	Learning int64 `json:"learning"`
}

// Verdict: Mode ist open, learning oder blocked; Reason pause, free, time,
// limit, learning oder leer. Until = 0 heißt „unbekannt“.
type Verdict struct {
	Mode   string
	Reason string
	Until  int64
	Left   *int
}

func (v Verdict) Blocked() bool { return v.Mode == "blocked" }

// Judge urteilt für den Zeitpunkt now; used sind die heute verbrauchten Minuten.
func Judge(p Plan, now int64, used int) Verdict {
	if now < p.Pause {
		if p.Pause >= forever {
			return Verdict{Mode: "blocked", Reason: "pause"}
		}
		return Verdict{Mode: "blocked", Reason: "pause", Until: p.Pause}
	}
	if now < p.Free {
		return Verdict{Mode: "open", Reason: "free", Until: p.Free}
	}
	var shift int64
	for len(p.Days) > 0 && now >= p.Days[len(p.Days)-1].End+shift {
		shift += week // länger offline, als der Plan reicht: Es zählt der Wochentag
	}
	var day *Day
	var end int64
	next := func(after int64) int64 {
		var best int64
		for _, d := range p.Days {
			for _, o := range d.Open {
				if from := o[0] + shift; from > after && (best == 0 || from < best) {
					best = from
				}
			}
		}
		return best
	}
	for i := range p.Days {
		d := &p.Days[i]
		if day == nil && now >= d.Start+shift && now < d.End+shift {
			day = d
		}
		for _, o := range d.Open {
			if end == 0 && now >= o[0]+shift && now < o[1]+shift {
				end = o[1] + shift
			}
		}
	}
	if day == nil || end == 0 {
		return Verdict{Mode: "blocked", Reason: "time", Until: next(now)}
	}
	var left *int
	if day.Limit != nil {
		n := max(*day.Limit-used, 0)
		left = &n
		if n == 0 {
			return Verdict{Mode: "blocked", Reason: "limit", Until: next(day.End + shift - 1), Left: left}
		}
	}
	if now < p.Learning {
		return Verdict{Mode: "learning", Reason: "learning", Until: p.Learning, Left: left}
	}
	return Verdict{Mode: "open", Until: end, Left: left}
}
