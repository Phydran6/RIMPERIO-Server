# Hardware: Specs und Hardware-Fehler

← [Fernwartung](README.md)

Der Agent (ab 0.27.0) liefert zu jedem Rechner die vollständigen Hardware-Angaben und prüft alle 15 Minuten,
ob die Hardware Fehler meldet. Probleme werden **quittierbare Alarme** (Ereignis *Hardware-Fehler*, Art `hw:…`),
wie bei [RAID & Quittieren](raid.md).

## Wo

- **Überwachung → Hardware:** Asset-Liste aller Rechner – Hersteller, Modell, Seriennummer, CPU, RAM
  (belegte Steckplätze), Platten, Betriebssystem, BIOS, TPM/Secure Boot/Verschlüsselung, Zustand. Suche, Sortierung,
  **CSV-Export** (Excel, Semikolon).
- **Rechner → Hardware:** Zustand mit allen Problemen, Platten mit SMART, alle Specs.
- **App:** Gerät → *Hardware*.

## Specs (alle 30 Minuten mit der Inventur)

| Bereich | Windows | Linux |
|---|---|---|
| System, BIOS, Mainboard, Bauform | CIM | `/sys/class/dmi/id`, dmidecode |
| CPU | `Win32_Processor` | dmidecode, sonst `/proc/cpuinfo` |
| RAM-Riegel (Steckplatz, Größe, Typ, Takt, Teilenummer, Seriennr., ECC) | `Win32_PhysicalMemory` | dmidecode (root) |
| Platten (Modell, Seriennr., Firmware, SMART) | `Get-PhysicalDisk` + Zuverlässigkeitszähler | smartctl (root), sonst `/sys/block` |
| Grafik, Netzwerkkarten | `Win32_VideoController`, `Get-NetAdapter` | lspci, `/sys/class/net` |
| Betriebssystem, Build, Installation, Aktivierung, Domäne/Entra ID, angemeldete Benutzer | CIM, Registry, `dsregcmd` | os-release, utmp |
| Virenschutz, Firewall, TPM, Secure Boot, BitLocker / LUKS | SecurityCenter2/Defender, `Win32_Tpm`, `Win32_EncryptableVolume` | `/sys/class/tpm`, EFI-Variablen, dm-crypt |

## Hardware-Fehler (alle 15 Minuten)

| Problem | Schwere | Quelle |
|---|---|---|
| Platte: SMART sagt Ausfall voraus, NVMe kritische Warnung | **kritisch** | smartctl, `Get-PhysicalDisk`, `MSStorageDriver_FailurePredictStatus` |
| Platte: umgelagerte/schwebende/nicht korrigierbare Sektoren, Medienfehler, Verschleiß ≥ 90 %, zu heiß | Warnung | dito |
| Platte: Lese-/Schreibfehler, Controller-Resets, NTFS beschädigt (24 h) | Warnung | Kernel-Log, Ereignisprotokoll |
| RAM: nicht korrigierbare Fehler, Speicherdiagnose findet Fehler | **kritisch** | EDAC, WHEA 46, MemoryDiagnostics 1102 |
| RAM: korrigierte Fehler (ECC) | Warnung | EDAC, WHEA 47, Kernel-Log |
| CPU/PCIe: schwerer Machine-Check / PCIe-Fehler | **kritisch** | WHEA 18/20, Kernel-Log |
| CPU/PCIe: korrigierte Fehler | Warnung | WHEA 17/19, MCE |
| Treiber: Gerät mit Fehlercode (Gerätemanager), fehlende Firmware | Warnung | `Win32_PnPEntity`, Kernel-Log |
| Bluescreen, unerwartet ausgegangen (3 Tage) | Warnung | BugCheck 1001, Kernel-Power 41 |

Ist ein Problem im nächsten Bericht weg, wird der Alarm entwarnt – aber nur, wenn die Quelle diesmal gelesen werden
konnte. Was nicht gelesen werden kann, steht als Hinweis beim Rechner (etwa „smartmontools ist nicht installiert“).

## Linux: root-Angaben

RAM-Riegel, Seriennummern und SMART brauchen root. Der Agent läuft als Dienstkonto und holt sie über das
Hilfsskript (`rimperio-helper hw-report`, nur lesend). Bei älteren Installationen `install-agent.sh` einmal erneut
ausführen; SMART braucht das Paket `smartmontools`, RAM-Riegel `dmidecode`.

**USB-Platten ohne SMART** (ab 0.78.0): Manche USB-Adapter hängen sich an `smartctl` auf, der Kernel setzt sie dann
zurück – auch mitten in einer Kopie. Der Agent lässt Platten am USB darum aus und nennt sie als Hinweis beim Rechner.
