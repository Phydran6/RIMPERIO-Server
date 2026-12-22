// ---------------------------------------------------------------------------
// Datei:        shamir_test.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.23.12.00.00
//
// Beschreibung: Tests für shamir.go - mit echten Teilen eines OpenBao 2.7
//               (3 von 5, Wegwerf-Tresor): jede Auswahl von 3 Teilen ergibt
//               denselben Schlüssel, 2 Teile einen anderen.
// ---------------------------------------------------------------------------

package hostd

import (
	"bytes"
	"testing"
)

// Aus "bao operator init -key-shares=5 -key-threshold=3" eines Wegwerf-Tresors.
var realShares35 = []string{"+fDOmp5gzR8JSWljJ6GLEyaIL9b4JP1mWneyRdjA4L72", "9LMH8JLY44zqQuO+NJ6TQxtlIOB5UPWEOFBK/IEU7UWQ", "JsBhEkALZR3Es6RfMWxzmYmiE1Z0EC7YBKdGQwNvQRyR", "JbWfEhjy7AAjn7/ESFRx333Wa8tvoZYr7+VtX8ZUyc4S", "DRVbUc66XtvzJnRKmdzr2F3B0xv2g4NmCBTqAViXJQQI"}

func TestShamirCombineRealShares(t *testing.T) {
	var first []byte
	n := 0
	for a := 0; a < 5; a++ {
		for b := a + 1; b < 5; b++ {
			for c := b + 1; c < 5; c++ {
				k, err := combineShares([]string{realShares35[c], realShares35[a], realShares35[b]})
				if err != nil {
					t.Fatal(err)
				}
				if len(k) != 32 {
					t.Fatalf("Länge %d", len(k))
				}
				if first == nil {
					first = k
				} else if !bytes.Equal(first, k) {
					t.Fatalf("Teile %d,%d,%d ergeben einen anderen Schlüssel", a, b, c)
				}
				n++
			}
		}
	}
	if n != 10 {
		t.Fatal(n)
	}
	two, err := combineShares(realShares35[:2])
	if err != nil || bytes.Equal(two, first) {
		t.Fatal("2 von 3 nötigen Teilen ergeben schon den Schlüssel")
	}
	if _, err := combineShares([]string{realShares35[0], realShares35[0], realShares35[1]}); err == nil {
		t.Fatal("doppelter Teil angenommen")
	}
	if !bytes.Equal(boxKey(first), boxKey(first)) || bytes.Equal(boxKey(first), first) {
		t.Fatal("boxKey")
	}
	one := bytes.Repeat([]byte{7}, 32)
	if k, _ := shamirCombine([][]byte{one}); !bytes.Equal(k, one) {
		t.Fatal("Modell 1: der Teil ist der Schlüssel")
	}
}

func TestGFInverse(t *testing.T) {
	for a := 1; a < 256; a++ {
		if gfMul(uint8(a), gfInv(uint8(a))) != 1 {
			t.Fatalf("Inverses von %d", a)
		}
	}
}
