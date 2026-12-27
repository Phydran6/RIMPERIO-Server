# Hypervisor-Überwachung (Proxmox VE, VMware vCenter/ESXi, Hyper-V)

Alle Hypervisoren an einer Stelle: Knoten, jede VM und jeder Container, Speicher,
Replikation, Sicherungen und Hochverfügbarkeit – mit Alarmen und Verlauf. In der
Oberfläche unter **Überwachung → Hypervisoren**, in der App ab Server 0.36.0 über die
Fähigkeit `hypervisors` (VMware ab Server 0.40.0: `hypervisors-vmware`).

← [Fernwartung](README.md) · [Proxmox & Patchen](patching.md#proxmox-sicherung-vorher-aufräumen-danach) · [RAID & Quittieren](raid.md)

## Woher die Daten kommen

| Hypervisor | Wer fragt | Takt | Braucht |
|---|---|---|---|
| **Proxmox VE** (einzeln oder Cluster) | der RIMPERIO-Server über die Proxmox-API | alle 5 Minuten (einstellbar 1–60 min) | den Host unter *Geräte → Proxmox* verbunden – sonst nichts, kein Agent auf den Knoten |
| **VMware vCenter** (alle Hosts, Cluster, VMs, Datastores darunter) oder **einzelner ESXi-Host** | der RIMPERIO-Server über die vSphere-API (SOAP) – direkt oder über einen RIMPERIO-Agent am Standort | alle 5 Minuten (wie Proxmox) | die Anbindung unter *Überwachung → Hypervisoren → VMware verbinden* mit einem Lesekonto – kein Agent auf den ESXi-Hosts |
| **Hyper-V** (einzeln oder Failover-Cluster) | der RIMPERIO-Agent auf dem Hyper-V-Host | alle 5 Minuten mit dem Check-in | Agent ab 0.36.0; die Rolle wird an `vmms.exe` erkannt, andere Rechner starten dafür nichts |

Ein Proxmox-Host erscheint nach dem Verbinden von selbst (der erste Stand kommt innerhalb einer Minute),
ein Hyper-V-Host nach dem ersten Check-in des aktualisierten Agents. *Jetzt abfragen* auf der Detailseite
holt einen Proxmox- oder VMware-Stand sofort.

### VMware verbinden

*Überwachung → Hypervisoren → VMware verbinden* (Betreiber-Administrator): Name, Adresse
(`https://vcenter.firma.local` oder die IP eines ESXi-Hosts), Benutzer und Passwort, dazu der **Weg**:

* **direkt vom RIMPERIO-Server** – wenn der Server den vCenter/ESXi auf Port 443 erreicht;
* **über einen Agent am Standort** – derselbe verschlüsselte Agent-Tunnel wie bei NAS-Geräten; der
  vCenter braucht dann keine Freigabe nach außen.

*Verbindung prüfen* zeigt, was antwortet (vCenter oder ESXi, Version), ob die Anmeldung geht und bis wann
das Zertifikat gilt. Ein **vCenter bringt alle Hosts, Cluster, VMs und Datastores darunter mit** – die
ESXi-Hosts darunter nicht noch einmal einzeln verbinden. Ein einzelner ESXi ohne vCenter geht genauso.

Benutzer und Passwort liegen im **Tresor** (Vaultwarden, sonst lokal verschlüsselt) und werden bei jeder
Abfrage live gelesen. Über *Zugang* in der Liste der VMware-Anbindungen lässt sich das Passwort ändern
oder ein vorhandener Vaultwarden-Eintrag zuordnen – vorher prüft RIMPERIO die Anmeldung am vCenter.

## Was erfasst wird

**Knoten:** Zustand (online/offline), CPU, RAM, Swap, Systemplatte, Laufzeit, Last und IO-Wartezeit
(Proxmox), Version, Kernel, Prozessor, Ablauf des Web-/API-Zertifikats (Proxmox). Bei Hyper-V die
CPU-Last des Hypervisors (alle logischen Prozessoren, nicht nur der Root-Partition), dazu Zustand des
Verwaltungsdienstes `vmms` und die anderen Knoten eines Failover-Clusters.

**Gäste (VMs und Container):** Zustand, CPU, RAM (bei Hyper-V auch Bedarf und dynamischer Speicher),
Platten (Belegung, Art, Pfad), Netzwerkadapter (Switch, MAC, IP-Adressen), Laufzeit, Tags, Sperren,
HA-Zustand, Prüfpunkte bzw. Snapshots mit Alter, Replikation; Proxmox zusätzlich Netz- und
Plattendurchsatz (Byte/s) und ob der Gast in einem Sicherungsauftrag steckt; Hyper-V zusätzlich
Takt-Signal (Heartbeat), Integrationsdienste, Generation, Konfigurationsversion, automatischer Start.

**Speicher:** Proxmox-Speicher (lokal, NFS, Ceph, ZFS …; gemeinsame nur einmal) mit Belegung und
Erreichbarkeit; Hyper-V-Volumes und Cluster Shared Volumes – markiert, wo VM-Dateien liegen.

**Proxmox zusätzlich:** physische Platten (SMART und SSD-Restlebensdauer nur, wenn eingeschaltet – siehe
[Schwellen](#schwellen)), ZFS-Pools (Zustand,
Fragmentierung), Replikationsjobs (letzter Abgleich, Fehlversuche, Fehlertext), HA-Dienste, letzte
Sicherung (vzdump) je Knoten und fehlgeschlagene Tasks.

**VMware zusätzlich:**

* **Hosts:** Verbindungs- und Wartungszustand (Wartungsmodus, Standby, getrennt), Hardware-Sensoren
  (Lüfter, Netzteile, Temperatur, Speicher, Speicher-Controller – aus dem Hardware-Status des Hosts),
  Konfigurationshinweise (z. B. „SSH ist aktiviert“), Hersteller und Modell, Sockel, Kerne und Takt,
  Ablauf des Host-Zertifikats.
* **VMs:** Zustand, CPU (MHz und %), RAM (belegt und aktiv), VMware Tools (Version, läuft, veraltet),
  Gastbetriebssystem, IP-Adresse, Snapshots mit Alter, „muss konsolidiert werden“, belegter und
  zugesagter Speicher, Datastores; Netz- und Plattendurchsatz aus den Echtzeit-Leistungsdaten.
* **Datastores:** Belegung, zugesagter Speicher (Überbuchung bei Thin Provisioning), erreichbar,
  Wartungsmodus, gemeinsam genutzt.
* **Cluster:** Hosts, HA an/aus, DRS mit Automatisierungsstufe.
* **Alarme & Lizenzen** (eigener Reiter): ausgelöste vCenter-Alarme (rot/gelb, mit Objekt, Zeit und ob in
  vCenter quittiert), Lizenzen mit Belegung und Ablaufdatum, Zustand der **vCenter-Appliance** (Gesamt,
  Speicherplatz, Arbeitsspeicher, Auslagerung, Last, Datenbank-Speicher, Dienste).
* **Ereignisse:** Fehler und Warnungen der letzten 24 Stunden.

**Hyper-V zusätzlich:** virtuelle Switches und die Fehler der letzten 24 Stunden aus den Protokollen
*Hyper-V-VMMS*, *Hyper-V-Worker* und *Hyper-V-High-Availability*.

## Alarme

Alarme laufen wie RAID- und Hardware-Alarme über *Überwachung → Alarme* (quittierbar, Erinnerung bei
unquittierten kritischen) und über Mail, Telegram, n8n und die App – Ereignis **„Hypervisor: Problem“**
unter *Einstellungen → Benachrichtigungen*. Sobald der Zustand behoben ist, kommt die Entwarnung.

| Schwere | Wann |
|---|---|
| kritisch | Knoten offline · Cluster ohne Quorum · Hyper-V-Verwaltungsdienst läuft nicht · VM ohne Zugriff auf ihren Speicher (Hyper-V „…Critical“) · Speicher offline oder über der kritischen Schwelle · Platte meldet SMART-Fehler · ZFS-Pool nicht ONLINE · HA-Zustand `error`/`fence`/`recovery` · Replikation kritisch bzw. 3× in Folge fehlgeschlagen · Zertifikat abgelaufen · Proxmox bzw. VMware mehrfach in Folge nicht erreichbar · VMware: Hardware-Sensor rot · vCenter-Alarm rot · Lizenz abgelaufen · vCenter-Appliance meldet orange/rot · VM nicht zugreifbar (`inaccessible`/`invalid`) |
| Warnung | Gast lief und läuft nicht mehr · Gast angehalten (oft: Speicher voll) · Gast reagiert nicht (Takt-Signal verloren) · Speicher über der Warnschwelle oder nicht erreichbar · Knoten-RAM knapp · SSD verschlissen · Replikation mit Fehlern · Prüfpunkt/Snapshot zu alt · Sicherung (vzdump) fehlgeschlagen · Zertifikat läuft bald ab · VMware: Hardware-Sensor gelb · vCenter-Alarm gelb · Lizenz läuft bald ab · Appliance meldet gelb · VM muss konsolidiert werden |

**„Läuft nicht mehr“** meldet nur Gäste, die beim letzten Mal liefen – ein Gast, der immer aus ist, stört
nicht. Ist er absichtlich aus, den Alarm schließen: dann ist er vergessen, bis er wieder läuft. Ein
gelöschter oder auf einen anderen Hyper-V-Knoten verschobener Gast wird nicht gemeldet.

**Hyper-V-Cluster:** Jeder Knoten meldet seine eigenen VMs. Einen ausgefallenen Knoten meldet nur der erste
laufende (nach Namen) – derselbe Alarm kommt nicht von jedem Knoten.

**vCenter-Alarme:** Übernommen werden nur ausgelöste (rot/gelb) und nicht in vCenter quittierte. Was
RIMPERIO ohnehin selbst prüft – Datastore-Füllstand, Host nicht erreichbar, Konsolidierung –, steht in der
Alarmliste, löst aber keinen zweiten Alarm aus. Wer die vCenter-Alarme gar nicht übernehmen will, schaltet
sie unter *Schwellen* ab. Ein Host im Wartungsmodus gilt nicht als ausgefallen.

Alarme eines Hyper-V-Hosts hängen am Rechner (sichtbar auch auf seiner Seite und für den Mandanten), die
eines Proxmox-Hosts bzw. einer VMware-Anbindung stehen unter deren Namen.

## Schwellen

Unter *Überwachung → Hypervisoren → Schwellen* (Betreiber-Administrator):

| Einstellung | Standard |
|---|---|
| Proxmox und VMware abfragen alle | 300 s |
| Speicher: Warnung / kritisch ab | 85 % / 95 % |
| Knoten-RAM: Warnung ab | 95 % |
| Prüfpunkt/Snapshot zu alt ab | 7 Tage (0 = aus) |
| Zertifikat: Warnung vor Ablauf | 14 Tage |
| SSD: Warnung ab Restlebensdauer | 10 % |
| Proxmox: SMART der Platten mit abfragen | aus |
| Proxmox/VMware nicht erreichbar: melden nach | 3 Fehlversuchen |
| VMware-Lizenz: Warnung vor Ablauf | 30 Tage (0 = aus) |
| vCenter-Alarme übernehmen | an |
| melden, wenn ein Gast nicht mehr läuft | an |

Systemplatten eines Hyper-V-Hosts ohne VM-Dateien bewertet weiter die normale Plattenschwelle des Agents.

## Verlauf

Je Knoten, Gast und Speicher speichert RIMPERIO alle 5 Minuten CPU, RAM und Belegung, bei Proxmox-Gästen
auch Netz- und Plattendurchsatz – **14 Tage**. Auf der Detailseite einen Knoten, Speicher oder Gast
anklicken; Zeitraum 6 Stunden bis 14 Tage.

## Rechte

* **Proxmox:** der beim Verbinden angelegte Token (`root@pam!rimperio`) kann alles. Ein eigener Token
  braucht für die Überwachung mindestens `Sys.Audit`, `VM.Audit` und `Datastore.Audit`. Was nicht lesbar
  ist (z. B. Platten ohne `Sys.Audit`), steht als „Nicht lesbar“ oben auf der Seite – der Rest geht trotzdem.
* **VMware:** ein Konto mit der Rolle **Nur Lesen** (*Read-only*) genügt – im vCenter auf der obersten
  Ebene (vCenter-Server) vergeben und an die Unterobjekte weitergeben, beim einzelnen ESXi unter
  *Host → Berechtigungen*. Ohne das Recht *Global → Lizenzen* bleibt die Lizenzliste leer; der Zustand der
  vCenter-Appliance kommt über deren REST-API und braucht ein Konto, das dort lesen darf (sonst fehlt nur
  dieser Teil). RIMPERIO ändert in VMware nichts.
* **Hyper-V:** der Agent läuft als SYSTEM. Fehlt das PowerShell-Modul für Hyper-V (auf Server Core
  manchmal), meldet die Seite das; nachinstallieren mit
  `Install-WindowsFeature RSAT-Hyper-V-Tools` bzw. `Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Hyper-V-Management-PowerShell`.

## API

| Aufruf | Inhalt |
|---|---|
| `GET /api/hypervisors` | alle Hypervisoren (Kurzfassung, offene Probleme) |
| `GET /api/hypervisors/{key}` | vollständiger Bericht und offene Alarme; `key` = `pve:<id>`, `vmw:<id>` oder `agent:<id>` |
| `GET /api/hypervisors/{key}/history?obj=guest:101&hours=24` | Verlauf (`node:<name>`, `guest:<id>`, `storage:<knoten>/<name>`) |
| `POST /api/hypervisors/{key}/refresh` | Proxmox bzw. VMware jetzt abfragen (Admin) |
| `GET`/`POST /api/hypervisors/vmware`, `PUT`/`DELETE …/vmware/{id}` | VMware-Anbindungen (Betreiber-Admin); `DELETE ?keep_secret=1` lässt den Tresor-Eintrag stehen |
| `POST /api/hypervisors/vmware/test` | Verbindung und Anmeldung prüfen, ohne zu speichern (`host_id` = gespeicherten Zugang nehmen) |
| `GET`/`PUT /api/vault/systems/vmware/{id}` (+ `/suggest`) | Zugang einer VMware-Anbindung ändern oder Vaultwarden-Eintrag zuordnen |
| `GET`/`PUT /api/hypervisors/settings` | Takt und Schwellen (Betreiber-Admin) |

## Weitere Hypervisoren

Die Daten haben für jeden Hypervisor dieselbe Form (`platform`, `nodes`, `guests`, `storages` …).
XCP-ng und KVM/libvirt folgen nach demselben Muster.
