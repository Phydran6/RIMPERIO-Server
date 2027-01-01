# Dokumentation

Alles, was über die [Übersicht](../README.md) hinausgeht — nach Aufgaben
sortiert, nicht nach Bauteilen.

> **In RIMPERIO selbst nachlesen:** *Hilfe → Handbuch* zeigt genau diese Seiten in der Oberfläche –
> passend zur installierten Version, mit Suche über alle Seiten und ohne Internetzugang.

## Nach Aufgabe

| Ich will … | steht in |
|------------|----------|
| RIMPERIO aufsetzen | [Installation](install/README.md) |
| nur RMM, MDM oder LogM nutzen | [Module](install/modules.md) |
| wissen, wie groß die VM sein muss, und sie in Proxmox VE, VMware oder Hyper-V anlegen | [Systemvoraussetzungen](install/requirements.md) |
| wissen, ob mein Server reicht | [Installation → Systemprüfung](install/README.md#systemprüfung) |
| mehrere Kunden betreuen (Mandanten oder eine Instanz je Kunde) | [Mandanten](tenants/README.md) |
| Portainer, n8n, Open WebUI, Postfix dazunehmen | [Installation → Zusatzdienste](install/README.md#zusatzdienste) |
| täglich damit arbeiten | [Betrieb](operate/README.md) |
| die Oberfläche auf Englisch stellen | [Betrieb → Sprache](operate/README.md#sprache) |
| eine Shell auf dem Server öffnen | [Betrieb → Konsole](operate/README.md#konsole-im-browser) · [Terminal im Browser](security/terminal.md) |
| nur Updates zulassen, die ich selbst unterschrieben habe | [Releases unterschreiben](security/release-signing.md) |
| wissen, welche Rechte RIMPERIO auf dem Server hat (Host-Helfer, Socket Proxy) | [Rechte des Servers](security/hostd.md) |
| wissen, wie die Container vom Host getrennt sind (userns-remap) | [Container-Isolation](security/userns.md) |
| die Konsole einrichten, SSH härten, sudo mit zweitem Faktor | [Terminal im Browser](security/terminal.md) |
| wissen, wo Passwörter und API-Schlüssel liegen (OpenBao) | [OpenBao](security/openbao.md) |
| wissen, was bei den wöchentlichen Sicherheitsprüfungen herauskam | [Prüfprotokoll](security/pruefprotokoll.md) |
| wissen, wer wann was am System gemacht hat | [Betrieb → Systemtagebuch](operate/README.md#systemtagebuch) |
| verstehen, welcher Container wem gehört | [Betrieb → Container](operate/README.md#container-und-ihre-updates) |
| PostgreSQL, Caddy & Co. aktualisieren | [Betrieb → Container](operate/README.md#container-und-ihre-updates) |
| verhindern, dass die Platte volläuft | [Betrieb → Platte läuft voll](operate/README.md#platte-läuft-voll) |
| mit dem Microsoft-365-Konto anmelden | [Betrieb → Single Sign-on](operate/README.md#single-sign-on-microsoft-365-und-andere) |
| Agents sicher anbinden | [Betrieb → Zugangsschlüssel](operate/README.md#zugangsschlüssel-für-agents) |
| aktualisieren | [Updates](updates/README.md) |
| den aktuellsten Stand per Einzeiler drüberbügeln | [Updates → Einzeiler](updates/README.md#einzeiler-auf-einen-blick) |
| wissen, welcher Update-Weg wann passt | [Updates → Welchen Weg nehmen?](updates/README.md#welchen-weg-nehmen) |
| auf einer bestimmten Version bleiben | [Updates → Kanal](updates/README.md#welchen-stand-soll-der-server-fahren) |
| sofort erfahren, wenn etwas gepusht wurde | [Updates → Sofortmeldung](updates/README.md#sofortmeldung) |
| auf einen früheren Stand zurückfallen | [Updates → Zurückfallen](updates/README.md#zurückfallen) |
| einem fehlgeschlagenen Update nachgehen | [Updates → Fehlersuche](updates/README.md#fehlersuche) |
| sichern und zurückspielen | [Sicherung](backup/README.md) |
| etwas wiederherstellen: RIMPERIO, Ordner, NAS, FRITZ!Box, VM, Handy | [Wiederherstellen](backup/restore.md) |
| Rechner, Raspberry Pis, NAS und Proxmox-VMs nach Zeitplan verschlüsselt sichern (NAS per SMB, SFTP, HiDrive, S3, WebDAV) | [Backup-Bereich](backup/jobs.md) |
| in STRATO HiDrive sichern – nur nachts, fortsetzbar über mehrere Nächte | [STRATO HiDrive](backup/hidrive.md) |
| in SharePoint, OneDrive (Business und privat), Google Drive oder Dropbox sichern – Ort im Assistenten wählen oder anlegen | [Cloud-Orte](backup/cloud.md) |
| große Sicherungen in Teilen und nur in einem Zeitfenster übertragen | [Backup-Bereich → Übertragung in Teilen](backup/jobs.md#übertragung-in-teilen-und-zeitfenster) |
| eine Sicherung ohne RIMPERIO entschlüsseln | [Backup-Bereich → Ohne RIMPERIO entschlüsseln](backup/jobs.md#ohne-rimperio-entschlüsseln) |
| ein Synology-NAS anbinden, überwachen und aktualisieren | [NAS und Spezialsysteme](rmm/nas.md) |
| ein NAS an einem anderen Standort anbinden – nur ausgehendes HTTPS, ohne VPN | [NAS an einem anderen Standort](rmm/nas.md#nas-an-einem-anderen-standort) |
| Raspberry Pis verwalten | [NAS und Spezialsysteme → Raspberry Pi](rmm/nas.md#raspberry-pi-und-andere-einplatinenrechner) |
| Zugangsdaten in Vaultwarden ablegen | [Integrationen → Vaultwarden](integrations/README.md#vaultwarden-zugangsdaten) |
| Logs von einer KI auswerten lassen | [Integrationen → KI](integrations/README.md#ki-auswertung) |
| das Ganze mit einer lokalen KI, ohne Datenabfluss | [Integrationen → Open WebUI](integrations/README.md#open-webui) |
| Mails vom Server bekommen | [Integrationen → Mail](integrations/README.md#mail) |
| die API benutzen | [API](api/README.md) |
| RIMPERIO als Systemhaus je Gerät abrechnen | [Lizenz & Abrechnung](license/README.md) |
| wissen, wann eine Lizenz nötig ist (je Gerät, Instanz, Mandant) | [Lizenz & Abrechnung](license/README.md) |
| Lizenzen über GitHub ausstellen und widerrufen | [Lizenzen ausstellen](../licensing/README.md) |
| iPhones, iPads und Android-Geräte verwalten – in der Firma oder zu Hause (Richtlinien, Apps, Updates, Verloren-Modus) | [Mobilgeräte (MDM)](mdm/README.md) |
| Geräte der Kinder steuern: Zeiten, Pause, Apps, Internet (Kindersicherung) | [Familie](family/README.md) |
| Rechner fernwarten (Befehle, Skripte, Patches, Checks) | [Fernwartung](rmm/README.md) |
| Windows, Linux und Docker patchen (Freigaben, KI, Proxmox-Snapshot) | [Patchmanagement](rmm/patching.md) |
| Netzwerkgeräte per SNMP überwachen | [SNMP](rmm/snmp.md) |
| prüfen, ob die Internetleitung liefert, was Modem und Vertrag sagen (Provider-Störung melden) | [Provider-Check](rmm/provider-check.md) |
| Logs von Rechnern einsammeln | [Log-Agents](../agent/logship/README.md) |
| wissen, was der Rauschfilter weglässt, und Unnötiges sperren | [Logs](operate/logs.md) |
| PostgreSQL-Datenbanken für andere Anwendungen auf einer eigenen VM betreiben | [Datenbankserver](dbserver/README.md) |
| PostgreSQL migrieren | [Datenbank](../server/db/README.md) |

## Nach Bauteil

| Verzeichnis | Inhalt |
|-------------|--------|
| [`backend/`](../server/backend/README.md) | FastAPI: API, Auth, Patchmanagement, Sicherung, KI, Mail, Konsole, Systemtagebuch |
| [`frontend/`](../server/frontend/README.md) | Vue 3: Oberfläche, Sprachen, Design-System |
| [`syslog/`](../server/syslog/README.md) | Syslog-Empfänger auf UDP/TCP 514 |
| [`db/`](../server/db/README.md) | Schema, Migration, PostgreSQL-Upgrade |
| [`caddy/`](../server/caddy/README.md) | Reverse Proxy und TLS |
| [`deploy/`](../server/deploy/README.md) | Compose-Varianten: externe DB, gehärtet, Zusatzdienste |
| [`dbserver/`](dbserver/README.md) | Datenbankserver auf eigener VM: `rimperio-db` |
| [`install/`](../server/install/README.md) | Systemprüfung vor der Installation |
| [`agents/`](../agent/logship/README.md) | Installer für Linux und Windows |
| [`n8n/`](../server/n8n/README.md) | Fertige Workflows |
| [`docs/changelog/`](changelog/README.md) | Änderungen je Bereich |

## Bilder und Zeichen

Unter [`assets/`](assets/README.md) liegt das RIMPERIO-Zeichen — dasselbe wie in
der Android-App.
