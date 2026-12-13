# Schwachstellen

← [Fernwartung](README.md)

RIMPERIO (ab 0.28.0) zeigt je Rechner und für alle Rechner, wie es um die Sicherheit steht: *Überwachung →
Schwachstellen*, je Rechner der Reiter *Sicherheit*, in der App unter Gerät → *Sicherheit*.

## Was geprüft wird

| Bereich | Wie | Wann |
|---|---|---|
| **Lücken in installierten Paketen** (Linux: Debian, Ubuntu, Raspberry Pi OS, Proxmox, Rocky, Alma) | Paketliste aus der Inventur gegen die freie Datenbank [OSV](https://osv.dev) – Debian/Ubuntu über Quellpakete | alle 12 h je Rechner und sobald sich Pakete ändern |
| **Aktiv ausgenutzte Lücken** | CISA-KEV-Katalog (Update-Quellen) | mit dem Abgleich |
| **Fehlende Sicherheitsupdates** (Windows und Linux) | letzter Patch-Scan | mit jeder Inventur |
| **Konfiguration** | Prüfungen des Agents (siehe unten) | mit jeder Inventur (30 min) |
| **Support-Ende** des Betriebssystems | Windows (Build und Edition), Windows Server, Debian, Ubuntu, CentOS, Rocky/Alma/RHEL | mit jeder Inventur |

Aufgeführt werden nur Lücken, für die es **ein Update gibt** – die übrigen (Hersteller hat noch keinen Fix oder
stuft sie als unwichtig ein) werden nur gezählt. Schwere nach CVSS 3.x; aktiv ausgenutzte Lücken zählen immer als
kritisch. Windows-Lücken zeigen sich als fehlende Sicherheitsupdates.

### Prüfungen des Agents

- **Windows:** SMBv1 aus, Remotedesktop nur mit NLA, Benutzerkontensteuerung an, keine automatische Anmeldung (mit
  Passwort in der Registry), Gastkonto aus, Virenschutz aktiv, Defender-Echtzeitschutz, Signaturen höchstens 7 Tage
  alt, Firewall in allen Profilen, Windows Update nicht abgeschaltet, kein Neustart ausstehend, BitLocker auf dem
  Systemlaufwerk, Secure Boot.
- **Linux:** SSH-Anmeldung als root mit Passwort gesperrt, SSH nur mit Schlüssel, Firewall-Dienst aktiv, kein
  Neustart ausstehend, nur root hat UID 0.

## Kennzahl

0–100, 100 = keine bekannten Mängel. Abzüge: aktiv ausgenutzte Lücke 25, kritische 8, hohe 3, mittlere 1, schwerer
Konfigurationsmangel 10, übriger 3, fehlendes Sicherheitsupdate 1 (höchstens 20), Betriebssystem ohne Support 30.

## Alarme (Ereignis *Schwachstellen und Sicherheitsmängel*, quittierbar)

| Art | Schwere | Wann |
|---|---|---|
| `vuln:kev` | kritisch | aktiv ausgenutzte Lücke, Update verfügbar |
| `vuln:critical` | Warnung | Lücken mit CVSS ≥ 9, Update verfügbar |
| `vuln:eol` | Warnung | Betriebssystem bekommt keine Sicherheitsupdates mehr |
| `vuln:cfg:<prüfung>` | Warnung | schwerer Konfigurationsmangel (SMBv1, RDP ohne NLA, UAC aus, Virenschutz aus …) |

## Netz und Einstellungen

Der Server fragt `https://api.osv.dev` ab (nur Paketname, Version und Distribution – keine Rechnernamen).
Ergebnisse werden zwischengespeichert, gleiche Pakete auf vielen Rechnern also nur einmal abgefragt. Abschalten oder
Takt ändern: `PUT /api/rmm/vulns/config` (`enabled`, `interval_hours`, `osv_url` für einen eigenen Spiegel).
