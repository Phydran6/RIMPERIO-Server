#!/usr/bin/env python3
# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.25.07.03.46
# Changelog:   docs/changelog/syslog.md
# Beschreibung: RIMPERIO - Syslog Server mit erweitertem Parsing
#               Unterstützt: RFC 5424, RFC 3164 (BSD), UniFi Netconsole,
#               UniFi MAC/Model, Cisco IOS, Fortinet key=value,
#               JSON-Logs, generische Formate
# ==============================================================================

import asyncio
import fnmatch
import json
import logging
import math
import os
import re
import signal
import socket
import time
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Optional, Tuple

import asyncpg

import lognoise

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger('syslog_server')
# asyncpg meldet jeden misslungenen Verbindungsversuch mit Stacktrace. Dass die
# Datenbank weg ist (und wieder da), steht schon einmal lesbar hier im Protokoll.
logging.getLogger('asyncpg').setLevel(logging.ERROR)

DB_HOST      = os.getenv('DB_HOST',      'localhost')
DB_PORT      = int(os.getenv('DB_PORT',  '5432'))
DB_USER      = os.getenv('DB_USER',      'rimperio')
DB_PASSWORD  = os.getenv('DB_PASSWORD',  '')
DB_NAME      = os.getenv('DB_NAME',      'rimperio')
SYSLOG_PORT  = int(os.getenv('SYSLOG_PORT', '514'))
# Externe Datenbank: komplette Verbindung in einer Variable (hat Vorrang vor den
# Einzelwerten). DB_SSLMODE gehoert gesetzt, sobald die DB ausserhalb des
# Docker-Netzes steht - sonst laufen Zugangsdaten und Logs im Klartext.
DATABASE_URL = os.getenv('DATABASE_URL', '').strip()
DB_SSL       = os.getenv('DB_SSLMODE',   '').strip()
# Kurzlebiges Konto aus OpenBao (Sicherheitsumbau Stufe 4b): das Backend legt
# es in ein Volume im Arbeitsspeicher und stellt rechtzeitig ein neues aus.
DB_SOURCE    = os.getenv('RIMPERIO_DB_SOURCE', '').strip().lower()
DB_CREDS_FILE = os.getenv('RIMPERIO_DB_CREDS_FILE', '/run/rimperio-db/syslog.json')

BATCH_SIZE       = 500       # so viele Zeilen: sofort schreiben ...
BATCH_INTERVAL   = 2.0       # ... sonst spaetestens nach dieser Zeit
COPY_MAX         = 5000      # hoechstens so viele Zeilen in einem COPY
AGENT_CACHE_TTL  = 300
LAST_SEEN_INTERVAL = 10      # "zuletzt gesehen" gebuendelt schreiben
REPEAT_INTERVAL  = 30        # Wiederholungen gebuendelt nachtragen (wie im Backend)

# So viele Zeilen warten hoechstens im Speicher (rund 1 KB je Zeile). Die
# Datenbank darf kurz weg sein - Neustart, Update, Wechsel im Cluster -, ohne
# dass Meldungen verloren gehen. Darueber hinaus: UDP verwirft, TCP wartet.
BUFFER_MAX = int(os.getenv('SYSLOG_BUFFER_MAX', '50000'))

# Platte fast voll: Syslog verwerfen statt die Datenbank zu ersticken. Bei
# UDP gibt es kein "spaeter nochmal" - aber eine Datenbank, die wegen voller
# Platte nicht mehr startet, verliert ALLES (so geschehen am 2026-10-10).
# Gleiche Grenze wie im Backend (DISK_INGEST_STOP).
DISK_INGEST_STOP = float(os.getenv('DISK_INGEST_STOP', '95'))
_disk_checked_at = 0.0
_disk_blocked = False
_dropped = 0
_dropped_logged_at = 0.0



def utcnow() -> datetime:
    """UTC ohne Zeitzone - so stehen alle Zeiten in der Datenbank."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def disk_blocked() -> bool:
    """Wie `df` gerechnet, hoechstens alle 5 s gemessen."""
    global _disk_checked_at, _disk_blocked
    now = time.monotonic()
    if now - _disk_checked_at > 5:
        _disk_checked_at = now
        try:
            st = os.statvfs('/')
            used = st.f_blocks - st.f_bfree
            usable = used + st.f_bavail
            _disk_blocked = usable > 0 and used / usable * 100.0 >= DISK_INGEST_STOP
        except OSError:
            _disk_blocked = False
    return _disk_blocked


# Spaltenbreiten in logs/agents. Ein einziger zu langer Wert liess sonst den
# ganzen COPY-Stapel scheitern - bis zu 100 Meldungen anderer Geraete gleich mit.
FIELD_LIMITS = {'hostname': 255, 'ip_address': 45, 'level': 20, 'source': 100,
                'device_type': 50}


# =============================================================================
# Log-Handling: Rauschfilter, Sperrregeln und Dubletten (Kurzform von
# backend/app/loghandling.py; lognoise.py und lognoise.json sind Kopien aus dem
# Backend - scripts/lognoise.sh sync)
# =============================================================================
# Die Regeln pflegt die Oberflaeche (Logs -> Log-Handling); hier werden sie nur
# gelesen, alle RULES_REFRESH Sekunden. Gibt es die Tabelle (noch) nicht, laeuft
# alles wie bisher.
RULES_REFRESH = 30
LOW_LEVELS = ('debug', 'info', 'informational', 'notice')

_TPL_RULES = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}\b", re.I), "<mac>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"\b[0-9a-f]{12,}\b", re.I), "<hex>"),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), "<hex>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"), "<ts>"),
    (re.compile(r"\b\d+(?:[.,]\d+)?\b"), "#"),
]
_SPACES = re.compile(r"\s+")


@lru_cache(maxsize=4096)
def _template(text: str) -> str:
    for pattern, repl in _TPL_RULES:
        text = pattern.sub(repl, text)
    return _SPACES.sub(" ", text).strip()


def template(message: str, limit: int = 300) -> str:
    """Wie logexplain.template im Backend - beide muessen gleich rechnen."""
    return _template((message or "")[:2000])[:limit]


class LogRules:
    def __init__(self):
        self.rules = []
        self.loaded_at = 0.0
        self.hits = Counter()
        self.dedup = {'enabled': True, 'window_seconds': 300}
        self.noise = lognoise.load()

    async def refresh(self, pool):
        if time.monotonic() - self.loaded_at < RULES_REFRESH:
            return
        self.loaded_at = time.monotonic()
        try:
            async with pool.acquire() as conn:
                exists = await conn.fetchval("SELECT to_regclass('public.log_rules') IS NOT NULL")
                if exists:
                    rows = await conn.fetch(
                        "SELECT id, action, hostname, source, levels, match, pattern "
                        "FROM log_rules WHERE enabled ORDER BY id")
                    rules = []
                    for r in rows:
                        levels = r['levels']
                        if isinstance(levels, str):
                            try:
                                levels = json.loads(levels)
                            except ValueError:
                                levels = []
                        compiled = None
                        if r['match'] == 'regex':
                            try:
                                compiled = re.compile(r['pattern'])
                            except re.error:
                                continue
                        rules.append({'id': r['id'], 'action': r['action'], 'hostname': (r['hostname'] or '').lower(),
                                      'source': (r['source'] or '').lower(), 'levels': levels or [],
                                      'match': r['match'], 'pattern': r['pattern'], 'compiled': compiled})
                    self.rules = rules
                    if self.hits:
                        pending = dict(self.hits)
                        await conn.executemany(
                            "UPDATE log_rules SET hits = hits + $1, last_hit_at = NOW() WHERE id = $2",
                            [(n, rid) for rid, n in pending.items()])
                        self.hits.subtract(pending)         # erst abziehen, wenn sie gebucht sind
                        self.hits += Counter()              # Nullen raus
                saved = {row['key']: json.loads(row['value']) if isinstance(row['value'], str) else row['value']
                         for row in await conn.fetch(
                             "SELECT key, value FROM settings WHERE key IN ('log_dedup', 'log_noise_filter')")}
                cfg = saved.get('log_dedup')
                if cfg:
                    self.dedup = {'enabled': bool(cfg.get('enabled', True)),
                                  'window_seconds': int(cfg.get('window_seconds', 300) or 0)}
                cfg = saved.get('log_noise_filter') or {}
                self.noise.configure(cfg.get('mode'), cfg.get('keep') or ())
        except Exception as e:
            logger.debug("Log-Regeln nicht geladen: %s", e)

    def check(self, hostname, source, level, message):
        if not self.rules:
            return None
        lv = (level or '').lower()
        tpl = None
        for r in self.rules:
            if r['levels'] and lv not in r['levels']:
                continue
            if r['hostname'] and not fnmatch.fnmatch((hostname or '').lower(), r['hostname']):
                continue
            if r['source'] and not fnmatch.fnmatch((source or '').lower(), r['source']):
                continue
            msg = message or ''
            if r['match'] == 'contains':
                hit = r['pattern'].lower() in msg.lower()
            elif r['match'] == 'regex':
                hit = bool(r['compiled'] and r['compiled'].search(msg))
            else:
                if tpl is None:
                    tpl = template(msg)
                hit = tpl == r['pattern']
            if hit:
                self.hits[r['id']] += 1
                return r['action']
        return None


LOG_RULES = LogRules()


def clean_text(value: Any) -> str:
    """Text, den PostgreSQL annimmt: ohne NUL und ohne halbe Ersatzzeichen.

    Beides kann ein JSON-Log als Escape-Folge einschleusen ("\\u0000",
    "\\ud800") - das Netzpaket selbst sieht dabei harmlos aus.
    """
    text = str(value)
    if '\x00' in text:
        text = text.replace('\x00', '')
    if not text.isascii():
        text = text.encode('utf-8', 'replace').decode('utf-8')
    return text


def clean_json(value: Any) -> Any:
    """clean_text fuer jeden Text in einer JSON-Struktur."""
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, dict):
        return {clean_text(k): clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_json(v) for v in value]
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)                           # NaN/Infinity kennt JSON nicht
    return value


def dump_json(value: Any) -> str:
    """JSON-Text fuer die Spalte extra_data. Der Normalfall kostet nichts extra."""
    try:
        text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        if '\\u0000' not in text:
            text.encode('utf-8')
            return text
    except ValueError:                              # auch UnicodeEncodeError
        pass
    return json.dumps(clean_json(value), ensure_ascii=False)


def sanitize(data: Dict[str, Any]) -> Dict[str, Any]:
    """Textfelder auf Typ und Spaltenbreite bringen.

    JSON-Logs duerfen 'app' oder 'host' als Zahl liefern; COPY verlangt fuer
    VARCHAR aber Text und verwirft sonst den ganzen Stapel.
    """
    for key in ('hostname', 'ip_address', 'level', 'source', 'device_type',
                'message', 'raw_message'):
        value = data.get(key)
        if value is None:
            continue
        value = clean_text(value)
        limit = FIELD_LIMITS.get(key)
        if limit:
            value = value[:limit]
        data[key] = value
    return data


LEVEL_NAMES = {
    0: 'emergency', 1: 'alert', 2: 'critical', 3: 'error',
    4: 'warning',   5: 'notice', 6: 'info',    7: 'debug',
}

# Andere Schreibweisen in JSON-Logs. pino und bunyan nummerieren ihre Stufen.
LEVEL_ALIASES = {
    'emerg': 'emergency', 'panic': 'emergency', 'crit': 'critical', 'fatal': 'critical',
    'err': 'error', 'warn': 'warning', 'information': 'info', 'informational': 'info',
    'trace': 'debug', 'verbose': 'debug',
    '10': 'debug', '20': 'debug', '30': 'info', '40': 'warning', '50': 'error', '60': 'critical',
}

# Facility-Namen für lesbares Logging
FACILITY_NAMES = {
    0:  'kern',     1:  'user',    2:  'mail',   3:  'daemon',
    4:  'auth',     5:  'syslog',  6:  'lpr',    7:  'news',
    8:  'uucp',     9:  'cron',    10: 'authpriv', 11: 'ftp',
    16: 'local0',  17: 'local1',  18: 'local2', 19: 'local3',
    20: 'local4',  21: 'local5',  22: 'local6', 23: 'local7',
}

# ==============================================================================
# REGEX PATTERNS
# ==============================================================================

# RFC 5424 – modernes Syslog
# <34>1 2003-10-11T22:14:15.003Z host app - - - message
# structured-data ist "-" oder [id name="wert" ...][...]: die Werte duerfen
# Leerzeichen und (mit \\ davor) auch ] enthalten. Fehlt der Teil bei einem
# nachlaessigen Absender ganz, ist alles ab hier die Meldung.
RFC5424 = re.compile(
    r'^<(\d{1,3})>1\s+'
    r'(\S+)\s+'                          # timestamp (ISO 8601)
    r'(\S+)\s+'                          # hostname
    r'(\S+)\s+'                          # app-name
    r'(\S+)\s+'                          # procid
    r'(\S+)(?:\s+|$)'                    # msgid
    r'(?:(-|(?:\[(?:[^\]"\\]|\\.|"(?:[^"\\]|\\.)*")*\])+)(?:\s+|$))?'  # structured-data
    r'(.*)$',                            # message
    re.DOTALL,
)

# BSD / RFC 3164 – klassisches Syslog mit optionalem Jahr und Millisekunden
# <34>Oct 11 22:14:15 mymachine su: 'su root' failed
# <34>Oct 11 22:14:15.123 mymachine su[1234]: message
# <34>Oct 11 2024 22:14:15 mymachine su: message
BSD_SYSLOG = re.compile(
    r'^<(\d{1,3})>'
    r'([A-Z][a-z]{2}\s+\d{1,2}(?:\s+\d{4})?\s+\d{1,2}:\d{2}:\d{2}(?:\.\d+)?)'  # timestamp
    r'\s+(\S+)'                          # hostname
    r'\s+(\S+?)(?:\[\d+\])?:\s*'        # program[pid]:
    r'(.*)$',
    re.DOTALL,                           # mehrzeilig (Stacktrace): Stufe und Quelle behalten
)

# UniFi Netconsole – {hex} ist Sequenznummer, NICHT Hostname
# <6>{f1d1} [1234.567890] mclagsyncd[1234]: Message
UNIFI_NETCONSOLE = re.compile(
    r'^<(\d+)>\{([a-fA-F0-9]+)\}\s*\[[\d.]+\]\s*(\S+?)(?:\[\d+\])?:\s*(.*)$', re.DOTALL
)

# UniFi MAC/Model – <30>784558fc21cf,U6-LR-6.7.31+15618: hostapd: Message
UNIFI_MAC_MODEL = re.compile(
    r'^<(\d+)>([a-fA-F0-9]{12}),([^:]+):\s*(\S+?):\s*(.*)$', re.DOTALL
)

# Cisco IOS – <189>Oct 15 09:13:55.123: %LINK-3-UPDOWN: Interface ...
# Variante mit Sequence: <189>1234: Oct 15 09:13:55: %FAC-SEV-MNEM: msg
CISCO_IOS = re.compile(
    r'^<(\d+)>(?:\d+:\s*)?'
    r'(?:[A-Z][a-z]{2}\s+\d{1,2}\s+[\d:.]+\s*)?'  # optionaler Timestamp
    r':\s*%([A-Z0-9_]+-\d+-[A-Z0-9_]+):\s*(.*)$', re.DOTALL
)

# Nur Priority ohne weitere Struktur
SIMPLE = re.compile(r'^<(\d+)>\s*(.*)$', re.DOTALL)

# Fortinet key=value Erkennung (für lesbare Nachrichten)
_KV_PATTERN = re.compile(r'\b(\w+)=("(?:[^"\\]|\\.)*"|\S+)')

# Eingebettete Timestamps aus Nachrichten entfernen
# z.B. "2024-01-15T12:30:45 message" oder "Jan 15 12:30:45 message"
_EMBEDDED_TS = re.compile(
    r'^(?:\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\s+|'
    r'[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}\s+)'
)


class SyslogParser:
    """Parst alle gängigen Syslog-Formate."""

    @staticmethod
    def parse_priority(pri: int) -> Tuple[int, str]:
        facility = pri >> 3
        severity = pri & 0x07
        return facility, LEVEL_NAMES.get(severity, 'info')

    @staticmethod
    def format_mac(mac: str) -> str:
        return ':'.join(mac[i:i+2].lower() for i in range(0, 12, 2))

    @staticmethod
    def _clean_message(msg: str) -> str:
        """Entfernt führende eingebettete Timestamps aus dem Nachrichtentext."""
        return _EMBEDDED_TS.sub('', msg).strip()

    @staticmethod
    def _extract_kv(msg: str) -> Dict[str, str]:
        """Extrahiert key=value Paare aus Fortinet/Palo-Alto-Style Nachrichten."""
        result = {}
        for m in _KV_PATTERN.finditer(msg):
            key = m.group(1)
            val = m.group(2).strip('"')
            result[key] = val
        return result

    def parse(self, raw: str, sender_ip: str) -> Dict[str, Any]:
        raw = raw.strip()

        result: Dict[str, Any] = {
            'hostname':    sender_ip,
            'ip_address':  sender_ip,
            'mac_address': None,
            'device_type': 'syslog',
            'facility':    1,
            'level':       'info',
            'source':      'unknown',
            'message':     raw,
            'raw_message': raw,
            'extra_data':  {},
        }

        # ── 1. RFC 5424 ──────────────────────────────────────────────────────
        m = RFC5424.match(raw)
        if m:
            pri, ts, host, app, procid, msgid, sd, msg = m.groups()
            fac, lvl = self.parse_priority(int(pri))
            hostname = host if host != '-' else sender_ip
            source   = app  if app  != '-' else 'unknown'
            message  = self._clean_message(msg) if msg else ''
            # BOM entfernen falls vorhanden
            if message.startswith('\ufeff'):
                message = message[1:]
            result.update({
                'hostname':    hostname,
                'facility':    fac,
                'level':       lvl,
                'source':      source,
                'message':     message or msg,
                'device_type': 'syslog',
                'extra_data':  {
                    'format':    'rfc5424',
                    'timestamp': ts,
                    'procid':    procid if procid != '-' else None,
                    'msgid':     msgid  if msgid  != '-' else None,
                    **({'structured_data': sd} if sd and sd != '-' else {}),
                },
            })
            return result

        # ── 2. UniFi Netconsole ──────────────────────────────────────────────
        m = UNIFI_NETCONSOLE.match(raw)
        if m:
            pri, hex_seq, source, msg = m.groups()
            fac, lvl = self.parse_priority(int(pri))
            result.update({
                'hostname':    sender_ip,
                'facility':    fac,
                'level':       lvl,
                'source':      source,
                'message':     msg,
                'device_type': 'unifi_ap',
                'extra_data':  {'format': 'netconsole', 'sequence': hex_seq},
            })
            return result

        # ── 3. UniFi MAC/Model ───────────────────────────────────────────────
        m = UNIFI_MAC_MODEL.match(raw)
        if m:
            pri, mac_raw, model, source, msg = m.groups()
            fac, lvl = self.parse_priority(int(pri))
            mac = self.format_mac(mac_raw)
            result.update({
                'hostname':    mac,
                'mac_address': mac,
                'facility':    fac,
                'level':       lvl,
                'source':      source,
                'message':     msg,
                'device_type': 'unifi_ap',
                'extra_data':  {'format': 'mac_model', 'model': model},
            })
            return result

        # ── 4. Cisco IOS ─────────────────────────────────────────────────────
        m = CISCO_IOS.match(raw)
        if m:
            pri, mnemonic, msg = m.groups()
            fac, lvl = self.parse_priority(int(pri))
            # %LINK-3-UPDOWN → source=LINK, level aus Ziffer
            parts = mnemonic.split('-')
            cisco_source = parts[0] if parts else mnemonic
            # Cisco-Severity überschreibt ggf. das Priority-Level
            if len(parts) >= 2:
                try:
                    lvl = LEVEL_NAMES.get(int(parts[1]), lvl)
                except ValueError:
                    pass
            result.update({
                'hostname':    sender_ip,
                'facility':    fac,
                'level':       lvl,
                'source':      cisco_source,
                'message':     msg,
                'device_type': 'network_device',
                'extra_data':  {'format': 'cisco_ios', 'mnemonic': mnemonic},
            })
            return result

        # ── 5. BSD / RFC 3164 ────────────────────────────────────────────────
        m = BSD_SYSLOG.match(raw)
        if m:
            pri, ts, host, source, msg = m.groups()
            fac, lvl = self.parse_priority(int(pri))
            message = self._clean_message(msg)
            extra: Dict[str, Any] = {'format': 'bsd', 'timestamp': ts.strip()}

            # Fortinet / Palo Alto key=value Erkennung
            if '=' in message:
                kv = self._extract_kv(message)
                if len(kv) >= 3:
                    extra['format'] = 'kv'
                    extra['kv'] = kv
                    # Lesbare Zusammenfassung aus wichtigen Feldern bauen
                    readable = self._kv_to_readable(kv, message)
                    if readable:
                        message = readable

            result.update({
                'hostname':    host,
                'facility':    fac,
                'level':       lvl,
                'source':      source,
                'message':     message or msg,
                'extra_data':  extra,
            })
            return result

        # ── 6. JSON-Log ──────────────────────────────────────────────────────
        # Versuche, JSON nach der Priority zu parsen
        m = SIMPLE.match(raw)
        if m:
            pri, rest = m.groups()
            fac, lvl = self.parse_priority(int(pri))
            rest = rest.strip()
            if rest.startswith('{'):
                try:
                    data = json.loads(rest)
                    msg     = data.get('message') or data.get('msg') or data.get('log') or rest
                    source  = data.get('app') or data.get('service') or data.get('program') or 'unknown'
                    host    = data.get('hostname') or data.get('host') or sender_ip
                    # str(): pino/bunyan liefern das Level als Zahl ("level": 30).
                    # Ohne Umwandlung warf .lower() - die Meldung ging verloren,
                    # bei TCP sogar die ganze Verbindung.
                    j_level = str(data.get('level') or data.get('severity') or '').strip().lower()
                    j_level = LEVEL_ALIASES.get(j_level, j_level)
                    if j_level in LEVEL_NAMES.values():
                        lvl = j_level
                    result.update({
                        'hostname':    host,
                        'facility':    fac,
                        'level':       lvl,
                        'source':      source,
                        'message':     str(msg),
                        'extra_data':  {'format': 'json', 'json': data},
                    })
                    return result
                except (json.JSONDecodeError, TypeError):
                    pass

            # Kein strukturiertes Format – Nachricht so gut wie möglich bereinigen
            message = self._clean_message(rest)
            result.update({'facility': fac, 'level': lvl, 'message': message or rest})

        return result

    @staticmethod
    def _kv_to_readable(kv: Dict[str, str], fallback: str) -> str:
        """Baut eine lesbare Zusammenfassung aus key=value Paaren."""
        # Häufige Felder bevorzugen
        msg = kv.get('msg') or kv.get('message') or kv.get('action', '')
        devname = kv.get('devname') or kv.get('device') or ''
        user = kv.get('user') or kv.get('srcuser') or ''
        src  = kv.get('srcip') or kv.get('src') or ''
        dst  = kv.get('dstip') or kv.get('dst') or ''

        parts = []
        if devname: parts.append(devname)
        if msg:     parts.append(msg)
        if user:    parts.append(f'user={user}')
        if src:     parts.append(f'src={src}')
        if dst:     parts.append(f'dst={dst}')

        if parts:
            return ' | '.join(parts)
        # Wenn keine bekannten Felder, Fallback
        return ''


# Zustand einer Zeile auf dem Weg in die Datenbank
QUEUED, WRITING, STORED, LOST = range(4)

LOG_COLUMNS = ('id', 'agent_id', 'hostname', 'ip_address', 'timestamp', 'created_at',
               'facility', 'level', 'source', 'message', 'raw_message', 'extra_data')

# Die Datenbank ist gerade nicht zu gebrauchen (weg, voll, startet, Wechsel im
# Cluster, Konto wird getauscht): aufheben und spaeter noch einmal. Alles andere
# liegt an den Daten - dann hilft auch ein zweiter Versuch nicht.
DB_TROUBLE = (
    OSError, asyncio.TimeoutError,
    asyncpg.PostgresConnectionError,                    # 08...: Verbindung
    asyncpg.OperatorInterventionError,                  # 57...: faehrt herunter/hoch
    asyncpg.InsufficientResourcesError,                 # 53...: Platte, Speicher, Verbindungen
    asyncpg.ReadOnlySQLTransactionError,                # 25006: dieser Knoten ist jetzt Standby
    asyncpg.InvalidAuthorizationSpecificationError,     # 28...: Konto abgelaufen
    asyncpg.InsufficientPrivilegeError, asyncpg.UndefinedTableError,
    asyncpg.ObjectNotInPrerequisiteStateError, asyncpg.TransactionRollbackError,
)


class LogRow:
    """Eine Zeile fuer `logs`."""
    __slots__ = ('device', 'at', 'facility', 'level', 'source', 'message', 'raw', 'extra', 'id', 'state')

    def __init__(self, device: tuple, at: datetime, data: Dict[str, Any], extra: dict):
        self.device = device                            # (hostname, ip, mac)
        self.at = at
        self.facility = data['facility']
        self.level = data['level']
        self.source = data['source']
        self.message = data['message']
        self.raw = data['raw_message']
        self.extra = extra
        self.id: Optional[int] = None
        self.state = QUEUED

    def record(self, agent_id: Optional[int]) -> tuple:
        return (self.id, agent_id, self.device[0], self.device[1], self.at, self.at, self.facility,
                self.level, self.source, self.message, self.raw, dump_json(self.extra))

    def done(self, state: int) -> None:
        """Gespeichert oder verloren - gebraucht wird ab jetzt nur noch die ID."""
        self.state = state
        self.message = self.raw = self.extra = None


class DatabaseManager:
    """Sammelt Meldungen im Speicher und schreibt sie gebuendelt.

    Annehmen (submit) und Schreiben (flush) sind getrennt: submit fasst die
    Datenbank nie an und wartet nie. Ist sie langsam oder kurz weg, wachsen nur
    die wartenden Zeilen (hoechstens BUFFER_MAX) - verloren geht dabei nichts.
    """

    def __init__(self):
        self.pool = None
        self._agent_cache: Dict[tuple, Tuple[int, float]] = {}
        # Bekannte Angaben je Absender fuer die Zuordnung zum Geraet
        self._device_info: Dict[tuple, Tuple[str, dict]] = {}
        self._buffer: List[LogRow] = []                 # wartet auf den naechsten Stapel
        self._backlog: List[LogRow] = []                # gerade in Arbeit bzw. noch nicht losgeworden
        # (Absender, Stufe, Quelle, Text) -> Zeile, die noch im Puffer liegt.
        # Gleiche Meldungen innerhalb eines Stapels werden zu einer Zeile mit
        # Anzahl zusammengefasst statt hundertfach gespeichert.
        self._batch_index: Dict[tuple, LogRow] = {}
        # Dubletten ueber Stapel hinweg: (Absender, Stufe, Quelle, Vorlage) ->
        # (erstes Auftreten, Zeile). Aelteste zuerst.
        self._recent: "OrderedDict[tuple, Tuple[float, LogRow]]" = OrderedDict()
        # Zeile -> [ausstehende Wiederholungen, zuletzt]
        self._repeats: Dict[LogRow, list] = {}
        self._seen: set = set()                         # Absender seit dem letzten last_seen
        self._noise: Counter = Counter()                # (Absender, Regel) -> vom Rauschfilter weggelassen
        self._id_sequence: Optional[str] = None
        self._wake = asyncio.Event()
        self._flush_lock = asyncio.Lock()
        self._stopping = False
        self._trouble_since: Optional[float] = None
        self.blocked = 0

    def _file_creds(self) -> Optional[dict]:
        """Konto aus OpenBao (vom Backend in syslog.json gelegt)."""
        try:
            with open(DB_CREDS_FILE) as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        if not data.get('user') or not data.get('password'):
            return None
        return data

    async def _create_pool(self, user: str, password: str):
        if DATABASE_URL:
            # Im Cluster: Liste der Hosts (eigener + Partner) aus der URL,
            # Konto aus OpenBao - Angaben hier gehen der URL vor.
            return await asyncpg.create_pool(
                dsn=DATABASE_URL, user=user, password=password,
                min_size=2, max_size=10, ssl=DB_SSL or None,
            )
        return await asyncpg.create_pool(
            host=DB_HOST, port=DB_PORT, user=user,
            password=password, database=DB_NAME,
            min_size=2, max_size=10, ssl=DB_SSL or None,
        )

    async def connect(self):
        if DB_SOURCE == 'openbao':
            await self._connect_openbao()
            return
        for i in range(30):
            try:
                if DATABASE_URL:
                    # Externe Datenbank als fertige URL (gleiche Variable wie im Backend).
                    self.pool = await asyncpg.create_pool(
                        dsn=DATABASE_URL, min_size=2, max_size=10, ssl=DB_SSL or None,
                    )
                    logger.info("DB verbunden ueber DATABASE_URL")
                    return
                self.pool = await self._create_pool(DB_USER, DB_PASSWORD)
                logger.info("DB verbunden: %s:%s/%s", DB_HOST, DB_PORT, DB_NAME)
                return
            except Exception as e:
                logger.warning("DB Verbindung fehlgeschlagen (%s/30): %s", i + 1, e)
                await asyncio.sleep(2)
        raise RuntimeError("DB Verbindung dauerhaft fehlgeschlagen")

    async def _connect_openbao(self):
        """Wartet auf das Konto vom Backend und verbindet sich damit."""
        waited = 0
        while True:
            creds = self._file_creds()
            if creds:
                try:
                    self.pool = await self._create_pool(creds['user'], creds['password'])
                    self._creds_written = creds.get('written')
                    logger.info("DB verbunden mit kurzlebigem Konto %s", creds['user'])
                    return
                except Exception as e:
                    logger.warning("DB Verbindung mit Konto aus OpenBao fehlgeschlagen: %s", e)
            elif waited % 30 == 0:
                logger.info("Warte auf das Datenbank-Konto vom Backend (%s) ...", DB_CREDS_FILE)
            await asyncio.sleep(3)
            waited += 3

    async def creds_watch(self):
        """Neues Konto vom Backend: neue Verbindungen damit, alte schliessen."""
        while True:
            await asyncio.sleep(15)
            creds = self._file_creds()
            if not creds or creds.get('written') == getattr(self, '_creds_written', None):
                continue
            try:
                pool = await self._create_pool(creds['user'], creds['password'])
            except Exception as e:
                logger.warning("Neues Datenbank-Konto %s nicht nutzbar: %s", creds['user'], e)
                continue
            old, self.pool = self.pool, pool
            self._creds_written = creds.get('written')
            logger.info("DB: neues kurzlebiges Konto %s", creds['user'])
            if old:
                try:
                    await asyncio.wait_for(old.close(), timeout=30)
                except Exception:
                    old.terminate()

    # ------------------------------------------------------------------ Annahme
    def waiting(self) -> int:
        """Meldungen, die noch nicht in der Datenbank stehen."""
        return len(self._buffer) + len(self._backlog)

    def crowded(self) -> bool:
        """Haelfte des Puffers voll - TCP-Absender sollen kurz warten."""
        return self.waiting() >= BUFFER_MAX // 2

    def _drop(self, reason: str) -> bool:
        global _dropped, _dropped_logged_at
        _dropped += 1
        now = time.monotonic()
        if now - _dropped_logged_at > 60:
            _dropped_logged_at = now
            logger.error("%s - %s Syslog-Meldungen verworfen", reason, _dropped)
        return False

    def submit(self, data: Dict[str, Any]) -> bool:
        """Nimmt eine Meldung an. False: verworfen (Platte voll, Puffer voll,
        Rauschen, Sperrregel)."""
        if disk_blocked():
            return self._drop(f"Platte >= {DISK_INGEST_STOP} %")
        if self.waiting() >= BUFFER_MAX:
            return self._drop(f"Datenbank kommt nicht nach, {self.waiting()} Zeilen warten")

        data = sanitize(data)
        extra = data.get('extra_data') or {}
        if not isinstance(extra, dict):
            extra = {'value': extra}
        # Der Absender lebt - auch wenn seine Zeile gleich wegfaellt.
        device = (data['hostname'], data['ip_address'], data.get('mac_address'))
        if device not in self._device_info:
            self._device_info[device] = (data['device_type'], dict(extra))
        self._seen.add(device)

        # Bei key=value (Fortinet, Sophos ...) ist `message` nur die Kurzfassung.
        text = data['raw_message'] if extra.get('format') == 'kv' else data['message']
        noise = LOG_RULES.noise.check(data['source'], data['level'], text)
        if noise is not None:
            if noise.drop:
                self._noise[device, noise.id] += 1
                return False
            data['level'] = 'info'
        verdict = LOG_RULES.check(data['hostname'], data['source'], data['level'], data['message'])
        if verdict == 'drop':
            self.blocked += 1
            return False
        if verdict == 'downgrade':
            data['level'] = 'debug'
        now = utcnow()
        level = (data['level'] or '').lower()

        # Info/Hinweis/Debug, die bis auf Zahlen/IPs gerade schon kam: nur
        # hochzaehlen. Warnungen und Fehler bleiben immer einzelne Zeilen.
        similar = None
        window = LOG_RULES.dedup.get('window_seconds') if LOG_RULES.dedup.get('enabled') else 0
        if window and level in LOW_LEVELS:
            similar = (device, level, data['source'] or '', template(data['message'] or '', 200))
            entry = self._recent.get(similar)
            if entry and time.monotonic() - entry[0] <= window:
                self._count(entry[1], now, similar=True)
                return True
        same = (device, data['level'], data['source'], data['message'])
        row = self._batch_index.get(same)
        if row is not None:
            self._count(row, now, similar=False)
            return True

        row = LogRow(device, now, data, extra)
        self._batch_index[same] = row
        self._buffer.append(row)
        if similar:
            self._remember(similar, row, window)
        if len(self._buffer) >= BATCH_SIZE:
            self._wake.set()
        return True

    def _count(self, row: LogRow, now: datetime, similar: bool) -> None:
        """Eine Wiederholung von `row` - direkt an der Zeile, solange sie noch hier liegt."""
        if row.state == QUEUED:
            row.extra['repeat'] = row.extra.get('repeat', 1) + 1
            row.extra['repeat_last'] = now.isoformat()
            if similar:
                row.extra['repeat_similar'] = True
        elif row.state != LOST:
            entry = self._repeats.setdefault(row, [0, now])
            entry[0] += 1
            entry[1] = now

    def _remember(self, key: tuple, row: LogRow, window: float) -> None:
        now = time.monotonic()
        self._recent[key] = (now, row)
        self._recent.move_to_end(key)
        # Vorne liegen die aeltesten: Abgelaufenes gleich mit wegraeumen.
        for _ in range(4):
            oldest = next(iter(self._recent))
            if now - self._recent[oldest][0] <= window and len(self._recent) <= 50000:
                break
            del self._recent[oldest]

    # ----------------------------------------------------------------- Schreiben
    async def flush(self) -> bool:
        """Schreibt, was gerade wartet. False: Datenbank nicht bereit - alles
        noch nicht Gespeicherte bleibt fuer den naechsten Versuch liegen."""
        async with self._flush_lock:
            self._backlog += self._buffer
            self._buffer, self._batch_index = [], {}
            for row in self._backlog:
                row.state = WRITING
            while self._backlog:
                chunk = self._backlog[:COPY_MAX]
                try:
                    async with self.pool.acquire(timeout=10) as conn:
                        await self._store(conn, chunk)
                except Exception as e:
                    # _store laesst nur Fehler durch, die an der Datenbank
                    # liegen. Was davor schon geschrieben war, ist erledigt.
                    self._backlog = [row for row in self._backlog if row.state == WRITING]
                    await self._report_trouble(e)
                    return False
                self._backlog = self._backlog[len(chunk):]
            if self._trouble_since is not None:
                logger.info("Datenbank wieder da (nach %.0f s) - alle wartenden Meldungen gespeichert",
                            time.monotonic() - self._trouble_since)
                self._trouble_since = None
            return True

    async def _report_trouble(self, error: Exception) -> None:
        if self._trouble_since is None:
            self._trouble_since = time.monotonic()
            logger.error("Datenbank nicht bereit (%s: %s) - %s Meldungen warten im Speicher",
                         type(error).__name__, error, self.waiting())
        try:
            # Bestehende Verbindungen nicht weiter benutzen: nach einem Wechsel
            # im Cluster zeigen sie auf den falschen Knoten.
            await self.pool.expire_connections()
        except Exception:                               # Pool wird gerade getauscht
            pass

    async def _store(self, conn, rows: List[LogRow]) -> None:
        fresh = [row for row in rows if row.id is None]
        if fresh:
            await self._assign_ids(conn, fresh)
        agents = await self._resolve_agents(conn, [row.device for row in rows])
        try:
            await self._copy(conn, rows, agents)
        except asyncpg.ForeignKeyViolationError:
            # Ein Geraet wurde in der Oberflaeche geloescht, der Zwischenspeicher
            # kennt aber noch seine alte ID: neu nachschlagen (und anlegen).
            self._agent_cache.clear()
            rows = [row for row in rows if row.state == WRITING]
            agents = await self._resolve_agents(conn, [row.device for row in rows])
            try:
                await self._copy(conn, rows, agents)
            except asyncpg.ForeignKeyViolationError:    # gerade eben wieder geloescht
                await self._copy(conn, [row for row in rows if row.state == WRITING], {})

    async def _assign_ids(self, conn, rows: List[LogRow]) -> None:
        """IDs vorab ziehen. So laesst sich eine Zeile spaeter gezielt
        hochzaehlen - und ein zweiter Versuch nach einem Abbruch mitten im
        Schreiben legt sie nicht doppelt an."""
        if self._id_sequence is None:
            self._id_sequence = await conn.fetchval("SELECT pg_get_serial_sequence('logs', 'id')") or 'logs_id_seq'
        ids = await conn.fetch("SELECT nextval($1::text::regclass) FROM generate_series(1, $2::int)",
                               self._id_sequence, len(rows))
        for row, record in zip(rows, ids):
            row.id = record[0]

    async def _copy(self, conn, rows: List[LogRow], agents: Dict[tuple, int]) -> None:
        """COPY; ein einzelner unbrauchbarer Wert kostet nur seine eigene Zeile."""
        if not rows:
            return
        try:
            await conn.copy_records_to_table(
                'logs', records=[row.record(agents.get(row.device)) for row in rows],
                columns=LOG_COLUMNS, timeout=60)
        except asyncpg.ForeignKeyViolationError:
            raise
        except DB_TROUBLE:
            raise
        except Exception as e:
            if conn.is_closed():
                raise
            if len(rows) > 1:
                middle = len(rows) // 2
                await self._copy(conn, rows[:middle], agents)
                await self._copy(conn, rows[middle:], agents)
                return
            row = rows[0]
            if isinstance(e, asyncpg.UniqueViolationError):
                # Schon da: der vorige Versuch kam durch, nur die Bestaetigung nicht.
                # (Oder die ID gehoert nach einem Restore jemand anderem.)
                if await conn.fetchval("SELECT message IS NOT DISTINCT FROM $2 FROM logs WHERE id = $1",
                                       row.id, row.message):
                    row.done(STORED)
                    return
                await self._assign_ids(conn, rows)
                await self._copy(conn, rows, agents)
                return
            logger.error("Meldung von %s nicht speicherbar (%s): %s", row.device[1], type(e).__name__, e)
            row.done(LOST)
            return
        for row in rows:
            row.done(STORED)

    async def _resolve_agents(self, conn, devices: Iterable[tuple]) -> Dict[tuple, int]:
        """Absender -> Geraete-ID, aus dem Zwischenspeicher oder der Datenbank."""
        now = time.monotonic()
        known: Dict[tuple, int] = {}
        for device in devices:
            if device in known:
                continue
            cached = self._agent_cache.get(device)
            if cached and now - cached[1] < AGENT_CACHE_TTL:
                known[device] = cached[0]
                continue
            agent_id = await self._find_or_create_agent(conn, device)
            if agent_id is not None:
                known[device] = agent_id
                self._agent_cache[device] = (agent_id, now)
        if len(self._agent_cache) > 10_000:
            # Abgelaufene Eintraege wegwerfen - viele wechselnde Absender
            # (DHCP, Scanner) liessen den Zwischenspeicher sonst endlos wachsen.
            self._agent_cache = {k: v for k, v in self._agent_cache.items() if now - v[1] < AGENT_CACHE_TTL}
        return known

    async def _find_or_create_agent(self, conn, device: tuple) -> Optional[int]:
        hostname, ip, mac = device
        device_type, extra = self._device_info.get(device, ('syslog', {}))
        find = "SELECT id, device_type, mac_address FROM agents WHERE {} ORDER BY id LIMIT 1"
        row = await conn.fetchrow(find.format("mac_address = $1"), mac) if mac else None
        if row is None:
            row = await conn.fetchrow(find.format("hostname = $1 AND ip_address = $2"), hostname, ip)
        if row is None:
            try:
                new_id = await conn.fetchval(
                    """INSERT INTO agents (hostname, ip_address, mac_address, device_type, extra_data)
                       VALUES ($1, $2, $3, $4, $5::jsonb) ON CONFLICT DO NOTHING RETURNING id""",
                    hostname, ip, mac, device_type, dump_json(extra))
            except DB_TROUBLE:
                raise
            except Exception as e:
                logger.error("Gerät %s (%s) nicht angelegt: %s", hostname, ip, e)
                return None
            if new_id is not None:
                return new_id
            # Kam im selben Moment ueber einen anderen Weg dazu (HTTPS-Agent).
            return await conn.fetchval("SELECT id FROM agents WHERE hostname = $1 AND ip_address = $2 "
                                       "ORDER BY id LIMIT 1", hostname, ip)
        updates, params = [], [row['id']]
        if row['device_type'] in (None, 'unknown') and device_type and device_type != 'unknown':
            params.append(device_type)
            updates.append(f"device_type = ${len(params)}")
        if not row['mac_address'] and mac:
            params.append(mac)
            updates.append(f"mac_address = ${len(params)}")
        if updates:
            await conn.execute(f"UPDATE agents SET {', '.join(updates)} WHERE id = $1", *params)
        return row['id']

    async def _flush_last_seen(self) -> None:
        """Wer hat sich gemeldet - und was davon war Rauschen? Ein Geraet, von
        dem nur Rauschen kommt, wird hier auch erst angelegt."""
        seen, self._seen = self._seen, set()
        if seen:
            async with self.pool.acquire(timeout=10) as conn:
                agents = await self._resolve_agents(conn, seen)
                await conn.execute("UPDATE agents SET last_seen = $2 WHERE id = ANY($1::int[])",
                                   sorted(set(agents.values())), utcnow(), timeout=30)
                await self._flush_noise(conn, agents)
        self._device_info = {k: v for k, v in self._device_info.items() if k in seen}

    async def _flush_noise(self, conn, agents: Dict[tuple, int]) -> None:
        due = [(agents[device], rule, n) for (device, rule), n in self._noise.items() if device in agents]
        self._noise.clear()
        if not due:
            return
        try:
            await conn.execute(
                "INSERT INTO log_noise AS n (day, agent_id, rule, lines, last_at) "
                "SELECT $4::date, u.agent_id, u.rule, sum(u.lines), $5::timestamp "
                "FROM unnest($1::int[], $2::text[], $3::bigint[]) AS u(agent_id, rule, lines) "
                "JOIN agents a ON a.id = u.agent_id GROUP BY u.agent_id, u.rule "
                "ON CONFLICT (day, agent_id, rule) DO UPDATE "
                "SET lines = n.lines + EXCLUDED.lines, last_at = EXCLUDED.last_at",
                *(list(column) for column in zip(*due)), utcnow().date(), utcnow(), timeout=30)
        except asyncpg.PostgresError as e:
            # Nur Statistik: vor dem ersten Start des neuen Backends fehlt die Tabelle noch.
            logger.debug("Rauschfilter-Zähler nicht gespeichert: %s", e)

    async def _flush_repeats(self) -> None:
        """Wiederholungen an ihrer Zeile nachtragen - ueber die ID, nicht ueber
        den Text: die Suche nach dem Text kostete auf einer grossen Tabelle
        hunderte Millisekunden je Meldung."""
        pending, self._repeats = self._repeats, {}
        due = []
        for row, (count, last) in pending.items():
            if row.state == STORED:
                due.append((row.id, count, last.isoformat()))
            elif row.state != LOST:                     # noch nicht geschrieben
                self._merge_repeat(row, count, last)
        if not due:
            return
        due.sort()
        try:
            async with self.pool.acquire(timeout=10) as conn:
                await conn.execute(
                    "UPDATE logs l SET extra_data = COALESCE(l.extra_data::jsonb, '{}'::jsonb) || jsonb_build_object("
                    "'repeat', COALESCE((l.extra_data::jsonb->>'repeat')::int, 1) + u.n, "
                    "'repeat_last', u.last, 'repeat_similar', true) "
                    "FROM unnest($1::bigint[], $2::int[], $3::text[]) AS u(id, n, last) WHERE l.id = u.id",
                    *(list(column) for column in zip(*due)), timeout=60)
        except Exception:
            for row, (count, last) in pending.items():
                if row.state == STORED:
                    self._merge_repeat(row, count, last)
            raise

    def _merge_repeat(self, row: LogRow, count: int, last: datetime) -> None:
        entry = self._repeats.setdefault(row, [0, last])
        entry[0] += count
        entry[1] = max(entry[1], last)

    async def run(self) -> None:
        """Schreibt fortlaufend, bis stop() kommt."""
        last_seen_at = repeats_at = time.monotonic()
        while not self._stopping:
            try:
                await asyncio.wait_for(self._wake.wait(), BATCH_INTERVAL)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()
            try:
                if not await self.flush():
                    if not self._stopping:
                        await asyncio.sleep(BATCH_INTERVAL)
                    continue
                now = time.monotonic()
                if now - last_seen_at >= LAST_SEEN_INTERVAL:
                    last_seen_at = now
                    await self._flush_last_seen()
                if now - repeats_at >= REPEAT_INTERVAL:
                    repeats_at = now
                    await self._flush_repeats()
                await LOG_RULES.refresh(self.pool)
            except Exception as e:
                logger.error("Fehler beim Schreiben: %s: %s", type(e).__name__, e)

    async def close(self) -> None:
        """Letzter Stapel vor dem Ende: nichts bleibt im Speicher zurueck."""
        if not self.pool:
            if self.waiting():
                logger.error("Beendet ohne Datenbank - %s Meldungen verloren", self.waiting())
            return
        try:
            if await self.flush():
                await self._flush_last_seen()
                await self._flush_repeats()
            else:
                logger.error("Beendet ohne Datenbank - %s Meldungen verloren", self.waiting())
        except Exception as e:
            logger.error("Letzter Stapel nicht vollständig geschrieben: %s", e)
        self.pool.terminate()

    def stop(self) -> None:
        self._stopping = True
        self._wake.set()


class SyslogUDPProtocol(asyncio.DatagramProtocol):
    def __init__(self, parser: SyslogParser, db: DatabaseManager):
        self.parser = parser
        self.db = db

    def datagram_received(self, data: bytes, addr: Tuple[str, int]):
        # NUL-Zeichen entfernen: PostgreSQL nimmt sie weder in Text noch in
        # JSONB an, und eine solche Meldung riss den ganzen Stapel mit.
        msg = data.decode('utf-8', errors='replace').replace('\x00', '').strip()
        if not msg:
            return
        try:
            self.db.submit(self.parser.parse(msg, addr[0]))
        except Exception as e:
            logger.error("UDP-Verarbeitungsfehler (%s): %s", addr[0], e)


# TCP-Syslog ist ohne Anmeldung erreichbar. Ohne Grenzen konnte jeder im Netz
# tausende Verbindungen oeffnen und still halten (Slowloris) - bis dem
# Empfaenger die Dateideskriptoren ausgingen und auch echte Geraete nicht mehr
# liefern konnten. Daher: hoechstens so viele Verbindungen insgesamt und je
# Absender, und eine Verbindung ohne Zeile in dieser Zeit wird geschlossen
# (Geraete mit dauerhafter Verbindung bauen sie beim naechsten Ereignis neu auf).
TCP_MAX_CONNECTIONS = int(os.getenv('SYSLOG_TCP_MAX_CONNECTIONS', '1000'))
TCP_MAX_PER_SOURCE = int(os.getenv('SYSLOG_TCP_MAX_PER_SOURCE', '50'))
TCP_IDLE_TIMEOUT = float(os.getenv('SYSLOG_TCP_IDLE_TIMEOUT', '900'))
_tcp_open: Dict[str, int] = {}
_tcp_rejected_logged_at = 0.0


def _tcp_admit(ip: str) -> bool:
    """Darf diese Verbindung bleiben? Zaehlt sie bei Ja mit."""
    global _tcp_rejected_logged_at
    total = sum(_tcp_open.values())
    if total >= TCP_MAX_CONNECTIONS or _tcp_open.get(ip, 0) >= TCP_MAX_PER_SOURCE:
        now = time.monotonic()
        if now - _tcp_rejected_logged_at > 60:
            _tcp_rejected_logged_at = now
            logger.warning("TCP-Verbindung von %s abgewiesen: %s offen (davon %s von diesem Absender)",
                           ip, total, _tcp_open.get(ip, 0))
        return False
    _tcp_open[ip] = _tcp_open.get(ip, 0) + 1
    return True


def _tcp_release(ip: str) -> None:
    left = _tcp_open.get(ip, 0) - 1
    if left > 0:
        _tcp_open[ip] = left
    else:
        _tcp_open.pop(ip, None)


MAX_FRAME = 65536


async def read_message(reader: asyncio.StreamReader) -> Optional[bytes]:
    """Naechste Meldung einer TCP-Verbindung, None am Ende.

    Zwei Schreibweisen (RFC 6587): eine Zeile je Meldung - oder die Laenge
    voran ("83 <34>1 ..."), so senden rsyslog und syslog-ng auf Wunsch. Dort
    gibt es keinen Zeilenumbruch, und die Meldung darf selbst welche enthalten.
    """
    head = await reader.read(1)
    if not head:
        return None
    if head in b'123456789':
        while len(head) <= 6:
            char = await reader.read(1)
            head += char
            if char == b' ':
                start = await reader.read(1)
                if start == b'<' and int(head) <= MAX_FRAME:
                    try:
                        return start + await reader.readexactly(int(head) - 1)
                    except asyncio.IncompleteReadError as e:
                        return start + e.partial    # Verbindung mitten in der Meldung zu Ende
                head += start
                break
            if not char.isdigit():
                break
        if head.endswith(b'\n'):
            return head
    elif head == b'\n':
        return head
    return head + await reader.readline()


async def handle_tcp(reader, writer, parser: SyslogParser, db: DatabaseManager):
    addr = writer.get_extra_info('peername')
    ip   = addr[0] if addr else 'unknown'
    if not _tcp_admit(ip):
        writer.close()
        return
    try:
        while True:
            try:
                data = await asyncio.wait_for(read_message(reader), timeout=TCP_IDLE_TIMEOUT)
            except asyncio.TimeoutError:
                break                       # still zu lange - Platz fuer andere
            if data is None:
                break
            while db.crowded():
                await asyncio.sleep(0.2)    # der Absender puffert solange selbst
            msg = data.decode('utf-8', errors='replace').replace('\x00', '').strip()
            if msg:
                # Fehler pro Zeile abfangen: frueher beendete eine einzige
                # unlesbare Zeile kommentarlos die ganze Verbindung.
                try:
                    db.submit(parser.parse(msg, ip))
                except Exception as e:
                    logger.error("TCP-Verarbeitungsfehler (%s): %s", ip, e)
    except ConnectionError:
        pass                                # Gegenstelle hat aufgelegt - normal
    except Exception as e:
        # z.B. eine Zeile ueber 64 KiB (readline-Grenze)
        logger.warning("TCP-Verbindung von %s beendet: %s", ip, e)
    finally:
        _tcp_release(ip)
        writer.close()


def udp_socket(port: int) -> socket.socket:
    """UDP-Socket mit grossem Empfangspuffer: eine Spitze (Neustart eines
    Switches, Netzstoerung) soll im Kernel warten koennen statt verworfen zu
    werden. Der Kernel deckelt den Wert bei net.core.rmem_max."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setblocking(False)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024 * 1024)
    except OSError:
        pass
    sock.bind(('0.0.0.0', port))
    return sock


async def main():
    logger.info("=" * 60)
    logger.info("RIMPERIO Syslog Server")
    logger.info("Unterstützte Formate: RFC5424, BSD/RFC3164, UniFi, Cisco IOS, Fortinet kv, JSON")
    logger.info("=" * 60)

    # Im Container ist dieser Prozess die Nummer 1. Fuer die gibt es keine
    # Standardreaktion auf SIGTERM: ohne eigene wartete `docker stop` zehn
    # Sekunden, schoss den Prozess ab - und der letzte Stapel war weg.
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    parser = SyslogParser()
    db     = DatabaseManager()

    async def write():
        await db.connect()
        await LOG_RULES.refresh(db.pool)
        connected.set()
        await db.run()

    # Normalfall: die Datenbank steht schon, die Sperrregeln sind sofort da.
    # Sonst wird trotzdem angenommen - die Meldungen warten im Speicher.
    connected = asyncio.Event()
    writer_task = asyncio.create_task(write())
    stop_task = asyncio.create_task(stop.wait())
    ready_task = asyncio.create_task(connected.wait())
    await asyncio.wait({writer_task, stop_task, ready_task}, timeout=5, return_when=asyncio.FIRST_COMPLETED)
    ready_task.cancel()

    # Ebenso: neues Datenbank-Konto vom Backend uebernehmen (OpenBao).
    creds_task = asyncio.create_task(db.creds_watch()) if DB_SOURCE == 'openbao' else None

    transport, _ = await loop.create_datagram_endpoint(
        lambda: SyslogUDPProtocol(parser, db), sock=udp_socket(SYSLOG_PORT))
    tcp_server = await asyncio.start_server(
        lambda r, w: handle_tcp(r, w, parser, db),
        '0.0.0.0', SYSLOG_PORT)

    logger.info("Syslog Server läuft auf UDP/TCP Port %s", SYSLOG_PORT)
    logger.info("Batch: %s Logs oder alle %.1fs", BATCH_SIZE, BATCH_INTERVAL)

    await asyncio.wait({writer_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)

    # Erst nichts mehr annehmen, dann schreiben, was noch wartet.
    transport.close()
    tcp_server.close()
    if creds_task:
        creds_task.cancel()
    if writer_task.done():
        writer_task.result()                # Verbindung dauerhaft gescheitert: mit Fehler enden
    logger.info("Beende - %s Meldungen werden noch geschrieben", db.waiting())
    db.stop()
    if db.pool is None:
        writer_task.cancel()
    try:
        # Docker laesst zehn Sekunden Zeit.
        await asyncio.wait({writer_task}, timeout=4)
        await asyncio.wait_for(db.close(), timeout=4)
    except asyncio.TimeoutError:
        logger.error("Datenbank antwortet nicht - %s Meldungen verloren", db.waiting())


if __name__ == '__main__':
    asyncio.run(main())
