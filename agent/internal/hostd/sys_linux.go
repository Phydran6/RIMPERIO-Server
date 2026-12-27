// ---------------------------------------------------------------------------
// Datei:        sys_linux.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.27.19.00.00
//
// Beschreibung: Linux-Teile: freier Plattenplatz, die UID am anderen Ende
//               des Unix-Sockets (SO_PEERCRED), der Besitzer beim
//               Ersetzen einer Datei (keepOwner) und die Sperre zwischen
//               Prozessen (tryLock).
// ---------------------------------------------------------------------------

//go:build linux

package hostd

import (
	"net"
	"os"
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

// tryLock sperrt eine offene Datei für andere Prozesse, ohne zu warten. Die
// Sperre endet mit dem Schließen der Datei, also auch, wenn der Prozess stirbt.
func tryLock(f *os.File) (bool, error) {
	err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
	if err == syscall.EWOULDBLOCK || err == syscall.EINTR {
		return false, nil
	}
	return err == nil, err
}

// keepOwner: tmp bekommt Besitzer und Gruppe von path (falls es path gibt).
func keepOwner(tmp, path string) error {
	fi, err := os.Lstat(path)
	if err != nil {
		return nil
	}
	st, ok := fi.Sys().(*syscall.Stat_t)
	if !ok || (int(st.Uid) == os.Geteuid() && int(st.Gid) == os.Getegid()) {
		return nil
	}
	return os.Lchown(tmp, int(st.Uid), int(st.Gid))
}
