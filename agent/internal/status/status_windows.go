//go:build windows

// ---------------------------------------------------------------------------
// Datei:        status_windows.go
// Projekt:      RIMPERIO — Agent
// Paket:        status
// Autor:        Phydran6
// Version:      2026.12.01.12.00.00
//
// Beschreibung: Status in der Registry (HKLM\SOFTWARE\RIMPERIO\Agent\Status).
//               Das MSI entfernt den Schlüssel beim Deinstallieren
//               (RemoveRegistryKey), ohne MSI erledigt das Remove().
// ---------------------------------------------------------------------------

package status

import (
	"time"

	"golang.org/x/sys/windows/registry"
)

// Key ist der Registry-Pfad unter HKLM.
const Key = `SOFTWARE\RIMPERIO\Agent\Status`

func fmtTime(t time.Time) string {
	if t.IsZero() {
		return ""
	}
	return t.UTC().Format(time.RFC3339)
}

func parseTime(s string) time.Time {
	t, _ := time.Parse(time.RFC3339, s)
	return t
}

// Write veröffentlicht den Status (nur als SYSTEM/Administrator möglich).
func Write(s Status) error {
	k, _, err := registry.CreateKey(registry.LOCAL_MACHINE, Key, registry.SET_VALUE)
	if err != nil {
		return err
	}
	defer k.Close()
	if s.Updated.IsZero() {
		s.Updated = time.Now()
	}
	for name, val := range map[string]string{
		"State":       s.State,
		"Message":     s.Message,
		"Server":      s.Server,
		"AgentID":     s.AgentID,
		"Site":        s.Site,
		"Version":     s.Version,
		"LastCheckin": fmtTime(s.LastCheckin),
		"Updated":     fmtTime(s.Updated),
	} {
		if err := k.SetStringValue(name, val); err != nil {
			return err
		}
	}
	return nil
}

// Read liest den Status (als normaler Benutzer möglich).
func Read() (Status, error) {
	k, err := registry.OpenKey(registry.LOCAL_MACHINE, Key, registry.QUERY_VALUE)
	if err != nil {
		return Status{}, err
	}
	defer k.Close()
	get := func(name string) string { v, _, _ := k.GetStringValue(name); return v }
	return Status{
		State:       get("State"),
		Message:     get("Message"),
		Server:      get("Server"),
		AgentID:     get("AgentID"),
		Site:        get("Site"),
		Version:     get("Version"),
		LastCheckin: parseTime(get("LastCheckin")),
		Updated:     parseTime(get("Updated")),
	}, nil
}

// Remove löscht den Status-Schlüssel (Deinstallation ohne MSI).
func Remove() {
	_ = registry.DeleteKey(registry.LOCAL_MACHINE, Key)
}
