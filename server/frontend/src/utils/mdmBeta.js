// ==============================================================================
// Name:        Phydran6
// Kontakt:     Phydran6
// Version:     2027.01.01.22.50.00
// Changelog:   docs/changelog/frontend.md
// Beschreibung: RIMPERIO - ab wann MDM RIMPERIO als fertig gilt
// ==============================================================================

/** Bis 2.0.0 ist die App eine Beta (docs/changelog/README.md#hauptversion). Dieselbe Grenze hat sie selbst: BuildInfo.beta. */
export const isBeta = (version) => /^[01]\./.test(version || '')
