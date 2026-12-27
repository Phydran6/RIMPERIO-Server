// ---------------------------------------------------------------------------
// Datei:        sys_other.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.21.23.40.00
//
// Beschreibung: Platzhalter für andere Systeme. Der Host-Helfer läuft nur auf
//               dem Linux-Server; hier wird er nur mitgebaut, damit
//               `go build ./...` überall durchläuft.
// ---------------------------------------------------------------------------

//go:build !linux

package hostd

import (
	"net"
	"os"
)

func diskFreeMB(path string) (int64, bool) { return 0, false }

func peerUID(conn net.Conn) int { return -1 }

func listenUnix(path string) (net.Listener, error) { return net.Listen("unix", path) }

func tryLock(f *os.File) (bool, error) { return true, nil }

func keepOwner(tmp, path string) error { return nil }
