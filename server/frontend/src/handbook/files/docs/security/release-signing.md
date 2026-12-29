# Releases unterschreiben

Ohne weitere Einrichtung spielt RIMPERIO ein, was auf GitHub liegt. Wer das GitHub-Konto (oder ein Token dafür) übernimmt, käme damit
als root auf deinen Server und auf alle Rechner mit Agent. Er könnte auch die Schwachstellen-Prüfung so umbauen, dass sie „alles in
Ordnung“ meldet.

Seit **0.94** kannst du das abstellen: Du hinterlegst auf dem Server deinen Schlüssel. Danach nimmt er **nur noch Releases an, die du
selbst unterschrieben hast**. GitHub, die CI und auch eine KI-Sitzung können deinen Server dann nicht mehr verändern.

← [Dokumentation](../README.md) · [Updates](../updates/README.md)

## So sieht dein Aufbau danach aus

| | Test-RIMPERIO | Dein RIMPERIO (Prod) |
|---|---|---|
| Wo | eigene kleine VM, eigene Datenbank | wie bisher |
| Folgt | Kanal **Aktuell** (`main`), sofort | Kanal **Stabil**, nur mit deiner Unterschrift |
| Agents | ein, zwei Testrechner | deine echten Geräte |
| Daten | nichts Echtes, keine Prod-Passwörter, kein Prod-Backup | alles |

Einen zweiten Branch oder ein privates Repo brauchst du nicht. `main` bleibt die Baustelle. Die Grenze ist deine Unterschrift.

## Einmal einrichten

### 1. GitHub absichern

1. *Settings → Password and authentication*: Passkey einrichten, SMS als zweiten Faktor entfernen, Wiederherstellungscodes ausdrucken.
2. *Settings → Developer settings → Personal access tokens*: alles löschen, was du nicht sicher brauchst.
   Ebenso unter *Settings → SSH keys* und *Applications*.
3. In **RIMPERIO-Server** und **RIMPERIO-App**: *Settings → Actions → General* → **Allow GitHub Actions to create and approve pull requests**
   einschalten (sonst kann Dependabot kein Release mehr anlegen).
4. In beiden Repos: *Settings → Rules → Rulesets → New ruleset → Import a ruleset*, nacheinander `main.json` und `tags.json` aus
   `.github/rulesets/` wählen, jeweils **Create**. Danach lässt sich `main` nur noch über geprüfte Pull Requests ändern, und Release-Tags
   lassen sich nicht verschieben. „Immutable releases“ bleibt **aus**: Die Unterschrift kommt erst nach dem Release dazu.

### 2. Schlüssel auf deinem eigenen Rechner

Auf deinem PC, **nicht auf dem Server**. Unter Windows in *Git Bash*. Nötig sind `git` und die
[GitHub CLI](https://cli.github.com) (einmal `gh auth login`).

```bash
mkdir -p ~/.rimperio-sign
curl -fsSL -o ~/.rimperio-sign/rimperio-sign.sh https://raw.githubusercontent.com/Phydran6/RIMPERIO-Server/main/scripts/rimperio-sign.sh
less ~/.rimperio-sign/rimperio-sign.sh      # einmal ansehen
bash ~/.rimperio-sign/rimperio-sign.sh keygen
```

Vergib ein gutes Passwort. Mit einem FIDO2-Stick (z. B. YubiKey) nimm `keygen --token`: Dann verlässt der Schlüssel den Stick nie, und jede
Unterschrift braucht eine Berührung. Das ist die sicherste Fassung.

Das Skript bleibt ab jetzt diese Kopie. Lade es nicht bei jedem Release neu, sonst käme die Prüfung wieder von GitHub.

**Sicherung:** Kopiere den Ordner `~/.rimperio-sign` auf einen USB-Stick, der in der Schublade liegt. Bei einem FIDO2-Stick: einen zweiten
Stick als Ersatz einrichten und beide hinterlegen.

### 3. Prod umstellen

1. Prod auf 0.94 oder neuer bringen. In *System → Updates* den Kanal **Stabil** wählen.
2. Auf dem PC das installierte Release unterschreiben: `bash ~/.rimperio-sign/rimperio-sign.sh server v0.94.0`
3. Den **öffentlichen** Schlüssel anzeigen: `bash ~/.rimperio-sign/rimperio-sign.sh key`
4. Auf dem Server hinterlegen (die Zeile aus Schritt 3 in Anführungszeichen):

```bash
sudo bash /opt/rimperio/server/backend/scripts/rimperio-trust.sh add 'ssh-ed25519 AAAA…'
```

Danach steht in *System → Updates*: **Unterschrift: Pflicht – dieser Stand ist bestätigt**. Vergleiche den Fingerabdruck dort mit dem auf
deinem PC.

Beim [Cluster](../cluster/README.md) den Schlüssel auf **beiden** Knoten hinterlegen.

### 4. Test-RIMPERIO aufsetzen

Neue VM (2 Kerne, 4 GB, 40 GB), RIMPERIO [wie gewohnt installieren](../install/README.md), Kanal **Aktuell**, ein, zwei Testrechner anmelden.
Am besten in ein eigenes Netz ohne Zugriff auf Prod. Dort keinen Schlüssel hinterlegen und kein Prod-Backup einspielen.

## Bei jedem Release

1. Das Test-RIMPERIO hat die Änderung schon. Kurz ansehen: Anmeldung, Agents online, das Neue.
2. RIMPERIO meldet auf Prod: „v0.95.0 wartet auf deine Unterschrift“.
3. Auf dem PC: `bash ~/.rimperio-sign/rimperio-sign.sh server v0.95.0`. Das Skript zeigt, was sich seit deiner letzten Unterschrift geändert
   hat, prüft Tag, Dateien und Herkunftsnachweis und fragt nach.
4. Fertig. Prod spielt es im nächsten Wartungsfenster ein, die Agents folgen.

Neue Fassungen von „RIMPERIO-MDM“ genauso: `… rimperio-sign.sh mdm mdm-v1.16.0`.

**Hast du ein Release nicht selbst veranlasst, unterschreibe es nicht**, sondern sieh nach, wer in deinem GitHub-Konto war. Auch Updates von
Dependabot warten jetzt auf dich. Sieh darum mindestens einmal in der Woche nach; Sicherheitsupdates stehen mit „Sicherheit“ im Titel.

## Was dann geprüft wird

| Weg | Prüfung |
|---|---|
| Update von RIMPERIO (Oberfläche, Autopilot, Konsole, `install.sh update`, Cluster) | auf dem Host: Unterschrift, Commit, Quellbaum. Kein Rückschritt auf ältere Stände (nur mit `--allow-downgrade` in der Konsole) |
| Agent-Update | Prüfsumme aus dem unterschriebenen Release |
| Installationsbefehle, Einbinden per SSH, WinRM und Proxmox, GPO- und DSM-Paket, Datenbankserver-Skript | feste Version, Prüfsumme aus dem unterschriebenen Release |
| RIMPERIO-MDM für Android | Unterschrift, dazu wie bisher der App-Schlüssel |
| Kanal „Aktuell“ | auf diesem Server gesperrt |

Fehlt eine Unterschrift oder passt etwas nicht, bleibt der alte Stand laufen. Hinterlegen und Abschalten geht nur als root auf dem Server,
nicht über die Oberfläche. Den installierten Stand jederzeit nachprüfen:

```bash
sudo bash /opt/rimperio/server/backend/scripts/rimperio-update.sh verify
```

## Wenn etwas schiefgeht

| Fall | Was tun |
|---|---|
| Schlüssel verloren, Sicherung da | Sicherung zurückkopieren |
| Schlüssel ganz verloren | neuen anlegen, auf dem Server `rimperio-trust.sh add '…neu…'`, dann `rimperio-trust.sh remove '…alt…'` |
| Schlüssel gestohlen | sofort dasselbe, zuerst den alten entfernen |
| Dringendes Update, PC nicht da | warten. `rimperio-trust.sh off` schaltet den Schutz ab – nur, wenn du dem Release auf anderem Weg traust |
| Zurück auf eine Version vor 0.94 | geht, aber diese Versionen kennen die Pflicht nicht; danach gleich wieder aktualisieren |

## Was bleibt

„Keinerlei Angriffsfläche“ gibt es nicht. Diese Punkte deckt die Unterschrift nicht ab:

- **Dein PC.** Wer ihn übernimmt, kann mitunterschreiben. Darum am besten ein FIDO2-Stick.
- **Du unterschreibst etwas, das du nicht erkannt hast.** Darum erst testen und die Liste der Änderungen lesen.
- **Fremde Bausteine.** Basis-Images (Docker Hub) und Python-/npm-Pakete kommen beim Bauen aus dem Netz. Ein vergiftetes Paket prüft die
  Unterschrift nicht.
- **root auf dem Server** kann alles, auch den Schlüssel austauschen.
- **Ein gekaperter Rechner** kann seine eigenen Angaben fälschen, etwa installierte Versionen. Für die anderen Rechner ändert das nichts.
- **Zurückhalten.** Ein Angreifer kann verhindern, dass dich ein Update erreicht, aber keins unterschieben.
- **Die erste Installation** läuft ohne hinterlegten Schlüssel. Hinterlege ihn gleich danach.

## Dazu gehört auch

- **Schwachstellen-Prüfung:** Jede Änderung an den Einstellungen steht im Systemtagebuch, jede Abschwächung kommt als Meldung. Die Quelle
  wird bei jedem Lauf mit einer altbekannten Lücke gegengeprüft ([Schwachstellen](../rmm/vulns.md#gegenprobe-der-quelle)).
- **Anmeldung an RIMPERIO:** Passkey oder zweiter Faktor für jeden Admin, Oberfläche nicht offen im Internet, sondern über VPN.
- **Backups:** eine Kopie außerhalb des Servers, die der Server nicht löschen kann; den Backup-Schlüssel ausgedruckt aufbewahren; einmal im
  Vierteljahr auf dem Test-RIMPERIO zurückspielen und die Kopie dort wieder löschen.
- **Geheimnisse der CI:** In *RIMPERIO-App* liegt der Android-Schlüssel als Secret. Unter *Settings → Environments* lässt er sich in eine
  Umgebung mit deiner Freigabe legen. Dafür müssen die Bau-Aufträge diese Umgebung nennen; bis dahin schützt ihn der Regelsatz für `main`
  nur zum Teil. Der Server verlangt für RIMPERIO-MDM ohnehin zusätzlich deine Unterschrift.
