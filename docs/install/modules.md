# Module: RMM, MDM, LogM

← [Installation](README.md) · [Alle Dokumente](../README.md)

RIMPERIO besteht aus drei Modulen. Du wählst bei der Installation, welche laufen –
**eines, zwei oder alle** – und kannst es später jederzeit ändern.

| Modul | Was es tut |
|---|---|
| **RMM** (`rmm`) | Rechner und Netz: Agents, Alarme, Checks, Updates, Fernzugriff, SNMP, Proxmox, NAS, FRITZ!Box |
| **MDM** (`mdm`) | Handys und Tablets, [Kindersicherung](../family/README.md) |
| **LogM** (`logm`) | Logmanagement: Syslog auf Port 514, Logs der Rechner, Regeln, Aufbewahrung, Webhooks |

Immer dabei: Benutzer, Mandanten, Backup, Benachrichtigungen, KI, Cluster, Updates des Servers.

## Auswählen

| Weg | So geht es |
|---|---|
| **Setup-Assistent** (`server/setup.sh`) | fragt danach, bei der Installation und beim Update |
| **Installer** (`install.sh`) | fragt danach oder nimmt `--modules` |
| **Appliance-ISO** | Frage im Browser und auf der Konsole |
| **Weitere Instanz** (`--instance`) | je Instanz eine eigene Auswahl |
| **Cluster** | Auswahl auf Knoten 1, Knoten 2 übernimmt sie |
| **Docker Compose von Hand** | drei Zeilen in der `.env`, siehe unten |
| **Im laufenden Betrieb** | *Einstellungen → Module* (Administratoren) |

Ohne Rückfragen:

```bash
curl -sSL … /install.sh | sudo bash -s -- --modules mdm --yes          # nur MDM
curl -sSL … /install.sh | sudo bash -s -- --modules rmm,logm --yes     # RMM und LogM
curl -sSL … /install.sh | sudo bash -s -- --yes                        # alle
```

Auf einem vorhandenen Server:

```bash
sudo bash install.sh update --modules rmm,mdm
```

Mit Docker Compose von Hand, in die `.env` (hier nur MDM), danach `docker compose up -d`:

```
RIMPERIO_MODULES=mdm
RIMPERIO_SYSLOG_REPLICAS=0
RIMPERIO_GUACD_REPLICAS=0
```

`RIMPERIO_MODULES` kennt `rmm`, `mdm` und `logs`, leer heißt alle. Der Syslog-Empfänger gehört zu LogM,
der Container für den Fernzugriff (`guacd`) zu RMM: `0` lässt ihn weg, `1` startet ihn.

## Was „aus“ bedeutet

- Menü, Seiten und Schnittstellen des Moduls sind weg, auch in der App. Seine Aufgaben im Hintergrund ruhen.
- **Gelöscht wird nichts.** Nach dem Einschalten ist alles wieder da.
- Agents bleiben angemeldet und versuchen es später erneut.
- **LogM aus:** Neue Logs nimmt der Server nicht an, Syslog-Meldungen aus dieser Zeit fehlen also. Vorhandene Logs
  verschwinden wie gewohnt nach ihrer Aufbewahrungszeit.
- **MDM aus:** Handys und PCs behalten ihre letzten Regeln, auch die der Kindersicherung. Wer sie aufheben will, tut das
  **vor** dem Ausschalten.
- **RMM aus:** Keine Alarme und Updates für Rechner und Netzwerkgeräte. Die Kindersicherung für Konsolen und Fernseher
  läuft über die FRITZ!Box und braucht RMM.

Vorhandene Installationen behalten nach dem Update alle drei Module.

Es gilt die zuletzt getroffene Wahl: Was du in der Oberfläche einstellst, bleibt bei Updates erhalten, bis du
`--modules` erneut angibst oder `RIMPERIO_MODULES` von Hand änderst.
