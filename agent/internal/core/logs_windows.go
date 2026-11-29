// ---------------------------------------------------------------------------
// Datei:        logs_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.11.29.12.00.00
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
// ---------------------------------------------------------------------------

//go:build windows

package core

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
	"syscall"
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
	pos        map[string]uint64 // Kanal → letzte gelesene EventRecordID
	publishers map[string]uintptr
}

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
	r := &winReader{file: filepath.Join(logStateDir(), "logs.pos"), pos: map[string]uint64{},
		publishers: map[string]uintptr{}}
	if data, err := os.ReadFile(r.file); err == nil {
		_ = json.Unmarshal(data, &r.pos)
	}
	for _, ch := range winLogChannels {
		if _, ok := r.pos[ch]; !ok {
			if newest, err := newestRecord(ch); err == nil {
				r.pos[ch] = newest // ab jetzt
			}
		}
	}
	_ = r.Commit(r.encode(r.pos))
	return r, nil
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
	for _, ch := range winLogChannels {
		if newest, err := newestRecord(ch); err == nil {
			r.pos[ch] = newest
		}
	}
	return r.Commit(r.encode(r.pos))
}

func (r *winReader) Read(minPrio, max int) ([]LogEvent, string, bool, error) {
	next := map[string]uint64{}
	for k, v := range r.pos {
		next[k] = v
	}
	var events []LogEvent
	more := false
	channels := append([]string(nil), winLogChannels...)
	sort.Strings(channels)
	for _, ch := range channels {
		after, known := next[ch]
		if !known {
			newest, err := newestRecord(ch)
			if err != nil {
				continue // Kanal gibt es auf diesem Rechner nicht
			}
			next[ch] = newest
			continue
		}
		// Protokoll geleert? Dann beginnt die Nummer neu.
		if newest, err := newestRecord(ch); err == nil && newest < after {
			after = 0
			next[ch] = 0
		}
		left := max - len(events)
		if left <= 0 {
			more = true
			break
		}
		got, last, full, err := r.readChannel(ch, after, left, minPrio)
		if err != nil {
			continue
		}
		events = append(events, got...)
		if last > next[ch] {
			next[ch] = last
		}
		if full {
			more = true
			break
		}
	}
	return events, r.encode(next), more, nil
}

// readChannel liest Ereignisse mit EventRecordID > after, höchstens max
// gefilterte, und liefert die letzte gelesene Nummer.
func (r *winReader) readChannel(channel string, after uint64, max, minPrio int) ([]LogEvent, uint64, bool, error) {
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
				if we := r.render(ev, channel); we != nil {
					if we.Record > last {
						last = we.Record
					}
					if we.Prio <= minPrio {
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

func (r *winReader) render(ev uintptr, channel string) *winEvent {
	raw, err := evtRenderXML(ev)
	if err != nil {
		return nil
	}
	we, err := parseWinEventXML([]byte(raw), channel, "")
	if err != nil {
		return nil
	}
	if msg := r.formatMessage(we.Provider, ev); msg != "" {
		if again, err := parseWinEventXML([]byte(raw), channel, msg); err == nil {
			return again
		}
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
	we, err := parseWinEventXML([]byte(raw), channel, "x")
	if err != nil {
		return 0, err
	}
	return we.Record, nil
}
