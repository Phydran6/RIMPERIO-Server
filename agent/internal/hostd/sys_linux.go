// ---------------------------------------------------------------------------
// Datei:        sys_linux.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.18.23.00.00
//
// Beschreibung: Linux-Teile: freier Plattenplatz und die UID am anderen Ende
//               des Unix-Sockets (SO_PEERCRED).
// ---------------------------------------------------------------------------

//go:build linux

package hostd

import (
	"net"
	"syscall"
)

func diskFreeMB(path string) (int64, bool) {
	var st syscall.Statfs_t
	if err := syscall.Statfs(path, &st); err != nil {
		return 0, false
	}
	return int64(st.Bavail) * int64(st.Bsize) / (1 << 20), true
}

// peerUID: wer hat sich verbunden? -1, wenn es sich nicht feststellen lässt.
func peerUID(conn net.Conn) int {
	uc, ok := conn.(*net.UnixConn)
	if !ok {
		return -1
	}
	raw, err := uc.SyscallConn()
	if err != nil {
		return -1
	}
	uid := -1
	_ = raw.Control(func(fd uintptr) {
		cred, err := syscall.GetsockoptUcred(int(fd), syscall.SOL_SOCKET, syscall.SO_PEERCRED)
		if err == nil {
			uid = int(cred.Uid)
		}
	})
	return uid
}

// listenUnix legt den Socket ohne Ausführrechte an.
func listenUnix(path string) (net.Listener, error) {
	old := syscall.Umask(0o111)
	defer syscall.Umask(old)
	return net.Listen("unix", path)
}
