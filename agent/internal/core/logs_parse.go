// ---------------------------------------------------------------------------
// Datei:        logs_parse.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.11.29.12.00.00
//
// Beschreibung: Zerlegen der Rohdaten für den Log-Versand (logship.go):
//               journald-JSON (journalctl -o json) und Windows-Ereignis-XML.
//               Ohne Build-Tag, damit die Tests auf jeder Plattform laufen.
// ---------------------------------------------------------------------------

package core

import (
	"encoding/json"
	"encoding/xml"
	"strconv"
	"strings"
	"time"
)

// journalEntry sind die Felder aus `journalctl -o json`, die wir brauchen.
// MESSAGE kann Text oder (bei Binärdaten) eine Liste von Bytes sein.
type journalEntry struct {
	Cursor     string          `json:"__CURSOR"`
	Realtime   string          `json:"__REALTIME_TIMESTAMP"`
	Priority   string          `json:"PRIORITY"`
	Facility   string          `json:"SYSLOG_FACILITY"`
	Identifier string          `json:"SYSLOG_IDENTIFIER"`
	Comm       string          `json:"_COMM"`
	Unit       string          `json:"_SYSTEMD_UNIT"`
	Message    json.RawMessage `json:"MESSAGE"`
}

// decodeJournalMessage macht aus MESSAGE einen einzeiligen Text.
func decodeJournalMessage(raw json.RawMessage) string {
	if len(raw) == 0 || string(raw) == "null" {
		return ""
	}
	var text string
	if raw[0] == '"' {
		if err := json.Unmarshal(raw, &text); err != nil {
			return ""
		}
	} else if raw[0] == '[' {
		var bytes []int
		if err := json.Unmarshal(raw, &bytes); err != nil {
			return ""
		}
		b := make([]byte, 0, len(bytes))
		for _, v := range bytes {
			b = append(b, byte(v))
		}
		text = strings.ToValidUTF8(string(b), "�")
	} else {
		text = string(raw)
	}
	return clip(strings.Join(strings.Fields(text), " "), logMessageMax)
}

// parseJournalLine zerlegt eine Zeile von `journalctl -o json`. Liefert den
// Cursor immer (damit die Position auch über gefilterte Zeilen vorrückt) und
// ein Ereignis nur, wenn es die Mindeststufe erreicht und Text hat.
func parseJournalLine(line []byte, minPrio int) (ev *LogEvent, cursor string) {
	var j journalEntry
	if err := json.Unmarshal(line, &j); err != nil {
		return nil, ""
	}
	prio := 6
	if p, err := strconv.Atoi(j.Priority); err == nil && p >= 0 && p <= 7 {
		prio = p
	}
	if prio > minPrio {
		return nil, j.Cursor
	}
	msg := decodeJournalMessage(j.Message)
	if msg == "" {
		return nil, j.Cursor
	}
	ident := j.Identifier
	if ident == "" {
		ident = j.Comm
	}
	if ident == "" {
		ident = "journal"
	}
	source := ident
	if j.Unit != "" {
		source = j.Unit + "/" + ident
	}
	e := &LogEvent{Level: prioLevel[prio], Source: clip(source, logSourceMax), Message: msg}
	if us, err := strconv.ParseInt(j.Realtime, 10, 64); err == nil && us > 0 {
		t := time.UnixMicro(us).UTC()
		e.Timestamp = &t
	}
	if f, err := strconv.Atoi(j.Facility); err == nil && f >= 0 && f <= 23 {
		e.Facility = &f
	}
	return e, j.Cursor
}

// --- Windows-Ereignis (EvtRender, EvtRenderEventXml) ------------------------

type winEventXML struct {
	System struct {
		Provider struct {
			Name string `xml:"Name,attr"`
		} `xml:"Provider"`
		EventID     string `xml:"EventID"`
		Level       string `xml:"Level"`
		Keywords    string `xml:"Keywords"`
		TimeCreated struct {
			SystemTime string `xml:"SystemTime,attr"`
		} `xml:"TimeCreated"`
		EventRecordID string `xml:"EventRecordID"`
		Channel       string `xml:"Channel"`
	} `xml:"System"`
	EventData struct {
		Data []struct {
			Name  string `xml:"Name,attr"`
			Value string `xml:",chardata"`
		} `xml:"Data"`
	} `xml:"EventData"`
	UserData struct {
		Inner []byte `xml:",innerxml"`
	} `xml:"UserData"`
}

// winEvent ist ein zerlegtes Ereignis samt Datensatznummer (Leseposition).
type winEvent struct {
	Record   uint64
	Provider string
	Prio     int
	Event    LogEvent
}

// Windows-Stufe → Syslog-Schweregrad. 0 (LogAlways, u. a. die Überwachung im
// Sicherheitsprotokoll) gilt als Info, „Überwachung fehlgeschlagen“ als Warnung.
func winPrio(level string, keywords string) int {
	switch strings.TrimSpace(level) {
	case "1":
		return 2
	case "2":
		return 3
	case "3":
		return 4
	case "5":
		return 7
	}
	if kw, err := strconv.ParseUint(strings.TrimPrefix(strings.TrimSpace(keywords), "0x"), 16, 64); err == nil {
		if kw&0x0010000000000000 != 0 { // Audit Failure
			return 4
		}
	}
	return 6
}

// parseWinEventXML zerlegt das XML eines Ereignisses. message ist der von
// Windows formatierte Text (EvtFormatMessage); fehlt er, werden die
// Ereignisdaten aneinandergehängt.
func parseWinEventXML(data []byte, channel, message string) (*winEvent, error) {
	var x winEventXML
	if err := xml.Unmarshal(data, &x); err != nil {
		return nil, err
	}
	rec, _ := strconv.ParseUint(strings.TrimSpace(x.System.EventRecordID), 10, 64)
	prio := winPrio(x.System.Level, x.System.Keywords)
	msg := strings.TrimSpace(message)
	if msg == "" {
		parts := make([]string, 0, len(x.EventData.Data))
		for _, d := range x.EventData.Data {
			v := strings.TrimSpace(d.Value)
			if v == "" {
				continue
			}
			if d.Name != "" {
				parts = append(parts, d.Name+"="+v)
			} else {
				parts = append(parts, v)
			}
		}
		msg = strings.Join(parts, " ")
	}
	if msg == "" && len(x.UserData.Inner) > 0 {
		msg = string(x.UserData.Inner)
	}
	if msg == "" {
		msg = "(ohne Text)"
	}
	ch := x.System.Channel
	if ch == "" {
		ch = channel
	}
	ev := LogEvent{
		Level:   prioLevel[prio],
		Source:  clip(ch+"/"+x.System.Provider.Name, logSourceMax),
		Message: clip(strings.Join(strings.Fields(msg), " "), logMessageMax),
	}
	if id, err := strconv.Atoi(strings.TrimSpace(x.System.EventID)); err == nil {
		ev.EventID = &id
	}
	if t, err := time.Parse(time.RFC3339Nano, x.System.TimeCreated.SystemTime); err == nil {
		t = t.UTC()
		ev.Timestamp = &t
	}
	return &winEvent{Record: rec, Provider: x.System.Provider.Name, Prio: prio, Event: ev}, nil
}
