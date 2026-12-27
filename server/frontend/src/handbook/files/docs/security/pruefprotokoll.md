# Prüfprotokoll

Wöchentliche Prüfung des Repositorys auf Sicherheit, Integrität, Stabilität, Datenschutz und Performance.
Neuester Eintrag oben, höchstens zwölf Einträge.

← [Alle Dokumente](../README.md)

## 2026-12-27

- **Geprüft:** Anmeldung (Passwort, zweiter Faktor, Passkey, LDAP, Single Sign-on), Sitzungen und Tickets, Zugangsschlüssel der
  Agents, Trennung der Mandanten, Wege ohne Anmeldung, Webhooks, Selbst-Update und Rückfall.
- **Scanner:** Abhängigkeiten (Python, npm, Go), Zugangsdaten in der ganzen Git-Historie, statische Analyse des Backends,
  Dependabot-Alarme, Rechte der Workflows. Container-Images: nur der Trivy-Bericht der CI, nicht gesondert ausgewertet.
- **Behoben:** Obergrenze für Anfragen (#166), Update-Sicherungen auf dem Host nur für root (#167).
- **Nächster Bereich:** Host-Helfer (`agent/internal/hostd`) und Befehle an Agents, dazu die Container-Images.
