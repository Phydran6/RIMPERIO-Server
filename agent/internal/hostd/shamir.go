// ---------------------------------------------------------------------------
// Datei:        shamir.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.23.12.00.00
//
// Beschreibung: Stufe 5c - Teile von OpenBao zusammensetzen (Shamir über
//               GF(2^8), wie OpenBao: das letzte Byte eines Teils ist die
//               x-Stelle, Polynom x^8+x^4+x^3+x+1). Damit ergeben t Teile des
//               Hosts und t Teile des Wiederherstellungsschlüssels denselben
//               Schlüssel - er verschlüsselt das Token des Helfers in der
//               Sicherung (bao_snapshot.go). Nur zum Zusammensetzen, nie zum
//               Teilen (das macht OpenBao selbst).
// ---------------------------------------------------------------------------

package hostd

import (
	"crypto/hkdf"
	"crypto/sha256"
	"encoding/base64"
	"errors"
)

func gfMul(a, b uint8) uint8 {
	var r uint8
	for i := 7; i >= 0; i-- {
		r = (-(b >> uint(i) & 1) & a) ^ (-(r >> 7) & 0x1B) ^ (r + r)
	}
	return r
}

func gfInv(a uint8) uint8 {
	// a^254 = a^-1 in GF(2^8)
	r := a
	for i := 0; i < 6; i++ {
		r = gfMul(r, r)
		r = gfMul(r, a)
	}
	return gfMul(r, r)
}

// shamirCombine: Lagrange an der Stelle 0. Ein einzelner Teil ohne x-Byte
// (Modell "1": 32 Bytes) ist der Schlüssel selbst.
func shamirCombine(parts [][]byte) ([]byte, error) {
	if len(parts) == 1 && len(parts[0]) == 32 {
		return append([]byte(nil), parts[0]...), nil
	}
	if len(parts) < 2 {
		return nil, errors.New("zu wenige Teile")
	}
	n := len(parts[0])
	if n < 2 {
		return nil, errors.New("Teil zu kurz")
	}
	xs := make([]uint8, len(parts))
	seen := map[uint8]bool{}
	for i, p := range parts {
		if len(p) != n {
			return nil, errors.New("Teile verschieden lang")
		}
		xs[i] = p[n-1]
		if seen[xs[i]] {
			return nil, errors.New("derselbe Teil doppelt")
		}
		seen[xs[i]] = true
	}
	out := make([]byte, n-1)
	for k := 0; k < n-1; k++ {
		var acc uint8
		for i := range parts {
			basis := uint8(1)
			for j := range parts {
				if i == j {
					continue
				}
				basis = gfMul(basis, gfMul(xs[j], gfInv(xs[j]^xs[i])))
			}
			acc ^= gfMul(parts[i][k], basis)
		}
		out[k] = acc
	}
	return out, nil
}

// combineShares: base64-Teile (wie OpenBao sie ausgibt) zusammensetzen.
func combineShares(shares []string) ([]byte, error) {
	parts := make([][]byte, 0, len(shares))
	for _, s := range shares {
		b, err := base64.StdEncoding.DecodeString(NormalizeShare(s))
		if err != nil {
			return nil, errors.New("Teil ist kein base64")
		}
		parts = append(parts, b)
	}
	return shamirCombine(parts)
}

// boxKey: Schlüssel für das Token in der Sicherung - abgeleitet, nie der
// Tresorschlüssel selbst.
func boxKey(root []byte) []byte {
	k, _ := hkdf.Key(sha256.New, root, nil, "rimperio-openbao-hostd-token/v1", 32)
	return k
}
