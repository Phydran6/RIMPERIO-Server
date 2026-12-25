// ---------------------------------------------------------------------------
// Datei:        logs_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.25.07.03.46
//
// Beschreibung: Log-Quelle unter Windows: das Ereignisprotokoll über die
//               Windows-API (wevtapi.dll: EvtQuery/EvtNext/EvtRender/
//               EvtFormatMessage) — ohne PowerShell und ohne CGO. Leseposition
//               je Kanal ist die fortlaufende EventRecordID; sie liegt in
//               ProgramData\RIMPERIO\logs.pos. Neue Kanäle beginnen "ab jetzt".
//               Wird ein Protokoll geleert, beginnt die Nummer neu — das
//               erkennt der Agent und liest dann von vorn.
//
//               Der Agent läuft als SYSTEM und darf so auch das
//               Sicherheitsprotokoll lesen.
//
//               Mindeststufe und Rauschfilter entscheiden anhand von Nummer,
//               Stufe und Ereignisdaten. Erst was übrig bleibt, bekommt seinen
//               lesbaren Text: den zu formatieren ist der teure Schritt — und
//               im Sicherheitsprotokoll eines Servers fielen sonst tausende
//               Zeilen an, die gleich danach verworfen werden.
// ---------------------------------------------------------------------------

//go:build windows

package core

import (
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
	"time"
	"unsafe"

	"golang.org/x/sys/windows"
)

// Kanäle, die der Agent liest: die klassischen Protokolle und die
// Betriebsprotokolle, die im Alltag zählen (Anmeldungen, Aufgaben, Defender,
// Updates, PowerShell).
var winLogChannels = []string{
	"Application",
	"System",
	"Security",
	"Setup",
	"Microsoft-Windows-PowerShell/Operational",
	"Microsoft-Windows-TaskScheduler/Operational",
	"Microsoft-Windows-Windows Defender/Operational",
	"Microsoft-Windows-WindowsUpdateClient/Operational",
	"Microsoft-Windows-TerminalServices-LocalSessionManager/Operational",
	"Microsoft-Windows-TerminalServices-RemoteConnectionManager/Operational",
	"Microsoft-Windows-GroupPolicy/Operational",
	"Microsoft-Windows-Bits-Client/Operational",
}

var (
	modwevtapi                   = windows.NewLazySystemDLL("wevtapi.dll")
	procEvtQuery                 = modwevtapi.NewProc("EvtQuery")
	procEvtNext                  = modwevtapi.NewProc("EvtNext")
	procEvtRender                = modwevtapi.NewProc("EvtRender")
	procEvtClose                 = modwevtapi.NewProc("EvtClose")
	procEvtFormatMessage         = modwevtapi.NewProc("EvtFormatMessage")
	procEvtOpenPublisherMetadata = modwevtapi.NewProc("EvtOpenPublisherMetadata")
)

const (
	evtQueryChannelPath      = 0x1
	evtQueryForwardDirection = 0x100
	evtQueryReverseDirection = 0x200
	evtRenderEventXml        = 1
	evtFormatMessageEvent    = 1

	errNoMoreItems            = 259
	errInsufficientBuffer     = 122
	errEvtChannelNotFound     = 15007
	errEvtUnresolvedValue     = 15029
	errEvtUnresolvedParameter = 15030
	errEvtMaxInserts          = 15031
)

type winReader struct {
	file       string
	channels   []string
	pos        map[string]uint64    // Kanal → letzte gelesene EventRecordID
	looked     map[string]time.Time // Kanal → zuletzt nach der neuesten Nummer gesehen
	publishers map[string]uintptr
}

// So oft wird ein ruhiger Kanal gefragt, ob sein Protokoll geleert wurde.
const winResetCheck = time.Minute

func logStateDir() string { return ConfigDir() }

// legacyLogAgent: Der frühere Windows-Log-Agent lief als geplante Aufgabe
// "RIMPERIOAgent" aus ProgramData\RIMPERIO-Agent.
func legacyLogAgent() string {
	base := os.Getenv("ProgramData")
	if base == "" {
		base = `C:\ProgramData`
	}
	if fileExists(filepath.Join(base, "RIMPERIO-Agent", "RIMPERIOAgent.ps1")) {
		return `Aufgabe RIMPERIOAgent in ProgramData\RIMPERIO-Agent`
	}
	return ""
}

func newLogReader() (logReader, error) {
	if err := modwevtapi.Load(); err != nil {
		return nil, fmt.Errorf("wevtapi.dll: %w", err)
	}
	return newWinReader(filepath.Join(logStateDir(), "logs.pos"), winLogChannels), nil
}

func newWinReader(file string, channels []string) *winReader {
	r := &winReader{file: file, channels: slices.Sorted(slices.Values(channels)), pos: map[string]uint64{},
		looked: map[string]time.Time{}, publishers: map[string]uintptr{}}
	if data, err := os.ReadFile(r.file); err == nil {
		_ = json.Unmarshal(data, &r.pos)
	}
	for _, ch := range r.channels {
		if _, ok := r.pos[ch]; !ok {
			if newest, err := newestRecord(ch); err == nil {
				r.pos[ch] = newest // ab jetzt
			}
		}
	}
	_ = r.Commit(r.encode(r.pos))
	return r
}

func (r *winReader) Name() string { return "Windows-Ereignisprotokoll" }

func (r *winReader) encode(pos map[string]uint64) string {
	b, _ := json.Marshal(pos)
	return string(b)
}

func (r *winReader) Commit(pos string) error {
	next := map[string]uint64{}
	if err := json.Unmarshal([]byte(pos), &next); err != nil {
		return err
	}
	r.pos = next
	tmp := r.file + ".tmp"
	if err := os.WriteFile(tmp, []byte(pos), 0o600); err != nil {
		return err
	}
	return os.Rename(tmp, r.file)
}

func (r *winReader) Reset() error {
	for _, ch := range r.channels {
		if newest, err := newestRecord(ch); err == nil {
			r.pos[ch] = newest
		}
	}
	return r.Commit(r.encode(r.pos))
}

// newest fragt höchstens einmal je winResetCheck nach der neuesten Nummer.
func (r *winReader) newest(channel string) (uint64, bool) {
	if time.Since(r.looked[channel]) < winResetCheck {
		return 0, false
	}
	r.looked[channel] = time.Now()
	record, err := newestRecord(channel)
	return record, err == nil
}

func (r *winReader) Read(sieve *logSieve, max int) ([]LogEvent, string, bool, error) {
	next := maps.Clone(r.pos)
	var events []LogEvent
	for _, ch := range r.channels {
		after, known := next[ch]
		if !known { // gibt es auf diesem Rechner (noch) nicht
			if newest, ok := r.newest(ch); ok {
				next[ch] = newest
			}
			continue
		}
		if len(events) >= max {
			return events, r.encode(next), true, nil
		}
		got, last, full, err := r.readChannel(ch, after, max-len(events), sieve)
		if err != nil {
			continue
		}
		events = append(events, got...)
		if last > after {
			next[ch] = last
		} else if newest, ok := r.newest(ch); ok && newest < after {
			next[ch] = 0 // Protokoll geleert: die Nummer beginnt neu, gleich von vorn lesen
		}
		if full {
			return events, r.encode(next), true, nil
		}
	}
	return events, r.encode(next), false, nil
}

// readChannel liest Ereignisse mit EventRecordID > after, höchstens max nach
// dem Sieb, und liefert die letzte gelesene Nummer.
func (r *winReader) readChannel(channel string, after uint64, max int, sieve *logSieve) ([]LogEvent, uint64, bool, error) {
	query := fmt.Sprintf("*[System[(EventRecordID>%d)]]", after)
	h, err := evtQuery(channel, query, evtQueryChannelPath|evtQueryForwardDirection)
	if err != nil {
		return nil, after, false, err
	}
	defer evtClose(h)

	var out []LogEvent
	last := after
	handles := make([]uintptr, 64)
	for {
		var returned uint32
		r1, _, e := procEvtNext.Call(h, uintptr(len(handles)), uintptr(unsafe.Pointer(&handles[0])),
			uintptr(1000), 0, uintptr(unsafe.Pointer(&returned)))
		if r1 == 0 {
			if errno, ok := e.(syscall.Errno); ok && errno == errNoMoreItems {
				return out, last, false, nil
			}
			return out, last, false, e
		}
		for i := 0; i < int(returned); i++ {
			ev := handles[i]
			if len(out) < max {
				if we := r.render(ev, channel, sieve); we != nil {
					if we.Record > last {
						last = we.Record
					}
					if we.Prio <= sieve.minPrio {
						out = append(out, we.Event)
					}
				}
			}
			evtClose(ev)
		}
		if len(out) >= max {
			return out, last, true, nil
		}
	}
}

// render liest ein Ereignis. Lässt das Sieb es nicht durch, bleibt der
// (teure) Text weg und Prio steht auf 8 — die Nummer zählt trotzdem als gelesen.
func (r *winReader) render(ev uintptr, channel string, sieve *logSieve) *winEvent {
	raw, err := evtRenderXML(ev)
	if err != nil {
		return nil
	}
	we, err := parseWinEventXML([]byte(raw), channel)
	if err != nil {
		return nil
	}
	if sieve.passEvent(we) {
		we.setMessage(r.formatMessage(we.Provider, ev))
	}
	return we
}

// formatMessage liefert den lesbaren Text, wie ihn die Ereignisanzeige zeigt.
func (r *winReader) formatMessage(provider string, ev uintptr) string {
	if provider == "" {
		return ""
	}
	pub, ok := r.publishers[provider]
	if !ok {
		name, _ := windows.UTF16PtrFromString(provider)
		h, _, _ := procEvtOpenPublisherMetadata.Call(0, uintptr(unsafe.Pointer(name)), 0, 0, 0)
		pub = h // 0 = Anbieter unbekannt; merken, um nicht jedes Mal zu fragen
		if len(r.publishers) > 500 {
			for k, v := range r.publishers {
				if v != 0 {
					evtClose(v)
				}
				delete(r.publishers, k)
			}
		}
		r.publishers[provider] = pub
	}
	if pub == 0 {
		return ""
	}
	var used uint32
	r1, _, e := procEvtFormatMessage.Call(pub, ev, 0, 0, 0, evtFormatMessageEvent, 0, 0,
		uintptr(unsafe.Pointer(&used)))
	if r1 == 0 {
		if errno, ok := e.(syscall.Errno); !ok || errno != errInsufficientBuffer || used == 0 {
			return ""
		}
	}
	buf := make([]uint16, used)
	r1, _, e = procEvtFormatMessage.Call(pub, ev, 0, 0, 0, evtFormatMessageEvent, uintptr(used),
		uintptr(unsafe.Pointer(&buf[0])), uintptr(unsafe.Pointer(&used)))
	if r1 == 0 {
		errno, _ := e.(syscall.Errno)
		// Fehlende Einfügewerte: der Text ist trotzdem da, nur unvollständig.
		if errno != errEvtUnresolvedValue && errno != errEvtUnresolvedParameter && errno != errEvtMaxInserts {
			return ""
		}
	}
	return strings.TrimSpace(windows.UTF16ToString(buf))
}

func evtQuery(channel, query string, flags uint32) (uintptr, error) {
	ch, err := windows.UTF16PtrFromString(channel)
	if err != nil {
		return 0, err
	}
	q, err := windows.UTF16PtrFromString(query)
	if err != nil {
		return 0, err
	}
	h, _, e := procEvtQuery.Call(0, uintptr(unsafe.Pointer(ch)), uintptr(unsafe.Pointer(q)), uintptr(flags))
	if h == 0 {
		return 0, e
	}
	return h, nil
}

func evtClose(h uintptr) {
	if h != 0 {
		_, _, _ = procEvtClose.Call(h)
	}
}

func evtRenderXML(ev uintptr) (string, error) {
	var used, props uint32
	r1, _, e := procEvtRender.Call(0, ev, evtRenderEventXml, 0, 0,
		uintptr(unsafe.Pointer(&used)), uintptr(unsafe.Pointer(&props)))
	if r1 == 0 {
		if errno, ok := e.(syscall.Errno); !ok || errno != errInsufficientBuffer {
			return "", e
		}
	}
	if used == 0 {
		return "", errors.New("leeres Ereignis")
	}
	buf := make([]uint16, (used+1)/2)
	r1, _, e = procEvtRender.Call(0, ev, evtRenderEventXml, uintptr(len(buf)*2),
		uintptr(unsafe.Pointer(&buf[0])), uintptr(unsafe.Pointer(&used)), uintptr(unsafe.Pointer(&props)))
	if r1 == 0 {
		return "", e
	}
	return windows.UTF16ToString(buf), nil
}

// newestRecord liefert die EventRecordID des neuesten Ereignisses (0 = leer).
func newestRecord(channel string) (uint64, error) {
	h, err := evtQuery(channel, "*", evtQueryChannelPath|evtQueryReverseDirection)
	if err != nil {
		return 0, err
	}
	defer evtClose(h)
	var ev uintptr
	var returned uint32
	r1, _, e := procEvtNext.Call(h, 1, uintptr(unsafe.Pointer(&ev)), uintptr(1000), 0,
		uintptr(unsafe.Pointer(&returned)))
	if r1 == 0 {
		if errno, ok := e.(syscall.Errno); ok && errno == errNoMoreItems {
			return 0, nil
		}
		return 0, e
	}
	defer evtClose(ev)
	raw, err := evtRenderXML(ev)
	if err != nil {
		return 0, err
	}
	we, err := parseWinEventXML([]byte(raw), channel)
	if err != nil {
		return 0, err
	}
	return we.Record, nil
}
