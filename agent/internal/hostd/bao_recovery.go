// ---------------------------------------------------------------------------
// Datei:        bao_recovery.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.27.19.00.00
//
// Beschreibung: Stufe 5a/5b - Wiederherstellungsschlüssel für OpenBao
//               (5b: Ort je Teil festhalten, bao.recovery.mark).
//
//               Der Wiederherstellungsschlüssel entsperrt nur OpenBao - kein
//               SSH, kein root auf dem Host. Zur Wahl: 1 Teil, 2 von 3
//               (Standard) oder 3 von 5 (Shamir). "2 von 2" gibt es bewusst
//               nicht: ein verlorener Teil sperrte für immer aus.
//
//               Umsetzung: OpenBao teilt seinen Schlüssel neu (sys/rotate/
//               root) in n + t Teile mit Schwelle t. t Teile behält der Host
//               (an den TPM gebunden, bao_seal.go) - damit entsperrt er nach
//               jedem Start allein. Die n übrigen sind der Wiederherstellungs-
//               schlüssel; je t davon entsperren ebenfalls. Bei "1 Teil" gibt
//               es nur einen Schlüssel, den Host und Ablage beide haben.
//
//               Nie ausgesperrt: der Wechsel läuft mit Prüfschritt
//               (require_verification). Die neuen Teile des Hosts liegen
//               verschlüsselt als "pending" bereit, bevor OpenBao sie gelten
//               lässt; bricht es dazwischen ab, versucht das Entsperren beide.
//
//               Entsperren mit dem Wiederherstellungsschlüssel (Konsole:
//               rimperio-hostd bao-unseal, Oberfläche: Aktion bao.unseal):
//               alle t Teile auf einmal. Waren die Teile des Hosts nicht
//               lesbar (TPM getauscht, PCR geändert), bindet der Host danach
//               die eingegebenen Teile neu an seinen TPM - der nächste Start
//               entsperrt wieder allein.
// ---------------------------------------------------------------------------

package hostd

import (
	"context"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"errors"
	"fmt"
	"net/http"
	"os"
	"strings"
	"time"
)

// RecoverySchemes: Teile für Menschen und Orte, Schwelle.
var RecoverySchemes = map[string][2]int{"1": {1, 1}, "2of3": {3, 2}, "3of5": {5, 3}}

// BaoRecovery: was es über den Wiederherstellungsschlüssel zu wissen gibt -
// ohne Inhalt. IDs sind Fingerabdrücke der Teile (erkennt Tippfehler und
// Teile eines anderen Servers, bevor OpenBao den Versuch zählt).
type BaoRecovery struct {
	Scheme    string   `json:"scheme"`
	Threshold int      `json:"threshold"`
	Shares    int      `json:"shares"`
	IDs       []string `json:"ids"`
	Created   string   `json:"created"`
	// 5b: wo der Assistent die Teile abgelegt und geprüft hat (ID -> Ort).
	Stored map[string]string `json:"stored,omitempty"`
	// Neuer Schlüssel, solange der Wechsel nicht bestätigt ist.
	PendingScheme *BaoRecovery `json:"pending,omitempty"`
}

func (r *BaoRecovery) public() map[string]any {
	if r == nil || r.Scheme == "" {
		return map[string]any{"configured": false}
	}
	return map[string]any{"configured": true, "scheme": r.Scheme, "threshold": r.Threshold,
		"shares": r.Shares, "ids": r.IDs, "created": r.Created, "stored": r.Stored}
}

// NormalizeShare: Leerzeichen, Zeilenumbrüche und Bindestriche (aus dem
// Ausdruck) weg. Base64 kennt keinen Bindestrich.
func NormalizeShare(s string) string {
	return strings.Map(func(r rune) rune {
		switch r {
		case ' ', '\t', '\n', '\r', '-':
			return -1
		}
		return r
	}, s)
}

// ShareID: Fingerabdruck eines Teils (8 Zeichen).
func ShareID(share string) string {
	raw, err := base64.StdEncoding.DecodeString(NormalizeShare(share))
	if err != nil {
		raw = []byte(NormalizeShare(share))
	}
	sum := sha256.Sum256(raw)
	return hex.EncodeToString(sum[:4])
}

func checkShare(share string) error {
	raw, err := base64.StdEncoding.DecodeString(share)
	if err != nil {
		return errors.New("kein gültiger Teil (Base64)")
	}
	// 32 Byte: ungeteilter Schlüssel ("1 Teil"), 33: Shamir-Teil.
	if len(raw) != 32 && len(raw) != 33 {
		return fmt.Errorf("kein gültiger Teil (%d Byte, erwartet 32 oder 33)", len(raw))
	}
	return nil
}

func dataOf(out map[string]any) map[string]any {
	if d := mapOf(out["data"]); d != nil {
		return d
	}
	return out
}

func strList(v any) []string {
	out := []string{}
	if arr, ok := v.([]any); ok {
		for _, x := range arr {
			out = append(out, fmt.Sprint(x))
		}
	}
	return out
}

func sealThreshold(ctx context.Context, b *baoClient) (int, bool, error) {
	out, err := b.do(ctx, http.MethodGet, "sys/seal-status", nil, nil)
	if err != nil {
		return 0, false, err
	}
	t, _ := out["t"].(float64)
	sealed, _ := out["sealed"].(bool)
	return int(t), sealed, nil
}

// BaoRecoverySetup: neuen Wiederherstellungsschlüssel erzeugen. Gibt die
// Teile EINMAL zurück - danach kennt sie nur, wer sie abgelegt hat. Ein
// älterer Wiederherstellungsschlüssel gilt danach nicht mehr.
func BaoRecoverySetup(ctx context.Context, cfg Config, scheme string, say func(string)) (map[string]any, error) {
	if say == nil {
		say = func(string) {}
	}
	sch, ok := RecoverySchemes[scheme]
	if !ok {
		return nil, fmt.Errorf("Modell %q: erlaubt sind 1, 2of3, 3of5 (2 von 2 gibt es bewusst nicht)", scheme)
	}
	n, t := sch[0], sch[1]
	total := n + t
	if scheme == "1" {
		total = 1
	}
	bc, err := LoadBaoCluster(cfg)
	if err != nil {
		return nil, err
	}
	if bc != nil && bc.Role != "leader" {
		return nil, errors.New("Cluster: den Wiederherstellungsschlüssel erzeugt der Knoten, auf dem OpenBao führt")
	}
	st, err := loadBao(cfg)
	if err != nil {
		return nil, err
	}
	if st.keysErr != nil {
		return nil, fmt.Errorf("%v - erst mit dem bisherigen Wiederherstellungsschlüssel entsperren", st.keysErr)
	}
	if st.Root || st.Token == "" {
		return nil, errors.New("OpenBao ist noch nicht eingerichtet (bao-setup)")
	}
	b := newBao(cfg.BaoAddr, st.Token)
	tOld, sealed, err := sealThreshold(ctx, b)
	if err != nil {
		return nil, err
	}
	if sealed {
		return nil, errors.New("OpenBao ist versiegelt - erst entsperren")
	}
	// Direkt nach dem Entsperren ist OpenBao kurz nur Standby: es antwortet
	// schon, lädt beim Aktivwerden aber alles neu und vergisst einen bis dahin
	// begonnenen Wechsel. Im Cluster führt evtl. gerade ein anderer Knoten.
	if bc == nil {
		if err := b.waitActive(ctx, 30*time.Second); err != nil {
			return nil, err
		}
	}
	if len(st.Keys) < tOld {
		return nil, fmt.Errorf("der Host hat %d Teile, OpenBao braucht %d", len(st.Keys), tOld)
	}
	// Ein liegengebliebener Wechsel (Abbruch) gilt nicht - weg damit.
	_, _ = b.do(ctx, http.MethodDelete, "sys/rotate/root/init", nil, nil)
	out, err := b.do(ctx, http.MethodPut, "sys/rotate/root/init", map[string]any{
		"secret_shares": total, "secret_threshold": t, "require_verification": true,
	}, nil)
	if err != nil {
		return nil, fmt.Errorf("Schlüsselwechsel beginnen: %w", err)
	}
	nonce, _ := dataOf(out)["nonce"].(string)
	cancel := func() { _, _ = b.do(context.Background(), http.MethodDelete, "sys/rotate/root/init", nil, nil) }
	var keys []string
	var vnonce string
	for _, k := range st.Keys {
		out, err := b.do(ctx, http.MethodPut, "sys/rotate/root/update", map[string]any{"key": k, "nonce": nonce}, nil)
		if err != nil {
			cancel()
			return nil, fmt.Errorf("Schlüsselwechsel: %w", err)
		}
		d := dataOf(out)
		if c, _ := d["complete"].(bool); c {
			keys = strList(d["keys_base64"])
			vnonce, _ = d["verification_nonce"].(string)
			break
		}
	}
	if len(keys) != total || vnonce == "" {
		cancel()
		return nil, fmt.Errorf("Schlüsselwechsel: OpenBao lieferte %d statt %d Teile", len(keys), total)
	}
	host, rec := keys[:t], keys[t:]
	if total == 1 {
		host, rec = keys, keys
	}
	ids := make([]string, 0, len(rec))
	for _, k := range rec {
		ids = append(ids, ShareID(k))
	}
	meta := &BaoRecovery{Scheme: scheme, Threshold: t, Shares: n, IDs: ids, Created: time.Now().UTC().Format(time.RFC3339)}
	// Erst sichern, dann gelten lassen.
	prev := st.Recovery
	st.Pending = host
	if st.Recovery == nil {
		st.Recovery = &BaoRecovery{}
	}
	st.Recovery.PendingScheme = meta
	if err := saveBao(cfg, st); err != nil {
		cancel()
		return nil, fmt.Errorf("neue Teile nicht gespeichert, nichts geändert: %w", err)
	}
	verified := false
	reason := errors.New("OpenBao verlangt weitere Teile")
	for _, k := range host {
		out, err := b.do(ctx, http.MethodPut, "sys/rotate/root/verify", map[string]any{"key": k, "nonce": vnonce}, nil)
		if err != nil {
			reason = err
			break
		}
		if c, _ := dataOf(out)["complete"].(bool); c {
			verified = true
			break
		}
	}
	if !verified {
		cancel()
		st.Pending, st.Recovery = nil, prev
		_ = saveBao(cfg, st)
		return nil, fmt.Errorf("Schlüsselwechsel nicht bestätigt (%w) - der bisherige Schlüssel gilt weiter", reason)
	}
	st.Keys, st.Pending, st.Recovery = host, nil, meta
	res := map[string]any{"scheme": scheme, "threshold": t, "shares": rec, "ids": ids, "created": meta.Created}
	if err := saveBao(cfg, st); err != nil {
		// Die neuen Teile liegen als pending bereit - das Entsperren findet sie.
		res["warning"] = "Neue Teile des Hosts nur vorläufig gespeichert: " + err.Error()
	}
	say(fmt.Sprintf("Wiederherstellungsschlüssel erzeugt: %d Teil(e), %d nötig", n, t))
	return res, nil
}

// recoveryRetryPause: Abstand der Versuche (Tests verkürzen ihn).
var recoveryRetryPause = 2 * time.Second

// baoRecoverySetupRetry: wie BaoRecoverySetup, bis zu drei Versuche - aber nur,
// wenn OpenBao den Wechsel abgelehnt hat. Dann gilt sicher noch der bisherige
// Schlüssel. Bricht die Verbindung ab, ist das offen: kein neuer Versuch.
func baoRecoverySetupRetry(ctx context.Context, cfg Config, scheme string, say func(string)) (map[string]any, error) {
	for i := 1; ; i++ {
		res, err := BaoRecoverySetup(ctx, cfg, scheme, say)
		var be *BaoError
		if err == nil || i == 3 || !errors.As(err, &be) {
			return res, err
		}
		say("Neuer Versuch: " + err.Error())
		if err := sleepCtx(ctx, recoveryRetryPause); err != nil {
			return nil, err
		}
	}
}

// BaoUnsealRecovery: mit Teilen des Wiederherstellungsschlüssels entsperren
// - alle nötigen auf einmal.
func BaoUnsealRecovery(ctx context.Context, cfg Config, shares []string, say func(string)) (map[string]any, error) {
	if say == nil {
		say = func(string) {}
	}
	seen := map[string]bool{}
	clean := []string{}
	for _, s := range shares {
		s = NormalizeShare(s)
		if s == "" || seen[s] {
			continue
		}
		if err := checkShare(s); err != nil {
			return nil, fmt.Errorf("Teil %d: %w", len(clean)+1, err)
		}
		seen[s] = true
		clean = append(clean, s)
	}
	if len(clean) == 0 {
		return nil, errors.New("kein Teil angegeben")
	}
	unlock, err := lockUnseal(ctx, cfg)
	if err != nil {
		return nil, err
	}
	defer unlock()
	meta, _ := loadBaoState(cfg.baoFile())
	if meta != nil && meta.Recovery != nil && len(meta.Recovery.IDs) > 0 {
		known := map[string]bool{}
		for _, id := range meta.Recovery.IDs {
			known[id] = true
		}
		if p := meta.Recovery.PendingScheme; p != nil {
			for _, id := range p.IDs {
				known[id] = true
			}
		}
		for i, s := range clean {
			if !known[ShareID(s)] {
				return nil, fmt.Errorf("Teil %d (%s) gehört nicht zum Wiederherstellungsschlüssel dieses Servers - Tippfehler, oder ein älterer Schlüssel?", i+1, ShareID(s))
			}
		}
	}
	bc, err := LoadBaoCluster(cfg)
	if err != nil {
		return nil, err
	}
	if bc != nil {
		if err := baoUnsealGate(cfg, bc); err != nil {
			return nil, err
		}
	}
	b := newBao(cfg.BaoAddr, "")
	t, sealed, err := sealThreshold(ctx, b)
	if err != nil {
		return nil, fmt.Errorf("%w - läuft der Container openbao?", err)
	}
	if !sealed {
		return map[string]any{"sealed": false, "already": true}, nil
	}
	if len(clean) < t {
		return nil, fmt.Errorf("es braucht %d Teile, angegeben: %d", t, len(clean))
	}
	_, _ = b.do(ctx, http.MethodPut, "sys/unseal", map[string]any{"reset": true}, nil)
	err = baoUnsealKeys(ctx, b, clean)
	rec := UnsealRecord{OK: err == nil, Method: "recovery"}
	if err != nil {
		rec.Error = err.Error()
		saveUnsealRecord(cfg, rec)
		return nil, fmt.Errorf("%w - die Teile passen nicht zu diesem OpenBao", err)
	}
	last := loadUnsealRecord(cfg)
	saveUnsealRecord(cfg, rec)
	say("OpenBao mit dem Wiederherstellungsschlüssel entsperrt")
	res := map[string]any{"sealed": false, "rebound": false}
	// Neu binden, wenn der Host allein nicht mehr entsperren konnte.
	st, lerr := loadBao(cfg)
	hostFailed := last != nil && !last.OK && last.Method == "host"
	if lerr != nil && meta != nil {
		st, lerr = meta, nil // Token unlesbar: nur die Teile neu, Token bleibt
		st.Token = ""
	}
	if lerr == nil && st != nil && (st.keysErr != nil || len(st.Keys) == 0 || hostFailed) {
		st.Keys, st.Pending, st.keysErr = clean[:t], nil, nil
		if st.Recovery != nil && st.Recovery.PendingScheme != nil {
			st.Recovery = st.Recovery.PendingScheme
		}
		if err := saveBao(cfg, st); err != nil {
			res["rebind_error"] = err.Error()
		} else {
			res["rebound"], res["store"] = true, st.Store
			say("Teile des Hosts neu gebunden (" + map[string]string{StoreTPM: "TPM", StoreHost: "Host-Schlüssel", StorePlain: "Datei"}[st.Store] + ") - der nächste Start entsperrt wieder allein")
		}
	}
	return res, nil
}

// BaoUnsealBoot: beim Start (rimperio-openbao-unseal.service) - auf OpenBao
// warten, Klartext-Schlüssel verschlüsseln, mit den Teilen des Hosts
// entsperren. Im Cluster nur mit Freigabe (sonst erledigt es
// rimperio-cluster).
func BaoUnsealBoot(ctx context.Context, cfg Config, wait time.Duration, say func(string)) error {
	b := newBao(cfg.BaoAddr, "")
	deadline := time.Now().Add(wait)
	var initialized, sealed bool
	var err error
	for {
		initialized, sealed, _, err = b.SealStatus(ctx)
		if err == nil || time.Now().After(deadline) {
			break
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(3 * time.Second):
		}
	}
	if err != nil {
		say("OpenBao nicht erreichbar - nichts zu tun (" + err.Error() + ")")
		return nil
	}
	st, err := loadBao(cfg)
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			say("OpenBao ist hier noch nicht eingerichtet")
			return nil
		}
		return err
	}
	if st.Store == StorePlain && len(st.Keys) > 0 && cfg.sealMode() != StorePlain {
		if err := saveBao(cfg, st); err != nil {
			say("WARNUNG: Schlüssel nicht verschlüsselt: " + err.Error())
		} else if st.StoreError != "" {
			say("WARNUNG: " + st.StoreError)
		} else {
			say("Schlüssel und Token jetzt verschlüsselt (" + st.Store + ")")
		}
	}
	if !initialized || !sealed {
		return nil
	}
	if bc, err := LoadBaoCluster(cfg); err != nil {
		return err
	} else if bc != nil {
		if gate := baoUnsealGate(cfg, bc); gate != nil {
			say("Cluster: " + gate.Error())
			return nil
		}
	}
	if err := baoUnsealHost(ctx, cfg, b, st); err != nil {
		return err
	}
	say("OpenBao entsperrt (" + map[string]string{StoreTPM: "TPM", StoreHost: "Host-Schlüssel", StorePlain: "Datei"}[st.Store] + ")")
	return nil
}

// BaoRecoveryMark: festhalten, wo ein Teil liegt (Assistent, 5b) - nur der
// Ort, nie der Teil. Leerer Ort nimmt den Eintrag weg.
func BaoRecoveryMark(cfg Config, id, place string) (map[string]any, error) {
	id = strings.ToLower(strings.TrimSpace(id))
	place = strings.TrimSpace(place)
	if len(place) > 200 || strings.ContainsFunc(place, func(r rune) bool { return r < 0x20 || r == 0x7f }) {
		return nil, errors.New("Ort: höchstens 200 Zeichen, eine Zeile")
	}
	st, err := loadBao(cfg)
	if err != nil {
		return nil, err
	}
	if st.Recovery == nil || st.Recovery.Scheme == "" {
		return nil, errors.New("noch kein Wiederherstellungsschlüssel")
	}
	known := false
	for _, x := range st.Recovery.IDs {
		known = known || x == id
	}
	if !known {
		return nil, fmt.Errorf("Teil %q gehört nicht zum aktuellen Wiederherstellungsschlüssel", id)
	}
	if st.Recovery.Stored == nil {
		st.Recovery.Stored = map[string]string{}
	}
	if place == "" {
		delete(st.Recovery.Stored, id)
	} else {
		st.Recovery.Stored[id] = place + " (" + time.Now().Format("2006-01-02") + ")"
	}
	if err := saveBao(cfg, st); err != nil {
		return nil, err
	}
	return st.Recovery.public(), nil
}

func init() {
	// bao.recovery.mark: Ort eines Teils festhalten (ohne den Teil).
	Actions["bao.recovery.mark"] = Action{Privileged: true, Timeout: 20 * time.Second, Keys: []string{"id", "place"},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			id := str(p, "id")
			if len(id) != 8 || strings.Trim(strings.ToLower(id), "0123456789abcdef") != "" {
				return nil, errors.New("id: 8 Hex-Zeichen erwartet")
			}
			return BaoRecoveryMark(h.Cfg, id, str(p, "place"))
		}}
	// bao.unseal: Wiederherstellungsschlüssel aus der Oberfläche. Geht auch
	// ohne Zertifikat (bootstrapActions) - ist OpenBao versiegelt, gibt es
	// keines. Die Teile selbst sind der Ausweis.
	Actions["bao.unseal"] = Action{Privileged: true, Timeout: 60 * time.Second, Keys: []string{"keys"},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			arr, ok := p["keys"].([]any)
			if !ok || len(arr) == 0 || len(arr) > 5 {
				return nil, errors.New("keys: 1 bis 5 Teile erwartet")
			}
			shares := []string{}
			for _, v := range arr {
				s, ok := v.(string)
				if !ok || len(s) > 200 {
					return nil, errors.New("keys: Teile als Text erwartet")
				}
				shares = append(shares, s)
			}
			return BaoUnsealRecovery(ctx, h.Cfg, shares, nil)
		}}
	// bao.recovery: neuen Wiederherstellungsschlüssel erzeugen (Assistent).
	Actions["bao.recovery"] = Action{Privileged: true, Timeout: 120 * time.Second, Keys: []string{"scheme"},
		Run: func(ctx context.Context, h *Host, p Params) (any, error) {
			return BaoRecoverySetup(ctx, h.Cfg, str(p, "scheme"), nil)
		}}
}
