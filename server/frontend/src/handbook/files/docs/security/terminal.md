# Terminal im Browser: SSH als normaler Benutzer

Seit **0.48** meldet sich die Konsole unter *RIMPERIO-Server → Konsole* per
**SSH als normaler Benutzer** auf dem Server an. root gibt es dort nur über
`sudo` mit dem **Passwort des Kontos**, auf Wunsch zusätzlich mit einem **Code
aus einer Authenticator-App** (TOTP). Wer das Backend übernimmt, bekommt damit
höchstens eine Shell ohne Rechte.

Das ist der dritte Schritt des Sicherheitsumbaus – nach
[Rechte des Servers](hostd.md) (Backend ohne Sonderrechte) und
[Container-Isolation](userns.md) (`userns-remap`). Bis 0.47 gab es die Konsole
nur im Notfall-Overlay als Root-Shell.

← [Dokumentation](../README.md)

## So läuft eine Sitzung

1. Das Backend erzeugt für jede Sitzung ein neues Ed25519-Schlüsselpaar –
   **nur im Speicher**, nie auf Platte.
2. Der Host-Helfer (`rimperio-hostd`, Aktion `terminal.cert`) lässt den
   öffentlichen Schlüssel von der RIMPERIO-Zertifizierungsstelle unterschreiben.
   Seit **0.54** liegt sie **in OpenBao** (SSH-Engine `ssh/`, Rolle `terminal`);
   der private Schlüssel ist nie auf dem Host, der alte unter
   `/etc/rimperio-hostd/ssh_user_ca` wird gelöscht. Unterschreiben darf nur der
   Host-Helfer – das Backend nicht. Ohne OpenBao unterschreibt der Helfer wie
   bisher selbst. Das Zertifikat
   - gilt **drei Minuten** (danach läuft die Sitzung weiter, eine neue Anmeldung
     damit geht nicht mehr) – die Rolle in OpenBao lässt höchstens zehn zu,
   - gilt nur für den Principal `rimperio-terminal` – und den nimmt sshd nur
     beim **Terminal-Konto** an (`AuthorizedPrincipalsFile`), nie bei root,
   - erlaubt **keine Weiterleitungen** (Ports, Agent, X11) und kein `~/.ssh/rc`,
   - gilt nur aus den **Docker-Netzen** des Servers (`source-address`).
3. Das Backend verbindet sich per SSH mit dem eigenen Server
   (`host.docker.internal`) und prüft den Schlüssel des Servers gegen die
   Liste, die der Host-Helfer mitschickt.

Welches Konto das ist, steht auf dem Server (`TERMINAL_USER` in
`/etc/rimperio-hostd/hostd.conf`) – das Backend kann es nicht wählen.

**Warum nicht über guacd?** guacd kann SSH, aber keine OpenSSH-Zertifikate
(libssh2). Das Ergebnis ist dasselbe: eine SSH-Sitzung als normaler Benutzer,
ohne gespeicherten Schlüssel.

## Das Terminal-Konto

| Installation | Konto |
|--------------|-------|
| ISO | `rimperio` (das Konto aus der Ersteinrichtung, Passwort von dort) |
| `install.sh` | `--terminal-user <konto>`, sonst das Konto hinter `sudo` (wer `sudo bash install.sh` aufruft), sonst das einzige persönliche Konto der Gruppe `sudo`/`wheel` |
| Update älterer Installationen | wie oben, ohne `--terminal-user`; ein vorhandener Wert bleibt |

Ändern (auf dem Server):

```bash
sudo /usr/local/lib/rimperio/rimperio-hostd terminal-user anna
```

Der Host-Helfer **lehnt ein Konto ab**, aus dem eine „unprivilegierte“ Shell
doch root machen würde:

| Grund | warum |
|-------|-------|
| Gruppe `docker`, `lxd`, `incus-admin`, `libvirt`, `disk`, `root` | darüber ist man ohne Passwort root |
| `sudo` mit `NOPASSWD` oder `!authenticate` | dito |
| kein Passwort (leeres Passwortfeld) | sudo ginge ohne Passwort |
| Systemkonto (UID < 1000), keine Anmelde-Shell, root | kein persönliches Konto |

Ein **gesperrtes** Passwort (z. B. vor der Ersteinrichtung des ISO) ist kein
Hindernis: die Anmeldung geht, nur `sudo` nicht – bis `sudo passwd <konto>`.

## SSH-Härtung des Servers

Unter *Konsole → Anmeldung und Absicherung → SSH härten* stellt RIMPERIO sshd
auf:

```
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
```

(Datei `/etc/ssh/sshd_config.d/09-rimperio-hardening.conf`; sshd nimmt den
ersten Wert, darum vor `50-cloud-init.conf`.)

So wie man es von Hand machen sollte:

1. **Vorher** meldet sich RIMPERIO mit einem neuen Zertifikat an – klappt das
   nicht, ändert sich nichts.
2. Hat **kein persönliches Konto** einen SSH-Schlüssel, fragt RIMPERIO nach:
   danach kommt man nur noch über das RIMPERIO-Terminal und die Konsole des
   Servers (Bildschirm, IPMI, Hypervisor) herein.
3. sshd prüft die Einstellung (`sshd -t`) und lädt neu. **Offene Sitzungen
   bleiben bestehen.**
4. **Nachher** meldet sich RIMPERIO wieder mit einem neuen Zertifikat an. Klappt
   das nicht, wird die Härtung sofort zurückgenommen.

Zurücknehmen: derselbe Bereich, *Härtung zurücknehmen* – oder auf dem Server
die Datei löschen und `sudo systemctl reload ssh`.

Für Menschen gilt: **ein Schlüssel pro Person, mit Passphrase** (`ssh-keygen -t
ed25519`, öffentlicher Teil in `~/.ssh/authorized_keys` des eigenen Kontos).
Für andere Linux-Server im Netz mit Agent geht dasselbe unter *Rechner →
Sicherheit → SSH-Härtung* (ab 0.55): Stand abfragen, härten (nur Schlüssel,
root gesperrt oder nur mit Schlüssel, optional der SSH-CA aus OpenBao
vertrauen), dann **in einer zweiten Sitzung anmelden und bestätigen** – sonst
nimmt der Rechner die Änderung nach 10 Minuten selbst zurück, auch wenn
RIMPERIO ihn nicht mehr erreicht. Das Hilfsskript des Agents prüft vorher
(`sshd -t`, wirkt die Datei?) und danach (bietet sshd nur noch Schlüssel an?);
siehe [Agent](../../agent/README.md). Die CA erlaubt dort Anmeldungen mit
kurzlebigen Zertifikaten aus OpenBao – heute signiert OpenBao nur für das
Terminal-Konto des RIMPERIO-Servers (`rimperio-terminal`), ein Zertifikat gilt
auf einem anderen Rechner also nur für ein gleichnamiges Konto.

## Zweiter Faktor für sudo (TOTP)

Unter *Konsole → Anmeldung und Absicherung → Zweiter Faktor für sudo*:

1. *Einrichten* – installiert bei Bedarf `pam_oath` (`libpam-oath`) und zeigt
   einen QR-Code.
2. Mit einer Authenticator-App scannen, den Code eingeben, *Bestätigen*. Erst
   jetzt fragt sudo danach – ein Tippfehler sperrt niemanden aus.

Danach fragt `sudo` für das Terminal-Konto erst nach dem Passwort, dann nach
dem Code. **Andere Konten bleiben unberührt** (die Zeilen in
`/etc/pam.d/sudo` und `sudo-i` gelten nur für das Terminal-Konto). Ein
mitgelesenes Passwort reicht damit nicht mehr, um root zu werden.

**Abschalten** geht nur mit einem gültigen Code – auch für RIMPERIO selbst. Ein
übernommenes Backend kann den zweiten Faktor also nicht still entfernen.

Schlüssel: `/etc/rimperio-hostd/users.oath` (root, 0600). Handy verloren: auf
dem Server als root (Konsole des Servers, nicht das Terminal) die Zeilen mit
`RIMPERIO` aus `/etc/pam.d/sudo` und `/etc/pam.d/sudo-i` entfernen.

## Was das Terminal nicht schützt

- Wer das Backend übernimmt, kann eine Shell als Terminal-Konto öffnen und dort
  z. B. `~/.bashrc` ändern, um das nächste sudo-Passwort mitzulesen. Der
  zweite Faktor macht das wertlos – darum: einschalten.
- Ein Konto, das selbst root-gleich ist, lehnt der Host-Helfer ab (siehe oben);
  neue sudo-Regeln nach der Einrichtung prüft er bei jeder Anmeldung erneut.

## Fehlersuche

Den Stand zeigt *Konsole* (Grund, wenn das Terminal nicht verfügbar ist) und
auf dem Server:

```bash
sudo /usr/local/lib/rimperio/rimperio-hostd ssh-setup     # richtet ein, meldet Probleme
sudo sshd -T | grep -E 'trustedusercakeys|authorizedprincipalsfile|passwordauth|permitroot'
journalctl -u ssh -n 50                                   # "Accepted publickey ... ID rimperio:<benutzer>"
```

| Meldung | Ursache | Abhilfe |
|---------|---------|---------|
| *Kein Terminal-Konto eingestellt* | kein passendes Konto gefunden | `rimperio-hostd terminal-user <konto>` |
| *… ist in der Gruppe docker* | Konto wäre root-gleich | aus der Gruppe nehmen oder anderes Konto |
| *… darf sudo ohne Passwort* | `NOPASSWD` in `/etc/sudoers.d/…` | Regel ändern oder anderes Konto |
| *sshd vertraut der RIMPERIO-Zertifizierungsstelle nicht* | Drop-in fehlt oder `Include` fehlt in `sshd_config` | `rimperio-hostd ssh-setup` |
| *TrustedUserCAKeys ist schon gesetzt* | eigene SSH-CA im Einsatz | RIMPERIO ändert das nicht; die eigene CA-Datei um `/etc/ssh/rimperio_user_ca.pub` ergänzen und `AuthorizedPrincipalsFile` passend setzen |
| *sshd lauscht nur auf localhost* | `ListenAddress 127.0.0.1` | eine Adresse des Servers dazunehmen |
| *Kein SSH-Server installiert* | openssh-server fehlt | `sudo apt install openssh-server`, dann `ssh-setup` |
| *Der Host-Helfer ist älter als dieses Backend* | Update läuft noch | Update abwarten |

## Für Entwickler

- Host-Helfer: `agent/internal/hostd/terminal.go` (Aktionen `terminal.status`,
  `terminal.cert`, `terminal.harden`, `totp.setup|confirm|disable`; Einrichtung
  `ssh-setup`, `terminal-user`, `ssh-keys`), Tests in `terminal_test.go` (u. a.
  echtes `ssh-keygen`, RFC-6238-Vektoren, PAM-Zeilen).
- Backend: `app/hostterm.py` (Schlüssel, Zertifikat, paramiko, Härtung mit
  Probe), `app/shell.py` (Sitzungen), `app/routes/shell.py`.
- Oberfläche: `components/TerminalSecurity.vue`.
- CI: der Smoke-Test meldet sich über den echten WebSocket an, prüft sudo mit
  Passwort und mit Code, dass andere Konten unberührt bleiben, und härtet und
  entschärft sshd.
