# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.28.20.22.00
# Beschreibung: RIMPERIO - SQLAlchemy Models
# ==============================================================================

from datetime import datetime
from sqlalchemy import BigInteger, Column, Integer, String, Text, Boolean, Date, DateTime, ForeignKey, Index, JSON, Float, UniqueConstraint, func
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import defer, relationship
from .database import Base


class Tenant(Base):
    """Ein Mandant (Kunde). Nur in Gebrauch, wenn die Mandantenfaehigkeit an ist.

    Was einem Mandanten gehoert, traegt dessen ``tenant_id``: Benutzer, Geraete,
    Zugangsschluessel, Proxmox-Hosts, SNMP-Geraete, Meldungen. Logs, Messwerte,
    Befehle und Updates haengen am Geraet und gehoeren damit automatisch dazu.
    ``tenant_id`` leer heisst: Betreiber (sieht alles) bzw. bei Skripten,
    Checks, Richtlinien und Vorlagen "gilt fuer alle Mandanten".
    """
    __tablename__ = "tenants"
    id = Column(Integer, primary_key=True)
    slug = Column(String(64), unique=True, nullable=False)       # kurz, fuer Adressen/Skripte
    name = Column(String(200), nullable=False)
    is_active = Column(Boolean, default=True, nullable=False)
    contact_name = Column(String(200), default="")
    contact_email = Column(String(200), default="")
    note = Column(Text, default="")
    # Meldungen dieses Mandanten zusaetzlich an diese Adressen (komma-getrennt)
    alert_emails = Column(Text, default="")
    # Installer, die „Agent hinzufuegen“ fuer diesen Mandanten anbietet, mit
    # Standort und sudo-Stufe (app/installers.py). Leer = alle, Standard.
    installers = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


TENANT_TABLES = [Tenant.__table__]

class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    username = Column(String(50), unique=True, nullable=False)
    email = Column(String(100))
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), default="user")
    is_active = Column(Boolean, default=True)
    # Woher das Konto kommt: "local" (Passwort in dieser Datenbank) oder "ldap"
    # (Anmeldung gegen das Verzeichnis, lokaler Hash ist unbrauchbar).
    auth_source = Column(String(20), default="local", nullable=False)
    # Startpasswort: einmal damit anmelden, dann muss ein eigenes her. Bis dahin
    # laesst die API nur Passwort aendern, /me und Abmelden durch.
    must_change_password = Column(Boolean, default=False, nullable=False, server_default="false")
    # Gast (app/guests.py): Rechte stehen in guest_access, nie hier. tenant_id
    # und role gelten fuer ihn nur je Anfrage (auth.apply_tenant_scope).
    is_guest = Column(Boolean, default=False, nullable=False, server_default="false")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    # MFA / TOTP
    mfa_enabled = Column(Boolean, default=False, nullable=False)
    mfa_secret = Column(String(64), nullable=True)                # Base32, erst nach erfolgreichem Verify gesetzt
    mfa_failed_count = Column(Integer, default=0, nullable=False)
    mfa_locked_until = Column(DateTime, nullable=True)
    app_login_tokens = relationship("AppLoginToken", back_populates="user", passive_deletes=True)
    mfa_backup_codes = relationship("MFABackupCode", back_populates="user", passive_deletes=True)
    webauthn_credentials = relationship("WebAuthnCredential", back_populates="user", passive_deletes=True)


class GuestAccess(Base):
    """Recht eines Gasts: Rolle in einem Mandanten; ohne Mandant = in allen."""
    __tablename__ = "guest_access"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    # CASCADE, nie SET NULL: aus dem Recht fuer einen geloeschten Mandanten
    # wuerde sonst ein Recht fuer alle.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    role = Column(String(20), default="user", nullable=False)


class GuestInvite(Base):
    """Link zum Passwort-Setzen (nur der Abdruck). Je Gast gilt hoechstens einer."""
    __tablename__ = "guest_invites"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True)
    token_hash = Column(String(64), nullable=False, unique=True)
    created_by = Column(String(50), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    expires_at = Column(DateTime, nullable=False)
    accepted_at = Column(DateTime, nullable=True)


GUEST_TABLES = [GuestAccess.__table__, GuestInvite.__table__]


class WebAuthnCredential(Base):
    """Ein registrierter Passkey (Sicherheitsschlüssel, Windows Hello, Face ID …).

    credential_id und public_key sind base64url-Text: so lassen sie sich ohne
    Sonderbehandlung speichern und mit dem vergleichen, was der Browser schickt.
    sign_count wächst bei jeder Nutzung und entlarvt geklonte Schlüssel.
    """
    __tablename__ = "webauthn_credentials"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    credential_id = Column(String(512), unique=True, nullable=False)
    public_key = Column(Text, nullable=False)
    sign_count = Column(Integer, default=0, nullable=False)
    name = Column(String(100))
    transports = Column(String(255))
    created_at = Column(DateTime, default=datetime.utcnow)
    last_used_at = Column(DateTime, nullable=True)
    user = relationship("User", back_populates="webauthn_credentials")


class MFABackupCode(Base):
    """Einmal-Backup-Code für TOTP-Recovery. code_hash = bcrypt."""
    __tablename__ = "mfa_backup_codes"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    code_hash = Column(String(255), nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    user = relationship("User", back_populates="mfa_backup_codes")

class Agent(Base):
    __tablename__ = "agents"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    hostname = Column(String(255), nullable=False)
    ip_address = Column(String(45))
    mac_address = Column(String(17))
    device_type = Column(String(50), default="unknown")
    last_seen = Column(DateTime, default=datetime.utcnow)
    first_seen = Column(DateTime, default=datetime.utcnow)
    extra_data = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Retention-Policy pro Gerät (NULL = kein Limit)
    retention_max_logs = Column(Integer, nullable=True)
    retention_days = Column(Integer, nullable=True)
    logs = relationship("Log", back_populates="agent", passive_deletes=True)

    # --- RMM: nur gefüllt, wenn auf dem Gerät der RIMPERIO-Agent läuft ---------
    # Ein Gerät ist eine Zeile — egal ob es Logs schickt, den RMM-Agent trägt
    # oder beides. Die Spalten kommen per ALTER TABLE dazu (siehe rmm.py).
    agent_uid = Column(String(64), unique=True, nullable=True)      # öffentliche RMM-Kennung
    rmm_token_hash = Column(String(64), nullable=True)              # SHA-256 des Agent-Tokens
    site = Column(String(128), nullable=True)
    description = Column(String(255), nullable=True)
    os = Column(String(128), nullable=True)
    platform = Column(String(32), nullable=True)                    # windows | linux | darwin
    arch = Column(String(32), nullable=True)
    agent_version = Column(String(64), nullable=True)
    public_ip = Column(String(64), nullable=True)
    enrolled_at = Column(DateTime, nullable=True)
    rmm_last_seen = Column(DateTime, nullable=True)                 # letzter Check-in
    boot_time = Column(DateTime, nullable=True)
    last_cpu = Column(Float, nullable=True)
    last_mem = Column(Float, nullable=True)
    last_disk = Column(Float, nullable=True)
    inventory = Column(JSON, nullable=True)
    # --- Patchmanagement (Spalten per ALTER TABLE in patchmgmt.py) -------------
    patch_scan_queued_at = Column(DateTime, nullable=True)         # letzte Patch-Suche eingereiht
    maintenance_until = Column(DateTime, nullable=True)            # Wartung: kein Offline-Alarm
    # --- Ausschalten statt Ausfall (app/rmm.py, Spalten per ALTER TABLE) --------
    goodbye_at = Column(DateTime, nullable=True)                   # letzte Abmeldung des Agents
    goodbye_reason = Column(String(16), nullable=True)             # shutdown | sleep | stop
    offline_alert = Column(String(16), nullable=True)              # auto | server | workstation | never
    docker_inventory = Column(JSON, nullable=True)                 # letzter Docker-Scan
    docker_scanned_at = Column(DateTime, nullable=True)
    # --- RAID (app/raid.py, Spalten per ALTER TABLE in rmm.py) -----------------
    raid = Column(JSON, nullable=True)                             # letzter Bericht + bekannte Verbünde
    raid_at = Column(DateTime, nullable=True)
    # --- Hardware-Zustand (app/hwhealth.py): SMART, RAM, Treiber, Abstürze ------
    hwhealth = Column(JSON, nullable=True)
    hwhealth_at = Column(DateTime, nullable=True)
    # --- Schwachstellen (app/vulns.py): CVEs, Konfiguration, Support-Ende -------
    vulns = Column(JSON, nullable=True)
    vulns_at = Column(DateTime, nullable=True)

class Log(Base):
    __tablename__ = "logs"
    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="SET NULL"))
    hostname = Column(String(255))
    ip_address = Column(String(45))
    timestamp = Column(DateTime, default=datetime.utcnow)
    facility = Column(Integer)
    level = Column(String(20))
    source = Column(String(100))
    message = Column(Text)
    # Die Zeile, wie sie ankam - nur gespeichert, wenn sie anders aussah als
    # `message` (Syslog mit seinem Kopf). Agents liefern den reinen Text; der
    # stand frueher doppelt in der Datenbank. Gelesen wird ueber `raw_message`.
    raw_stored = Column("raw_message", Text)
    extra_data = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)
    # Duplikat-Erkennung beim HTTPS-Ingest (SHA256 aus Host/Zeit/Ereignis/Text).
    # NULL = keine Pruefung (z.B. Syslog), Unique-Index greift nur auf NOT NULL.
    dedup_key = Column(String(64), nullable=True)
    agent = relationship("Agent", back_populates="logs")

    @hybrid_property
    def raw_message(self):
        """Die Originalzeile - ist keine eigene gespeichert, der Text selbst."""
        return self.raw_stored if self.raw_stored is not None else self.message

    @raw_message.inplace.setter
    def _set_raw_message(self, value):
        self.raw_stored = value

    @raw_message.inplace.expression
    @classmethod
    def _raw_message_sql(cls):
        return func.coalesce(cls.raw_stored, cls.message).label("raw_message")

class Webhook(Base):
    __tablename__ = "webhooks"
    id = Column(Integer, primary_key=True)
    name = Column(String(100), nullable=False)
    token = Column(String(64), unique=True, nullable=False)
    description = Column(Text)
    filters = Column(JSON, default=dict)
    max_results = Column(Integer, default=100)
    include_raw = Column(Boolean, default=False)
    is_active = Column(Boolean, default=True)
    call_count = Column(Integer, default=0)
    last_called_at = Column(DateTime)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class AgentToken(Base):
    """Ein Zugangsschluessel fuer die Maschinen-Schnittstelle.

    Drei Arten, und die Art entscheidet, was der Schluessel darf (siehe
    app/tokens.py):

    * ``global``  - der Generalschluessel des Administrators. Darf alles:
                    anmelden, liefern, abmelden. Genau einer davon, und er
                    liegt nur als Pruefsumme in der Datenbank.
    * ``agent``   - gehoert genau einem Geraet. Darf nur fuer dieses Geraet
                    liefern und sich selbst abmelden. Wird beim Anmelden
                    erzeugt und beim Deinstallieren wieder entwertet.
    * ``enroll``  - eine Einladung: kurzlebig, zaehlbar, darf ausschliesslich
                    einen Geraete-Schluessel anfordern. Damit muss der
                    Generalschluessel nicht mehr auf jeden Rechner kopiert
                    werden.

    ``token`` (Klartext) gibt es nur noch fuer Schluessel aus der Zeit vor
    dieser Fassung. Neue Schluessel werden *nie* im Klartext gespeichert -
    sie werden einmal angezeigt und danach nur noch als ``token_hash``
    (SHA-256) wiedererkannt.
    """
    __tablename__ = "agent_tokens"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(100), nullable=False)
    # Altbestand: Klartext. Neue Schluessel lassen die Spalte leer.
    token = Column(String(64), unique=True, nullable=True)
    token_hash = Column(String(64), unique=True, nullable=True)
    # Die ersten Zeichen, damit man einen Schluessel in der Liste wiedererkennt.
    prefix = Column(String(24))
    kind = Column(String(20), default="agent", nullable=False)
    device_type = Column(String(50))
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), nullable=True)
    # Nur fuer 'enroll': wie oft die Einladung noch gilt.
    max_uses = Column(Integer, nullable=True)
    use_count = Column(Integer, default=0, nullable=False)
    # Absenderbeschraenkung, z.B. "10.0.0.0/8,192.168.1.5/32". Leer = ueberall.
    allowed_cidrs = Column(Text, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    last_used_at = Column(DateTime, nullable=True)
    last_used_ip = Column(String(45), nullable=True)
    created_by = Column(String(50), nullable=True)
    note = Column(Text, nullable=True)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SystemEvent(Base):
    """Was RIMPERIO selbst getan hat - das Systemtagebuch.

    Der Grundsatz dahinter: es darf auf diesem Server nichts passieren, das
    hinterher niemand mehr nachvollziehen kann. Jeder Eingriff (Update,
    Sicherung, Aufraeumen, Terminal, Anmeldung, Container) schreibt hier eine
    Zeile - getrennt von den Logs der ueberwachten Geraete, damit ein
    Aufraeumlauf die eigene Spur nicht mitloescht.
    """
    __tablename__ = "system_events"
    id = Column(Integer, primary_key=True)
    at = Column(DateTime, default=datetime.utcnow, nullable=False)
    # 'update', 'backup', 'retention', 'auth', 'shell', 'container', 'settings' ...
    category = Column(String(40), nullable=False)
    # 'debug' | 'info' | 'notice' | 'warning' | 'error' | 'critical'
    level = Column(String(20), default="info", nullable=False)
    # Kurzer Maschinenname des Vorgangs, z.B. 'update.apply.started'
    event = Column(String(80), nullable=False)
    # Ein Satz in Klartext - das, was in der Oberflaeche steht.
    message = Column(Text, nullable=False)
    actor = Column(String(100))              # wer: Benutzername, 'system', Token-Name
    source_ip = Column(String(45))
    target = Column(String(200))             # worauf: Container, Sicherung, Geraet ...
    ok = Column(Boolean, default=True, nullable=False)
    duration_ms = Column(Integer, nullable=True)
    detail = Column(JSON, default=dict)      # alles Weitere, maschinenlesbar

class Setting(Base):
    __tablename__ = "settings"
    id = Column(Integer, primary_key=True)
    key = Column(String(100), unique=True, nullable=False)
    value = Column(JSON, nullable=False)
    description = Column(Text)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class AppLoginToken(Base):
    """Kurzlebiger Einmal-Token für die App-Authentifizierung via QR-Code."""
    __tablename__ = "app_login_tokens"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token = Column(String(64), unique=True, nullable=False)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    user = relationship("User", back_populates="app_login_tokens")


class DiscoveredDevice(Base):
    """Ein System, das die Netzwerksuche gefunden hat (app/discovery.py).

    Bewusst getrennt von `Agent`: ein Agent *liefert* Logs, ein gefundenes
    System *existiert* nur. Ob beides dasselbe Geraet ist, wird beim Lesen
    ueber MAC, IP und Hostname entschieden.
    """
    __tablename__ = "discovered_devices"
    id = Column(Integer, primary_key=True)
    ip_address = Column(String(45), unique=True, nullable=False)
    mac_address = Column(String(17))
    hostname = Column(String(255))
    kind = Column(String(30), default="unknown", nullable=False)   # linux, windows, network, ...
    os_guess = Column(String(120))
    open_ports = Column(JSON, default=list)
    network = Column(String(100))           # in welchem Bereich gefunden
    same_subnet = Column(Boolean)           # im selben Subnetz wie der Server
    ignored = Column(Boolean, default=False, nullable=False)
    note = Column(Text)
    details = Column(JSON, default=dict)    # SSH-Kennung, SNMP, wie gefunden
    first_seen = Column(DateTime, default=datetime.utcnow)
    last_seen = Column(DateTime, default=datetime.utcnow)


# ==============================================================================
# RMM — Fernwartung über den RIMPERIO-Agent
# ==============================================================================
# Alle Tabellen hängen an agents.id. Angelegt werden sie beim Start (rmm.py),
# damit auch bestehende Installationen sie ohne Handarbeit bekommen.

class Telemetry(Base):
    """Messwerte je Check-in (CPU, RAM, Platten, Top-Prozesse)."""
    __tablename__ = "telemetry"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), index=True, nullable=False)
    ts = Column(DateTime, default=datetime.utcnow, index=True)
    cpu_percent = Column(Float, default=0.0)
    mem_percent = Column(Float, default=0.0)
    mem_used_mb = Column(Float, default=0.0)
    mem_total_mb = Column(Float, default=0.0)
    uptime_seconds = Column(Integer, default=0)
    disk = Column(JSON, nullable=True)
    top_procs = Column(JSON, nullable=True)


class Command(Base):
    """Ein Auftrag an den Agent: Shell-Befehl oder eingebaute Aktion
    (patch_scan | patch_apply | software_inventory).
    pending → der Agent holt ihn ab → running → done | error | timeout"""
    __tablename__ = "commands"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), index=True, nullable=False)
    shell = Column(String(16), default="powershell")
    command = Column(Text, nullable=False)
    timeout = Column(Integer, default=300)
    kind = Column(String(24), default="shell")
    source = Column(String(128), default="")          # z. B. Skriptname
    status = Column(String(16), default="pending", index=True)
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    picked_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    exit_code = Column(Integer, nullable=True)
    stdout = Column(Text, nullable=True)
    stderr = Column(Text, nullable=True)


class RmmAlert(Base):
    """Ein Zustand, der Aufmerksamkeit braucht (offline, Schwelle, Check, RAID).

    `active`: der Zustand besteht noch. Er endet von selbst (Entwarnung) oder
    wenn jemand den Alarm schließt. Quittieren (`acknowledged_at`) heißt
    „gesehen, wird erledigt“: Der Alarm bleibt sichtbar, bis der Zustand weg
    ist, erinnert aber nicht mehr. Wird es schlimmer (höhere Schwere), ist die
    Quittung hinfällig und es wird neu gemeldet."""
    __tablename__ = "rmm_alerts"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), index=True, nullable=True)
    kind = Column(String(128), nullable=False)         # offline | cpu | mem | disk | check:<id> | raid:<quelle>:<name>
    severity = Column(String(16), default="warning")   # info | warning | critical
    message = Column(String(512), nullable=False)
    subject = Column(String(255), nullable=True)       # z. B. SNMP-Gerät, wenn kein Agent dahintersteht
    active = Column(Boolean, default=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    resolved_at = Column(DateTime, nullable=True)
    # Quittieren (Spalten per ALTER TABLE in rmm.py)
    acknowledged_at = Column(DateTime, nullable=True)
    acknowledged_by = Column(String(128), nullable=True)
    ack_note = Column(String(512), nullable=True)
    updated_at = Column(DateTime, nullable=True)       # letzte Änderung von Text/Schwere
    notified_at = Column(DateTime, nullable=True)      # zuletzt gemeldet (für Erinnerungen)
    resolved_by = Column(String(128), nullable=True)   # wer ihn von Hand geschlossen hat
    detail = Column(JSON, nullable=True)               # Zusatzangaben (z. B. RAID-Verbund)


class Script(Base):
    """Wiederverwendbares Skript. Ein Lauf erzeugt daraus einen Command."""
    __tablename__ = "scripts"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False, index=True)
    description = Column(String(512), default="")
    shell = Column(String(16), default="powershell")
    body = Column(Text, nullable=False)
    default_timeout = Column(Integer, default=300)
    platform = Column(String(16), default="any")      # windows | linux | any
    category = Column(String(64), default="Allgemein")
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Check(Base):
    """Wiederkehrende Prüfung, die der Agent selbst ausführt.
    Gilt global, je Standort oder für ein einzelnes Gerät."""
    __tablename__ = "checks"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    type = Column(String(24), nullable=False)          # cpu | mem | disk | service | port | ping | script
    params = Column(JSON, default=dict)
    interval_sec = Column(Integer, default=300)
    scope_type = Column(String(16), default="global")  # global | site | agent
    scope_value = Column(String(128), default="")
    severity = Column(String(16), default="warning")
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class CheckResult(Base):
    """Letztes Ergebnis einer Prüfung je Gerät (wird überschrieben, nicht angehäuft)."""
    __tablename__ = "check_results"
    __table_args__ = (UniqueConstraint("check_id", "agent_id", name="uq_check_agent"),)
    id = Column(Integer, primary_key=True)
    check_id = Column(Integer, ForeignKey("checks.id", ondelete="CASCADE"), index=True, nullable=False)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), index=True, nullable=False)
    status = Column(String(16), default="unknown")     # pass | fail | unknown
    value = Column(String(255), default="")
    output = Column(Text, nullable=True)
    ts = Column(DateTime, default=datetime.utcnow)


class PatchReport(Base):
    """Letzter Patch-Stand eines Geräts."""
    __tablename__ = "patch_reports"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), unique=True, index=True, nullable=False)
    updates = Column(JSON, default=list)               # [{id, title, severity, kb, size}]
    count = Column(Integer, default=0)
    scanned_at = Column(DateTime, nullable=True)
    last_apply_at = Column(DateTime, nullable=True)
    last_apply_output = Column(Text, nullable=True)


RMM_TABLES = [Telemetry.__table__, Command.__table__, RmmAlert.__table__, Script.__table__,
              Check.__table__, CheckResult.__table__, PatchReport.__table__]


# ==============================================================================
# Patchmanagement — Richtlinien, Updates, Läufe (app/patchmgmt.py)
# ==============================================================================
# Ein Update ist eine Zeile je Gerät und Kennung. Es wandert durch Zustände:
#   new → (eingestuft) auto | needs_approval | ignored | deferred
#       → approved | rejected → installing → installed | failed
# Ein Lauf (PatchRun) bündelt, was in einem Wartungsfenster auf einem Gerät
# installiert wird: Sicherung (Proxmox) → vorher/nachher → Prüfung → Aufräumen.

class PatchPolicy(Base):
    """Wie, wann und mit welcher Freigabe auf einer Gruppe von Geräten gepatcht wird."""
    __tablename__ = "patch_policies"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    description = Column(String(512), default="")
    enabled = Column(Boolean, default=True)
    priority = Column(Integer, default=100)            # kleiner = gewinnt bei gleichem Geltungsbereich
    scope_type = Column(String(16), default="global")  # global | site | agent
    scope_value = Column(String(128), default="")
    settings = Column(JSON, default=dict)               # siehe patchmgmt.DEFAULT_POLICY
    builtin = Column(Boolean, default=False)            # die Standardrichtlinie
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class PatchItem(Base):
    """Ein verfügbares Update auf einem Gerät (Betriebssystem oder Container)."""
    __tablename__ = "patch_items"
    __table_args__ = (UniqueConstraint("agent_id", "kind", "key", name="uq_patch_item"),)
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), index=True, nullable=False)
    kind = Column(String(16), nullable=False)           # os | docker
    key = Column(String(255), nullable=False)           # Update-ID, Paketname oder Containername
    title = Column(String(512), default="")
    platform = Column(String(16), default="")           # windows | linux | docker
    category = Column(String(64), default="")
    severity = Column(String(32), default="")
    kb = Column(String(128), default="")
    version_from = Column(String(128), default="")
    version_to = Column(String(128), default="")
    security = Column(Boolean, default=False)
    reboot = Column(Boolean, default=False)
    urgent = Column(Boolean, default=False)             # behebt eine aktiv ausgenutzte Lücke (CISA KEV)
    # Einstufung (Spalten per ALTER TABLE in patchmgmt.py):
    # tier    = normal | important | critical  - wie viel Mensch es braucht
    # urgency = immediate | soon | low         - wie schnell es drauf muss
    tier = Column(String(16), default="")
    urgency = Column(String(16), default="")
    data = Column(JSON, default=dict)                   # alles, was der Agent meldet
    status = Column(String(24), default="new", index=True)
    rule = Column(String(255), default="")              # welche Regel entschieden hat
    reason = Column(String(1024), default="")           # warum (Klartext)
    ai = Column(JSON, nullable=True)                    # KI-Einschätzung
    advisories = Column(JSON, default=list)             # passende Meldungen aus den Quellen
    decided_by = Column(String(64), default="")
    decided_at = Column(DateTime, nullable=True)
    not_before = Column(DateTime, nullable=True)        # Rückstellung: frühestens dann
    first_seen = Column(DateTime, default=datetime.utcnow)
    last_seen = Column(DateTime, default=datetime.utcnow)
    installed_at = Column(DateTime, nullable=True)
    run_id = Column(Integer, nullable=True, index=True)
    error = Column(Text, nullable=True)


class PatchRun(Base):
    """Ein Patch-Lauf auf einem Gerät — mit Sicherung, Prüfung und Aufräumen."""
    __tablename__ = "patch_runs"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), index=True, nullable=False)
    policy_id = Column(Integer, nullable=True)
    trigger = Column(String(32), default="schedule")    # schedule | urgent | manual | app
    created_by = Column(String(64), default="system")
    status = Column(String(24), default="pending", index=True)
    stage_since = Column(DateTime, default=datetime.utcnow)
    items = Column(JSON, default=list)                  # PatchItem-IDs
    settings = Column(JSON, default=dict)               # eingefrorene Richtlinie für diesen Lauf
    snapshot = Column(JSON, default=dict)               # Proxmox: Host, Knoten, VM, Name, Löschtermin
    baseline = Column(JSON, nullable=True)              # Gesundheitsbild vorher
    after = Column(JSON, nullable=True)                 # Gesundheitsbild nachher
    verify = Column(JSON, nullable=True)                # Ergebnis der Prüfung
    commands = Column(JSON, default=dict)               # Stufe → Command-ID
    log = Column(JSON, default=list)                    # [{ts, level, text}]
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    started_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)


class PatchKnowledge(Base):
    """Einmal eingeschätzt, überall verwendet: KI-Bewertung je Update (nicht je Gerät)."""
    __tablename__ = "patch_knowledge"
    id = Column(Integer, primary_key=True)
    fingerprint = Column(String(255), unique=True, nullable=False)
    data = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)


class PveHost(Base):
    """Ein Proxmox-VE-Server oder -Cluster für Sicherungen vor dem Patchen."""
    __tablename__ = "pve_hosts"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    url = Column(String(255), nullable=False)           # https://pve.example:8006
    auth_type = Column(String(16), default="token")     # token | password
    token_id = Column(String(255), default="")          # user@realm!tokenname
    username = Column(String(128), default="")          # root@pam
    secret = Column(Text, default="")                   # nur Altbestand: wandert beim Start in den Tresor
    # Zugang im Tresor (stored_secrets.id): Benutzer = Token-ID bzw. benutzer@realm,
    # Passwort = Token-Geheimnis bzw. Passwort. Liegt er in Vaultwarden, liest RIMPERIO
    # ihn bei jeder Verbindung live (app/pve.py: login_for). Ohne Fremdschluessel, weil
    # pve_hosts vor stored_secrets angelegt wird.
    secret_id = Column(Integer, nullable=True)
    verify_tls = Column(Boolean, default=False)
    enabled = Column(Boolean, default=True)
    default_storage = Column(String(128), default="")   # für vzdump-Sicherungen
    last_ok_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    guests = Column(JSON, default=list)                 # zuletzt gelesene VMs/Container
    guests_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class HvState(Base):
    """Letzter Stand eines Hypervisors (app/hypervisor.py): Proxmox-Host
    (vom Server abgefragt), VMware vCenter/ESXi (vom Server abgefragt) oder
    Hyper-V-Host (Bericht des Agents).

    `source` ist eindeutig: ``pve:<host_id>``, ``vmw:<vmware_host_id>`` bzw.
    ``agent:<agent_id>``.
    `known` merkt sich, was beim letzten Mal lief (für „läuft nicht mehr“),
    und Zähler für Tasks und Fehlversuche."""
    __tablename__ = "hv_states"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    source = Column(String(48), unique=True, nullable=False)
    platform = Column(String(16), nullable=False)          # proxmox | hyperv | vmware
    name = Column(String(255), default="")
    pve_host_id = Column(Integer, ForeignKey("pve_hosts.id", ondelete="CASCADE"), nullable=True, index=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), nullable=True, index=True)
    report = Column(JSON, nullable=True)
    known = Column(JSON, nullable=True)
    collected_at = Column(DateTime, nullable=True)
    fails = Column(Integer, default=0)                     # Abfragen ohne Erfolg in Folge
    last_error = Column(Text, nullable=True)
    updated_at = Column(DateTime, default=datetime.utcnow)


class HvSample(Base):
    """Verlauf je Knoten, Gast und Speicher eines Hypervisors (alle 5 min,
    14 Tage). `obj`: ``node:<name>``, ``guest:<id>``, ``storage:<node>/<name>``.
    Raten (Netz, Platte) in Byte/s, sofern der Hypervisor Zähler liefert."""
    __tablename__ = "hv_samples"
    id = Column(Integer, primary_key=True)
    state_id = Column(Integer, ForeignKey("hv_states.id", ondelete="CASCADE"), nullable=False)
    obj = Column(String(160), nullable=False)
    ts = Column(DateTime, default=datetime.utcnow, nullable=False)
    cpu = Column(Float, nullable=True)                     # Prozent
    mem = Column(Float, nullable=True)                     # Bytes
    maxmem = Column(Float, nullable=True)
    disk = Column(Float, nullable=True)
    maxdisk = Column(Float, nullable=True)
    netin = Column(Float, nullable=True)                   # Byte/s
    netout = Column(Float, nullable=True)
    diskread = Column(Float, nullable=True)
    diskwrite = Column(Float, nullable=True)


class VmwHost(Base):
    """Ein VMware vCenter oder ESXi-Host für die Hypervisor-Überwachung
    (app/hvvmw.py). Der Server fragt die vSphere-API (SOAP) ab - direkt oder,
    an einem anderen Standort, über einen Agent dort (app/relay.py).

    Die Anmeldung (Benutzer, Passwort) liegt als Zugang in ``stored_secrets``
    (lokal verschlüsselt oder in Vaultwarden). `kind` und `version` stellt
    die erste Abfrage fest."""
    __tablename__ = "vmware_hosts"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    url = Column(String(255), nullable=False)               # https://vcenter.example
    verify_tls = Column(Boolean, default=False)
    secret_id = Column(Integer, ForeignKey("stored_secrets.id", ondelete="SET NULL"), nullable=True)
    via_agent_id = Column(Integer, ForeignKey("agents.id", ondelete="SET NULL"), nullable=True)
    enabled = Column(Boolean, default=True)
    kind = Column(String(16), default="")                   # vcenter | esxi
    version = Column(String(128), default="")
    last_ok_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class PveLink(Base):
    """Welche VM / welcher Container auf Proxmox ist dieses Gerät?"""
    __tablename__ = "pve_links"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), unique=True, nullable=False)
    host_id = Column(Integer, ForeignKey("pve_hosts.id", ondelete="CASCADE"), nullable=False)
    node = Column(String(128), nullable=False)
    vmid = Column(Integer, nullable=False)
    guest_type = Column(String(8), default="qemu")      # qemu | lxc
    guest_name = Column(String(255), default="")
    matched_by = Column(String(16), default="manual")   # manual | name | mac
    created_at = Column(DateTime, default=datetime.utcnow)


class UpdateSource(Base):
    """Eine Quelle für Update-Informationen: RSS/Atom, CISA-KEV, GitHub-Releases."""
    __tablename__ = "update_sources"
    id = Column(Integer, primary_key=True)
    key = Column(String(64), unique=True, nullable=True)  # nur für mitgelieferte Quellen
    name = Column(String(128), nullable=False)
    kind = Column(String(24), default="rss")              # rss | kev | github
    url = Column(String(1024), nullable=False)
    platforms = Column(JSON, default=list)                # windows | linux | docker
    enabled = Column(Boolean, default=True)
    builtin = Column(Boolean, default=False)
    interval_minutes = Column(Integer, default=360)
    language = Column(String(8), default="en")
    note = Column(String(512), default="")
    last_fetch_at = Column(DateTime, nullable=True)
    last_status = Column(String(512), default="")
    item_count = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)


class OsvCache(Base):
    """Zwischenspeicher für OSV (app/vulns.py): Abfragen je Paket und Einträge je Lücke."""
    __tablename__ = "osv_cache"
    key = Column(String(512), primary_key=True)          # q|<ökosystem>|<paket>|<version> bzw. v|<id>
    data = Column(JSON, nullable=True)
    fetched_at = Column(DateTime, default=datetime.utcnow, index=True)


class Advisory(Base):
    """Eine Meldung aus einer Quelle (Sicherheitshinweis, bekanntes Problem, Release)."""
    __tablename__ = "advisories"
    __table_args__ = (UniqueConstraint("source_id", "guid", name="uq_advisory"),)
    id = Column(Integer, primary_key=True)
    source_id = Column(Integer, ForeignKey("update_sources.id", ondelete="CASCADE"), index=True, nullable=False)
    guid = Column(String(512), nullable=False)
    title = Column(String(1024), default="")
    link = Column(String(1024), default="")
    summary = Column(Text, default="")
    published_at = Column(DateTime, nullable=True, index=True)
    refs = Column(JSON, default=dict)                    # {"kb": [...], "cve": [...], "words": [...]}
    fetched_at = Column(DateTime, default=datetime.utcnow)


class Notification(Base):
    """Eingang in Oberfläche und App: Freigaben, Fehlschläge, Hinweise."""
    __tablename__ = "notifications"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    category = Column(String(32), default="system")      # patch | snmp | rmm | system
    level = Column(String(16), default="info")           # info | warning | critical
    title = Column(String(255), nullable=False)
    body = Column(Text, default="")
    link = Column(String(255), default="")               # Pfad in der Oberfläche
    action = Column(String(32), default="")              # approve | rollback | …
    data = Column(JSON, default=dict)
    read_at = Column(DateTime, nullable=True)
    resolved_at = Column(DateTime, nullable=True)


class SystemList(Base):
    """Welche Systeme laufen auf einem Gerät (Dienste, Container, Proxmox-Gäste)?

    Der Agent erkennt sie, ein Mensch bestätigt die Liste einmal. Erst dann
    darf das Gerät Updates bekommen, und vor dem Löschen der Sicherung eines
    Patch-Laufs wird jedes bestätigte System geprüft (app/systemlist.py)."""
    __tablename__ = "system_lists"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), unique=True, nullable=False)
    status = Column(String(16), default="detecting")    # detecting | pending | confirmed
    detected = Column(JSON, default=list)               # [{kind, name, label}] zuletzt erkannt
    confirmed = Column(JSON, default=list)              # [{kind, name, label}] bestätigt
    detect_command_id = Column(Integer, nullable=True)
    detect_error = Column(Text, nullable=True)
    detected_at = Column(DateTime, nullable=True)
    confirmed_at = Column(DateTime, nullable=True)
    confirmed_by = Column(String(64), default="")
    last_check = Column(JSON, nullable=True)            # {at, ok, problems, context}
    # {seen: ['kind|name', …] entschieden, ai: {Dienst: {important, reason}}, ai_at, ai_error, ai_next}
    rating = Column(JSON, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


PATCH_TABLES = [PatchPolicy.__table__, PatchItem.__table__, PatchRun.__table__,
                PatchKnowledge.__table__, PveHost.__table__, PveLink.__table__,
                UpdateSource.__table__, Advisory.__table__, Notification.__table__,
                SystemList.__table__]


# ==============================================================================
# SNMP-Überwachung (app/snmpmon.py)
# ==============================================================================

class SnmpCredential(Base):
    """Zugangsdaten für SNMP — einmal anlegen, für viele Geräte nutzen."""
    __tablename__ = "snmp_credentials"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    version = Column(String(4), default="2c")           # 1 | 2c | 3
    community = Column(String(255), default="")         # v1/v2c (nie ausgeliefert)
    username = Column(String(128), default="")          # v3
    auth_proto = Column(String(16), default="none")     # none | md5 | sha | sha224 | sha256 | sha384 | sha512
    auth_pass = Column(String(255), default="")
    priv_proto = Column(String(16), default="none")     # none | des | aes | aes192 | aes256
    priv_pass = Column(String(255), default="")
    context = Column(String(128), default="")
    port = Column(Integer, default=161)
    created_at = Column(DateTime, default=datetime.utcnow)


class SnmpTemplate(Base):
    """Eigene Vorlage: welche Werte von einem Gerätetyp gelesen und wie bewertet werden."""
    __tablename__ = "snmp_templates"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    key = Column(String(64), unique=True, nullable=False)
    name = Column(String(128), nullable=False)
    vendor = Column(String(64), default="")
    description = Column(String(512), default="")
    match = Column(JSON, default=list)                  # sysObjectID-Präfixe / sysDescr-Wörter
    metrics = Column(JSON, default=list)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class SnmpDevice(Base):
    """Ein per SNMP überwachtes Gerät."""
    __tablename__ = "snmp_devices"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    host = Column(String(255), nullable=False)
    port = Column(Integer, nullable=True)               # leer = Port der Zugangsdaten
    credential_id = Column(Integer, ForeignKey("snmp_credentials.id", ondelete="SET NULL"), nullable=True)
    poller = Column(String(64), default="server")       # server | agent_uid
    site = Column(String(128), default="Standard")
    templates = Column(JSON, default=list)              # Schlüssel der Vorlagen
    custom = Column(JSON, default=list)                 # eigene Werte (wie Vorlagen-Metriken)
    overrides = Column(JSON, default=dict)              # Schwellen je Metrik überschreiben
    interval_sec = Column(Integer, default=300)
    enabled = Column(Boolean, default=True)
    status = Column(String(16), default="unknown")      # up | down | warning | critical | unknown
    system = Column(JSON, default=dict)                 # sysName, sysDescr, sysObjectID, Laufzeit
    last_poll_at = Column(DateTime, nullable=True)
    last_ok_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    rtt_ms = Column(Integer, nullable=True)
    state = Column(JSON, default=dict)                  # Zählerstände für Raten
    discovered_device_id = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class SnmpMetric(Base):
    """Letzter Stand eines Messwerts (eine Zeile je Gerät und Wert)."""
    __tablename__ = "snmp_metrics"
    __table_args__ = (UniqueConstraint("device_id", "key", name="uq_snmp_metric"),)
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("snmp_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    key = Column(String(255), nullable=False)           # z. B. if.in_bps:3
    label = Column(String(255), default="")
    group = Column(String(64), default="")
    value = Column(Float, nullable=True)
    text = Column(String(512), nullable=True)
    unit = Column(String(32), default="")
    status = Column(String(16), default="ok")           # ok | warning | critical | unknown
    ts = Column(DateTime, default=datetime.utcnow)


class SnmpSample(Base):
    """Verlauf eines Messwerts (für Diagramme), 14 Tage."""
    __tablename__ = "snmp_samples"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("snmp_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    key = Column(String(255), nullable=False, index=True)
    ts = Column(DateTime, default=datetime.utcnow, index=True)
    value = Column(Float, nullable=False)


SNMP_TABLES = [SnmpCredential.__table__, SnmpTemplate.__table__, SnmpDevice.__table__,
               SnmpMetric.__table__, SnmpSample.__table__]


# ==============================================================================
# Log-Handling: Sperrregeln (app/loghandling.py)
# ==============================================================================
class LogRule(Base):
    """Eine Regel fuer unnoetige Logzeilen: nicht speichern oder nur kurz behalten.

    Greift beim Empfang (Syslog und HTTPS), nicht erst beim Anzeigen - was
    gesperrt ist, kostet keinen Platz. Die Zaehler zeigen, ob eine Regel noch
    etwas trifft.
    """
    __tablename__ = "log_rules"
    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False)
    enabled = Column(Boolean, default=True, nullable=False)
    # drop = gar nicht speichern; downgrade = als 'debug' speichern (kuerzeste
    # Aufbewahrung, in den Ansichten standardmaessig unsichtbar)
    action = Column(String(16), default="drop", nullable=False)
    hostname = Column(String(255), default="")          # Glob, leer = alle Geraete
    source = Column(String(255), default="")            # Glob, leer = alle Programme
    levels = Column(JSON, default=list)                 # leer = alle Stufen
    match = Column(String(16), default="contains")      # contains | regex | template
    pattern = Column(Text, nullable=False)
    sample = Column(Text, default="")                   # Beispielzeile (aus der Rausch-Erkennung)
    note = Column(Text, default="")
    hits = Column(Integer, default=0, nullable=False)
    last_hit_at = Column(DateTime, nullable=True)
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class LogNoise(Base):
    """Was der Rauschfilter weggelassen hat (app/noisefilter.py): je Tag, Geraet
    und Regel eine Zahl. Die Zeilen selbst gibt es nicht mehr."""
    __tablename__ = "log_noise"
    day = Column(Date, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), primary_key=True)
    rule = Column(String(40), primary_key=True)
    lines = Column(BigInteger, default=0, nullable=False)
    last_at = Column(DateTime, nullable=False)


LOG_TABLES = [LogRule.__table__, LogNoise.__table__]


class AppDevice(Base):
    """Ein Handy mit der RIMPERIO-App - fuer die Abfrage neuer Meldungen.

    Der Sitzungs-Token der App laeuft nach 24 h ab; die Hintergrundabfrage
    stuende dann still, bis jemand die App oeffnet. Der Geraeteschluessel darf
    deshalb genau eines: neue Meldungen abholen. Nichts entscheiden, nichts
    lesen ausser dem Eingang. Gespeichert wird nur seine Pruefsumme.
    """
    __tablename__ = "app_devices"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    name = Column(String(120), default="")
    platform = Column(String(16), default="")
    key_hash = Column(String(64), unique=True, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)
    last_seen_at = Column(DateTime, nullable=True)
    last_ip = Column(String(45), nullable=True)
    revoked_at = Column(DateTime, nullable=True)


APP_TABLES = [AppDevice.__table__]


# ==============================================================================
# Datenbank-Updates mit Probelauf (app/dbmigrate.py)
# ==============================================================================
class DbMigration(Base):
    """Ein Datenbank-Update eines Containers: Analyse, Sicherung, Probelauf,
    Freigabe, Ausfuehrung, Pruefung - jeder Schritt nachvollziehbar."""
    __tablename__ = "db_migrations"
    id = Column(Integer, primary_key=True)
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="CASCADE"), index=True, nullable=False)
    container = Column(String(255), nullable=False)
    engine = Column(String(32), default="")              # postgres | mariadb | mysql | mongo | redis
    image = Column(String(512), default="")              # wie konfiguriert
    target_image = Column(String(512), default="")       # leer = gleicher Tag, neuer Stand
    mode = Column(String(16), default="manual")          # manual | auto (aus einem Patch-Lauf)
    status = Column(String(32), default="new", index=True)
    stage_since = Column(DateTime, default=datetime.utcnow)
    plan = Column(JSON, default=dict)                    # Versionen, Pfade, Groessen, Anpassungen
    report = Column(JSON, default=dict)                  # Ergebnisse je Schritt
    commands = Column(JSON, default=dict)                # Schritt -> Command-ID
    log = Column(JSON, default=list)
    patch_item_id = Column(Integer, nullable=True)
    created_by = Column(String(64), default="")
    approved_by = Column(String(64), default="")
    error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)


DB_MIGRATION_TABLES = [DbMigration.__table__]


# ==============================================================================
# Lizenz und Abrechnung je Gerät (app/licensing.py, app/billing.py)
# ==============================================================================
class LicenseDevice(Base):
    """Ein Gerät, das RIMPERIO für die Lizenz und die Abrechnung zählt.

    Eine Zeile je überwachtem Ding - Rechner/Log-Quelle (`agents`),
    SNMP-Gerät, Proxmox-Host. RIMPERIO legt sie selbst an, sobald ein Gerät
    angeschlossen ist ("lizenziert sich automatisch"); von Hand gepflegt
    werden nur Ausnahmen: nicht abrechnen, eigener Preis, anderer Mandant.
    """
    __tablename__ = "license_devices"
    id = Column(Integer, primary_key=True)
    device_key = Column(String(64), unique=True, nullable=False)   # agent:12 | snmp:3 | pve:1
    kind = Column(String(16), nullable=False)                      # agent | snmp | pve
    ref_id = Column(Integer, nullable=False)
    name = Column(String(255), default="")
    device_class = Column(String(32), default="other")             # erkannt
    class_override = Column(String(32), nullable=True)             # von Hand
    tenant = Column(String(128), default="Standard")               # erkannt (Mandant/Standort)
    tenant_override = Column(String(128), nullable=True)           # von Hand
    state = Column(String(16), default="licensed", index=True)     # licensed | over_limit | excluded | inactive | removed
    billable = Column(Boolean, default=True, nullable=False)       # False = nie abrechnen, belegt keinen Platz
    price_override = Column(Float, nullable=True)                  # eigener Monatspreis
    note = Column(Text, default="")
    first_seen_at = Column(DateTime, default=datetime.utcnow)
    licensed_at = Column(DateTime, nullable=True)                  # seit wann belegt es einen Platz
    last_active_at = Column(DateTime, nullable=True)
    removed_at = Column(DateTime, nullable=True)                   # Gerät gelöscht
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class LicenseDeviceDay(Base):
    """Ein Tag, an dem ein Gerät aktiv war - die Grundlage der Monatsabrechnung."""
    __tablename__ = "license_device_days"
    day = Column(Date, primary_key=True)
    device_key = Column(String(64), primary_key=True)
    tenant = Column(String(128), default="Standard", index=True)
    device_class = Column(String(32), default="other")
    billable = Column(Boolean, default=True, nullable=False)
    licensed = Column(Boolean, default=True, nullable=False)       # innerhalb des Kontingents


class BillingStatement(Base):
    """Festgeschriebene Monatsabrechnung - spätere Preisänderungen ändern sie nicht mehr."""
    __tablename__ = "billing_statements"
    id = Column(Integer, primary_key=True)
    month = Column(String(7), unique=True, nullable=False)         # YYYY-MM
    data = Column(JSON, default=dict)
    created_at = Column(DateTime, default=datetime.utcnow)
    created_by = Column(String(64), default="system")


LICENSE_TABLES = [LicenseDevice.__table__, LicenseDeviceDay.__table__, BillingStatement.__table__]


# ==============================================================================
# Zugangsdaten: lokal verschluesselt oder in Vaultwarden (app/vault.py)
# ==============================================================================
class StoredSecret(Base):
    """Ein Zugang, den RIMPERIO braucht (NAS-Anmeldung, Backup-Passwort, Ziel).

    Andere Tabellen zeigen nur auf diese Zeile (``secret_id``). Wo der Inhalt
    liegt, entscheidet ``backend``: ``vaultwarden`` = als Eintrag im Tresor
    (``external_id`` = Cipher-ID, mit secretbox verschluesselt - das ist alles,
    was RIMPERIO davon speichert; Benutzer und Adresse bleiben leer und werden
    bei jedem Gebrauch live gelesen), ``local`` = hier in ``data`` mit
    secretbox verschluesselt.
    """
    __tablename__ = "stored_secrets"
    id = Column(Integer, primary_key=True)
    kind = Column(String(32), default="login", index=True)   # nas | backup_key | backup_target | ssh | other
    name = Column(String(255), nullable=False)
    backend = Column(String(16), default="local")            # local | vaultwarden
    # True = ein vorhandener Eintrag in Vaultwarden, nur zugeordnet: RIMPERIO
    # benennt ihn nicht um und legt ihn beim Entfernen nicht in den Papierkorb.
    linked = Column(Boolean, default=False, nullable=False, server_default="false")
    external_id = Column(String(512), default="")            # Cipher-ID in Vaultwarden (secretbox)
    data = Column(Text, default="")                          # secretbox-Chiffrat (nur local)
    username = Column(String(255), default="")               # nur lokal (Anzeige); Vaultwarden: leer
    uri = Column(String(512), default="")
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


VAULT_TABLES = [StoredSecret.__table__]


# ==============================================================================
# NAS und Spezialsysteme per HTTPS (app/nas.py)
# ==============================================================================
class NasDevice(Base):
    """Ein NAS, das RIMPERIO ueber seine Web-API anspricht (Synology DSM, TrueNAS …)."""
    __tablename__ = "nas_devices"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    vendor = Column(String(24), default="synology")          # synology | truenas | generic
    host = Column(String(255), nullable=False)               # IP oder Name
    port = Column(Integer, default=5001)
    scheme = Column(String(8), default="https")
    verify_tls = Column(Boolean, default=False)
    secret_id = Column(Integer, ForeignKey("stored_secrets.id", ondelete="SET NULL"), nullable=True)
    # NAS an einem anderen Standort: alle Aufrufe laufen ueber diesen Agent dort (app/relay.py)
    via_agent_id = Column(Integer, ForeignKey("agents.id", ondelete="SET NULL"), nullable=True)
    enabled = Column(Boolean, default=True)
    site = Column(String(128), default="Standard")
    status = Column(String(16), default="unknown")           # ok | warning | critical | down | unknown
    model = Column(String(128), default="")
    serial = Column(String(128), default="")
    firmware = Column(String(128), default="")
    state = Column(JSON, default=dict)                       # letzter Gesamtzustand (System, Speicher, Platten …)
    checks = Column(JSON, default=list)                      # Ergebnis der Einrichtungs-Pruefung
    updates = Column(JSON, default=dict)                     # {"dsm": {...}, "packages": [...], "checked_at"}
    # Automatik: {"dsm": "off|notify|auto", "packages": "off|notify|auto", "days": [0..6],
    #             "start": "03:00", "duration_min": 120, "tz": "Europe/Berlin",
    #             "dsm_major": false, "exclude": [paket-ids], "backup_config_first": true}
    automation = Column(JSON, default=dict)
    snmp_device_id = Column(Integer, nullable=True)
    discovered_device_id = Column(Integer, nullable=True)
    poll_interval_sec = Column(Integer, default=600)
    last_poll_at = Column(DateTime, nullable=True)
    last_ok_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class NasJob(Base):
    """Ein Vorgang am NAS: Firmware-Update, Paket-Updates, SNMP einschalten …"""
    __tablename__ = "nas_jobs"
    id = Column(Integer, primary_key=True)
    nas_id = Column(Integer, ForeignKey("nas_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    kind = Column(String(32), nullable=False)                # dsm_update | package_update | snmp_enable | config_backup
    trigger = Column(String(16), default="manual")           # manual | schedule
    status = Column(String(16), default="running", index=True)  # running | done | error
    target = Column(JSON, default=dict)                      # z. B. {"packages": ["Docker"]} / {"version": "7.2.2-72806"}
    log = Column(JSON, default=list)
    error = Column(Text, nullable=True)
    created_by = Column(String(64), default="")
    started_at = Column(DateTime, default=datetime.utcnow)
    finished_at = Column(DateTime, nullable=True)


NAS_TABLES = [NasDevice.__table__, NasJob.__table__]


# ==============================================================================
# FRITZ!Box ueber einen Agent im selben Netz als Sonde (app/fritzprobe.py)
# ==============================================================================
class FritzDevice(Base):
    """Eine FRITZ!Box, die RIMPERIO ueber TR-064 und ihre Weboberflaeche anspricht -
    in der Regel ueber einen RIMPERIO-Agent (Windows/Linux) im selben Netz."""
    __tablename__ = "fritz_devices"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    host = Column(String(255), nullable=False, default="fritz.box")  # IP oder Name, vom Agent aus gesehen
    web_port = Column(Integer, default=80)                    # Weboberflaeche (Ereignisprotokoll)
    tr064_port = Column(Integer, default=49000)               # TR-064 (Zustand, Aktionen)
    secret_id = Column(Integer, ForeignKey("stored_secrets.id", ondelete="SET NULL"), nullable=True)
    # Die Sonde: alle Aufrufe laufen ueber diesen Agent (app/relay.py). NULL = direkt vom Server.
    via_agent_id = Column(Integer, ForeignKey("agents.id", ondelete="SET NULL"), nullable=True)
    # Geraetezeile, unter der das Ereignisprotokoll in den Logs erscheint (device_type "fritzbox")
    log_agent_id = Column(Integer, ForeignKey("agents.id", ondelete="SET NULL"), nullable=True)
    collect_logs = Column(Boolean, default=True)
    enabled = Column(Boolean, default=True)
    site = Column(String(128), default="Standard")
    status = Column(String(16), default="unknown")           # ok | warning | critical | down | unknown
    model = Column(String(128), default="")
    serial = Column(String(128), default="")
    firmware = Column(String(128), default="")
    state = Column(JSON, default=dict)                       # letzter Zustand (System, Internet, WLAN, Geraete …)
    poll_interval_sec = Column(Integer, default=300)
    last_poll_at = Column(DateTime, nullable=True)
    last_ok_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    last_log_at = Column(DateTime, nullable=True)
    # Kennwort der Konfigurationssicherungen (.export) im Tresor - ohne es nimmt
    # die Box eine Sicherung nicht wieder an.
    export_secret_id = Column(Integer, ForeignKey("stored_secrets.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


FRITZ_TABLES = [FritzDevice.__table__]


# ==============================================================================
# Backup: Orte, Auftraege, Laeufe (app/backupjobs.py)
# ==============================================================================
class BackupTarget(Base):
    """Wohin gesichert wird: Ordner am Server, SMB-Freigabe (z. B. das NAS), SFTP, FTP(S)."""
    __tablename__ = "backup_targets"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    kind = Column(String(16), default="smb")                 # smb | sftp | ftp | ftps | s3 (local: nur Altbestand)
    host = Column(String(255), default="")
    port = Column(Integer, nullable=True)
    share = Column(String(255), default="")                  # SMB-Freigabe
    path = Column(String(512), default="")                   # Unterordner / Pfad
    secret_id = Column(Integer, ForeignKey("stored_secrets.id", ondelete="SET NULL"), nullable=True)
    nas_id = Column(Integer, ForeignKey("nas_devices.id", ondelete="SET NULL"), nullable=True)
    # Art-spezifisches, z. B. S3: {"region": "eu-central-1", "path_style": true, "storage_class": "STANDARD"}
    options = Column(JSON, default=dict)
    enabled = Column(Boolean, default=True)
    last_ok_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    free_bytes = Column(Float, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class BackupJob(Base):
    """Was gesichert wird, wann und wohin."""
    __tablename__ = "backup_jobs"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    # rimperio   = RIMPERIO selbst (Datenbank-Bereiche wie unter Sicherung)
    # files      = Ordner auf einem Rechner mit Agent (Linux/Windows/Raspberry Pi)
    # nas_config = Konfiguration eines NAS (Synology .dss)
    # nas_task   = Sicherungsaufgabe auf dem NAS anstossen und ueberwachen (Hyper Backup)
    # pve        = Proxmox-VM/-Container per vzdump
    # mdm_device = Mobilgeraet: Geraetedaten, Apps, Bilder (app/mdm/export.py)
    kind = Column(String(16), nullable=False)
    source = Column(JSON, default=dict)                      # je Art: scopes | agent_id+paths | nas_id | task_id | host_id+vmid
    # Erster Ort - fuer aeltere Apps; massgeblich ist target_ids (ab 0.48.0: ein Auftrag je System,
    # beliebig viele Orte; RIMPERIO holt die Daten einmal und legt sie an allen Orten ab).
    target_id = Column(Integer, ForeignKey("backup_targets.id", ondelete="SET NULL"), nullable=True)
    target_ids = Column(JSON, default=list)
    key_secret_id = Column(Integer, ForeignKey("stored_secrets.id", ondelete="SET NULL"), nullable=True)
    encrypt = Column(Boolean, default=True)
    # {"type": "daily|weekly|hourly|manual", "time": "02:30", "days": [0..6], "every_hours": 6, "tz": "Europe/Berlin"}
    schedule = Column(JSON, default=dict)
    keep_last = Column(Integer, default=14)
    keep_days = Column(Integer, default=0)                   # 0 = nur keep_last
    # Weitere Aufbewahrung (app/retention.py): daily, weekly, monthly, yearly, max_days, max_gb.
    # keep_last/keep_days bleiben eigene Spalten (aeltere Apps schicken nur diese beiden).
    retention = Column(JSON, default=dict)
    max_age_hours = Column(Integer, default=0)               # 0 = aus Zeitplan ableiten; danach "ueberfaellig"
    enabled = Column(Boolean, default=True)
    note = Column(Text, default="")
    last_run_at = Column(DateTime, nullable=True)
    last_ok_at = Column(DateTime, nullable=True)
    last_status = Column(String(16), default="")
    next_run_at = Column(DateTime, nullable=True)
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class BackupRun(Base):
    """Ein Lauf eines Auftrags - mit Ort, Groesse, Pruefsumme und Protokoll."""
    __tablename__ = "backup_runs"
    id = Column(Integer, primary_key=True)
    job_id = Column(Integer, ForeignKey("backup_jobs.id", ondelete="CASCADE"), index=True, nullable=False)
    # Ort dieses Laufs (je Ort eines Auftrags ein Lauf) und die Gruppe: Id des ersten Laufs derselben
    # Ausfuehrung - der holt die Daten, die anderen legen dieselbe Datei an ihrem Ort ab.
    target_id = Column(Integer, nullable=True, index=True)
    batch_id = Column(Integer, nullable=True, index=True)
    status = Column(String(16), default="running", index=True)  # running | waiting | paused | done | error | deleted
    trigger = Column(String(16), default="schedule")         # schedule | manual
    started_at = Column(DateTime, default=datetime.utcnow, index=True)
    finished_at = Column(DateTime, nullable=True)
    file_name = Column(String(255), default="")
    location = Column(String(1024), default="")              # wo die Datei liegt (lesbar)
    size_bytes = Column(Float, nullable=True)
    plain_bytes = Column(Float, nullable=True)
    sha256 = Column(String(64), default="")                  # ueber die gespeicherte (verschluesselte) Datei
    encrypted = Column(Boolean, default=False)
    upload_token_hash = Column(String(64), default="", index=True)   # nur Rechner-Sicherungen
    command_id = Column(Integer, nullable=True)
    detail = Column(JSON, default=dict)
    log = Column(JSON, default=list)
    error = Column(Text, nullable=True)
    created_by = Column(String(64), default="")


BACKUP_TABLES = [BackupTarget.__table__, BackupJob.__table__, BackupRun.__table__]


# ==============================================================================
# Provider-Check: Leistung der Internetleitung je Modem (app/linecheck.py)
# ==============================================================================
class LineCheck(Base):
    """Regelmaessiger Geschwindigkeitstest einer Internetleitung, verglichen mit
    dem, was das Modem (FRITZ!Box, Digitalisierungsbox) bzw. der Vertrag sagt.
    Liegt die Leitung laenger als ``window_hours`` deutlich darunter, meldet
    RIMPERIO eine Provider-Stoerung."""
    __tablename__ = "line_checks"
    id = Column(Integer, primary_key=True)
    # Mandant (app/tenancy.py). NULL = Betreiber bzw. fuer alle Mandanten.
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    # Woher die Werte des Modems kommen: fritzbox | snmp | none (nur Vertragswerte)
    source = Column(String(16), nullable=False, default="none")
    fritz_id = Column(Integer, ForeignKey("fritz_devices.id", ondelete="CASCADE"), nullable=True, index=True)
    snmp_device_id = Column(Integer, ForeignKey("snmp_devices.id", ondelete="CASCADE"), nullable=True, index=True)
    # Wer misst: ein Agent im Netz des Modems. NULL = der Agent der Sonde/des SNMP-Pollers.
    agent_id = Column(Integer, ForeignKey("agents.id", ondelete="SET NULL"), nullable=True)
    auto = Column(Boolean, default=True)                     # von RIMPERIO angelegt (Standard-Check)
    # Vom Benutzer entfernt. Die Zeile bleibt, sonst legte sync_defaults den Check neu an.
    removed = Column(Boolean, nullable=False, default=False, server_default="false")
    enabled = Column(Boolean, default=True)
    interval_min = Column(Integer, default=30)
    window_hours = Column(Float, default=4.0)                # so lange muss es schlecht sein
    threshold_pct = Column(Integer, default=50)              # unter so viel % des Erwarteten = schlecht
    booked_down_mbps = Column(Float, nullable=True)          # Vertrag (optional)
    booked_up_mbps = Column(Float, nullable=True)
    test_seconds = Column(Integer, default=8)                # je Richtung
    test_url = Column(String(255), default="")               # leer = Vorgabe des Servers
    status = Column(String(16), default="unknown")           # ok | degraded | fault | unknown | error
    state = Column(JSON, default=dict)                       # letzte Bewertung (Text, Zahlen)
    bad_since = Column(DateTime, nullable=True)
    fault_since = Column(DateTime, nullable=True)
    last_run_at = Column(DateTime, nullable=True)
    last_ok_at = Column(DateTime, nullable=True)
    last_error = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class LineSample(Base):
    """Eine Messung: was der Agent geschafft hat, was das Modem sagt."""
    __tablename__ = "line_samples"
    id = Column(Integer, primary_key=True)
    check_id = Column(Integer, ForeignKey("line_checks.id", ondelete="CASCADE"), index=True, nullable=False)
    ts = Column(DateTime, default=datetime.utcnow, index=True)
    verdict = Column(String(16), default="ok")               # ok | bad | error | skipped
    down_mbps = Column(Float, nullable=True)                 # gemessen (Agent bzw. Zaehler des Modems, das Hoehere)
    up_mbps = Column(Float, nullable=True)
    ping_ms = Column(Float, nullable=True)
    jitter_ms = Column(Float, nullable=True)
    expected_down_mbps = Column(Float, nullable=True)        # Vertrag oder Leitung laut Modem
    expected_up_mbps = Column(Float, nullable=True)
    sync_down_mbps = Column(Float, nullable=True)            # Leitung laut Modem
    sync_up_mbps = Column(Float, nullable=True)
    detail = Column(JSON, default=dict)
    error = Column(Text, nullable=True)


LINE_TABLES = [LineCheck.__table__, LineSample.__table__]

# Fuer Abfragen ueber viele Geraete: select(Agent).options(*AGENT_SLIM).
# Inventur und Docker-Stand sind je Geraet schnell 50-500 KB gross; eine Liste
# lud und zerlegte sie fuer alle, ohne sie zu brauchen. Wer sie danach doch
# liest, bekommt einen Fehler (kein Nachladen in async) - dort also weglassen.
AGENT_NO_INVENTORY = (defer(Agent.inventory),)
AGENT_SLIM = (defer(Agent.inventory), defer(Agent.docker_inventory))

# ==============================================================================
# Mobilgeräte (MDM): iPhone, iPad und Android (app/mdm/, ab 0.65.0)
# ==============================================================================
class MdmOrg(Base):
    """MDM-Grunddaten je Mandant (NULL = Betreiber): Absender auf den Geräten,
    feste Serveradresse, eigene Zertifizierungsstelle, Datenschutz.

    Die Adresse gilt für NEUE Geräte. Ein registriertes iPhone meldet sich für
    immer an der Adresse aus seinem Registrierungsprofil - Apple lässt sie auch
    beim Erneuern nicht ändern. Zieht der Server um, muss die alte Adresse
    weiter auf ihn zeigen, bis die Geräte neu registriert sind."""
    __tablename__ = "mdm_orgs"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    # Kennung für Adressen (BYOD-Anmeldung) und Profil-Kennungen
    uuid = Column(String(36), unique=True, nullable=False)
    name = Column(String(200), default="")                   # "Muster GmbH IT" - steht auf den Geräten
    phone = Column(String(64), default="")
    email = Column(String(200), default="")
    note = Column(Text, default="")                          # Hinweis auf der Registrierungsseite
    server_url = Column(String(255), default="")             # leer = öffentliche Adresse des Servers
    ca_cert = Column(Text, default="")                       # PEM; der Schlüssel liegt in mdm_secrets
    settings = Column(JSON, default=dict)                    # Datenschutz, Takte, Android (app/mdm/org.py)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmSecret(Base):
    """Geheimnisse des MDM (Schlüssel der Zertifizierungsstelle, Push-Schlüssel,
    Token von Apple und Google, Codes der Geräte, Kennwörter in Richtlinien).

    Bewusst nicht in ``stored_secrets``: die liegen je nach Einstellung in
    Vaultwarden, und der kann gesperrt sein. Ein iPhone wartet aber nicht, bis
    jemand den Tresor aufschließt. Hier: OpenBao, sonst secretbox."""
    __tablename__ = "mdm_secrets"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(160), unique=True, nullable=False)  # org/3/ca, push/2, device/17, profile/4 ...
    backend = Column(String(16), default="local")            # local | openbao
    value = Column(Text, default="")                         # secretbox-Chiffrat (nur local)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmDevice(Base):
    """Ein verwaltetes Mobilgerät."""
    __tablename__ = "mdm_devices"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    platform = Column(String(16), nullable=False, index=True)    # ios | ipados | android
    # ade    = Apple Business Manager (betreut)      device = Registrierungsprofil von Hand
    # user   = eigenes iPhone, verwalteter Account   owner  = Android vollständig verwaltet
    # work   = Android-Arbeitsprofil                 amapi  = Android über Googles Verwaltung
    channel = Column(String(16), default="device")
    ownership = Column(String(16), default="company")        # company | personal
    status = Column(String(16), default="pending", index=True)   # pending | enrolled | wiping | wiped | unenrolled
    status_reason = Column(String(255), default="")
    name = Column(String(255), default="")
    user_name = Column(String(200), default="")              # wer das Gerät benutzt
    user_email = Column(String(200), default="")
    note = Column(Text, default="")
    udid = Column(String(128), default="", index=True)       # Apple: UDID/EnrollmentID; Android: Kennung des Agents
    serial = Column(String(64), default="", index=True)
    imei = Column(String(32), default="")
    phone = Column(String(64), default="")
    manufacturer = Column(String(64), default="")
    model = Column(String(128), default="")                  # iPhone 17 Pro | Pixel 10
    product = Column(String(64), default="")                 # iPhone18,1 | SM-S938B
    os_version = Column(String(32), default="")
    build = Column(String(64), default="")
    security_patch = Column(String(32), default="")          # Android: 2026-12-05
    agent_version = Column(String(32), default="")           # Android-Agent
    supervised = Column(Boolean, default=False)              # betreut | Device Owner
    awaiting = Column(Boolean, default=False)                # steht noch im Einrichtungsassistenten
    lost_mode = Column(Boolean, default=False)
    battery = Column(Integer, nullable=True)                 # Prozent
    storage_total = Column(Float, nullable=True)             # GB
    storage_free = Column(Float, nullable=True)
    info = Column(JSON, default=dict)                        # Bestandsdaten
    security = Column(JSON, default=dict)                    # Code gesetzt, Verschlüsselung, Root ...
    ddm = Column(JSON, default=dict)                         # Status der deklarativen Verwaltung
    location = Column(JSON, nullable=True)                   # letzter Standort (nur auf Anforderung)
    push = Column(JSON, default=dict)                        # topic, magic, token | Agent-Kanal
    push_cert_id = Column(Integer, nullable=True)
    pushed_at = Column(DateTime, nullable=True)
    push_error = Column(String(255), default="")
    token_hash = Column(String(64), default="", index=True)  # Android: Geräteschlüssel
    enrollment_id = Column(Integer, nullable=True)
    state = Column(JSON, default=dict)                       # Soll-Stände: ddm_token, policy, renew ...
    app_rules = Column(JSON, nullable=True)                  # Android, je App: siehe mdm/appcontrol.py
    compliance = Column(String(16), default="unknown", index=True)  # unknown | ok | grace | violation
    compliance_detail = Column(JSON, default=list)
    violation_since = Column(DateTime, nullable=True)
    enrolled_at = Column(DateTime, nullable=True)
    unenrolled_at = Column(DateTime, nullable=True)
    last_seen_at = Column(DateTime, nullable=True)
    inventory_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmGroup(Base):
    """Gerätegruppe: von Hand gefüllt oder nach Regeln (dann füllt sie sich selbst)."""
    __tablename__ = "mdm_groups"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    name = Column(String(128), nullable=False)
    description = Column(Text, default="")
    kind = Column(String(16), default="static")              # static | dynamic
    rule = Column(JSON, default=dict)                        # {"match": "all|any", "rules": [{field, op, value}]}
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmGroupMember(Base):
    __tablename__ = "mdm_group_members"
    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey("mdm_groups.id", ondelete="CASCADE"), index=True, nullable=False)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    __table_args__ = (UniqueConstraint("group_id", "device_id", name="uq_mdm_group_member"),)


class MdmProfile(Base):
    """Eine Richtlinie: beliebig viele Bausteine (WLAN, Code, Einschränkungen ...)."""
    __tablename__ = "mdm_profiles"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    uuid = Column(String(36), unique=True, nullable=False)
    platform = Column(String(16), nullable=False)            # apple | android
    name = Column(String(128), nullable=False)
    description = Column(Text, default="")
    # [{"id": "a1b2", "type": "com.apple.wifi.managed", "name": "", "values": {...}}]; Geheimnisse
    # stehen als {"$secret": "<name>"} darin und liegen in mdm_secrets.
    content = Column(JSON, default=list)
    version = Column(Integer, default=1)
    priority = Column(Integer, default=100)                  # Android: bei Widerspruch gewinnt die kleinere Zahl
    options = Column(JSON, default=dict)                     # quarantine_keep: bleibt auch bei Regelverstoß drauf
    enabled = Column(Boolean, default=True)
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmApp(Base):
    """Eine App im Firmenkatalog."""
    __tablename__ = "mdm_apps"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    platform = Column(String(16), nullable=False)            # apple | android
    # store = App Store / Google Play   vpp = Lizenz aus Apple Business   enterprise = eigene Datei   web = Webseite
    kind = Column(String(16), nullable=False)
    name = Column(String(200), nullable=False)
    identifier = Column(String(255), default="", index=True)     # Bundle-ID | Paketname
    store_id = Column(String(64), default="")                # App-Store-Nummer (adamId)
    publisher = Column(String(200), default="")
    version = Column(String(64), default="")
    version_code = Column(String(32), default="")
    icon_url = Column(String(512), default="")
    file = Column(JSON, default=dict)                        # name, stored, sha256, size, min_os, signer
    config = Column(JSON, default=dict)                      # Vorgaben für die App (Managed App Configuration)
    options = Column(JSON, default=dict)                     # remove_on_unenroll, no_backup, removable, take_over ...
    connection_id = Column(Integer, nullable=True)           # vpp: welcher Token
    licenses = Column(JSON, default=dict)                    # vpp: total, used, available
    enabled = Column(Boolean, default=True)
    revision = Column(Integer, default=1)                    # steigt bei jeder Änderung an Konfiguration/Datei
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmAssignment(Base):
    """Wer bekommt was: Richtlinie, App, Compliance-Regel oder Update-Plan an
    alle, eine Gruppe oder ein Gerät - oder ausdrücklich nicht (exclude)."""
    __tablename__ = "mdm_assignments"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    kind = Column(String(16), nullable=False, index=True)    # profile | app | compliance | update
    object_id = Column(Integer, nullable=False, index=True)
    target = Column(String(16), default="all")               # all | group | device
    target_id = Column(Integer, nullable=True)
    mode = Column(String(16), default="include")             # include | exclude
    intent = Column(String(16), default="required")          # Apps: required | available | remove
    created_at = Column(DateTime, default=datetime.utcnow)


class MdmDeviceProfile(Base):
    """Soll und Ist einer Richtlinie auf einem Gerät."""
    __tablename__ = "mdm_device_profiles"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    profile_id = Column(Integer, nullable=True, index=True)  # NULL = Richtlinie gelöscht, wird noch entfernt
    identifier = Column(String(160), default="")             # Kennung auf dem Gerät
    want_hash = Column(String(64), default="")
    have_hash = Column(String(64), default="")
    status = Column(String(16), default="pending")           # pending | installed | failed | partial | removing
    error = Column(Text, default="")
    detail = Column(JSON, default=dict)                      # je Baustein: ok | unsupported | failed ...
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("device_id", "identifier", name="uq_mdm_device_profile"),)


class MdmDeviceApp(Base):
    """Eine App auf einem Gerät (Bestand) bzw. eine, die dorthin soll."""
    __tablename__ = "mdm_device_apps"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    app_id = Column(Integer, nullable=True, index=True)      # aus dem Katalog
    identifier = Column(String(255), nullable=False)
    name = Column(String(255), default="")
    version = Column(String(64), default="")
    version_code = Column(String(32), default="")
    managed = Column(Boolean, default=False)
    installed = Column(Boolean, default=False)
    system = Column(Boolean, default=False)                  # Android: System-App
    status = Column(String(24), default="installed")         # pending | installing | prompting | installed | failed | removing
    error = Column(String(500), default="")
    size_mb = Column(Float, nullable=True)
    revision = Column(Integer, default=0)                    # Stand der Vorgaben auf dem Gerät (MdmApp.revision)
    license = Column(String(16), default="")                 # vpp: assigned
    update_available = Column(Boolean, default=False)
    tries = Column(Integer, default=0)                       # Installationsversuche in Folge
    details = Column(JSON, nullable=True)                    # Android: Quelle, Datum, Rechte ...
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("device_id", "identifier", name="uq_mdm_device_app"),)


class MdmAppBackup(Base):
    """Sicherung einer App von einem Familiengerät (app/mdm/appbackup.py). Die Dateien liegen auf der Platte."""
    __tablename__ = "mdm_app_backups"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    package = Column(String(255), nullable=False, index=True)
    name = Column(String(255), default="")
    version = Column(String(64), default="")
    version_code = Column(String(32), default="")
    status = Column(String(16), default="uploading", index=True)     # uploading | ready
    mark = Column(String(64), default="")                    # Fingerabdruck des Geräts: hat sich etwas geändert?
    apks = Column(JSON, default=list)                        # [{name, sha256, size}]
    data = Column(JSON, nullable=True)                       # Dateien der App: {sha256, size, count, roots}
    permissions = Column(JSON, default=list)                 # erteilte Rechte
    size = Column(BigInteger, default=0)
    note = Column(String(500), default="")                   # was nicht mitkam
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class MdmMedia(Base):
    """Ein Bild oder Video von einem Familiengerät (app/mdm/mediabackup.py). Geht es am Gerät verloren,
    bleibt die Zeile mit ``deleted_at`` noch eine Weile stehen und lässt sich zurückholen."""
    __tablename__ = "mdm_media"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    path = Column(String(1000), nullable=False)              # ab dem gemeinsamen Speicher: DCIM/Camera/x.jpg
    sha256 = Column(String(64), nullable=False, index=True)
    size = Column(BigInteger, default=0)
    modified = Column(BigInteger, default=0)                 # Änderungszeit am Gerät, Millisekunden
    status = Column(String(16), default="uploading")         # uploading | ready
    deleted_at = Column(DateTime, nullable=True, index=True)  # am Gerät gelöscht oder ersetzt
    created_at = Column(DateTime, default=datetime.utcnow)
    __table_args__ = (Index("ix_mdm_media_device_path", "device_id", "path"),)


class MdmDataBackup(Base):
    """Ein Stand von Kontakten, Kalender, Anrufliste, SMS, Hintergrundbild oder Einstellungen (app/mdm/databackup.py).
    Der Inhalt liegt verschlüsselt auf der Platte."""
    __tablename__ = "mdm_data_backups"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    kind = Column(String(16), nullable=False)                # contacts | calendar | calls | wallpaper | settings
    status = Column(String(16), default="uploading")         # uploading | ready
    sha256 = Column(String(64), nullable=False)              # Inhalt, unverschlüsselt
    size = Column(BigInteger, default=0)
    count = Column(Integer, default=0)                       # Kontakte, Termine, Anrufe ...
    file = Column(String(64), nullable=False)                # Name in der Ablage (zufällig)
    note = Column(String(500), default="")                   # was nicht mitkam
    created_at = Column(DateTime, default=datetime.utcnow)
    seen_at = Column(DateTime, nullable=True)                # zuletzt unverändert


class MdmBlob(Base):
    """Eine Datei aus den Sicherungen der Handys, die an einem Backup-Ort liegt statt auf dem Server (app/mdm/offsite.py).
    Wie bei ``mdm_secrets`` fragt keine Anfrage diese Zeilen beim Namen ab, sondern nur dieses Modul."""
    __tablename__ = "mdm_blobs"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, nullable=True)
    name = Column(String(64), nullable=False)                # wie in der Ablage auf dem Server: Prüfsumme oder zufällig
    target_id = Column(Integer, nullable=False, index=True)  # BackupTarget
    folder = Column(String(120), nullable=False)
    object = Column(String(32), nullable=False)              # Name am Ort (zufällig), dazu .0001, .0002 ...
    parts = Column(Integer, default=1)
    size = Column(BigInteger, default=0)
    gone = Column(Boolean, default=False, nullable=False, index=True)   # am Ort noch zu löschen
    created_at = Column(DateTime, default=datetime.utcnow)
    __table_args__ = (Index("ix_mdm_blobs_tenant_name", "tenant_id", "name"),)


class MdmCommand(Base):
    """Warteschlange und Verlauf der Befehle an ein Gerät."""
    __tablename__ = "mdm_commands"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    uuid = Column(String(36), unique=True, nullable=False)
    kind = Column(String(48), nullable=False)                # DeviceLock, InstallProfile ... | Android: lock, wipe ...
    payload = Column(JSON, default=dict)                     # ohne Geheimnisse; große Inhalte entstehen beim Zustellen
    status = Column(String(16), default="queued", index=True)    # queued | sent | notnow | done | error | canceled
    priority = Column(Integer, default=100)
    origin = Column(String(16), default="system")            # user | system | policy | compliance
    created_by = Column(String(64), default="")
    result = Column(JSON, default=dict)
    error = Column(Text, default="")
    attempts = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    sent_at = Column(DateTime, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    expires_at = Column(DateTime, nullable=True)


class MdmEvent(Base):
    """Verlauf eines Geräts in Klartext (registriert, Regel verletzt, verloren ...)."""
    __tablename__ = "mdm_events"
    id = Column(Integer, primary_key=True)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), index=True, nullable=False)
    kind = Column(String(48), nullable=False)
    level = Column(String(16), default="info")               # info | warning | error
    message = Column(String(1000), default="")
    actor = Column(String(64), default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class MdmDeviceDetail(Base):
    """Alles, was ein Android-Gerät über sich verrät - nur der letzte Stand."""
    __tablename__ = "mdm_device_details"
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), primary_key=True, autoincrement=False)
    sections = Column(JSON, default=list)                    # [{"title": "Akku", "rows": [["Temperatur", "28 °C"]]}]
    updated_at = Column(DateTime, default=datetime.utcnow)


class MdmDeviceControl(Base):
    """Android: Einstellungen des Handys, die RIMPERIO vorgibt, und was das Handy dazu meldet (mdm/controls.py)."""
    __tablename__ = "mdm_device_controls"
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), primary_key=True, autoincrement=False)
    wanted = Column(JSON, default=dict)                      # {Punkt: {value, hold, stamp, at, by}}
    seen = Column(JSON, default=dict)                        # {raw, own, access, choices, done}
    seen_at = Column(DateTime, nullable=True)


class MdmLog(Base):
    """Protokollzeile eines Mobilgeräts. Eigene Tabelle: ``logs`` gehört Agents, Mobilgeräte sind keine."""
    __tablename__ = "mdm_logs"
    id = Column(BigInteger().with_variant(Integer, "sqlite"), primary_key=True)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), nullable=False)
    key = Column(String(64), nullable=False)                 # vom Gerät vergeben: doppelt geschickt zählt einmal
    at = Column(DateTime, nullable=False)
    level = Column(String(16), default="info")               # debug | info | warning | error
    source = Column(String(32), default="")                  # agent | security | network
    message = Column(Text, default="")
    __table_args__ = (UniqueConstraint("device_id", "key", name="uq_mdm_log"), Index("ix_mdm_logs_device_at", "device_id", "at"))


class MdmEnrollment(Base):
    """Einladung: ein Link bzw. QR-Code, mit dem sich Geräte registrieren."""
    __tablename__ = "mdm_enrollments"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    label = Column(String(128), default="")
    token_hash = Column(String(64), unique=True, nullable=False)
    platform = Column(String(16), default="any")             # any | apple | android
    channel = Column(String(16), default="device")           # Apple: device | user; Android: owner | work | app
    ownership = Column(String(16), default="company")
    user_name = Column(String(200), default="")
    user_email = Column(String(200), default="")
    group_ids = Column(JSON, default=list)
    options = Column(JSON, default=dict)                     # Android: WLAN, System-Apps behalten ...
    max_uses = Column(Integer, default=1)                    # 0 = beliebig oft
    uses = Column(Integer, default=0)
    expires_at = Column(DateTime, nullable=True)
    revoked = Column(Boolean, default=False)
    last_used_at = Column(DateTime, nullable=True)
    progress = Column(JSON, nullable=True)                   # wie weit das letzte Gerät kam (mdm/enroll.py: track)
    created_by = Column(String(64), default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class MdmCertificate(Base):
    """Ausgestellte Zertifikate der eigenen Zertifizierungsstelle.

    Über den Fingerabdruck wird jede Anfrage eines iPhones seinem Gerät
    zugeordnet. ``released`` = Gerät wurde in RIMPERIO gelöscht: nur dann bekommt
    es die Antwort, die es aus der Verwaltung entlässt."""
    __tablename__ = "mdm_certificates"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    org_id = Column(Integer, nullable=True, index=True)
    device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="SET NULL"), nullable=True, index=True)
    enrollment_id = Column(Integer, nullable=True)
    purpose = Column(String(16), default="identity")         # identity | client (WLAN/VPN)
    serial = Column(String(64), default="", index=True)
    subject = Column(String(255), default="")
    fingerprint = Column(String(64), unique=True, nullable=False)
    not_before = Column(DateTime, nullable=True)
    not_after = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    released = Column(Boolean, default=False)
    detail = Column(JSON, default=dict)                      # was die Registrierung mitgab (Person, Kanal ...)
    created_at = Column(DateTime, default=datetime.utcnow)


class MdmChallenge(Base):
    """Einmal-Kennwort, mit dem ein Gerät genau ein Zertifikat holen darf (SCEP)."""
    __tablename__ = "mdm_challenges"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    org_id = Column(Integer, nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False)
    purpose = Column(String(16), default="identity")
    device_id = Column(Integer, nullable=True)               # Erneuerung bzw. Zertifikat für WLAN/VPN
    enrollment_id = Column(Integer, nullable=True)
    detail = Column(JSON, default=dict)                      # was die Registrierung mitgibt (Person, Kanal ...)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class MdmPushCert(Base):
    """Push-Zertifikat von Apple (APNs). Ohne kann kein iPhone geweckt werden.

    Das Thema (``topic``) steckt in jedem registrierten Gerät: beim jährlichen
    Verlängern muss es DASSELBE Zertifikat sein (gleicher Apple-Account, im
    Portal „Renew“), sonst sind alle Geräte neu zu registrieren."""
    __tablename__ = "mdm_push_certs"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    status = Column(String(16), default="request")           # request (CSR wartet) | active | replaced
    topic = Column(String(160), default="", index=True)
    subject = Column(String(255), default="")
    apple_id = Column(String(200), default="")               # mit welchem Apple-Account erstellt (Merkhilfe)
    cert = Column(Text, default="")                          # PEM; Schlüssel in mdm_secrets
    csr = Column(Text, default="")
    not_after = Column(DateTime, nullable=True)
    checked_at = Column(DateTime, nullable=True)
    error = Column(String(500), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmCompliance(Base):
    """Compliance-Regel: Anforderungen und was bei Verstoß passiert."""
    __tablename__ = "mdm_compliance"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    platform = Column(String(16), default="any")             # any | apple | android
    name = Column(String(128), nullable=False)
    description = Column(Text, default="")
    rules = Column(JSON, default=dict)                       # {"passcode": true, "min_os": "26.2", ...}
    actions = Column(JSON, default=list)                     # [{"after_hours": 0, "do": "alert"}, ...]
    enabled = Column(Boolean, default=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmUpdatePlan(Base):
    """Update-Plan: welche Betriebssystemversion bis wann installiert sein muss."""
    __tablename__ = "mdm_update_plans"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    platform = Column(String(16), default="apple")           # apple | android
    name = Column(String(128), nullable=False)
    # apple: {"mode": "latest|version", "version": "", "days": 7, "time": "20:00", "url": ""}
    # android: {"type": "automatic|windowed|postpone", "start": 1320, "end": 300, "freeze": [...]}
    config = Column(JSON, default=dict)
    enabled = Column(Boolean, default=True)
    state = Column(JSON, default=dict)                       # Zielversionen mit Stichtag je Gerätefamilie
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmConnection(Base):
    """Verbindung zu Apple Business (ADE, Apps & Bücher) oder Google."""
    __tablename__ = "mdm_connections"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    kind = Column(String(16), nullable=False)                # ade | vpp | amapi
    name = Column(String(128), default="")
    status = Column(String(16), default="new")               # new | ok | error
    config = Column(JSON, default=dict)                      # öffentliche Angaben (Zertifikat, Enterprise-ID ...)
    state = Column(JSON, default=dict)                       # Organisation, Cursor, letzter Abgleich
    expires_at = Column(DateTime, nullable=True)
    synced_at = Column(DateTime, nullable=True)
    error = Column(String(500), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmAdeProfile(Base):
    """Einrichtungsprofil für Geräte aus Apple Business (Zero-Touch)."""
    __tablename__ = "mdm_ade_profiles"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    connection_id = Column(Integer, ForeignKey("mdm_connections.id", ondelete="CASCADE"), index=True, nullable=False)
    name = Column(String(125), nullable=False)
    profile_uuid = Column(String(64), default="")            # von Apple
    settings = Column(JSON, default=dict)                    # betreut, entfernbar, Seiten überspringen, Anmeldung ...
    group_ids = Column(JSON, default=list)
    is_default = Column(Boolean, default=False)              # neue Geräte bekommen dieses Profil von selbst
    error = Column(String(500), default="")
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class MdmAdeDevice(Base):
    """Ein Gerät aus Apple Business, das diesem Server zugeordnet ist."""
    __tablename__ = "mdm_ade_devices"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True, index=True)
    connection_id = Column(Integer, ForeignKey("mdm_connections.id", ondelete="CASCADE"), index=True, nullable=False)
    serial = Column(String(64), nullable=False, index=True)
    model = Column(String(128), default="")
    description = Column(String(255), default="")
    color = Column(String(64), default="")
    family = Column(String(32), default="")                  # iPhone | iPad
    profile_id = Column(Integer, nullable=True)              # welches Einrichtungsprofil es bekommen soll
    profile_status = Column(String(16), default="empty")     # empty | assigned | pushed | removed
    user_name = Column(String(200), default="")              # vorab zugeordnete Person
    user_email = Column(String(200), default="")
    assigned_at = Column(DateTime, nullable=True)
    assigned_by = Column(String(200), default="")
    removed = Column(Boolean, default=False)                 # nicht mehr diesem Server zugeordnet
    error = Column(String(255), default="")
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (UniqueConstraint("connection_id", "serial", name="uq_mdm_ade_device"),)


MDM_TABLES = [MdmOrg.__table__, MdmSecret.__table__, MdmDevice.__table__, MdmGroup.__table__,
              MdmGroupMember.__table__, MdmProfile.__table__, MdmApp.__table__, MdmAssignment.__table__,
              MdmDeviceProfile.__table__, MdmDeviceApp.__table__, MdmAppBackup.__table__, MdmMedia.__table__, MdmDataBackup.__table__,
              MdmBlob.__table__,
              MdmCommand.__table__, MdmEvent.__table__,
              MdmDeviceDetail.__table__, MdmDeviceControl.__table__, MdmLog.__table__,
              MdmEnrollment.__table__, MdmCertificate.__table__, MdmChallenge.__table__, MdmPushCert.__table__,
              MdmCompliance.__table__, MdmUpdatePlan.__table__, MdmConnection.__table__,
              MdmAdeProfile.__table__, MdmAdeDevice.__table__]


# ==============================================================================
# Familie: Kindersicherung (app/family)
# ==============================================================================
class FamilyChild(Base):
    """Ein Kind mit seinen Regeln. Eltern (``guardians``) steuern es ohne Admin-Rechte."""
    __tablename__ = "family_children"
    id = Column(Integer, primary_key=True)
    tenant_id = Column(Integer, ForeignKey("tenants.id", ondelete="CASCADE"), nullable=True, index=True)
    name = Column(String(100), nullable=False)
    color = Column(String(16), default="")
    timezone = Column(String(64), default="Europe/Berlin")
    guardians = Column(JSON, default=list)                   # Benutzer-IDs
    rules = Column(JSON, default=dict)                       # app/family/plan.py: DEFAULT_RULES
    state = Column(JSON, default=dict)                       # Pause, Extrazeit, Ferien ...
    applied = Column(JSON, default=dict)                     # zuletzt an die Geräte gegeben
    ask_token = Column(String(64), unique=True, nullable=False)  # Seite des Kindes: „Mehr Zeit“
    profiles = Column(JSON, default=dict)                    # {"apple": id, "android": id} in mdm_profiles
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class FamilyDevice(Base):
    """Ein Gerät des Kindes: verwaltetes Handy, Benutzer an einem PC oder Gerät an der FRITZ!Box."""
    __tablename__ = "family_devices"
    __table_args__ = (UniqueConstraint("mdm_device_id", name="ux_family_mdm"),
                      UniqueConstraint("agent_id", "os_user", name="ux_family_pc"),
                      UniqueConstraint("fritz_id", "mac", name="ux_family_fritz"))
    id = Column(Integer, primary_key=True)
    child_id = Column(Integer, ForeignKey("family_children.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(8), nullable=False)                 # mdm | pc | fritz
    label = Column(String(200), default="")
    mdm_device_id = Column(Integer, ForeignKey("mdm_devices.id", ondelete="CASCADE"), nullable=True)
    # Ohne Fremdschlüssel: Rechner und FRITZ!Boxen gehören zu anderen Teilen der Sicherung.
    agent_id = Column(Integer, nullable=True, index=True)
    os_user = Column(String(200), nullable=True)
    fritz_id = Column(Integer, nullable=True)
    mac = Column(String(17), nullable=True)
    state = Column(JSON, default=dict)                       # Rückmeldung des Geräts
    seen_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)


class FamilyUsage(Base):
    """Benutzte Minuten je Gerät und Tag."""
    __tablename__ = "family_usage"
    __table_args__ = (UniqueConstraint("device_id", "day", name="ux_family_usage"),)
    id = Column(Integer, primary_key=True)
    child_id = Column(Integer, ForeignKey("family_children.id", ondelete="CASCADE"), nullable=False, index=True)
    device_id = Column(Integer, ForeignKey("family_devices.id", ondelete="CASCADE"), nullable=False)
    day = Column(String(10), nullable=False, index=True)
    minutes = Column(Integer, default=0)
    apps = Column(JSON, default=dict)                        # {Name: Minuten}


class FamilyEvent(Base):
    """Wünsche des Kindes (mehr Zeit, neue App) und was Eltern entschieden haben."""
    __tablename__ = "family_events"
    id = Column(Integer, primary_key=True)
    child_id = Column(Integer, ForeignKey("family_children.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String(16), nullable=False)                # time | app | action | device
    status = Column(String(12), default="info", index=True)  # open | approved | denied | expired | info
    text = Column(Text, default="")
    data = Column(JSON, default=dict)
    actor = Column(String(100), default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)
    decided_at = Column(DateTime, nullable=True)


FAMILY_TABLES = [FamilyChild.__table__, FamilyDevice.__table__, FamilyUsage.__table__, FamilyEvent.__table__]
