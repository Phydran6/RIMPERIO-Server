// ---------------------------------------------------------------------------
// Datei:        brand.go
// Projekt:      RIMPERIO — Agent
// Paket:        brand
// Autor:        Phydran6
// Version:      2026.12.01.12.00.00
//
// Beschreibung: Das RIMPERIO-Logo als Windows-Symbol (rimperio.ico, 16–256 px).
//               Eine Datei für alles: Tray-Symbol (eingebettet), Symbol der
//               .exe (goversioninfo in build-agent.ps1), Startmenü und
//               „Apps & Features“ (rimperio-agent.wxs). Erzeugt aus
//               docs/brand/rimperio-icon.png mit docs/brand/make-ico.mjs.
// ---------------------------------------------------------------------------

package brand

import _ "embed"

// Icon ist der Inhalt von rimperio.ico.
//
//go:embed rimperio.ico
var Icon []byte
