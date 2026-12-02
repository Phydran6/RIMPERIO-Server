// ---------------------------------------------------------------------------
// Datei:        status.go
// Projekt:      RIMPERIO — Agent
// Paket:        status
// Autor:        Phydran6
// Version:      2026.12.01.12.00.00
//
// Beschreibung: Zustand des Agent-Dienstes für das Tray-Programm. Der Dienst
//               (SYSTEM) schreibt nach jedem Check-in, das Tray-Programm
//               (angemeldeter Benutzer) liest. Unter Windows liegt das in
//               HKLM\SOFTWARE\RIMPERIO\Agent\Status — dort dürfen Benutzer
//               lesen, aber nicht schreiben. Die Konfiguration selbst
//               (agent.json mit Token) bleibt nur für SYSTEM lesbar; hier
//               steht nichts Geheimes.
//
//               Auf anderen Plattformen ist Write ein No-op.
// ---------------------------------------------------------------------------

package status

import "time"

// Zustände des Dienstes aus Sicht des Servers.
const (
	StateOK        = "ok"        // letzter Check-in hat geklappt
	StateError     = "error"     // Server nicht erreichbar oder Fehler
	StateEnrolling = "enrolling" // wartet noch auf die erste Anmeldung
	StateStopped   = "stopped"   // Dienst wurde regulär angehalten
)

// Status ist, was der Dienst über sich veröffentlicht.
type Status struct {
	State       string    // siehe State*-Konstanten
	Message     string    // letzte Fehlermeldung, sonst leer
	Server      string    // Server-URL (ohne Zugangsdaten)
	AgentID     string    // Agent-ID beim Server
	Site        string    // Standort
	Version     string    // Agent-Version
	LastCheckin time.Time // letzter erfolgreicher Check-in (null = nie)
	Updated     time.Time // wann der Dienst zuletzt geschrieben hat
}
