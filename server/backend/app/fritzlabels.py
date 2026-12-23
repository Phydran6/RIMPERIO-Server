# ---------------------------------------------------------------------------
# Datei:        server/backend/app/fritzlabels.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2026.12.22.23.30.00
# Beschreibung: FRITZ!Box „Alle Funktionen“ in verständlichem Deutsch: Gruppe,
#               Titel und Erklärung je TR-064-Dienst und -Aktion, Namen,
#               Hinweise und Auswahltexte je Feld, lesbare Antworten.
#
# Die Box beschreibt ihre Funktionen nur mit technischen Namen
# (``X_AVM-DE_SetAutoWakeOnLANByMACAddress``). Hier stehen die Texte dazu,
# einmal für Weboberfläche und App. Grundlage sind die TR-064-Dokumente des
# Herstellers. Was hier fehlt (neue Funktion nach einem FRITZ!OS-Update),
# bekommt einen aus dem technischen Namen gebildeten Titel; der technische
# Name bleibt immer dabei.
#
# Aufbau der Tabellen (eine Zeile je Eintrag, Felder mit „|“ getrennt):
#   DIENSTE    ## Dienst | Gruppe | Titel | Erklärung
#              Aktion | Titel | Hinweis | Warnung (vor dem Ausführen)
#   FELDER     Name | Bezeichnung | Hinweis | Einheit
#              Dienst.Name gilt nur in diesem Dienst
# Namen ohne „New“ und ohne „X_AVM-DE_“, Groß/Klein egal.
# ---------------------------------------------------------------------------
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

GROUPS: List[Tuple[str, str]] = [
    ("internet", "Internet"),
    ("wlan", "WLAN"),
    ("home", "Heimnetz und Geräte"),
    ("phone", "Telefonie"),
    ("smart", "Smart Home"),
    ("storage", "Speicher und Medien"),
    ("remote", "Fernzugriff und Freigaben"),
    ("system", "System und Sicherung"),
    ("expert", "Für Fachleute"),
]

_SERVICES_TEXT = """
## WANCommonInterfaceConfig | internet | Internetanschluss | Art der Leitung, Geschwindigkeit und übertragene Datenmenge
GetCommonLinkProperties | Leitung und Geschwindigkeit ansehen | Zugangsart, höchste Geschwindigkeit und ob die Leitung steht
GetTotalBytesSent | Gesendete Datenmenge ansehen
GetTotalBytesReceived | Empfangene Datenmenge ansehen
GetTotalPacketsSent | Gesendete Datenpakete ansehen
GetTotalPacketsReceived | Empfangene Datenpakete ansehen
GetAddonInfos | Aktuelle Auslastung ansehen | Datenrate jetzt, Datenmenge und benutzte DNS-Server
GetOnlineMonitor | Online-Monitor ansehen | Verlauf der Auslastung wie unter Internet → Online-Monitor
GetActiveProvider | Internetanbieter ansehen
SetWANAccessType | Zugangsart umstellen | Zum Beispiel DSL, Glasfaser, Mobilfunk oder ein anderer Router | Mit der falschen Zugangsart ist die Internetverbindung weg – auch RIMPERIO erreicht die Box dann eventuell nicht mehr.

## WANIPConnection | internet | Internetverbindung (IP) | Verbindung bei Kabel, Glasfaser oder hinter einem anderen Router: Status, Adresse, Portfreigaben
## WANPPPConnection | internet | Internetverbindung (Einwahl) | Verbindung mit Zugangsdaten (PPPoE), meist bei DSL: Status, Adresse, Zugangsdaten, Portfreigaben
* GetInfo | Verbindung im Überblick ansehen | Status, öffentliche Adresse, Dauer und letzter Fehler
* GetConnectionTypeInfo | Verbindungsart ansehen
* SetConnectionType | Verbindungsart ändern | | Eine falsche Verbindungsart trennt das Internet.
* GetStatusInfo | Verbindungsstatus ansehen | Verbunden oder nicht, seit wann, letzter Fehler
* GetLinkLayerMaxBitRates | Höchste Geschwindigkeit ansehen
* GetUserName | Benutzername der Einwahl ansehen
* SetUserName | Benutzernamen der Einwahl ändern | Steht in den Zugangsdaten des Anbieters | Mit falschen Zugangsdaten gibt es kein Internet.
* SetPassword | Kennwort der Einwahl ändern | Steht in den Zugangsdaten des Anbieters | Mit falschen Zugangsdaten gibt es kein Internet.
* GetNATRSIPStatus | Adressumsetzung (NAT) ansehen
* SetConnectionTrigger | Ändern, wann die Box sich verbindet
* ForceTermination | Internet trennen und neu verbinden | Meist gibt es danach eine neue öffentliche Adresse | Das Internet ist kurz weg, laufende Gespräche und Übertragungen brechen ab.
* RequestConnection | Internetverbindung aufbauen
* GetDNSServers | DNS-Server ansehen
* SetDNSServers | DNS-Server ändern
* GetPortMappingNumberOfEntries | Anzahl der Portfreigaben ansehen
* GetGenericPortMappingEntry | Portfreigabe nach Nummer ansehen
* GetSpecificPortMappingEntry | Bestimmte Portfreigabe ansehen
* AddPortMapping | Portfreigabe anlegen oder ändern | Macht ein Gerät im Heimnetz aus dem Internet erreichbar. Einfacher geht es im Bereich Einstellungen | Das Gerät ist danach aus dem Internet erreichbar.
* DeletePortMapping | Portfreigabe entfernen
* GetExternalIPAddress | Öffentliche IP-Adresse ansehen
* SetRouteProtocolRx | Empfang von Routing-Meldungen einstellen
* SetIdleDisconnectTime | Trennen bei Inaktivität einstellen
* GetAutoDisconnectTimeSpan | Uhrzeit der Zwangstrennung ansehen
* SetAutoDisconnectTimeSpan | Uhrzeit der Zwangstrennung festlegen | Verschiebt die tägliche Trennung des Anbieters in eine ruhige Stunde

## WANDSLInterfaceConfig | internet | DSL-Leitung | Geschwindigkeit, Leitungswerte und Fehler der DSL-Leitung
GetInfo | DSL-Werte ansehen | Datenrate, Störabstand und Dämpfung
GetStatisticsTotal | DSL-Fehlerzähler ansehen
GetDSLDiagnoseInfo | Ergebnis der DSL-Diagnose ansehen | Zeigt auch, in welcher Entfernung ein Kabel beschädigt ist
GetDSLInfo | Ausführliche DSL-Messwerte ansehen

## WANFiber | internet | Glasfaser-Leitung | Zustand und optische Werte des Glasfaseranschlusses
GetInfo | Glasfaser-Zustand ansehen
GetInfoGPON | GPON-Kennungen ansehen | Kennungen, die der Anbieter zum Freischalten braucht
GetStatistics | Glasfaser-Zähler ansehen

## WANMobileConnection | internet | Mobilfunk (LTE/5G) | SIM-Karte, Netz und Empfang
GetInfo | Mobilfunk-Verbindung ansehen | SIM-Zustand, Empfang und verbleibende PIN-Versuche
GetInfoEx | Ausführliche Mobilfunk-Werte ansehen
SetPIN | PIN der SIM-Karte eingeben | | Nach drei falschen Versuchen sperrt sich die SIM-Karte.
SetPUK | SIM-Karte mit PUK entsperren | | Nach zehn falschen Versuchen ist die SIM-Karte unbrauchbar.
SetAccessTechnology | Mobilfunknetz festlegen | Zum Beispiel nur LTE oder nur 5G | Gibt es das Netz am Standort nicht, ist das Internet weg.
GetAccessTechnology | Mobilfunknetz ansehen
SetPreferredAccessTechnology | Bevorzugtes Mobilfunknetz ändern
GetPreferredAccessTechnology | Bevorzugtes Mobilfunknetz ansehen
SetEnabledBandCapabilities | Frequenzbänder auswählen | | Ohne passendes Band gibt es keinen Empfang.
GetEnabledBandCapabilities | Benutzte Frequenzbänder ansehen
GetBandCapabilities | Mögliche Frequenzbänder ansehen

## Speedtest | internet | Geschwindigkeitstest | Gegenstelle für Messungen zwischen einem Gerät und der Box
GetInfo | Einstellungen des Tests ansehen
SetConfig | Test ein- oder ausschalten
GetStatistics | Messergebnis ansehen
ResetStatistics | Messwerte zurücksetzen

## WLANConfiguration | wlan | WLAN | Ein und aus, Name, Schlüssel, Kanal und verbundene Geräte dieses Funknetzes
SetEnable | Dieses Funknetz ein- oder ausschalten | | Beim Ausschalten verlieren alle Geräte in diesem Funknetz die Verbindung.
GetInfo | Funknetz im Überblick ansehen | Name, an/aus, Kanal und Verschlüsselung
SetConfig | Funknetz komplett einstellen | Name, Kanal und Verschlüsselung in einem Schritt | Geräte müssen sich danach eventuell neu verbinden.
SetSecurityKeys | WLAN-Schlüssel ändern | Nur das Feld „WLAN-Schlüssel“ ist nötig, die übrigen sind veraltet | Alle Geräte müssen den neuen Schlüssel eingeben.
GetSecurityKeys | WLAN-Schlüssel ansehen
SetDefaultWEPKeyIndex | WEP-Schlüssel auswählen (veraltet)
GetDefaultWEPKeyIndex | Gewählten WEP-Schlüssel ansehen (veraltet)
SetBasBeaconSecurityProperties | Alte Verschlüsselung einstellen (veraltet)
GetBasBeaconSecurityProperties | Alte Verschlüsselung ansehen (veraltet)
GetBSSID | Funkadresse (BSSID) ansehen
GetSSID | WLAN-Namen ansehen
SetSSID | WLAN-Namen ändern | | Alle Geräte müssen sich mit dem neuen Namen neu verbinden.
GetBeaconType | Verschlüsselung ansehen
SetBeaconType | Verschlüsselung ändern | | Ältere Geräte können WPA3 eventuell nicht.
GetChannelInfo | Funkkanal ansehen
SetChannel | Funkkanal ändern | 0 = die Box sucht selbst den besten Kanal | Das WLAN ist kurz weg.
GetBeaconAdvertisement | Sichtbarkeit des Namens ansehen
SetBeaconAdvertisement | WLAN-Namen sichtbar machen oder verstecken
GetTotalAssociations | Anzahl verbundener Geräte ansehen
GetGenericAssociatedDeviceInfo | Verbundenes Gerät nach Nummer ansehen
GetSpecificAssociatedDeviceInfo | Verbundenes Gerät nach MAC-Adresse ansehen
GetSpecificAssociatedDeviceInfoByIp | Verbundenes Gerät nach IP-Adresse ansehen
GetWLANDeviceListPath | Liste der WLAN-Geräte abrufen | Liefert die Adresse der Liste auf der Box
SetStickSurfEnable | Stick & Surf ein- oder ausschalten | WLAN-Schlüssel per USB-Stick übertragen
GetIPTVOptimized | Optimierung für Live-TV ansehen (veraltet)
SetIPTVOptimized | Optimierung für Live-TV ändern (veraltet)
GetStatistics | Datenpakete im WLAN ansehen
GetPacketStatistics | Paketzähler ansehen
GetNightControl | WLAN-Zeitschaltung ansehen | Wann das WLAN nachts aus ist
SetHighFrequencyBand | 5-GHz-Band ein- oder ausschalten
GetWLANHybridMode | WLAN-Brücke ansehen
SetWLANHybridMode | WLAN-Brücke einstellen | Die Box nutzt das WLAN eines anderen Routers als Internetzugang | Falsche Angaben trennen das Internet.
GetWLANExtInfo | Gastzugang und Zeitlimit ansehen
SetWLANGlobalEnable | Gesamtes WLAN ein- oder ausschalten | Gilt für alle Funknetze der Box | Beim Ausschalten verlieren alle WLAN-Geräte die Verbindung.
GetWPSInfo | WPS-Zustand ansehen
SetWPSConfig | Gerät per WPS verbinden | Startet oder beendet die Schnellverbindung
SetWPSEnable | WPS ein- oder ausschalten
GetWLANConnectionInfo | WLAN-Verbindung des abfragenden Geräts ansehen

## Hosts | home | Geräte im Heimnetz | Namen, Adressen, Aufwecken und Vorrang der bekannten Geräte
GetHostNumberOfEntries | Anzahl bekannter Geräte ansehen
GetSpecificHostEntry | Gerät nach MAC-Adresse ansehen
GetGenericHostEntry | Gerät nach Nummer ansehen
GetInfo | Regeln für Gerätenamen ansehen
GetChangeCounter | Änderungszähler der Geräteliste ansehen
GetAutoWakeOnLANByMACAddress | Automatisches Aufwecken ansehen
SetAutoWakeOnLANByMACAddress | Automatisches Aufwecken ein- oder ausschalten | Die Box weckt das Gerät, sobald jemand aus dem Internet darauf zugreift
SetHostNameByMACAddress | Gerät umbenennen
WakeOnLANByMACAddress | Gerät aufwecken (Wake-on-LAN)
GetSpecificHostEntryByIP | Gerät nach IP-Adresse ansehen
HostDoUpdate | Update auf einem FRITZ!-Gerät starten | Zum Beispiel auf einem Repeater im Mesh | Das Gerät startet dabei neu.
SetPrioritizationByIP | Gerät beim Internet bevorzugen
GetHostListPath | Geräteliste abrufen | Liefert die Adresse der Liste auf der Box
GetMeshListPath | Mesh-Übersicht abrufen | Liefert die Adresse der Übersicht auf der Box
GetFriendlyName | Namen der FRITZ!Box ansehen
SetFriendlyName | Namen der FRITZ!Box ändern
SetFriendlyNameByIP | Gerät nach IP-Adresse umbenennen
SetFriendlyNameByMAC | Gerät nach MAC-Adresse umbenennen
SetDeviceClassUserByIP | Geräteart nach IP-Adresse festlegen | Bestimmt das Symbol in der Geräteliste
SetDeviceClassUserByMAC | Geräteart nach MAC-Adresse festlegen | Bestimmt das Symbol in der Geräteliste
StartMeshConnectByMAC | Gerät ins Mesh aufnehmen (MAC-Adresse)
StartMeshConnectByIP | Gerät ins Mesh aufnehmen (IP-Adresse)

## HostFilter | home | Kindersicherung und Internetsperre | Internet für einzelne Geräte sperren, Zeitprofile und Tickets
DisallowWANAccessByIP | Internet für ein Gerät sperren oder freigeben
DiscardAllTickets | Alle Zeit-Tickets ungültig machen | Die Box erzeugt danach neue
GetTicketIDStatus | Zeit-Ticket prüfen
GetWANAccessByIP | Internetsperre eines Geräts ansehen
MarkTicket | Neues Zeit-Ticket holen | Ein Ticket verlängert die Internetzeit eines Geräts
GetHostEntryByIP | Zeitprofil eines Geräts ansehen
GetFilterProfileByID | Zeitprofil ansehen
AddTicketTimeToHostEntryByIP | Internetzeit eines Geräts verlängern | Schreibt dem Gerät die Zeit eines Tickets gut
AddHostEntryToFilterProfile | Gerät einem Zeitprofil zuordnen
GetFilterProfiles | Alle Zeitprofile ansehen

## LANHostConfigManagement | home | Heimnetz-Adressen (DHCP) | Welche IP-Adressen die Box im Heimnetz verteilt
GetInfo | Adressvergabe ansehen
SetDHCPServerEnable | Automatische Adressvergabe (DHCP) ein- oder ausschalten | | Ohne DHCP bekommen Geräte keine Adresse und haben keine Verbindung.
SetIPInterface | IP-Adresse der Box ändern | | Die Box ist danach unter einer anderen Adresse erreichbar – RIMPERIO findet sie erst wieder, wenn die Adresse auch dort geändert ist.
GetAddressRange | Bereich der verteilten Adressen ansehen
SetAddressRange | Bereich der verteilten Adressen ändern
GetIPRoutersList | Adresse der Box im Heimnetz ansehen
SetIPRouter | Router-Adresse ändern | | Geräte verlieren mit einer falschen Adresse das Internet.
GetSubnetMask | Netzmaske ansehen
SetSubnetMask | Netzmaske ändern | | Eine falsche Netzmaske trennt Geräte vom Heimnetz.
GetIPInterfaceNumberOfEntries | Anzahl der Netzwerkadressen ansehen
GetDNSServer | DNS-Server im Heimnetz ansehen
GetDNSServers | DNS-Server im Heimnetz ansehen

## LANEthernetInterfaceConfig | home | LAN-Anschlüsse | Zustand und Datenmenge der Netzwerkbuchsen
GetInfo | LAN-Zustand ansehen
SetEnable | LAN ein- oder ausschalten | FRITZ!Boxen nehmen den Wert an, ändern aber nichts
GetStatistics | Datenmenge im LAN ansehen

## Homeplug | home | Powerline-Geräte | FRITZ!Powerline-Adapter im Stromnetz
GetNumberOfDeviceEntries | Anzahl der Powerline-Geräte ansehen
GetGenericDeviceEntry | Powerline-Gerät nach Nummer ansehen
GetSpecificDeviceEntry | Powerline-Gerät nach MAC-Adresse ansehen
DeviceDoUpdate | Update auf einem Powerline-Gerät starten | | Das Gerät ist während des Updates nicht erreichbar.

## OnTel | phone | Telefonbuch, Anrufe und Rufumleitung | Telefonbücher, Anrufliste, Rufsperren, Umleitungen und Schnurlostelefone
GetInfo | Online-Telefonbuch ansehen
SetEnable | Online-Telefonbuch ein- oder ausschalten
SetConfig | Online-Telefonbuch einrichten
GetInfoByIndex | Bestimmtes Online-Telefonbuch ansehen
SetEnableByIndex | Bestimmtes Online-Telefonbuch ein- oder ausschalten
SetConfigByIndex | Bestimmtes Online-Telefonbuch einrichten
GetNumberOfEntries | Anzahl der Online-Telefonbücher ansehen
DeleteByIndex | Online-Telefonbuch entfernen
GetCallList | Anrufliste abrufen | Liefert die Adresse der Liste auf der Box. Bequemer unter Protokolle → Anrufliste
GetPhonebookList | Vorhandene Telefonbücher ansehen
GetPhonebook | Telefonbuch abrufen
AddPhonebook | Telefonbuch anlegen
DeletePhonebook | Telefonbuch löschen | | Alle Einträge dieses Telefonbuchs sind danach weg.
GetPhonebookEntry | Telefonbucheintrag nach Nummer ansehen
GetPhonebookEntryUID | Telefonbucheintrag nach Kennung ansehen
SetPhonebookEntry | Telefonbucheintrag nach Nummer speichern
SetPhonebookEntryUID | Telefonbucheintrag speichern
DeletePhonebookEntry | Telefonbucheintrag nach Nummer löschen
DeletePhonebookEntryUID | Telefonbucheintrag nach Kennung löschen
GetCallBarringEntry | Rufsperre nach Nummer ansehen
GetCallBarringEntryByNum | Prüfen, ob eine Rufnummer gesperrt ist
GetCallBarringList | Alle Rufsperren abrufen
SetCallBarringEntry | Rufnummer sperren
DeleteCallBarringEntryUID | Rufsperre entfernen
GetDECTHandsetList | Schnurlostelefone auflisten
GetDECTHandsetInfo | Schnurlostelefon ansehen
SetDECTHandsetPhonebook | Telefonbuch eines Schnurlostelefons wählen
GetNumberOfDeflections | Anzahl der Rufumleitungen ansehen
GetDeflection | Rufumleitung ansehen
GetDeflections | Alle Rufumleitungen ansehen
SetDeflectionEnable | Rufumleitung ein- oder ausschalten
SetDeflection | Rufumleitung einrichten
DeleteDeflection | Rufumleitung löschen

## VoIP | phone | Rufnummern und Telefoniegeräte | Eigene Rufnummern, IP-Telefone, Vorwahlen, Weckruf und Wählhilfe
GetInfo | Sprachqualität und Fax ansehen
GetInfoEx | Regeln für Rufnummern-Angaben ansehen
SetConfig | Sprachqualität und Fax einstellen
GetExistingVoIPNumbers | Anzahl eingerichteter Rufnummern ansehen
GetMaxVoIPNumbers | Höchstzahl an Rufnummern ansehen
GetVoIPEnableAreaCode | Ortsvorwahl je Rufnummer ansehen
SetVoIPEnableAreaCode | Ortsvorwahl je Rufnummer ein- oder ausschalten
GetVoIPEnableCountryCode | Landesvorwahl je Rufnummer ansehen
SetVoIPEnableCountryCode | Landesvorwahl je Rufnummer ein- oder ausschalten
GetVoIPCommonAreaCode | Ortsvorwahl ansehen
SetVoIPCommonAreaCode | Ortsvorwahl ändern
GetVoIPCommonCountryCode | Landesvorwahl ansehen
SetVoIPCommonCountryCode | Landesvorwahl ändern
AddVoIPAccount | Rufnummer hinzufügen | Zugangsdaten vom Telefonanbieter
DelVoIPAccount | Rufnummer entfernen | | Unter dieser Nummer ist danach niemand mehr erreichbar.
GetVoIPAccount | Rufnummer ansehen
GetVoIPAccounts | Alle Rufnummern ansehen
GetVoIPStatus | Prüfen, ob eine Rufnummer angemeldet ist
DialGetConfig | Telefon der Wählhilfe ansehen
DialSetConfig | Telefon für die Wählhilfe festlegen
DialNumber | Rufnummer wählen (Wählhilfe) | Das gewählte Telefon klingelt; beim Abheben wird verbunden | Es wird wirklich angerufen, das kann Kosten verursachen.
DialHangup | Anruf der Wählhilfe beenden
GetNumberOfClients | Anzahl der IP-Telefone ansehen
GetClient | IP-Telefon ansehen (alte Fassung)
GetClient2 | IP-Telefon ansehen (zweite Fassung)
GetClient3 | IP-Telefon ansehen
GetClientByClientId | IP-Telefon nach Kennung ansehen
GetClients | Alle IP-Telefone ansehen
SetClient | IP-Telefon einrichten (alte Fassung)
SetClient2 | IP-Telefon einrichten (zweite Fassung)
SetClient3 | IP-Telefon einrichten (dritte Fassung)
SetClient4 | IP-Telefon einrichten
DeleteClient | IP-Telefon entfernen
SetDelayedCallNotification | IP-Telefon verzögert klingeln lassen | Für Telefone, die erst aufwachen müssen
GetNumberOfNumbers | Anzahl der Rufnummern ansehen
GetNumbers | Rufnummern auflisten
GetPhonePort | Telefon für die Wählhilfe nach Nummer ansehen
GetAlarmClock | Weckruf ansehen
GetNumberOfAlarmClocks | Anzahl der Weckrufe ansehen
SetAlarmClockEnable | Weckruf ein- oder ausschalten

## TAM | phone | Anrufbeantworter | Ein und aus, Nachrichten ansehen und löschen
GetInfo | Anrufbeantworter ansehen
SetEnable | Anrufbeantworter ein- oder ausschalten
GetMessageList | Nachrichten abrufen | Liefert die Adresse der Liste auf der Box
MarkMessage | Nachricht als gehört oder neu markieren
DeleteMessage | Nachricht löschen
GetList | Alle Anrufbeantworter ansehen

## Dect | phone | DECT-Geräte | Schnurlostelefone und andere DECT-Geräte samt Updates
GetNumberOfDectEntries | Anzahl der DECT-Geräte ansehen
GetGenericDectEntry | DECT-Gerät nach Nummer ansehen
GetSpecificDectEntry | DECT-Gerät nach Kennung ansehen
DectDoUpdate | Update auf einem DECT-Gerät starten | | Das Gerät ist während des Updates nicht nutzbar.
GetDectListPath | Liste der DECT-Geräte abrufen | Liefert die Adresse der Liste auf der Box

## Homeauto | smart | Smart-Home-Geräte | Steckdosen, Thermostate und Messwerte
GetInfo | Regeln für Gerätekennungen ansehen
GetGenericDeviceInfos | Gerät nach Nummer ansehen | Schaltzustand, Verbrauch und Temperatur
GetSpecificDeviceInfos | Gerät nach Kennung (AIN) ansehen | Schaltzustand, Verbrauch und Temperatur
SetDeviceName | Gerät umbenennen
SetSwitch | Steckdose schalten | | Was an der Steckdose hängt, geht an oder aus.

## Storage | storage | USB-Speicher und Netzlaufwerk | Zugriff auf den Speicher der Box im Heimnetz und per FTP
GetInfo | Freigaben ansehen
SetFTPServer | FTP im Heimnetz ein- oder ausschalten
SetFTPServerWAN | FTP aus dem Internet ein- oder ausschalten | | Der Speicher ist danach aus dem Internet erreichbar.
RequestFTPServerWAN | FTP aus dem Internet vorübergehend öffnen | | Der Speicher ist danach für eine Weile aus dem Internet erreichbar.
SetSMBServer | Netzlaufwerk (SMB) ein- oder ausschalten
GetUserInfo | Speicher-Benutzer ansehen
SetUserConfig | Speicher-Benutzer einstellen

## Media | storage | Live-TV (DVB-C) | Fernsehen über Kabel im Heimnetz
GetInfo | Live-TV ansehen
GetDVBCEnable | Prüfen, ob Live-TV an ist
SetDVBCEnable | Live-TV ein- oder ausschalten
StationSearch | Sendersuchlauf starten oder abbrechen
GetSearchProgress | Fortschritt der Sendersuche ansehen

## UPnP | storage | Mediaserver und Statusmeldungen | Musik, Bilder und Videos der Box im Heimnetz anbieten
GetInfo | Einstellung ansehen
SetConfig | Mediaserver und Statusmeldungen einstellen

## WebDAVClient | storage | Online-Speicher | Einen WebDAV-Speicher in die Box einbinden
GetInfo | Online-Speicher ansehen
SetConfig | Online-Speicher einrichten

## Filelinks | storage | Geteilte Dateien | Freigabelinks auf Dateien im Speicher der Box
GetNumberOfFilelinkEntries | Anzahl der Freigabelinks ansehen
GetGenericFilelinkEntry | Freigabelink nach Nummer ansehen
GetSpecificFilelinkEntry | Freigabelink nach Kennung ansehen
NewFilelinkEntry | Freigabelink anlegen | | Wer den Link kennt, kann die Datei laden.
SetFilelinkEntry | Freigabelink ändern
DeleteFilelinkEntry | Freigabelink löschen
GetFilelinkListPath | Liste der Freigabelinks abrufen | Liefert die Adresse der Liste auf der Box

## RemoteAccess | remote | Zugriff aus dem Internet und DynDNS | Oberfläche der Box aus dem Internet, fester Name (DynDNS), Zertifikat
GetInfo | Internetzugriff ansehen
SetConfig | Internetzugriff einrichten | | Die Anmeldeseite der Box ist danach aus dem Internet erreichbar.
SetEnable | Internetzugriff ein- oder ausschalten | | Eingeschaltet ist die Anmeldeseite der Box aus dem Internet erreichbar.
GetDDNSInfo | DynDNS ansehen
GetDDNSProviders | DynDNS-Anbieter auflisten
SetDDNSConfig | DynDNS einrichten | Die Box ist damit immer unter demselben Namen erreichbar
SetLetsEncryptEnable | Zertifikat von Let's Encrypt ein- oder ausschalten

## MyFritz | remote | MyFRITZ! | MyFRITZ!-Konto und MyFRITZ!-Freigaben
GetInfo | MyFRITZ! ansehen
SetMyFRITZ | MyFRITZ!-Konto einrichten
GetNumberOfServices | Anzahl der Freigaben ansehen
GetServiceByIndex | Freigabe ansehen
SetServiceByIndex | Freigabe anlegen oder ändern | | Das Gerät ist danach aus dem Internet erreichbar.
DeleteServiceByIndex | Freigabe entfernen

## AppSetup | remote | Apps und VPN-Zugänge | Angemeldete Apps, ihre Rechte und Benachrichtigungen
GetInfo | Regeln für App-Zugänge ansehen
GetConfig | Eigene Rechte ansehen | Was der hinterlegte Benutzer an der Box darf
GetAppMessageFilter | Benachrichtigungen einer App ansehen
SetAppMessageFilter | Benachrichtigungen einer App einstellen
GetAppRemoteInfo | Adressen für den Fernzugriff ansehen
RegisterApp | App an der Box anmelden
ResetEvent | Ereignis zurücksetzen
SetAppMessageReceiver | Empfänger für Benachrichtigungen einrichten
SetAppVPN | VPN-Zugang für eine App einrichten
SetAppVPNwithPFS | VPN-Zugang für eine App einrichten (mit PFS) | Sicherere Fassung
SetAppVoIP | Telefonie für eine App einrichten
GetBoxSenderId | Absender-Kennung der Box ansehen

## DeviceInfo | system | Gerät und Ereignisse | Modell, FRITZ!OS-Version, Laufzeit und Ereignisprotokoll
GetInfo | Modell und FRITZ!OS ansehen
GetDeviceLog | Ereignisprotokoll ansehen
GetDeviceLogPath | Ereignisprotokoll abrufen | Liefert die Adresse des Protokolls auf der Box
GetSecurityPort | Port für die verschlüsselte Verbindung ansehen
SetProvisioningCode | Einrichtungscode setzen | Nur für die Einrichtung durch den Anbieter

## DeviceConfig | system | Neustart, Sicherung und Support | Box neu starten, Einstellungen sichern und zurückspielen, Werkseinstellungen
Reboot | FRITZ!Box neu starten | | Internet, WLAN und Telefon sind für einige Minuten weg.
FactoryReset | Auf Werkseinstellungen zurücksetzen | | ALLE Einstellungen gehen verloren. Internet, WLAN und Telefon müssen neu eingerichtet werden, und RIMPERIO kommt nicht mehr auf die Box. Vorher eine Sicherung machen.
GetConfigFile | Einstellungen sichern | Bequemer im Bereich Sicherung
SetConfigFile | Einstellungen aus einer Sicherung zurückspielen | | Die jetzigen Einstellungen werden ersetzt, die Box startet neu.
ConfigurationStarted | Änderungen gesammelt beginnen | Für Programme: Änderungen gelten erst mit „Gesammelte Änderungen übernehmen“
ConfigurationFinished | Gesammelte Änderungen übernehmen
GenerateUUID | Eindeutige Kennung erzeugen | Ändert keine Einstellung
CreateUrlSID | Anmeldung für Datei-Links erzeugen | Ändert keine Einstellung
GetPersistentData | Zusatzdaten des Anbieters ansehen
SetPersistentData | Zusatzdaten des Anbieters speichern
GetSupportDataInfo | Stand der Support-Daten ansehen
SendSupportData | Support-Daten an den Hersteller senden | | Diagnosedaten der Box gehen an den Hersteller.
GetSupportDataEnable | Prüfen, ob Support-Daten erlaubt sind
SetSupportDataEnable | Senden von Support-Daten erlauben oder verbieten
GetUserAgreement | Nutzungsbedingungen ansehen
SetUserAgreement | Nutzungsbedingungen zustimmen

## UserInterface | system | FRITZ!OS-Update und Sprache | Updates suchen und einspielen, Auto-Update, Sprache und Land
GetInfo | Update-Stand ansehen
CheckUpdate | Nach einem Update suchen
DoUpdate | FRITZ!OS-Update einspielen | | Die Box startet neu, Internet und Telefon sind für einige Minuten weg.
DoPrepareCGI | Datei-Übertragung vorbereiten | Für Programme, die eine Datei auf die Box laden
DoManualUpdate | Bestimmte FRITZ!OS-Datei einspielen | | Eine falsche Datei kann die Box unbrauchbar machen.
GetInternationalConfig | Sprache und Land ansehen
SetInternationalConfig | Sprache und Land ändern | | Die Box startet neu; ein falscher Annex-Wert trennt DSL.
GetInfo@avm | Einstellung für automatische Updates ansehen
SetConfig | Automatische Updates einstellen

## Time | system | Datum und Uhrzeit | Zeitserver und Zeitzone
GetInfo | Uhrzeit und Zeitserver ansehen
SetNTPServers | Zeitserver ändern

## LANConfigSecurity | system | Anmeldung an der Box | Kennwort und Benutzer der Box
GetInfo | Regeln für das Kennwort ansehen
GetAnonymousLogin | Prüfen, ob die Anmeldung ohne Kennwort geht
GetCurrentUser | Angemeldeten Benutzer und Rechte ansehen
SetConfigPassword | Kennwort der FRITZ!Box ändern | | RIMPERIO braucht danach das neue Kennwort (Bereich Zugang).
GetUserList | Benutzer der Box auflisten

## Auth | system | Zusätzliche Bestätigung | Bestätigung an der Box für heikle Änderungen
GetInfo | Prüfen, ob eine Bestätigung nötig ist
GetState | Stand der Bestätigung ansehen
SetConfig | Bestätigung starten oder abbrechen

## ManagementServer | expert | Fernwartung durch den Anbieter (TR-069) | Ob und wie der Internetanbieter die Box fernwartet
GetInfo | Fernwartung ansehen
SetManagementServerURL | Adresse des Wartungsservers ändern
SetManagementServerUsername | Benutzernamen für den Wartungsserver ändern
SetManagementServerPassword | Kennwort für den Wartungsserver ändern
SetPeriodicInform | Regelmäßige Meldung an den Anbieter einstellen
SetConnectionRequestAuthentication | Zugangsdaten für Anfragen des Anbieters ändern
SetUpgradeManagement | Updates durch den Anbieter erlauben oder verbieten
SetTR069Enable | Fernwartung durch den Anbieter ein- oder ausschalten | | Manche Anbieter brauchen die Fernwartung für Internet und Telefonie.
GetTR069FirmwareDownloadEnabled | Prüfen, ob der Anbieter Updates einspielen darf
SetTR069FirmwareDownloadEnabled | Updates durch den Anbieter ein- oder ausschalten

## Layer3Forwarding | expert | Statische Routen | Wege in andere Netze
SetDefaultConnectionService | Standard-Internetverbindung wählen | | Eine falsche Auswahl trennt das Internet.
GetDefaultConnectionService | Standard-Internetverbindung ansehen | Zeigt, ob die Box „WANIPConnection“ oder „WANPPPConnection“ nutzt
GetForwardNumberOfEntries | Anzahl der Routen ansehen
AddForwardingEntry | Route anlegen
DeleteForwardingEntry | Route löschen
GetSpecificForwardingEntry | Bestimmte Route ansehen
GetGenericForwardingEntry | Route nach Nummer ansehen
SetForwardingEntryEnable | Route ein- oder ausschalten
SetForwardingEntryEnabled | Route ein- oder ausschalten

## WANDSLLinkConfig | expert | DSL-Verbindungsdetails (ATM) | Technische Werte älterer DSL-Anschlüsse, meist vom Anbieter vorgegeben
GetInfo | DSL-Verbindungsdetails ansehen
SetEnable | DSL-Verbindung ein- oder ausschalten | | Beim Ausschalten ist das Internet weg.
GetDSLLinkInfo | Verbindungsart ansehen
SetDSLLinkType | Verbindungsart ändern | | Ein falscher Wert trennt das Internet.
GetDestinationAddress | ATM-Zieladresse (VPI/VCI) ansehen
SetDestinationAddress | ATM-Zieladresse (VPI/VCI) ändern | | Ein falscher Wert trennt das Internet.
GetATMEncapsulation | ATM-Kapselung ansehen
SetATMEncapsulation | ATM-Kapselung ändern | | Ein falscher Wert trennt das Internet.
GetAutoConfig | Automatische Erkennung ansehen
GetStatistics | ATM-Zähler ansehen

## WANEthernetLinkConfig | expert | Internet über LAN-Kabel | Verbindung zu Modem oder Router am WAN-Anschluss
GetEthernetLinkStatus | Kabelverbindung ansehen

## USPController | expert | Fernsteuerung per USP | Externe Steuerung der Box (Nachfolger von TR-069)
GetInfo | Regeln für Angaben ansehen
GetUSPControllerByIndex | Steuerung ansehen
GetUSPControllerNumberOfEntries | Anzahl der Steuerungen ansehen
AddUSPController | Steuerung hinzufügen | | Der eingetragene Server kann die Box im Rahmen der Rechte steuern.
DeleteUSPControllerByIndex | Steuerung entfernen
SetUSPControllerEnableByIndex | Steuerung ein- oder ausschalten
GetUSPMyFRITZEnable | Steuerung über MyFRITZ! ansehen
SetUSPMyFRITZEnable | Steuerung über MyFRITZ! ein- oder ausschalten
"""

_FIELDS_TEXT = """
Enable | Eingeschaltet
Enabled | Eingeschaltet
Status | Status
State | Zustand
Index | Nummer in der Liste | Der erste Eintrag hat die Nummer 0
ID | Kennung
Name | Name
Description | Beschreibung
Type | Art
Mode | Betriebsart
Model | Modell
Manufacturer | Hersteller
Username | Benutzername
UserName | Benutzername
Password | Kennwort
Email | E-Mail-Adresse
Url | Adresse (URL)
URL | Adresse (URL)
Port | Port
Path | Pfad
Domain | Domain
Hostname | Name oder Adresse des Servers
HostName | Gerätename
IPAddress | IP-Adresse | Zum Beispiel 192.168.178.20
IPv4Address | IP-Adresse | Zum Beispiel 192.168.178.20
IPv6Address | IPv6-Adresse
IPv4Addresses | IPv4-Adressen
IPv6Addresses | IPv6-Adressen
IPv6InterfaceID | IPv6-Geräteteil
IPv6InterfaceIDs | IPv6-Geräteteile
MACAddress | MAC-Adresse | Geräteadresse, zum Beispiel 3C:A6:2F:12:34:56
SubnetMask | Netzmaske | Meist 255.255.255.0
Active | Gerade verbunden
AddressSource | Adresse vergeben durch
InterfaceType | Verbunden über
LeaseTimeRemaining | Adresse gilt noch | | s
Uptime | Verbunden seit | | s
NumberOfEntries | Anzahl
UpdateAvailable | Update verfügbar
UpdateSuccessful | Letztes Update
UpdateInfo | Hinweis zum Update
Token | Bestätigungscode
Methods | Mögliche Bestätigungen
Action | Aktion

AccessType | Zugangsart
WANAccessType | Zugangsart
Layer1UpstreamMaxBitRate | Höchste Senderate | | bit/s
Layer1DownstreamMaxBitRate | Höchste Empfangsrate | | bit/s
PhysicalLinkStatus | Leitung
UpstreamCurrentUtilization | Senderate, letzte Messwerte
DownstreamCurrentUtilization | Empfangsrate, letzte Messwerte
UpstreamCurrentMaxSpeed | Mögliche Senderate jetzt
DownstreamCurrentMaxSpeed | Mögliche Empfangsrate jetzt
TotalBytesSent | Gesendet | | B
TotalBytesReceived | Empfangen | | B
TotalPacketsSent | Gesendete Pakete
TotalPacketsReceived | Empfangene Pakete
ByteSendRate | Senderate jetzt | | B/s
ByteReceiveRate | Empfangsrate jetzt | | B/s
AutoDisconnectTime | Trennen nach Verbindungsdauer | 0 = nie | s
IdleDisconnectTime | Trennen, wenn nichts übertragen wird, nach | 0 = nie | s
DNSServer1 | Erster DNS-Server
DNSServer2 | Zweiter DNS-Server
VoipDNSServer1 | Erster DNS-Server für Telefonie
VoipDNSServer2 | Zweiter DNS-Server für Telefonie
UpnpControlEnabled | Geräte dürfen Ports selbst öffnen
Provider | Anbieter
SyncGroupIndex | Nummer der Leitung | Die erste hat die Nummer 0
SyncGroupName | Leitung
SyncGroupMode | Art der Leitung
TotalNumberSyncGroups | Anzahl der Leitungen
ConnectionType | Verbindungsart
PossibleConnectionTypes | Mögliche Verbindungsarten
ConnectionStatus | Verbindung
ConnectionTrigger | Verbinden
LastConnectionError | Letzter Fehler
LastConnect | Zuletzt verbunden
LastAuthErrorInfo | Letzter Anmeldefehler
UpstreamMaxBitRate | Höchste Senderate
DownstreamMaxBitRate | Höchste Empfangsrate
MaxBitRate | Höchste Datenrate | Meist „Auto“
RSIPAvailable | RSIP verfügbar
NATEnabled | Adressumsetzung (NAT) aktiv
ExternalIPAddress | Öffentliche IP-Adresse
RemoteIPAddress | Adresse der Gegenstelle
IPv6ConnectionStatus | IPv6-Verbindung
IPv6Uptime | IPv6 verbunden seit | | s
DNSServers | DNS-Server | Mehrere mit Komma trennen
DNSEnabled | DNS aktiv
DNSOverrideAllowed | Eigene DNS-Server erlaubt
RouteProtocolRx | Routing-Meldungen
PPPoEACName | Einwahlserver des Anbieters
PPPoEServiceName | Dienstname der Einwahl
TransportType | Übertragung
RemoteHost | Nur von dieser Adresse aus dem Internet | Leer = von überall
ExternalPort | Port im Internet | Diese Portnummer wird von außen aufgerufen
InternalPort | Port am Gerät | Meist derselbe wie im Internet
InternalClient | Gerät im Heimnetz (IP-Adresse) | Zum Beispiel 192.168.178.20
Protocol | Protokoll | Web und die meisten Dienste: TCP
PortMappingDescription | Bezeichnung der Freigabe | Frei wählbar, zum Beispiel „NAS“
PortMappingEnabled | Freigabe aktiv
PortMappingIndex | Nummer der Freigabe | Die erste hat die Nummer 0
PortMappingNumberOfEntries | Anzahl der Freigaben
LeaseDuration | Gültig für | 0 = dauerhaft | s
DisconnectPreventionEnable | Zwangstrennung selbst festlegen
DisconnectPreventionHour | Trennen um | Volle Stunde, 0 bis 23 | Uhr

UpstreamCurrRate | Senderate | | kbit/s
DownstreamCurrRate | Empfangsrate | | kbit/s
UpstreamMaxRate | Mögliche Senderate | | kbit/s
DownstreamMaxRate | Mögliche Empfangsrate | | kbit/s
UpstreamNoiseMargin | Störabstand Senden | Mehr ist besser | dB/10
DownstreamNoiseMargin | Störabstand Empfangen | Mehr ist besser | dB/10
UpstreamAttenuation | Dämpfung Senden | Weniger ist besser | dB/10
DownstreamAttenuation | Dämpfung Empfangen | Weniger ist besser | dB/10
UpstreamPower | Sendeleistung Senden
DownstreamPower | Sendeleistung Empfangen
DataPath | Datenweg
ModulationType | Übertragungsverfahren
ATURVendor | Hersteller des Modems
ATURCountry | Ländercode des Modems
ReceiveBlocks | Empfangene Blöcke
TransmitBlocks | Gesendete Blöcke
CellDelin | Zellfehler
LinkRetrain | Neue Leitungsabstimmungen
InitErrors | Fehler beim Verbinden
InitTimeouts | Zeitüberschreitungen beim Verbinden
LossOfFraming | Rahmenverluste
ErroredSecs | Sekunden mit Fehlern
SeverelyErroredSecs | Sekunden mit schweren Fehlern
FECErrors | Behobene Fehler (FEC)
ATUCFECErrors | Behobene Fehler der Gegenstelle (FEC)
HECErrors | Kopffehler (HEC)
ATUCHECErrors | Kopffehler der Gegenstelle (HEC)
CRCErrors | Nicht behobene Fehler (CRC)
ATUCCRCErrors | Nicht behobene Fehler der Gegenstelle (CRC)
DSLDiagnoseState | Diagnose
DSLDigagnoseState | Diagnose
CableNokDistance | Entfernung zum Kabelschaden | -1 = keiner gefunden | m
DSLLastDiagnoseTime | Letzte Diagnose
DSLSignalLossTime | Kein DSL-Signal seit | | s
DSLActive | DSL aktiv
DSLSync | DSL-Signal vorhanden
SNRGds | Störabstand Empfangen
SNRGus | Störabstand Senden
SNRpsds | Störabstand je Ton, Empfangen
SNRpsus | Störabstand je Ton, Senden
SNRMTds | Ziel-Störabstand Empfangen
SNRMTus | Ziel-Störabstand Senden
LATNds | Leitungsdämpfung Empfangen
LATNus | Leitungsdämpfung Senden
BestTrainState | Bester erreichter Zustand

ConnectionRateDown | Empfangsrate
ConnectionRateUp | Senderate
FiberMode | Glasfaser-Technik
UNIType | Anschlusstyp
GponSerial | GPON-Seriennummer
ONUId | Kennung am Verteiler (ONU)
PONId | Kennung des Netzes (PON)
GEMPortCount | Anzahl der GEM-Ports
SFPType | Bauart des Moduls
SFPVendor | Hersteller des Moduls
SFPPartNumber | Teilenummer des Moduls
SFPSerialNumber | Seriennummer des Moduls
TXWaveLength | Wellenlänge beim Senden
OpticalSignalLevel | Empfangspegel | | dBm/1000
TransmitOpticalLevel | Sendepegel | | dBm/1000
LowerOpticalThreshold | Untere Grenze Empfangspegel | | dBm/1000
UpperOpticalThreshold | Obere Grenze Empfangspegel | | dBm/1000
LowerTransmitPowerThreshold | Untere Grenze Sendepegel | | dBm/1000
UpperTransmitPowerThreshold | Obere Grenze Sendepegel | | dBm/1000
PacketErrorsSent | Fehler beim Senden
PacketErrorsReceived | Fehler beim Empfangen
Resyncs | Neu verbunden (Anzahl)
MinutesInShowtime | Verbunden seit | | min

PIN | PIN der SIM-Karte | 4 bis 8 Ziffern
PUK | PUK der SIM-Karte | 8 Ziffern, steht in den Unterlagen des Anbieters
IPIN | Neue PIN | Gilt nach dem Entsperren
PINFailureCount | Verbleibende PIN-Versuche
PUKFailureCount | Verbleibende PUK-Versuche
IMSI | Kennung der SIM-Karte (IMSI)
APN | Zugangspunkt (APN)
APN_VoIP | Zugangspunkt für Telefonie (APN)
EnableVoIPPDN | Eigene Verbindung für Telefonie
PDN1_MTU | Paketgröße Internet (MTU)
PDN2_MTU | Paketgröße Telefonie (MTU)
PPPUsername | Benutzername
PPPUsernameVoIP | Benutzername für Telefonie
PPPAuthProtocol | Anmeldeverfahren
PPPAuthProtocolVoIP | Anmeldeverfahren für Telefonie
Roaming | Auch in fremden Netzen (Roaming)
SoftwareVersion | Software-Version
SerialNumber | Seriennummer
SignalRSRP0 | Signalstärke Antenne 1 | Näher an 0 ist besser
SignalRSRP1 | Signalstärke Antenne 2 | Näher an 0 ist besser
CellList | Funkzellen
AccessTechnology | Mobilfunknetz
CurrentAccessTechnology | Mobilfunknetz jetzt
PossibleAccessTechnology | Mögliche Mobilfunknetze
PreferredAccessTechnology | Bevorzugtes Mobilfunknetz
PossiblePreferredAccessTechnology | Mögliche bevorzugte Netze
BandCapabilitiesLTE | LTE-Frequenzbänder
BandCapabilities5GNSA | 5G-Frequenzbänder (mit LTE)
BandCapabilities5GSA | 5G-Frequenzbänder (eigenständig)

EnableTcp | TCP-Test aus dem Heimnetz
EnableUdp | UDP-Test aus dem Heimnetz
EnableUdpBidirect | UDP-Test in beide Richtungen
WANEnableTcp | TCP-Test aus dem Internet
WANEnableUdp | UDP-Test aus dem Internet
PortTcp | TCP-Port
PortUdp | UDP-Port
PortUdpBidirect | UDP-Port für beide Richtungen
ByteCount | Übertragen | | B
KbitsCurrent | Geschwindigkeit jetzt | | kbit/s
KbitsAvg | Geschwindigkeit im Schnitt | | kbit/s
PacketCount | Pakete
PPSCurrent | Pakete je Sekunde jetzt
PPSAvg | Pakete je Sekunde im Schnitt

WLANConfiguration.Enable | Funknetz eingeschaltet
SSID | WLAN-Name (SSID) | 1 bis 32 Zeichen
BSSID | Funkadresse (BSSID)
Channel | Funkkanal | 0 = automatisch
PossibleChannels | Mögliche Kanäle
AutoChannelEnabled | Kanal automatisch
Auto_ChannelEnabled | Kanal automatisch
Standard | WLAN-Standard
BeaconType | Verschlüsselung
PossibleBeaconTypes | Mögliche Verschlüsselungen
MACAddressControlEnabled | Nur bekannte Geräte zulassen
BasicEncryptionModes | Alte Verschlüsselung | Unverändert lassen
BasicAuthenticationMode | Alte Anmeldung | Unverändert lassen
KeyPassphrase | WLAN-Schlüssel | 8 bis 63 Zeichen
PreSharedKey | Berechneter Schlüssel (PSK) | Leer lassen
WEPKey0 | WEP-Schlüssel 1 (veraltet) | Leer lassen
WEPKey1 | WEP-Schlüssel 2 (veraltet) | Leer lassen
WEPKey2 | WEP-Schlüssel 3 (veraltet) | Leer lassen
WEPKey3 | WEP-Schlüssel 4 (veraltet) | Leer lassen
DefaultWEPKeyIndex | Benutzter WEP-Schlüssel (veraltet)
BeaconAdvertisementEnabled | WLAN-Name sichtbar
TotalAssociations | Verbundene Geräte
AssociatedDeviceIndex | Nummer des Geräts | Das erste hat die Nummer 0
AssociatedDeviceMACAddress | MAC-Adresse des Geräts | Zum Beispiel 3C:A6:2F:12:34:56
AssociatedDeviceIPAddress | IP-Adresse des Geräts | Zum Beispiel 192.168.178.20
AssociatedDeviceAuthState | Angemeldet
Speed | Geschwindigkeit | | Mbit/s
SpeedRX | Geschwindigkeit Empfangen | | Mbit/s
SpeedMax | Höchste Geschwindigkeit | | Mbit/s
SpeedRXMax | Höchste Geschwindigkeit Empfangen | | Mbit/s
SignalStrength | Signalstärke | | %
ChannelWidth | Kanalbreite | | MHz
WLANDeviceListPath | Adresse der Geräteliste
StickSurfEnable | Stick & Surf eingeschaltet
IPTVoptimize | Für Live-TV optimieren
NightControl | Zeitschaltung
NightTimeControlNoForcedOff | Erst abschalten, wenn niemand mehr verbunden ist
EnableHighFrequency | 5-GHz-Band eingeschaltet
FrequencyBand | Frequenzband
WLANGlobalEnable | Gesamtes WLAN eingeschaltet
TrafficMode | Datenverkehr
ManualSpeed | Geschwindigkeit selbst angeben
MaxSpeedDS | Höchste Empfangsrate
MaxSpeedUS | Höchste Senderate
APEnabled | Funknetz aktiv
APType | Art des Funknetzes
TimeoutActive | Schaltet sich selbst ab
Timeout | Abschalten nach
TimeRemain | Restzeit
NoForcedOff | Erst abschalten, wenn niemand mehr verbunden ist
UserIsolation | Trennung der Geräte untereinander
EncryptionMode | Verschlüsselung
LastChangedStamp | Zuletzt geändert
WPSMode | WPS-Verfahren
WPSStatus | WPS-Zustand
WPSEnable | WPS eingeschaltet
MLOPossible | Wi-Fi 7 mit mehreren Bändern (MLO) möglich
MLOModes | MLO-Betriebsarten
MLOList | MLO-Verbindungen
MLDMACAddress | MLO-Adresse des Geräts
APMLDMACAddress | MLO-Adresse der Box
AllowedCharsPSK | Schlüssel: erlaubte Zeichen
MinCharsPSK | Schlüssel: Mindestlänge
MaxCharsPSK | Schlüssel: Höchstlänge

HostNumberOfEntries | Bekannte Geräte
AutoWOLEnabled | Automatisch aufwecken
FriendlyName | Name | Frei wählbar
FriendlyNameIsWriteable | Name änderbar
Priority | Beim Internet bevorzugt
DeviceClass | Geräteart (erkannt)
DeviceClassUser | Geräteart (selbst gewählt)
DeviceClassUserPossibleValues | Mögliche Gerätearten
SetDeviceClassUser | Geräteart | Mögliche Werte zeigt „Regeln für Gerätenamen ansehen“
HostListPath | Adresse der Geräteliste
MeshListPath | Adresse der Mesh-Übersicht
ChangeCounter | Änderungszähler
MACAddressList | MAC-Adressen
Guest | Im Gastnetz
VPN | Über VPN verbunden
RequestClient | Dieses Gerät fragt gerade
WANAccess | Internetzugang
Disallow | Internet gesperrt
FilterProfileID | Kennung des Zeitprofils | Steht unter „Alle Zeitprofile ansehen“
FilterProfile | Zeitprofil
FilterProfileList | Zeitprofile
CurrentProfile | Aktuelles Zeitprofil
TicketID | Ticket-Code
TicketIDStatus | Ticket
TicketValid | Gültigkeit | | min
TicketTime | Zeit je Ticket | | min
TicketsInAdvance | Tickets im Voraus
AddTicketAvailable | Ticket einlösbar
TimeMax | Erlaubte Zeit | | s
TimeUsed | Verbrauchte Zeit | | s
IsTimeShared | Zeit gilt für alle Geräte zusammen
IsMeshable | Kann ins Mesh
FritzMeshConnectModes | Wege ins Mesh
HostFilterEditHide | Internetsperre nicht änderbar
TrafficPrioritizationActive | Bevorzugt bis
TrafficPrioritizationList | Verlauf der Bevorzugung
URLParameters | Anmeldung am Mesh-Gerät
MeshStatus | Mesh-Zustand
MeshConnectTimeout | Zeit für die Aufnahme ins Mesh

DHCPServerEnable | Adressen automatisch vergeben (DHCP)
DHCPServerConfigurable | DHCP einstellbar
DHCPRelay | DHCP weiterleiten
MinAddress | Erste Adresse | Zum Beispiel 192.168.178.20
MaxAddress | Letzte Adresse | Zum Beispiel 192.168.178.200
ReservedAddresses | Reservierte Adressen
IPRouters | Router-Adresse
DomainName | Name des Heimnetzes
IPAddressingType | Adressvergabe | Die Box erlaubt nur „Fest“
IPInterfaceNumberOfEntries | Anzahl der Adressen
DuplexMode | Übertragungsart
BytesSent | Gesendet | | B
BytesReceived | Empfangen | | B
PacketsSent | Gesendete Pakete
PacketsReceived | Empfangene Pakete
PacketsMulticast | Gruppenpakete (Multicast)

PhonebookID | Nummer des Telefonbuchs | Das Haupttelefonbuch hat die Nummer 0
PhonebookName | Name des Telefonbuchs
PhonebookExtraID | Zusatzkennung | Darf leer bleiben
PhonebookEntryID | Nummer des Eintrags | Der erste hat die Nummer 0
PhonebookEntryUniqueID | Eindeutige Kennung des Eintrags
PhonebookEntryData | Eintrag (XML) | Kontakt im XML-Format der FRITZ!Box
PhonebookList | Telefonbücher
PhonebookURL | Adresse des Telefonbuchs
CallListURL | Adresse der Anrufliste
OntelNumberOfEntries | Anzahl der Online-Telefonbücher
OnTel.Url | Adresse des Online-Telefonbuchs
OnTel.ServiceId | Anbieter-Kennung
OnTel.Enable | Eingeschaltet
Number | Rufnummer
DectID | Nummer des Schnurlostelefons
DectIDList | Nummern der Schnurlostelefone
HandsetName | Name des Schnurlostelefons
DeflectionId | Nummer der Rufumleitung | Die erste hat die Nummer 0
DeflectionToNumber | Umleiten an
NumberOfDeflections | Anzahl der Rufumleitungen
DeflectionList | Rufumleitungen
Outgoing | Umleiten über

VoIPAccountIndex | Nummer der Rufnummer in der Liste | Die erste hat die Nummer 0
VoIPNumber | Rufnummer
VoIPUsername | Benutzername
VoIPPassword | Kennwort
VoIPRegistrar | Server des Anbieters (Registrar)
VoIPOutboundProxy | Proxy-Server | Darf meist leer bleiben
VoIPSTUNServer | STUN-Server | Darf meist leer bleiben
VoIPAreaCode | Ortsvorwahl
VoIPCountryCode | Landesvorwahl
VoIPEnableAreaCode | Ortsvorwahl mitwählen
VoIPEnableCountryCode | Landesvorwahl mitwählen
VoIPStatus | Anmeldung
VoIPAccountList | Rufnummern
ExistingVoIPNumbers | Eingerichtete Rufnummern
MaxVoIPNumbers | Höchstens möglich
FaxT38Enable | Fax über T.38
T38FaxEnable | Fax über T.38
VoiceCoding | Sprachqualität
OKZ | Ortsvorwahl ohne 0 | Zum Beispiel 30 für Berlin
OKZPrefix | Vorsatz der Ortsvorwahl | In Deutschland 0
LKZ | Landesvorwahl ohne 00 | Deutschland: 49
LKZPrefix | Vorsatz der Landesvorwahl | Meist 00
PhoneName | Name des Telefons
PhoneNumber | Rufnummer
VoIP.Index | Nummer in der Liste
ClientIndex | Nummer des IP-Telefons | Das erste hat die Nummer 0
ClientId | Kennung des Geräts | Darf leer bleiben
ClientUsername | Benutzername des IP-Telefons
ClientPassword | Kennwort des IP-Telefons
ClientRegistrar | Server für das IP-Telefon
ClientRegistrarPort | Port des Servers
ClientList | IP-Telefone
NumberOfClients | Anzahl der IP-Telefone
NumberOfNumbers | Anzahl der Rufnummern
NumberList | Rufnummern
OutGoingNumber | Nummer für abgehende Anrufe | Leer = die erste freie Rufnummer
InComingNumbers | Reagiert auf Anrufe an | Rufnummern im XML-Format der FRITZ!Box
InternalNumber | Interne Nummer
ExternalRegistration | Anmeldung aus dem Internet erlauben | Die Box beachtet diese Angabe nicht mehr
DelayedCallNotification | Verzögert klingeln
AlarmClockEnable | Weckruf eingeschaltet
AlarmClockName | Name des Weckrufs
AlarmClockTime | Uhrzeit (HHMM)
AlarmClockWeekdays | Wochentage (leer = einmalig)
AlarmClockPhoneName | Telefon
NumberOfAlarmClocks | Anzahl der Weckrufe

TAM.Index | Nummer des Anrufbeantworters | Der erste hat die Nummer 0
TAMRunning | Anrufbeantworter in Betrieb
TAMList | Anrufbeantworter
Stick | USB-Stick für Aufnahmen
Capacity | Freie Aufnahmezeit | | min
RingSeconds | Geht ran nach | | s
PhoneNumbers | Gilt für Rufnummern | Leer = alle
MessageIndex | Nummer der Nachricht | Steht in der Nachrichtenliste
MarkedAsRead | Als gehört markiert
TAM.URL | Adresse der Nachrichtenliste
Dect.ID | Kennung des DECT-Geräts
DectListPath | Adresse der DECT-Liste

AIN | Gerätekennung (AIN) | Steht auf dem Gerät und in der Oberfläche der Box
DeviceName | Gerätename
DeviceId | Interne Nummer
ProductName | Modell
FunctionBitMask | Funktionen (Kennzahl)
FirmwareVersion | Firmware
Present | Verbindung
SwitchState | Schaltzustand
SwitchMode | Schaltart
SwitchLock | Tasten gesperrt
SwitchIsEnabled | Kann schalten
SwitchIsValid | Schaltzustand bekannt
MultimeterPower | Leistung jetzt | | W/100
MultimeterEnergy | Verbrauch bisher | | Wh
MultimeterIsEnabled | Misst den Verbrauch
MultimeterIsValid | Messwert gültig
TemperatureCelsius | Temperatur | | °C/10
TemperatureOffset | Korrektur der Temperatur | | °C/10
TemperatureIsEnabled | Misst die Temperatur
TemperatureIsValid | Temperatur gültig
HkrIsEnabled | Ist ein Thermostat
HkrIsValid | Thermostat-Werte gültig
HkrIsTemperature | Temperatur am Thermostat | | °C/10
HkrSetTemperature | Eingestellte Temperatur | | °C/10
HkrComfortTemperature | Komforttemperatur | | °C/10
HkrReduceTemperature | Spartemperatur | | °C/10
HkrSetVentilStatus | Ventil
HkrComfortVentilStatus | Ventil bei Komfort
HkrReduceVentilStatus | Ventil beim Sparen

FTPEnable | FTP im Heimnetz
FTPStatus | FTP-Zustand
FTPWANEnable | FTP aus dem Internet
FTPWANSSLOnly | Nur verschlüsselt
FTPWANPort | FTP-Port aus dem Internet
FTPWANLifetime | Offen für
SMBEnable | Netzlaufwerk (SMB)
NetworkAccessReadOnly | Nur lesen
DVBCEnabled | Live-TV eingeschaltet
StationSearchMode | Sendersuche
StationSearchStatus | Sendersuche
SearchProgress | Fortschritt | | %
UPnP.Enable | Statusmeldungen über UPnP
UPnPMediaServer | Mediaserver eingeschaltet
HostURL | Adresse des Online-Speichers
MountpointName | Name des Ordners auf der Box
AccessCount | Zugriffe bisher
AccessCountLimit | Höchstens so viele Zugriffe | 0 = unbegrenzt
Expire | Gültig für | 0 = unbegrenzt | Tage
ExpireDate | Gültig bis
IsDirectory | Ist ein Ordner
FilelinkListPath | Adresse der Liste
Filelinks.Path | Datei oder Ordner auf der Box
Filelinks.Valid | Link gültig
Filelinks.Url | Link

RemoteAccess.Enabled | Eingeschaltet
RemoteAccess.Port | Port im Internet | Zum Beispiel 443
RemoteAccess.Domain | Eigener Name im Internet | Zum Beispiel meinname.anbieter.de
RemoteAccess.Mode | Welche Adressen gemeldet werden
LetsEncryptEnabled | Zertifikat von Let's Encrypt
LetsEncryptState | Zustand des Zertifikats
ProviderName | Anbieter
ProviderList | Anbieter
UpdateURL | Update-Adresse des Anbieters | Nur bei „Benutzerdefiniert“
ServerIPv4 | Server des Anbieters (IPv4)
ServerIPv6 | Server des Anbieters (IPv6)
StatusIPv4 | Stand IPv4
StatusIPv6 | Stand IPv6
DynDNSName | MyFRITZ!-Adresse
DynDnsLabel | MyFRITZ!-Name
DeviceRegistered | Box bei MyFRITZ! angemeldet
SyncState | Abgleich mit MyFRITZ!
NumberOfServices | Anzahl der Freigaben
Scheme | Art der Adresse | Zum Beispiel https://
URLPath | Pfad hinter der Adresse | Darf leer bleiben
IPv4ForwardingWarning | Hinweis zur Freigabe

AppId | Kennung der App
AppDisplayName | Anzeigename der App
AppDeviceMac | MAC-Adresse des Handys | Darf leer bleiben
AppUsername | Benutzername der App
AppPassword | Kennwort der App
AppRight | Recht: Box einstellen
NasRight | Recht: Speicher
PhoneRight | Recht: Telefonie
HomeautoRight | Recht: Smart Home
DialRight | Recht: Wählen
ConfigRight | Recht: Einstellungen
InternetRights | Auch aus dem Internet
AppInternetRights | Auch aus dem Internet
AccessFromInternet | Zugriff kommt aus dem Internet
IPSecIdentifier | VPN-Kennung
IPSecPreSharedKey | VPN-Schlüssel
IPSecXauthUsername | VPN-Benutzername
IPSecXauthPassword | VPN-Kennwort
EventId | Kennung des Ereignisses
BoxSenderId | Absender-Kennung
ExternalIPv6Address | Öffentliche IPv6-Adresse
RemoteAccessDDNSEnabled | DynDNS eingeschaltet
RemoteAccessDDNSDomain | DynDNS-Name
MyFritzEnabled | MyFRITZ! eingeschaltet
MyFritzDynDNSName | MyFRITZ!-Adresse

ManufacturerName | Hersteller
ManufacturerOUI | Herstellerkennung
ModelName | Modell
ProductClass | Produktklasse
HardwareVersion | Hardware
SpecVersion | Version der Schnittstelle
ProvisioningCode | Einrichtungscode
DeviceInfo.UpTime | Läuft seit | | s
DeviceInfo.SoftwareVersion | FRITZ!OS
DeviceLog | Ereignisse
DeviceLogPath | Adresse des Protokolls
SecurityPort | Port (verschlüsselt)
DeviceConfig.Password | Kennwort der Sicherung | Ohne dieses Kennwort lässt sich die Sicherung nicht zurückspielen
ConfigFileUrl | Adresse der Sicherungsdatei
SessionID | Sitzungskennung
UUID | Kennung
UrlSID | Anmeldung für Links
PersistentData | Zusatzdaten
SupportDataMode | Umfang
SupportDataID | Vorgangsnummer
SupportDataStatus | Stand
SupportDataTimestamp | Zeitpunkt
SupportDataEnabled | Senden erlaubt
UserAgreed | Zugestimmt
TermsOfUsePath | Adresse der Nutzungsbedingungen
TermsOfUseVersion | Fassung der Nutzungsbedingungen
UpgradeAvailable | Update verfügbar
PasswordRequired | Kennwort nötig
PasswordUserSelectable | Kennwort frei wählbar
WarrantyDate | Garantie bis
Version | Neue Version
DownloadURL | Adresse der FRITZ!OS-Datei
InfoURL | Adresse der Update-Hinweise
UpdateState | Update-Suche
BuildType | Art der Version
AllowDowngrade | Auch ältere Version erlauben
SetupAssistantStatus | Einrichtungsassistent abgeschlossen
AutoUpdateMode | Automatische Updates
UpdateTime | Zeitpunkt des Updates
LastFwVersion | Vorherige Version
LastInfoUrl | Hinweise zur vorherigen Version
CurrentFwVersion | Jetzige Version
CGI | Übertragungsadresse
Language | Sprache
LanguageList | Mögliche Sprachen
Country | Land
CountryList | Mögliche Länder
Annex | DSL-Variante (Annex) | In Deutschland B
AnnexList | Mögliche DSL-Varianten
NTPServer1 | Erster Zeitserver | Zum Beispiel ptbtime1.ptb.de
NTPServer2 | Zweiter Zeitserver | Darf leer bleiben
CurrentLocalTime | Uhrzeit der Box
LocalTimeZone | Zeitzone
LocalTimeZoneName | Name der Zeitzone
DaylightSavingsUsed | Sommerzeit
DaylightSavingsStart | Beginn der Sommerzeit
DaylightSavingsEnd | Ende der Sommerzeit
LANConfigSecurity.Password | Neues Kennwort der FRITZ!Box
AnonymousLoginEnabled | Anmeldung ohne Kennwort
CurrentUsername | Benutzer
CurrentUserRights | Rechte
IsDefaultPasswordActive | Noch das Kennwort vom Aufkleber
UserList | Benutzer

ManagementServer.URL | Adresse des Wartungsservers
ParameterKey | Parameter-Kennung
ParameterHash | Parameter-Prüfsumme
PeriodicInformEnable | Regelmäßig melden
PeriodicInformInterval | Abstand der Meldungen | | s
PeriodicInformTime | Zeitpunkt der Meldung
ConnectionRequestURL | Adresse für Anfragen
ConnectionRequestUsername | Benutzername für Anfragen
ConnectionRequestPassword | Kennwort für Anfragen
UpgradesManaged | Anbieter verwaltet Updates
TR069Enabled | Fernwartung eingeschaltet
TR069FirmwareDownloadEnabled | Anbieter darf Updates einspielen

DefaultConnectionService | Standard-Verbindung | Technischer Name des Verbindungsdienstes
ForwardNumberOfEntries | Anzahl der Routen
ForwardingIndex | Nummer der Route | Die erste hat die Nummer 0
ForwardingMetric | Rang der Route
DestIPAddress | Zielnetz | Zum Beispiel 10.0.0.0
DestSubnetMask | Netzmaske des Ziels | Zum Beispiel 255.255.255.0
SourceIPAddress | Quelle | 0.0.0.0 = alle
SourceSubnetMask | Netzmaske der Quelle | 0.0.0.0 = alle
GatewayIPAddress | Über diesen Router
Interface | Anschluss

LinkType | Verbindungsart
LinkStatus | Verbindung
DestinationAddress | ATM-Zieladresse | Zum Beispiel PVC: 1/32
ATMEncapsulation | ATM-Kapselung
AutoConfig | Automatisch erkennen
ATMQoS | ATM-Dienstklasse
ATMPeakCellRate | ATM-Spitzenrate
ATMSustainableCellRate | ATM-Dauerrate
ATMTransmittedBlocks | Gesendete ATM-Blöcke
ATMReceivedBlocks | Empfangene ATM-Blöcke
ATMCRCErrors | ATM-Fehler
AAL5CRCErrors | AAL5-Fehler
EthernetLinkStatus | Kabelverbindung

EndpointID | Kennung der Steuerung
MTP | Übertragungsweg
UseTLS | Verschlüsselt (TLS)
MQTTControllerTopic | MQTT-Thema der Steuerung
MQTTResponseTopic | MQTT-Thema für Antworten
MQTTClientID | MQTT-Kennung
AccessRightSmarthome | Recht: Smart Home
AccessRightMesh | Recht: Mesh
AccessRightInternet | Recht: Internet
AccessRightSystem | Recht: System
AccessRightController | Recht: Steuerungen verwalten
AccessRightWiFi | Recht: WLAN
AccessRightVoIP | Recht: Telefonie
USPControllerNumberOfEntries | Anzahl der Steuerungen
USPMyFRITZEnabled | Steuerung über MyFRITZ!
"""

# Auswahlwerte und Antworten. Schlüssel: Feld (oder Dienst.Feld), "" = überall.
_VALUES: Dict[str, Dict[str, str]] = {
    "": {"up": "Verbunden", "down": "Getrennt", "connected": "Verbunden", "disconnected": "Getrennt",
         "connecting": "Verbindet gerade", "disconnecting": "Trennt gerade", "unconfigured": "Nicht eingerichtet",
         "authenticating": "Meldet sich an", "pendingdisconnect": "Trennung steht an",
         "nolink": "Kein Kabel oder Signal", "initializing": "Verbindet gerade",
         "establishinglink": "Verbindet gerade", "disabled": "Aus", "enabled": "An", "unknown": "Unbekannt",
         "error": "Fehler", "error_none": "Kein Fehler", "failed": "Fehlgeschlagen", "succeeded": "Erfolgreich",
         "undefined": "Nicht festgelegt", "valid": "Ja", "invalid": "Nein", "unavailable": "Nicht verfügbar"},
    "accesstype": {"dsl": "DSL", "ethernet": "Anderer Router oder Modem am LAN-Anschluss", "fiber": "Glasfaser",
                   "umts": "Mobilfunk", "cable": "Kabel", "lte": "Mobilfunk (LTE)", "mobile": "Mobilfunk",
                   "ip-client": "Hinter einem anderen Router (IP-Client)", "other": "Anderer"},
    "beacontype": {"none": "Keine (offen)", "basic": "WEP (veraltet, unsicher)", "wpa": "WPA (veraltet)",
                   "11i": "WPA2", "wpaand11i": "WPA + WPA2 (veraltet)", "wpa3": "WPA3", "11iandwpa3": "WPA2 + WPA3",
                   "owe": "Offen, verschlüsselt (OWE)", "owetrans": "Offen, wenn möglich verschlüsselt (OWE)"},
    "frequencyband": {"2400": "2,4 GHz", "5000": "5 GHz", "6000": "6 GHz"},
    "wlanconfiguration.status": {"up": "In Betrieb", "disabled": "Aus"},
    "channel": {"0": "Automatisch"},
    "protocol": {"tcp": "TCP", "udp": "UDP"},
    "connectiontype": {"ip_routed": "Normal (Router)", "ip_bridged": "Durchgereicht (Bridge)"},
    "connectiontrigger": {"alwayson": "Immer verbunden", "ondemand": "Nur bei Bedarf", "manual": "Von Hand"},
    "routeprotocolrx": {"off": "Aus"},
    "ipaddressingtype": {"static": "Fest", "dhcp": "Automatisch (DHCP)", "autoip": "Automatisch (AutoIP)"},
    "addresssource": {"dhcp": "Box (DHCP)", "static": "Gerät selbst (fest)"},
    "interfacetype": {"ethernet": "LAN-Kabel", "802.11": "WLAN", "homeplug": "Powerline"},
    "wanaccess": {"granted": "Erlaubt", "denied": "Gesperrt"},
    "ticketidstatus": {"marked": "Ausgegeben, noch nicht benutzt", "unmarked": "Frei", "invalid": "Ungültig oder benutzt"},
    "voicecoding": {"fixed": "Immer beste Qualität", "auto": "Automatisch", "compressed": "Immer sparsam (komprimiert)",
                    "autocompressed": "Automatisch sparsam"},
    "switchstate": {"on": "An", "off": "Aus", "toggle": "Umschalten"},
    "switchmode": {"auto": "Automatisch (Zeitschaltung)", "manual": "Von Hand"},
    "present": {"connected": "Verbunden", "disconnected": "Nicht erreichbar", "registered": "Angemeldet, nicht erreichbar"},
    "stationsearchmode": {"start": "Starten", "stop": "Abbrechen"},
    "stationsearchstatus": {"active": "Läuft", "inactive": "Läuft nicht"},
    "autoupdatemode": {"off": "Aus (veraltet)", "all": "Alle Updates einspielen", "important": "Nur wichtige Updates einspielen",
                       "notify": "Nur Bescheid geben"},
    "updatestate": {"started": "Läuft", "stopped": "Beendet", "noupdate": "Kein Update vorhanden",
                    "updateavailable": "Update vorhanden"},
    "remoteaccess.mode": {"ddns_v4": "Nur IPv4", "ddns_v6": "Nur IPv6", "ddns_both": "IPv4 und IPv6 getrennt",
                          "ddns_together": "IPv4 und IPv6 zusammen"},
    "supportdatamode": {"normal": "Nur diese Box", "mesh": "Alle Geräte im Mesh"},
    "supportdatastatus": {"ok": "Fertig", "blocked": "Gesperrt", "preparing": "Wird vorbereitet", "creating": "Wird erstellt"},
    "auth.action": {"start": "Starten", "stop": "Abbrechen"},
    "wpsmode": {"pbc": "Per Tastendruck", "stop": "Beenden", "other": "Andere"},
    "wpsstatus": {"off": "Aus", "inactive": "Bereit", "active": "Wartet auf ein Gerät", "success": "Gerät verbunden",
                  "err_common": "Fehler", "err_timeout": "Zeit abgelaufen", "err_reconfig": "Fehler beim Einrichten",
                  "err_internal": "Interner Fehler", "err_abort": "Abgebrochen"},
    "right": {"no": "Kein Zugriff", "ro": "Nur lesen", "rw": "Lesen und ändern", "undefined": "Nicht festgelegt"},
    "tam.mode": {"play_announcement": "Nur Ansage", "record_message": "Ansage und Aufnahme", "timeprofile": "Nach Zeitplan"},
    "stick": {"0": "Kein USB-Stick", "1": "Wird benutzt", "2": "Vorhanden, nicht benutzt"},
    "deflection.mode": {"eimmediately": "Sofort", "eshortdelayed": "Nach kurzer Zeit", "elongdelayed": "Nach längerer Zeit",
                        "ebusy": "Wenn besetzt", "edelayed": "Nach einer Weile", "edelayedorbusy": "Nach einer Weile oder wenn besetzt",
                        "eparallelcall": "Beide klingeln", "enosignal": "Nicht klingeln",
                        "ebellblockade": "Klingelsperre", "edirectcall": "Direktruf", "evip": "Ausnahme für bestimmte Anrufer",
                        "eoff": "Aus", "eunknown": "Unbekannt"},
    "hkrventil": {"closed": "Zu", "open": "Offen", "temp": "Nach Temperatur"},
    "mtp": {"websocket": "WebSocket", "mqtt": "MQTT"},
}
_VALUES["wanaccesstype"] = _VALUES["accesstype"]
_VALUES["possiblebeacontypes"] = _VALUES["beacontype"]
_VALUES["ontel.mode"] = _VALUES["deflection.mode"]
for _f in ("apprights", "appright", "nasright", "phoneright", "homeautoright", "dialright", "configright"):
    _VALUES[_f] = _VALUES["right"]
for _f in ("hkrsetventilstatus", "hkrcomfortventilstatus", "hkrreduceventilstatus"):
    _VALUES[_f] = _VALUES["hkrventil"]

# Bausteine für Namen, die oben fehlen (neue Funktionen eines FRITZ!OS-Updates).
_WORDS = {
    "address": "Adresse", "allowed": "erlaubte", "available": "verfügbar", "call": "Anruf", "chars": "Zeichen",
    "client": "Gerät", "config": "Einstellungen", "connection": "Verbindung", "count": "Anzahl", "country": "Land",
    "current": "aktuell", "data": "Daten", "date": "Datum", "default": "Standard", "device": "Gerät", "devices": "Geräte",
    "enable": "eingeschaltet", "enabled": "eingeschaltet", "entries": "Einträge", "entry": "Eintrag", "external": "extern",
    "guest": "Gast", "host": "Gerät", "info": "Informationen", "internal": "intern", "key": "Schlüssel", "list": "Liste",
    "max": "höchstens", "min": "mindestens", "mode": "Betriebsart", "name": "Name", "number": "Nummer", "of": "",
    "password": "Kennwort", "path": "Pfad", "phone": "Telefon", "port": "Port", "possible": "mögliche", "server": "Server",
    "service": "Dienst", "speed": "Geschwindigkeit", "state": "Zustand", "statistics": "Statistik", "status": "Status",
    "time": "Zeit", "timeout": "Zeitlimit", "type": "Art", "user": "Benutzer", "username": "Benutzername", "by": "nach",
    "value": "Wert", "version": "Version",
}
_VERBS = {"get": "ansehen", "set": "ändern", "add": "hinzufügen", "delete": "löschen", "del": "löschen", "reset": "zurücksetzen",
          "start": "starten", "stop": "beenden", "do": "ausführen", "request": "anfordern", "create": "erzeugen",
          "send": "senden", "check": "prüfen", "register": "anmelden", "update": "aktualisieren"}


def _bare(name: str) -> str:
    return re.sub(r"^X_(AVM[-_]DE_?)?", "", name or "")


def _arg(name: str) -> str:
    return _bare(re.sub(r"^New", "", name or ""))


def _split(name: str) -> List[str]:
    return re.findall(r"IPv[46]|[A-Z]+(?![a-z])|[A-Z][a-z]+|[a-z]+|\d+", name.replace("_", " ").replace("-", " "))


def _cells(line: str, n: int) -> List[str]:
    c = [x.strip() for x in line.split("|")]
    return (c + [""] * n)[:n]


def _parse_services() -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    heads: List[dict] = []
    last_head = False
    for line in _SERVICES_TEXT.splitlines():
        line = line.strip()
        if not line:
            last_head = False
            continue
        if line.startswith("## "):
            key, group, title, desc = _cells(line[3:], 4)
            svc = {"group": group, "title": title, "desc": desc, "actions": {}}
            out[key.lower()] = svc
            heads = heads + [svc] if last_head else [svc]   # zwei Köpfe hintereinander teilen die Aktionen
            last_head = True
            continue
        last_head = False
        key, title, hint, warn = _cells(line[2:] if line.startswith("* ") else line, 4)
        for svc in heads:
            svc["actions"][key.lower()] = {"title": title, "hint": hint, "warn": warn}
    return out


def _parse_fields() -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    for line in _FIELDS_TEXT.splitlines():
        if line.strip():
            key, label, hint, unit = _cells(line.strip(), 4)
            out[key.lower()] = {"label": label, "hint": hint, "unit": unit}
    return out


SERVICES = _parse_services()
FIELDS = _parse_fields()


def service_key(name: str) -> str:
    return _bare(name).lower()


def _lookup(table: Dict[str, Any], service: str, arg: str) -> Optional[Any]:
    a = _arg(arg).lower()
    return table.get(f"{service_key(service)}.{a}", table.get(a))


def field(service: str, arg: str) -> dict:
    """Bezeichnung, Hinweis und Einheit eines Feldes."""
    found = _lookup(FIELDS, service, arg)
    if found:
        return found
    bare = _arg(arg)
    m = re.match(r"^(Min|Max|Allowed)Chars(.+)$", bare) or None
    if m is None:
        m2 = re.match(r"^(.+?)(Min|Max|Allowed)Chars$", bare)
        kind, rest = (m2.group(2), m2.group(1)) if m2 else ("", "")
    else:
        kind, rest = m.group(1), m.group(2)
    if kind:
        text = {"Min": "Mindestlänge", "Max": "Höchstlänge", "Allowed": "erlaubte Zeichen"}[kind]
        known = _lookup(FIELDS, service, rest)
        return {"label": f"{known['label'] if known else rest}: {text}", "hint": "", "unit": ""}
    words = [_WORDS.get(w.lower(), w) for w in _split(bare)]
    label = " ".join(w for w in words if w)
    return {"label": label[:1].upper() + label[1:] if label else arg, "hint": "", "unit": ""}


def action(service: str, name: str) -> dict:
    """Titel, Hinweis und Warnung einer Aktion."""
    svc = SERVICES.get(service_key(service))
    bare = _bare(name).lower()
    if svc:
        # Gleicher Name mit und ohne X_AVM-DE_ (UserInterface: GetInfo): „@avm“ meint die Fassung des Herstellers.
        found = (svc["actions"].get(bare + "@avm") if name.startswith("X_AVM") else None) or svc["actions"].get(bare)
        if found:
            return found
    parts = _split(_bare(name))
    verb = _VERBS.get(parts[0].lower()) if parts else None
    words = [_WORDS.get(w.lower(), w) for w in (parts[1:] if verb else parts)]
    text = " ".join([w for w in words if w] + ([verb] if verb else []))
    return {"title": text[:1].upper() + text[1:] if text else name, "hint": "", "warn": ""}


def is_secret(arg: str) -> bool:
    a = _arg(arg).lower()
    return bool(re.search(r"(password|passphrase|presharedkey|wepkey\d)$", a)) or a in ("pin", "puk", "ipin")


def _bool_text(arg: str, value: str) -> str:
    on = str(value).lower() in ("1", "true")
    if re.search(r"^Enable|Enabled?$", _arg(arg)):
        return "Ein" if on else "Aus"
    return "Ja" if on else "Nein"


def value_text(service: str, arg: str, value: str) -> str:
    """Wert in Worten; unbekannte Werte bleiben, wie sie sind."""
    v = _bare(str(value)).strip().lower()
    own = _lookup(_VALUES, service, arg) or {}
    if v in own:
        return own[v]
    # Allgemeine Wörter nur bei Zuständen übersetzen, nie in Namen, Adressen oder Kennwörtern.
    general = own or re.search(r"(status|state|valid|error|successful|present|type|isenabled)$", _arg(arg), re.I)
    return (_VALUES[""].get(v) if general else None) or str(value)


# Felder, die einen Eintrag auswählen - ihr Wert kommt nie aus der Box.
_KEYS = re.compile(r"(index|^id|dectid|deflectionid|phonebookid|entryid|uniqueid|clientid|^ain|macaddress|ipaddress|"
                   r"ipv4address|ticketid|profileid)$")


def _prefill(act: dict, actions: List[dict]) -> Optional[dict]:
    """Welche lesende Aktion den jetzigen Stand für das Formular liefert.

    ``needs``: Felder, die dafür erst ausgefüllt sein müssen (Nummer, MAC …).
    """
    if act["readonly"] or not re.match(r"^(Dial)?Set", _bare(act["name"])):
        return None
    mine = {_arg(a["name"]).lower(): a["name"] for a in act["in"]}
    best, best_rank = None, None
    for r in actions:
        # GetConfigFile erzeugt eine neue Sicherung - kein „jetziger Stand“.
        if not r["readonly"] or _bare(r["name"]) == "GetConfigFile":
            continue
        needs = [_arg(a["name"]).lower() for a in r["in"]]
        if any(n not in mine for n in needs):
            continue
        outs = {_arg(a["name"]).lower() for a in r.get("out") or []}
        fill = [k for k in mine if k in outs and k not in needs]
        # Bleibt ein Auswahlfeld offen, gehört die Antwort zu etwas anderem (z. B. Name der Box statt des Geräts).
        if not fill or any(_KEYS.search(k) and k not in outs and k not in needs for k in mine):
            continue
        same = _bare(r["name"]).lower() == re.sub(r"^(dial)?set", r"\1get", _bare(act["name"]).lower())
        rank = (len(fill), same, r["name"] == "GetInfo", -len(outs))
        if best_rank is None or rank > best_rank:
            best_rank = rank
            best = {"action": r["name"], "needs": [mine[n] for n in needs], "fields": [mine[k] for k in fill]}
    return best


def _range_hint(arg: dict) -> str:
    rng = arg.get("range") or {}
    lo, hi = rng.get("minimum", ""), rng.get("maximum", "")
    return f"{lo} bis {hi}" if lo and hi else ""


def _describe_arg(service: str, arg: dict) -> dict:
    f = field(service, arg["name"])
    unit = f["unit"]
    out = {**arg, "label": f["label"], "hint": f["hint"] or _range_hint(arg), "secret": is_secret(arg["name"]),
           # Eingaben schickt die Box so, wie sie sind: nur echte Einheiten zeigen, keine umgerechneten.
           "unit": {"s": "Sekunden", "min": "Minuten", "B": "Byte"}.get(unit, "" if "/1" in unit else unit)}
    if arg.get("allowed"):
        out["options"] = [{"value": v, "label": value_text(service, arg["name"], v) or "(leer)"} for v in arg["allowed"]]
    elif arg.get("type") == "boolean":
        out["options"] = [{"value": v, "label": _bool_text(arg["name"], v)} for v in ("1", "0")]
    return out


def annotate(catalog: List[dict], wlans: Optional[List[dict]] = None) -> List[dict]:
    """Den Katalog der Box um verständliche Texte ergänzen, nach Gruppen sortiert.

    Alle technischen Angaben bleiben erhalten (ältere Apps nutzen nur sie).
    """
    order = {k: i for i, (k, _) in enumerate(GROUPS)}
    titles = dict(GROUPS)
    rank = {k: i for i, k in enumerate(SERVICES)}
    nets = {str(w.get("index")): w for w in wlans or []}
    out = []
    for s in catalog:
        known = SERVICES.get(service_key(s["name"]))
        group = known["group"] if known else "expert"
        title = known["title"] if known else " ".join(_split(_bare(s["name"]))) or s["name"]
        if service_key(s["name"]) == "wlanconfiguration":
            net = nets.get(str(s["version"])) or {}
            band = _VALUES["frequencyband"].get(str(net.get("band") or ""), "")
            title = f"WLAN {s['version']}" + (f" – {net['ssid']}" if net.get("ssid") else "") + (f" ({band})" if band else "")
        elif known and str(s["version"]) not in ("", "1"):
            title += f" ({s['version']})"
        actions = []
        for a in s["actions"]:
            t = action(s["name"], a["name"])
            fill = _prefill(a, s["actions"])
            args = [_describe_arg(s["name"], x) for x in a["in"]]
            for x in args:   # Kennwörter gibt die Box nicht heraus: leer gelassen würden sie überschrieben
                if fill and x["secret"] and x["name"] not in fill["fields"] and not x["hint"]:
                    x["hint"] = "Zeigt die Box nicht an – bitte neu eingeben"
            actions.append({**a, "title": t["title"], "hint": t["hint"], "warn": "" if a["readonly"] else t["warn"],
                            "in": args,
                            "out": [{**x, "label": field(s["name"], x["name"])["label"]} for x in a.get("out") or []],
                            "prefill": fill})
        # Reihenfolge wie in der Tabelle (Wichtiges zuerst), Unbekanntes und Veraltetes ans Ende.
        pos = {t["title"]: i for i, t in enumerate(known["actions"].values())} if known else {}
        actions.sort(key=lambda a: (not a["readonly"], "veraltet" in a["title"] or "Fassung)" in a["title"],
                                    pos.get(a["title"], 999), a["title"].lower()))
        out.append({**s, "title": title, "desc": known["desc"] if known else "", "group": group,
                    "group_title": titles[group], "actions": actions})
    out.sort(key=lambda s: (order[s["group"]], rank.get(service_key(s["name"]), 999), s["name"].lower(), str(s["version"])))
    return out


def _de(num: float, digits: int) -> str:
    text = f"{num:,.{digits}f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text.replace(",", " ").replace(".", ",").replace(" ", ".")


def _scaled(num: float, unit: str, base: float, names: List[str]) -> str:
    i = 0
    while abs(num) >= base and i < len(names) - 1:
        num /= base
        i += 1
    return f"{_de(num, 1 if i else 0)} {names[i]}{unit}"


def _duration(sec: int) -> str:
    d, rest = divmod(sec, 86400)
    h, rest = divmod(rest, 3600)
    m, s = divmod(rest, 60)
    parts = [(d, "Tag" if d == 1 else "Tage"), (h, "Std."), (m, "Min."), (s, "Sek.")]
    shown = [f"{n} {t}" for n, t in parts if n][:2]
    return " ".join(shown) or "0 Sek."


def format_value(service: str, arg: str, value: str, type_: str = "string") -> str:
    """Antwort der Box lesbar: Ja/Nein, Einheiten, Dauer, bekannte Werte in Worten."""
    raw = str(value if value is not None else "")
    if raw == "":
        return "–"
    if type_ == "boolean" and raw.lower() in ("0", "1", "true", "false"):
        return _bool_text(arg, raw)
    unit = field(service, arg)["unit"]
    if unit and re.fullmatch(r"-?\d+", raw):
        n = int(raw)
        if unit == "s":
            return _duration(n) if n >= 0 else raw
        if unit == "B":
            return _scaled(n, "", 1024, ["Byte", "KB", "MB", "GB", "TB"])
        if unit == "B/s":
            return _scaled(n * 8, "bit/s", 1000, ["", "k", "M", "G"])
        if unit in ("bit/s", "kbit/s"):
            return _scaled(n * (1000 if unit == "kbit/s" else 1), "bit/s", 1000, ["", "k", "M", "G"])
        m = re.fullmatch(r"(.+)/(10+)", unit)
        if m:
            return f"{_de(n / int(m.group(2)), 3)} {m.group(1)}"
        return f"{_de(n, 0)} {unit}"
    key = _arg(arg).lower()
    if key == "possiblebeacontypes":
        return ", ".join(value_text(service, arg, v) for v in raw.split(",") if v.strip())
    if re.fullmatch(r"\d+", raw) and key not in ("channel", "frequencyband", "stick"):
        return raw
    return value_text(service, arg, raw)


def describe_result(service: str, act: dict, result: Dict[str, str]) -> List[dict]:
    """Antwort der Box als Zeilen mit Bezeichnung und lesbarem Wert."""
    types = {a["name"]: a.get("type", "string") for a in act.get("out") or []}
    return [{"name": k, "label": field(service, k)["label"], "value": v,
             "text": format_value(service, k, v, types.get(k, "string"))} for k, v in result.items()]
