# Agent per Active Directory (GPO)

Den RIMPERIO-Agent auf alle Windows-Server und -Clients einer Domäne bringen – ohne jeden
Rechner einzeln anzufassen. RIMPERIO baut dafür ein Paket für den Domänencontroller; ein
Skript dort richtet die Gruppenrichtlinie ein. Danach installiert sich der Agent beim
nächsten Start jedes Rechners in den gewählten OUs selbst, meldet sich an und hält sich
per MSI aktuell.

← [Fernwartung](README.md) · [Installer & Signatur](../../agent/installer/README.md)

## So geht's

1. **Paket holen:** *Geräte → Rechner → Agent hinzufügen → Windows per Active Directory
   (GPO) → Einrichten*. Standort, Name der GPO, Gültigkeit der Einladung und Anzahl der
   Rechner wählen, **GPO-Paket herunterladen**. RIMPERIO legt dafür eine eigene Einladung an
   (Standard: 365 Tage, 500 Rechner).
2. **Auf dem Domänencontroller** das ZIP entpacken und in einer PowerShell als
   Domänen-Administrator ausführen:

   ```powershell
   Unblock-File .\*.ps1
   .\Deploy-RimperioGpo.ps1 -LinkOU 'OU=Server,DC=firma,DC=local','OU=Clients,DC=firma,DC=local'
   ```

   Ohne `-LinkOU` zeigt das Skript alle OUs zur Auswahl.
3. **Rechner neu starten** (oder den nächsten Neustart abwarten). Der Agent erscheint unter
   *Geräte → Rechner*.

Einen Rechner sofort testen (dort als Administrator):

```powershell
gpupdate /force
powershell -ExecutionPolicy Bypass -File \\firma.local\NETLOGON\RIMPERIO\Install-RimperioAgent.ps1
```

## Was im Paket ist

| Datei | Zweck |
|---|---|
| `rimperio-agent.msi` | der Agent aus dem GitHub-Release (erreicht der RIMPERIO-Server GitHub nicht, fehlt es – dann lädt das Einrichtungsskript es selbst) |
| `Install-RimperioAgent.ps1` | Computer-Startskript, läuft bei jedem Start als SYSTEM |
| `Deploy-RimperioGpo.ps1` | einmal auf dem DC: Ordner, GPO, Verknüpfung |
| `rimperio-gpo.json` | Server-Adresse, Einladung, Standort, Schalter |
| `LIESMICH.txt` | die Schritte in Kurzform |

## Was das Einrichtungsskript macht

1. **Ordner** `\\<domain>\NETLOGON\RIMPERIO` (repliziert mit SYSVOL auf alle DCs) mit MSI,
   Startskript und Konfiguration. **Lesen dürfen nur Computerkonten** (Domänencomputer bzw.
   die gewählte Gruppe, Domänencontroller) und Administratoren – die Konfiguration enthält
   die Einladung. Rechte werden per SID gesetzt, funktionieren also auch in einer deutschen
   Domäne („Domänencomputer“).
2. **GPO „RIMPERIO Agent“** (oder die vorhandene gleichen Namens):
   - *Computerkonfiguration → Richtlinien → Windows-Einstellungen → Skripts → Starten*:
     `powershell.exe -ExecutionPolicy Bypass -File \\<domain>\NETLOGON\RIMPERIO\Install-RimperioAgent.ps1`
   - *Beim Neustart des Computers und bei der Anmeldung immer auf das Netzwerk warten* und
     60 s Wartezeit für die Richtlinienverarbeitung beim Start – sonst läuft das Startskript
     auf manchen Rechnern (WLAN, schneller Start) ohne Netz und tut nichts.
     Abschaltbar mit `-NoWaitForNetwork`.
   - Benutzerkonfiguration aus (die GPO hat dort nichts).
3. **Verknüpfung** mit den gewählten OUs – doppelt wird nichts.
4. Optional **Sicherheitsfilter**: `-ComputerGroup 'RIMPERIO-Rechner'` – dann gilt die GPO nur
   für Rechner dieser AD-Gruppe; *Authentifizierte Benutzer* dürfen sie nur noch lesen.

Ein zweiter Lauf (etwa mit einem neueren Paket) überschreibt die Dateien und aktualisiert
die GPO. Alles wieder heraus: `.\Deploy-RimperioGpo.ps1 -Remove` (GPO samt Verknüpfungen und
Ordner; installierte Agents bleiben – die entfernt man in RIMPERIO: Rechner öffnen →
*Agent entfernen*, Häkchen „auch auf dem Rechner deinstallieren“).

| Option | Bedeutung |
|---|---|
| `-LinkOU` | OUs als Distinguished Name oder eindeutiger OU-Name, mehrere mit Komma |
| `-GpoName` | Name der GPO (Standard aus dem Paket, sonst „RIMPERIO Agent“) |
| `-SharePath` | anderer Ordner statt `\\<domain>\NETLOGON\RIMPERIO` |
| `-ComputerGroup` | nur Rechner dieser AD-Gruppe |
| `-NoWaitForNetwork` | nicht auf das Netzwerk warten lassen (nicht empfohlen) |
| `-NonInteractive` | nichts fragen; ohne `-LinkOU` wird dann nicht verknüpft |
| `-Remove` | GPO, Verknüpfungen und Ordner entfernen |

## Was das Startskript macht

Bei jedem Start, vor der Anmeldung, als SYSTEM:

| Zustand | Aktion |
|---|---|
| kein Agent | MSI aus der Freigabe lokal kopieren und mit Server, Einladung und Standort installieren; der Dienst meldet sich selbst an |
| Agent per MSI, älter als das MSI in der Freigabe | aktualisieren (`"upgrade": true`); die Anmeldung bleibt, der Schlüssel wird danach aus der Registry gelöscht |
| Dienst angehalten | starten – außer er ist deaktiviert |
| alles in Ordnung | nichts (Millisekunden) |

Ein neueres MSI verteilen: neues Paket aus RIMPERIO holen und `Deploy-RimperioGpo.ps1` erneut
ausführen – oder nur `rimperio-agent.msi` im NETLOGON-Ordner ersetzen.

**Protokoll** auf dem Rechner: `C:\ProgramData\RIMPERIO-GPO\gpo-install.log`, das MSI-Protokoll
daneben (`gpo-msi-install.log`), und die Ereignisanzeige → *Anwendung*, Quelle
„RIMPERIO GPO“:

| ID | Bedeutung |
|---|---|
| 100 | Hinweis (was gerade passiert) |
| 110 / 111 | aktualisiert / installiert |
| 120 / 121 / 122 | Dienst neu gestartet / AD-Standort nicht ermittelbar / andere Installation läuft (nächster Start) |
| 201–203 | Konfiguration, MSI oder Server/Einladung fehlen (meist: Computerkonto darf den Ordner nicht lesen) |
| 210 / 211 | Aktualisierung / Installation fehlgeschlagen |
| 299 | sonstiger Fehler |

## Einstellungen im Paket

| Feld (`rimperio-gpo.json`) | Oberfläche | Bedeutung |
|---|---|---|
| `site` | Standort | Standort in RIMPERIO |
| `site_from_ad` | Standort = AD-Standort | Standort = AD-Standort des Rechners (*Active Directory-Standorte und -Dienste*); sonst `site` |
| `upgrade` | ältere Agents aktualisieren | Standard an |
| `skip_domain_controllers` | Domänencontroller auslassen | Agent nicht auf DCs (falls die GPO etwa an der Domäne hängt) |
| `insecure` | Zertifikat nicht prüfen | nur Labor |
| `gpo_name`, `share_folder` | Name der GPO, Ordner | Standard „RIMPERIO Agent“, `RIMPERIO` |
| — | Einladung gültig, für bis zu | Laufzeit und Anzahl der Rechner |
| — | Nur aus diesen Netzen | Einladung nur aus diesen Netzen (z. B. `10.0.0.0/8`) |

## Sicherheit

- Die Einladung meldet **nur neue Rechner** an, zählt mit und läuft ab. Jeder Agent bekommt
  bei der Anmeldung sein eigenes Token; die Einladung braucht er danach nicht mehr und löscht
  sie aus der Registry.
- Lesen können sie nur Computerkonten und Administratoren der Domäne. Wer die Einladung
  zurückziehen will: *Zugangsschlüssel* → „GPO RIMPERIO Agent“ sperren. Bereits angemeldete
  Agents laufen weiter.
- Wer den Kreis enger will: `-ComputerGroup` und „Nur aus diesen Netzen“.
- Signiert ist das MSI, wenn es aus einem signierten Release stammt; das Skript zeigt den
  Signierer an ([Code Signing](../../agent/installer/README.md#der-große-hebel-code-signing)).

## Voraussetzungen und Grenzen

- Rechner: Windows 10 / Server 2016 oder neuer (Windows PowerShell 5.1), 64 Bit.
- DC: Module *ActiveDirectory* und *GroupPolicy* (auf einem DC vorhanden, sonst RSAT).
- Das Startskript läuft nur beim **Start** – Rechner, die nie neu starten, bekommen den Agent
  erst beim nächsten Neustart (oder per Test-Befehl oben).
- Ein per PowerShell-Einzeiler installierter Agent wird nicht per MSI aktualisiert (kein
  Produktcode); das Startskript startet ihn nur, wenn er steht.
- Linux-Rechner in der Domäne: [Linux-Installer](../../agent/installer/README.md#verteilen).
