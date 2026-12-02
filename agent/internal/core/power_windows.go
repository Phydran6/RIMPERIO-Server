// ---------------------------------------------------------------------------
// Datei:        power_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        core
// Autor:        Phydran6
// Version:      2026.12.02.10.00.00
//
// Beschreibung: Energiezustand unter Windows. Ruhezustand, Energiesparen und
//               das "Herunterfahren" mit Schnellstart (Windows 10/11 legt
//               dabei Sitzung 0 schlafen, Dienste bekommen KEIN Shutdown)
//               kommen nur als Energieereignis an. Dafür meldet sich der
//               Agent über PowerRegisterSuspendResumeNotification an
//               (powrprof.dll, ab Windows 8) und ruft beim Einschlafen bzw.
//               Aufwachen die übergebenen Funktionen auf.
// ---------------------------------------------------------------------------

//go:build windows

package core

import (
	"sync"
	"unsafe"

	"golang.org/x/sys/windows"
)

const (
	deviceNotifyCallback  = 2    // DEVICE_NOTIFY_CALLBACK
	pbtAPMSuspend         = 0x4  // PBT_APMSUSPEND
	pbtAPMResumeSuspend   = 0x7  // PBT_APMRESUMESUSPEND
	pbtAPMResumeAutomatic = 0x12 // PBT_APMRESUMEAUTOMATIC
)

// deviceNotifySubscribeParameters entspricht DEVICE_NOTIFY_SUBSCRIBE_PARAMETERS.
type deviceNotifySubscribeParameters struct {
	callback uintptr
	context  uintptr
}

var (
	powerMu       sync.Mutex
	powerSuspend  func()
	powerResume   func()
	powerParams   *deviceNotifySubscribeParameters // muss leben, solange registriert
	powerCallback uintptr
)

func powerEvent(context, typ, setting uintptr) uintptr {
	powerMu.Lock()
	onSuspend, onResume := powerSuspend, powerResume
	powerMu.Unlock()
	switch typ {
	case pbtAPMSuspend:
		if onSuspend != nil {
			onSuspend()
		}
	case pbtAPMResumeSuspend, pbtAPMResumeAutomatic:
		if onResume != nil {
			onResume()
		}
	}
	return 0 // ERROR_SUCCESS
}

// watchPower meldet onSuspend/onResume beim System an. Die Rückgabe meldet
// wieder ab. Klappt die Anmeldung nicht (sehr altes Windows), bleibt es still
// — der Server kommt auch ohne Abschiedsgruß zurecht.
func watchPower(onSuspend, onResume func()) func() {
	dll := windows.NewLazySystemDLL("powrprof.dll")
	reg := dll.NewProc("PowerRegisterSuspendResumeNotification")
	unreg := dll.NewProc("PowerUnregisterSuspendResumeNotification")
	if reg.Find() != nil || unreg.Find() != nil {
		logf("Energieereignisse nicht verfügbar — Ruhezustand wird nicht gemeldet.")
		return func() {}
	}
	powerMu.Lock()
	powerSuspend, powerResume = onSuspend, onResume
	if powerCallback == 0 {
		powerCallback = windows.NewCallback(powerEvent)
	}
	powerParams = &deviceNotifySubscribeParameters{callback: powerCallback}
	params := powerParams
	powerMu.Unlock()

	var handle uintptr
	ret, _, _ := reg.Call(deviceNotifyCallback, uintptr(unsafe.Pointer(params)),
		uintptr(unsafe.Pointer(&handle)))
	if ret != 0 {
		logf("Energieereignisse nicht angemeldet (Fehler %d).", ret)
		return func() {}
	}
	return func() {
		_, _, _ = unreg.Call(handle)
		powerMu.Lock()
		powerSuspend, powerResume = nil, nil
		powerMu.Unlock()
	}
}
