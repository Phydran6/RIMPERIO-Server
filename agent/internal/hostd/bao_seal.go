// ---------------------------------------------------------------------------
// Datei:        bao_seal.go
// Projekt:      RIMPERIO — Host-Helfer (rimperio-hostd)
// Paket:        hostd
// Autor:        Phydran6
// Version:      2026.12.27.19.00.00
//
// Beschreibung: Stufe 5a - Entsperrschlüssel und Token nicht mehr im
//               Klartext. openbao.json enthält danach nur noch Angaben ohne
//               Geheimnis; die Geheimnisse liegen mit systemd-creds
//               verschlüsselt daneben:
//
//                 openbao.cred        Entsperr-Teile des Hosts - an den
//                                     (v)TPM gebunden (host+tpm2), ohne
//                                     TPM an den Host-Schlüssel
//                                     (/var/lib/systemd/credential.secret).
//                                     Wahlweise zusätzlich an PCRs
//                                     (BAO_TPM_PCRS, etwa 7 = Secure Boot).
//                 openbao-token.cred  Token des Host-Helfers - nur mit dem
//                                     Host-Schlüssel. So bleibt der Helfer
//                                     bedienbar, wenn der TPM ausfällt und
//                                     OpenBao mit dem Wiederherstellungs-
//                                     schlüssel entsperrt wird.
//
//               Kopiert jemand die Dateien weg (Sicherung, anderer Rechner),
//               sind sie ohne diesen TPM bzw. Host-Schlüssel nutzlos.
//
//               BAO_SEAL in hostd.conf: auto (Standard: TPM, wenn da, sonst
//               Host-Schlüssel; ohne systemd-creds Klartext wie bisher),
//               tpm2, host, off. Klappt das Verschlüsseln nicht, bleibt der
//               Schlüssel lesbar im Klartext (nie ausgesperrt) und der
//               Zustand meldet store_error.
//
//               Alte Installationen ziehen beim ersten Schreiben um
//               (bao-unseal --boot beim Start, bao-setup, bao-seal bind).
// ---------------------------------------------------------------------------

package hostd

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"sync"
	"time"
)

// Wo Schlüssel und Token liegen (BaoState.Store).
const (
	StorePlain = ""          // in openbao.json (alt, oder ohne systemd-creds)
	StoreHost  = "host"      // systemd-creds mit dem Host-Schlüssel
	StoreTPM   = "host+tpm2" // systemd-creds mit Host-Schlüssel und TPM
)

const (
	credKeysName  = "rimperio-openbao"
	credTokenName = "rimperio-openbao-token"
)

// credsBin: systemd-creds (Tests setzen ein Ersatzprogramm).
var credsBin = "systemd-creds"

var rePCRs = regexp.MustCompile(`^[0-9]{1,2}(\+[0-9]{1,2}){0,7}$`)

func (c Config) baoKeysCred() string { return filepath.Join(filepath.Dir(c.TokenFile), "openbao.cred") }
func (c Config) baoTokenCred() string {
	return filepath.Join(filepath.Dir(c.TokenFile), "openbao-token.cred")
}

// ErrKeysUnreadable: die Entsperr-Teile des Hosts sind nicht lesbar (TPM
// fehlt, PCR geändert, Datei weg) - dann hilft nur der Wiederherstellungs-
// schlüssel.
var ErrKeysUnreadable = errors.New("Entsperr-Teile des Hosts nicht lesbar")

type baoKeysBlob struct {
	Keys    []string `json:"unseal_keys_b64"`
	Pending []string `json:"pending_keys,omitempty"`
}

var (
	tpmOnce sync.Once
	tpmHave bool
)

// tpmAvailable: kann systemd-creds hier einen TPM nutzen?
func (c Config) tpmAvailable() bool {
	if c.TPMDevice != "" {
		return true
	}
	tpmOnce.Do(func() {
		ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
		defer cancel()
		tpmHave = exec.CommandContext(ctx, credsBin, "has-tpm2", "--quiet").Run() == nil
	})
	return tpmHave
}

// sealMode: wohin geschrieben wird.
func (c Config) sealMode() string {
	switch c.BaoSeal {
	case "", "off":
		return StorePlain
	case "host":
		return StoreHost
	case "tpm2":
		return StoreTPM
	}
	// auto
	if _, err := exec.LookPath(credsBin); err != nil {
		return StorePlain
	}
	if c.tpmAvailable() {
		return StoreTPM
	}
	return StoreHost
}

func credsArgs(c Config, verb, name string) []string {
	args := []string{verb, "--name=" + name}
	if c.TPMDevice != "" {
		args = append(args, "--tpm2-device="+c.TPMDevice)
	}
	return args
}

func runCreds(args []string, stdin []byte) ([]byte, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 60*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, credsBin, args...)
	cmd.Stdin = bytes.NewReader(stdin)
	var out, errb bytes.Buffer
	cmd.Stdout, cmd.Stderr = &out, &errb
	if err := cmd.Run(); err != nil {
		msg := strings.TrimSpace(errb.String())
		if i := strings.LastIndex(msg, "\n"); i >= 0 {
			msg = msg[i+1:]
		}
		if msg == "" {
			msg = err.Error()
		}
		return nil, errors.New(msg)
	}
	return out.Bytes(), nil
}

func credEncrypt(c Config, name, withKey, pcrs string, plain []byte) ([]byte, error) {
	args := credsArgs(c, "encrypt", name)
	args = append(args, "--with-key="+withKey)
	if strings.Contains(withKey, "tpm2") {
		args = append(args, "--tpm2-pcrs="+pcrs) // leer = an keine PCR gebunden
	}
	return runCreds(append(args, "-", "-"), plain)
}

func credDecrypt(c Config, name, path string) ([]byte, error) {
	if _, err := os.Stat(path); err != nil {
		return nil, err
	}
	return runCreds(append(credsArgs(c, "decrypt", name), path, "-"), nil)
}

// hasKeys: liegen Entsperr-Teile auf dem Host (ohne zu entschlüsseln)?
func (st *BaoState) hasKeys() bool { return len(st.Keys) > 0 || st.Store != StorePlain }

// keyID: Fingerabdruck der Entsperr-Teile des Hosts (ohne Inhalt) - zum
// Vergleich zwischen den Knoten.
func keyID(keys []string) string {
	if len(keys) == 0 {
		return ""
	}
	sum := sha256.Sum256([]byte(strings.Join(keys, "\n")))
	return hex.EncodeToString(sum[:8])
}

// loadBao: openbao.json samt Geheimnissen. Sind die Entsperr-Teile nicht
// lesbar, kommt der Zustand trotzdem (Token, Angaben) - st.keysErr sagt
// warum; Entsperren geht dann nur mit dem Wiederherstellungsschlüssel.
func loadBao(c Config) (*BaoState, error) {
	st, err := loadBaoState(c.baoFile())
	if err != nil {
		return nil, err
	}
	if st.Store == StorePlain {
		return st, nil
	}
	if raw, err := credDecrypt(c, credTokenName, c.baoTokenCred()); err != nil {
		return nil, fmt.Errorf("Token des Host-Helfers nicht lesbar (%s): %w", c.baoTokenCred(), err)
	} else {
		st.Token = strings.TrimSpace(string(raw))
	}
	raw, err := credDecrypt(c, credKeysName, c.baoKeysCred())
	if err != nil {
		st.keysErr = fmt.Errorf("%w (%s): %v", ErrKeysUnreadable, st.Store, err)
		return st, nil
	}
	var blob baoKeysBlob
	if err := json.Unmarshal(raw, &blob); err != nil {
		st.keysErr = fmt.Errorf("%w: %v", ErrKeysUnreadable, err)
		return st, nil
	}
	st.Keys, st.Pending = blob.Keys, blob.Pending
	return st, nil
}

// saveBao: schreibt den Zustand - Geheimnisse verschlüsselt, wenn möglich.
func saveBao(c Config, st *BaoState) error {
	path := c.baoFile()
	mode := c.sealMode()
	if st.Store != StorePlain && mode == StorePlain && c.BaoSeal == "" {
		// Ohne Einstellung (Tests, alte Aufrufer): bleibt, wie es ist.
		mode = st.Store
	}
	if st.keysErr != nil && len(st.Keys) == 0 {
		// Teile gerade nicht lesbar: nie mit leeren Teilen überschreiben -
		// die verschlüsselte Datei bleibt, wie sie ist (nur das Token neu).
		if st.Store == StorePlain {
			return errors.New("Entsperr-Teile fehlen - nichts gespeichert")
		}
		if err := sealSecrets(c, st, st.Store); err != nil {
			return err
		}
		return writeBaoMeta(path, st, st.Store)
	}
	if mode != StorePlain {
		err := sealSecrets(c, st, mode)
		if err == nil {
			st.StoreError = ""
			return writeBaoMeta(path, st, mode)
		}
		// Nie ausgesperrt: dann eben lesbar, mit Hinweis im Zustand.
		st.StoreError = "Verschlüsseln mit systemd-creds (" + mode + "): " + err.Error()
	}
	disk := *st
	disk.Store, disk.KeyID = StorePlain, keyID(st.Keys)
	if err := saveBaoState(path, &disk); err != nil {
		return err
	}
	st.Store, st.KeyID = StorePlain, disk.KeyID
	for _, p := range []string{c.baoKeysCred(), c.baoTokenCred()} {
		_ = os.Remove(p)
	}
	return nil
}

func sealSecrets(c Config, st *BaoState, mode string) error {
	// PCRs: was openbao.json sagt (bao-seal bind --pcrs), beim ersten
	// Verschlüsseln BAO_TPM_PCRS aus hostd.conf.
	pcrs := st.PCRs
	if st.Store == StorePlain && pcrs == "" {
		pcrs = c.TPMPCRs
	}
	if mode != StoreTPM {
		pcrs = ""
	}
	if len(st.Keys) > 0 {
		plain, _ := json.Marshal(baoKeysBlob{Keys: st.Keys, Pending: st.Pending})
		enc, err := credEncrypt(c, credKeysName, mode, pcrs, plain)
		if err != nil {
			return err
		}
		if err := writeFileAtomic(c.baoKeysCred(), enc, 0o600); err != nil {
			return err
		}
		st.PCRs = pcrs
	}
	if st.Token == "" {
		return nil // Token gerade unbekannt: die Datei bleibt
	}
	enc, err := credEncrypt(c, credTokenName, StoreHost, "", []byte(st.Token))
	if err != nil {
		return err
	}
	return writeFileAtomic(c.baoTokenCred(), enc, 0o600)
}

// writeBaoMeta: openbao.json ohne Geheimnisse.
func writeBaoMeta(path string, st *BaoState, mode string) error {
	disk := *st
	disk.Store = mode
	disk.Keys, disk.Pending, disk.Token = nil, nil, ""
	if len(st.Keys) > 0 {
		disk.KeyID = keyID(st.Keys)
	}
	if err := saveBaoState(path, &disk); err != nil {
		return err
	}
	st.Store, st.KeyID = mode, disk.KeyID
	return nil
}

// BaoSealBind: Geheimnisse (neu) verschlüsseln - zieht Klartext um, bindet
// nach einem Wechsel von TPM oder PCRs neu. pcrs: "" = Einstellung lassen,
// "none" = an keine PCR, sonst etwa "7".
func BaoSealBind(cfg Config, pcrs string, say func(string)) (map[string]any, error) {
	if pcrs != "" && pcrs != "none" && !rePCRs.MatchString(pcrs) {
		return nil, fmt.Errorf("PCRs %q: erwartet etwa 7 oder 7+14", pcrs)
	}
	st, err := loadBao(cfg)
	if err != nil {
		return nil, err
	}
	if st.keysErr != nil {
		return nil, fmt.Errorf("%v - erst mit dem Wiederherstellungsschlüssel entsperren (rimperio-hostd bao-unseal), das bindet neu", st.keysErr)
	}
	if pcrs == "" && st.Store != StorePlain && st.Store == cfg.sealMode() && st.StoreError == "" {
		return BaoSealStatus(cfg), nil // schon so gebunden
	}
	switch pcrs {
	case "":
	case "none":
		st.PCRs = ""
	default:
		if cfg.sealMode() != StoreTPM {
			return nil, errors.New("an PCRs binden geht nur mit TPM")
		}
		st.PCRs = pcrs
	}
	if err := saveBao(cfg, st); err != nil {
		return nil, err
	}
	if st.StoreError != "" {
		say("WARNUNG: " + st.StoreError)
	}
	return BaoSealStatus(cfg), nil
}

// BaoSealStatus: wo der Schlüssel liegt (ohne Inhalt, ohne zu entschlüsseln).
func BaoSealStatus(cfg Config) map[string]any {
	res := map[string]any{"mode": cfg.BaoSeal, "creds": false, "tpm": false}
	if _, err := exec.LookPath(credsBin); err == nil {
		res["creds"] = true
		res["tpm"] = cfg.tpmAvailable()
	}
	st, err := loadBaoState(cfg.baoFile())
	if err != nil {
		res["error"] = err.Error()
		return res
	}
	res["store"] = map[string]string{StorePlain: "file", StoreHost: "host", StoreTPM: "tpm2"}[st.Store]
	if st.Store == StorePlain && len(st.Keys) == 0 {
		res["store"] = "none"
	}
	res["pcrs"] = st.PCRs
	res["key_id"] = st.KeyID
	if st.StoreError != "" {
		res["store_error"] = st.StoreError
	}
	if u := loadUnsealRecord(cfg); u != nil {
		res["last_unseal"] = u
	}
	return res
}

// ------------------------------------------------------------ Entsperren

// UnsealRecord: wie das letzte Entsperren lief (für Zustand und Meldung).
type UnsealRecord struct {
	At     string `json:"at"`
	OK     bool   `json:"ok"`
	Method string `json:"method"` // host | recovery
	Store  string `json:"store,omitempty"`
	Error  string `json:"error,omitempty"`
}

func (c Config) unsealRecordFile() string { return filepath.Join(c.StateDir, "unseal.json") }

func loadUnsealRecord(c Config) *UnsealRecord {
	raw, err := os.ReadFile(c.unsealRecordFile())
	if err != nil {
		return nil
	}
	var u UnsealRecord
	if json.Unmarshal(raw, &u) != nil {
		return nil
	}
	return &u
}

func saveUnsealRecord(c Config, u UnsealRecord) {
	u.At = time.Now().UTC().Format(time.RFC3339)
	raw, _ := json.Marshal(u)
	_ = os.MkdirAll(c.StateDir, 0o750)
	_ = writeFileAtomic(c.unsealRecordFile(), append(raw, '\n'), 0o640)
}

const unsealLockWait = 60 * time.Second

// lockUnseal: Entsperren, Vermerk und Neubinden macht immer nur einer. Jede
// Aktion läuft in einem eigenen Prozess (bao.login, bao.unseal, Start, Konsole);
// ohne Sperre mischen sich ihre Teile in OpenBao, und der Vermerk des einen
// überschreibt den des anderen. Nicht doppelt nehmen: Die Sperre wartet auch
// auf den eigenen Prozess.
func lockUnseal(ctx context.Context, cfg Config) (unlock func(), err error) {
	_ = os.MkdirAll(cfg.StateDir, 0o750)
	f, err := os.OpenFile(filepath.Join(cfg.StateDir, "unseal.lock"), os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return func() {}, nil // nie ausgesperrt: dann ohne Sperre (etwa Platte voll)
	}
	ctx, cancel := context.WithTimeout(ctx, unsealLockWait)
	defer cancel()
	for {
		ok, err := tryLock(f)
		if ok || err != nil { // Dateisystem ohne Sperren: auch dann entsperren
			return func() { _ = f.Close() }, nil
		}
		if sleepCtx(ctx, 50*time.Millisecond) != nil {
			_ = f.Close()
			return nil, errors.New("OpenBao wird gerade von einem anderen Vorgang entsperrt - gleich noch einmal versuchen")
		}
	}
}

// baoUnsealHost: mit den Teilen des Hosts entsperren. Hängt noch ein
// unbestätigter Schlüsselwechsel (pending), wird der mitversucht und bei
// Erfolg übernommen. Hält das Ergebnis fest. Hat inzwischen jemand anderes
// entsperrt, bleibt dessen Vermerk stehen.
func baoUnsealHost(ctx context.Context, cfg Config, b *baoClient, st *BaoState) error {
	unlock, err := lockUnseal(ctx, cfg)
	if err != nil {
		return err
	}
	defer unlock()
	// Unter der Sperre neu lesen: Die Teile können gerade neu gebunden worden sein.
	if fresh, err := loadBao(cfg); err == nil {
		*st = *fresh
	}
	if _, sealed, _, err := b.SealStatus(ctx); err == nil && !sealed {
		return nil
	}
	return baoUnsealHostLocked(ctx, cfg, b, st)
}

func baoUnsealHostLocked(ctx context.Context, cfg Config, b *baoClient, st *BaoState) error {
	err := baoUnsealHostTry(ctx, cfg, b, st)
	if err != nil && needsRecovery(err) && !strings.Contains(err.Error(), RecoveryHint) {
		// Backend und Meldung erkennen daran, dass nur noch der
		// Wiederherstellungsschlüssel hilft (app/bao.py SEALED_HINT).
		err = fmt.Errorf("%w - mit dem %s entsperren (rimperio-hostd bao-unseal oder Oberfläche)", err, RecoveryHint)
	}
	rec := UnsealRecord{OK: err == nil, Method: "host", Store: st.Store}
	if err != nil {
		rec.Error = err.Error()
	}
	saveUnsealRecord(cfg, rec)
	return err
}

// RecoveryHint steht in jedem Fehler, bei dem der Host allein nicht mehr
// entsperren kann (nicht bei OpenBao "noch nicht erreichbar").
const RecoveryHint = "Wiederherstellungsschlüssel"

func needsRecovery(err error) bool {
	m := strings.ToLower(err.Error())
	return strings.Contains(m, "kein entsperr-teil") || strings.Contains(m, "teile passen nicht") ||
		strings.Contains(m, "invalid key") || strings.Contains(m, "unseal failed") ||
		strings.Contains(m, "nicht lesbar")
}

func baoUnsealHostTry(ctx context.Context, cfg Config, b *baoClient, st *BaoState) error {
	if st.keysErr != nil {
		return fmt.Errorf("%v - mit dem Wiederherstellungsschlüssel entsperren (rimperio-hostd bao-unseal oder Oberfläche)", st.keysErr)
	}
	if len(st.Keys) == 0 {
		return errors.New("kein Entsperr-Teil auf dem Host")
	}
	errMain := baoUnsealKeys(ctx, b, st.Keys)
	if errMain == nil {
		if len(st.Pending) > 0 {
			// Der Wechsel wurde nie bestätigt - die alten Teile gelten.
			st.Pending = nil
			_ = saveBao(cfg, st)
		}
		return nil
	}
	if len(st.Pending) == 0 {
		return errMain
	}
	_, _ = b.do(ctx, "PUT", "sys/unseal", map[string]any{"reset": true}, nil)
	if err := baoUnsealKeys(ctx, b, st.Pending); err != nil {
		return errMain
	}
	// Wechsel bestätigt, nur das Speichern fehlte (Abbruch dazwischen).
	st.Keys, st.Pending = st.Pending, nil
	if st.Recovery != nil && st.Recovery.PendingScheme != nil {
		st.Recovery = st.Recovery.PendingScheme
	}
	return saveBao(cfg, st)
}

func baoUnsealKeys(ctx context.Context, b *baoClient, keys []string) error {
	for _, k := range keys {
		out, err := b.do(ctx, "PUT", "sys/unseal", map[string]any{"key": k}, nil)
		if err != nil {
			return fmt.Errorf("entsperren: %w", err)
		}
		if s, _ := out["sealed"].(bool); !s {
			return nil
		}
	}
	return errors.New("OpenBao bleibt versiegelt - die Teile passen nicht")
}
