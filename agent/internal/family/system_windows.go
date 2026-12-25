//go:build windows

// ---------------------------------------------------------------------------
// Datei:        system_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        family
// Autor:        Phydran6
// Version:      2026.12.25.20.00.00
//
// Beschreibung: Kindersicherung unter Windows: Sitzungen über die Terminaldienste
//               (WTS). Gesperrt wird durch Trennen der Sitzung – der Rechner
//               zeigt die Anmeldung, die Programme laufen weiter.
// ---------------------------------------------------------------------------

package family

import (
	"fmt"
	"os"
	"slices"
	"strconv"
	"strings"
	"unsafe"

	"github.com/shirou/gopsutil/v4/process"
	"golang.org/x/sys/windows"
	"golang.org/x/sys/windows/registry"
)

var (
	wts            = windows.NewLazySystemDLL("wtsapi32.dll")
	wtsQuery       = wts.NewProc("WTSQuerySessionInformationW")
	wtsMessage     = wts.NewProc("WTSSendMessageW")
	wtsDisconnect  = wts.NewProc("WTSDisconnectSession")
	infoUserName   = uintptr(5)
	infoSessionEx  = uintptr(25)
	sessionLocked  = int32(0) // WTS_SESSIONSTATE_LOCK
	messageStyle   = uintptr(windows.MB_OK | windows.MB_ICONINFORMATION | windows.MB_SETFOREGROUND | windows.MB_TOPMOST)
	messageSeconds = uintptr(20)
)

type windowsSystem struct{}

func system() System { return windowsSystem{} }

func query(session uint32, class uintptr) (unsafe.Pointer, uint32, bool) {
	var data unsafe.Pointer
	var size uint32
	ok, _, _ := wtsQuery.Call(0, uintptr(session), class, uintptr(unsafe.Pointer(&data)), uintptr(unsafe.Pointer(&size)))
	return data, size, ok != 0 && data != nil
}

func (windowsSystem) Sessions() ([]Session, error) {
	var list *windows.WTS_SESSION_INFO
	var n uint32
	if err := windows.WTSEnumerateSessions(0, 0, 1, &list, &n); err != nil {
		return nil, err
	}
	defer windows.WTSFreeMemory(uintptr(unsafe.Pointer(list)))
	var out []Session
	for _, s := range unsafe.Slice(list, n) {
		if s.SessionID == 0 {
			continue
		}
		data, _, ok := query(s.SessionID, infoUserName)
		if !ok {
			continue
		}
		name := windows.UTF16PtrToString((*uint16)(data))
		windows.WTSFreeMemory(uintptr(data))
		if name == "" {
			continue
		}
		active := s.State == windows.WTSActive
		if active {
			// WTSINFOEX: Level (4) + 4 Füllung, dann SessionId, SessionState, SessionFlags
			if data, size, ok := query(s.SessionID, infoSessionEx); ok {
				if size >= 20 && *(*int32)(unsafe.Add(data, 16)) == sessionLocked {
					active = false
				}
				windows.WTSFreeMemory(uintptr(data))
			}
		}
		out = append(out, Session{ID: strconv.Itoa(int(s.SessionID)), User: name, Active: active})
	}
	return out, nil
}

// Accounts: wer sich an diesem Rechner schon einmal angemeldet hat.
func (windowsSystem) Accounts() []string {
	key, err := registry.OpenKey(registry.LOCAL_MACHINE, `SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList`, registry.ENUMERATE_SUB_KEYS)
	if err != nil {
		return nil
	}
	defer key.Close()
	names, _ := key.ReadSubKeyNames(-1)
	var out []string
	for _, name := range names {
		if !strings.HasPrefix(name, "S-1-5-21-") && !strings.HasPrefix(name, "S-1-12-1-") {
			continue
		}
		sid, err := windows.StringToSid(name)
		if err != nil {
			continue
		}
		if account, _, _, err := sid.LookupAccount(""); err == nil && !slices.Contains(out, account) {
			out = append(out, account)
		}
	}
	slices.Sort(out)
	return out
}

func (windowsSystem) Processes(user string) []Process {
	all, err := process.Processes()
	if err != nil {
		return nil
	}
	home := strings.ToLower(os.Getenv("SystemRoot")) + `\`
	var out []Process
	for _, p := range all {
		exe, err := p.Exe()
		if err != nil || exe == "" || strings.HasPrefix(strings.ToLower(exe), home) {
			continue // gehört zu Windows
		}
		owner, err := p.Username()
		if err != nil || key(owner[strings.LastIndex(owner, `\`)+1:]) != key(user) {
			continue
		}
		out = append(out, Process{PID: p.Pid, Name: exe[strings.LastIndex(exe, `\`)+1:]})
	}
	return out
}

func (windowsSystem) Kill(_ string, p Process) error {
	target, err := process.NewProcess(p.PID)
	if err != nil {
		return nil // schon weg
	}
	return target.Kill()
}

func number(s Session) uintptr {
	n, _ := strconv.Atoi(s.ID)
	return uintptr(n)
}

func (windowsSystem) Notify(s Session, title, text string) {
	t, err1 := windows.UTF16FromString(title)
	m, err2 := windows.UTF16FromString(text)
	if err1 != nil || err2 != nil {
		return
	}
	var answer uint32
	_, _, _ = wtsMessage.Call(0, number(s), uintptr(unsafe.Pointer(&t[0])), uintptr(len(t)*2-2), uintptr(unsafe.Pointer(&m[0])),
		uintptr(len(m)*2-2), messageStyle, messageSeconds, uintptr(unsafe.Pointer(&answer)), 0)
}

func (windowsSystem) Lock(s Session, _ int) error {
	if ok, _, err := wtsDisconnect.Call(0, number(s), 0); ok == 0 {
		return fmt.Errorf("Sitzung %s: %w", s.ID, err)
	}
	return nil
}

// Helper gibt es nur unter Linux.
var Helper string
