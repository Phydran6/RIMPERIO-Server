# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.28.21.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Netzwerksuche: findet Systeme im Netz und sagt, ob sie
#               schon Logs liefern und wie man sie einbindet.
# ==============================================================================
"""
Die Netzwerksuche.

Die Frage, die sie beantwortet: **Was haengt in meinem Netz, und liefert es
schon Logs?** Das Ergebnis landet in der Tabelle `discovered_devices` und in
der Oberflaeche unter "Systeme im Netz".

Woher die Systeme kommen
------------------------
1. **Die eigenen Subnetze.** Gelesen aus den Schnittstellen des *Hosts*, nicht
   des Containers - der Container haengt in einem Docker-Netz und saehe sonst
   nur sich selbst. Dafuer gibt es den Host-Helfer (rimperio-hostd, net.info).
2. **Router per SNMP.** Ein Router kennt, was hinter ihm haengt: seine
   ARP-Tabelle nennt IP und MAC jedes Nachbarn, seine Adress- und
   Routingtabelle die Subnetze. So wird subnetzuebergreifend gesucht, obwohl
   RIMPERIO selbst kein Gateway ist. Das Standard-Gateway wird von selbst
   gefragt, weitere Router traegt man ein.
3. **Von Hand eingetragene Bereiche** - fuer alles, was weder lokal ist noch
   von einem Router gemeldet wird.

Wie gesucht wird
----------------
Fuer jede Adresse: ein Ping (ICMP, falls der Container darf) und ein paar
TCP-Verbindungsversuche auf typische Ports. Wer antwortet - auch mit
"Verbindung abgelehnt" -, lebt. Danach liest die Suche die ARP-Tabelle des
Hosts: im eigenen Subnetz tauchen dort auch Geraete auf, die jede Anfrage
verwerfen (typisch: Smartphones). Fuer jedes gefundene System kommen dann die
Details: Hostname (DNS, mDNS, NetBIOS - siehe hostnames.py), SSH-Kennung,
SNMP-Systembeschreibung.

Das ist bewusst ein *hoeflicher* Scan: nur Verbindungsaufbau, keine
Schwachstellenpruefung, gedrosselt. Trotzdem kann eine Firewall mit
Angriffserkennung anschlagen - deshalb laesst sich die automatische Suche in
den Einstellungen abschalten.

Was danach passiert
-------------------
Jedes System wird mit der Tabelle `agents` abgeglichen (MAC, IP, Hostname).
Liefert es schon Logs, ist nichts zu tun. Sonst gibt es eine Empfehlung:

* Linux, Windows  -> HTTPS-Agent (verschluesselt, mit eigenem Schluessel)
* Netzwerkgeraete, Drucker, NAS, Appliances -> Syslog, weil dort kein Agent
  laeuft
* Smartphones     -> nicht einbindbar

Zugangsdaten werden hier nirgends gebraucht oder gespeichert. Das spaetere
automatische Einbinden (SSH) bekommt sie nur fuer den einen Vorgang.
"""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import os
import re
import socket
import struct
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Set, Tuple

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from . import hostd, hostexec, hostnames, journal, snmp
from .models import AGENT_SLIM, Agent, DiscoveredDevice, Setting, SnmpCredential

logger = logging.getLogger("rimperio.discovery")

CONFIG_KEY = "discovery_config"
STATE_KEY = "discovery_state"

DEFAULT_CONFIG: dict = {
    # Automatisch suchen: einmal kurz nach dem ersten Start, danach im Takt.
    "auto_scan": True,
    "interval_hours": 24,
    # Eigene Subnetze des Servers absuchen.
    "scan_local": True,
    # Standard-Gateway per SNMP nach ARP-/Routingtabelle fragen.
    "query_gateway": True,
    # Subnetze, die ein Router meldet, gleich mit absuchen.
    "scan_router_subnets": True,
    # Weitere Router: [{"host": "10.0.0.1", "community": "public"}]
    "routers": [],
    # Community fuer das Gateway und fuer die Abfrage einzelner Geraete.
    "snmp_community": "public",
    # Gefundene Geraete per SNMP nach Name und Beschreibung fragen.
    "snmp_probe_hosts": True,
    # Zusaetzliche Bereiche: "10.20.0.0/24", "10.20.0.5", "10.20.0.10-10.20.0.50"
    "extra_ranges": [],
    # Weitere Netze mit Beschreibung: [{"name", "range", "gateway", "note", "enabled"}].
    # Vom Server nicht direkt angebunden (VLANs, VM-Netze hinter einem Router,
    # Aussenstandorte per VPN). Werden vor der Aufnahme getestet.
    "networks": [],
    # Obergrenze, damit niemand aus Versehen ein /8 absucht.
    "max_hosts": 4096,
}

# Groesstes Netz, das ohne ausdrueckliche Angabe abgesucht wird. Ein Router,
# der ein /16 meldet, soll nicht 65.000 Adressen abklappern lassen.
AUTO_MAX_PREFIX = 22

# Wie lange ein Agent ohne Lebenszeichen noch als "liefert" gilt.
DELIVERING_WINDOW = timedelta(hours=24)

# Erster automatischer Lauf: kurz nach dem Start, wenn alles hochgefahren ist.
STARTUP_DELAY = int(os.getenv("DISCOVERY_STARTUP_DELAY", "120"))
WATCH_INTERVAL = 600

# Ports, an denen sich ein System verraet.
PORTS: Dict[int, str] = {
    21: "FTP", 22: "SSH", 23: "Telnet", 53: "DNS", 80: "HTTP", 135: "RPC",
    139: "NetBIOS", 443: "HTTPS", 445: "SMB", 515: "LPD", 548: "AFP",
    631: "IPP", 3389: "RDP", 5000: "DSM", 5001: "DSM (TLS)", 5555: "ADB",
    5985: "WinRM", 5986: "WinRM (TLS)", 8006: "Proxmox", 8080: "HTTP-Alt",
    8291: "Winbox", 8443: "HTTPS-Alt", 8728: "RouterOS-API", 9090: "Cockpit",
    9100: "JetDirect", 49000: "TR-064", 62078: "iOS-Sync",
}
# Erste Runde: wenige Ports, um herauszufinden, ob ueberhaupt jemand da ist.
QUICK_PORTS = (22, 80, 443, 445, 135, 3389, 8080, 9100, 62078, 49000)

CONNECT_TIMEOUT = 0.8
# Wie viele Adressen gleichzeitig abgetastet werden. Je Adresse sind bis zu
# ~20 Sockets offen - die Zahl wird deshalb am Dateilimit des Prozesses
# gedeckelt (siehe _parallelism).
MAX_PARALLEL = 96

KIND_LABELS: Dict[str, str] = {
    "linux": "Linux",
    "windows": "Windows",
    "network": "Netzwerkgerät",
    "printer": "Drucker",
    "nas": "NAS",
    "appliance": "Appliance",
    "iot": "IoT / Smart Home",
    "mobile": "Smartphone / Tablet",
    "rimperio": "RIMPERIO-Server",
    "unknown": "Unbekannt",
}

# Empfehlung je Geraeteart - die Regel: HTTPS-Agent ueberall dort, wo einer
# laeuft; Syslog nur, wo nichts anderes geht.
METHOD_BY_KIND: Dict[str, str] = {
    "linux": "agent_linux",
    "windows": "agent_windows",
    "network": "syslog",
    "printer": "syslog",
    "nas": "nas_api",
    "appliance": "syslog",
    "iot": "syslog",
    "mobile": "unsupported",
    "rimperio": "self",
    "unknown": "check",
}

_IGNORED_IFACES = ("lo", "docker", "br-", "veth", "virbr", "lxcbr", "lxdbr",
                   "cni", "flannel", "cali", "kube", "podman")


# =============================================================================
# Einstellungen
# =============================================================================
async def _get_setting(session: AsyncSession, key: str) -> Optional[Setting]:
    return (await session.execute(select(Setting).where(Setting.key == key))).scalar_one_or_none()


async def _put_setting(session: AsyncSession, key: str, value: dict, description: str) -> None:
    row = await _get_setting(session, key)
    if row:
        row.value = dict(value)             # neues Objekt, sonst merkt SQLAlchemy nichts
    else:
        session.add(Setting(key=key, value=dict(value), description=description))
    await session.commit()


async def load_config(session: AsyncSession) -> dict:
    row = await _get_setting(session, CONFIG_KEY)
    cfg = dict(DEFAULT_CONFIG)
    if row and isinstance(row.value, dict):
        cfg.update({k: v for k, v in row.value.items() if k in DEFAULT_CONFIG})
    return cfg


async def save_config(session: AsyncSession, cfg: dict) -> dict:
    merged = dict(DEFAULT_CONFIG)
    merged.update({k: v for k, v in cfg.items() if k in DEFAULT_CONFIG})
    await _put_setting(session, CONFIG_KEY, merged, "Netzwerksuche")
    return merged


async def load_state(session: AsyncSession) -> dict:
    row = await _get_setting(session, STATE_KEY)
    return dict(row.value) if row and isinstance(row.value, dict) else {}


# =============================================================================
# Bereiche lesen
# =============================================================================
def parse_range(text: str) -> List[ipaddress.IPv4Address]:
    """"10.0.0.0/24", "10.0.0.5" oder "10.0.0.10-10.0.0.50" / "10.0.0.10-50".

    Wirft ValueError mit einer Meldung, die man so anzeigen kann.
    """
    text = (text or "").strip()
    if not text:
        raise ValueError("Leerer Bereich")
    if "-" in text:
        start_s, end_s = (part.strip() for part in text.split("-", 1))
        start = ipaddress.IPv4Address(start_s)
        if "." not in end_s:
            end_s = start_s.rsplit(".", 1)[0] + "." + end_s
        end = ipaddress.IPv4Address(end_s)
        if end < start:
            raise ValueError(f"{text}: Ende liegt vor dem Anfang")
        return [ipaddress.IPv4Address(n) for n in range(int(start), int(end) + 1)]
    if "/" in text:
        net = ipaddress.IPv4Network(text, strict=False)
        if net.prefixlen >= 31:
            return list(net)
        return list(net.hosts())
    return [ipaddress.IPv4Address(text)]


def range_size(text: str) -> int:
    """Wie viele Adressen ein Bereich hat - ohne ihn auszurollen."""
    text = (text or "").strip()
    if "-" in text:
        return len(parse_range(text))
    if "/" in text:
        net = ipaddress.IPv4Network(text, strict=False)
        return max(1, net.num_addresses - (2 if net.prefixlen < 31 else 0))
    ipaddress.IPv4Address(text)
    return 1


# =============================================================================
# Netze des Hosts
# =============================================================================
@dataclass
class HostNetworks:
    """Was der Server selbst ueber sein Netz weiss."""
    host_access: bool = False
    interfaces: List[dict] = field(default_factory=list)   # {"iface","address","network"}
    gateways: List[str] = field(default_factory=list)
    routes: List[str] = field(default_factory=list)        # weitere, geroutete Netze
    resolv: Dict[str, str] = field(default_factory=dict)   # Pfad -> Inhalt (resolv.conf des Hosts)

    @property
    def addresses(self) -> Set[str]:
        return {i["address"] for i in self.interfaces}

    @property
    def networks(self) -> List[ipaddress.IPv4Network]:
        return [ipaddress.IPv4Network(i["network"]) for i in self.interfaces]

    def local_address_for(self, ip: str) -> Optional[str]:
        """Die eigene Adresse im selben Subnetz wie `ip` - oder None."""
        addr = ipaddress.IPv4Address(ip)
        for item in self.interfaces:
            if addr in ipaddress.IPv4Network(item["network"]):
                return item["address"]
        return None


def _iface_ignored(name: str) -> bool:
    return any(name == p or name.startswith(p) for p in _IGNORED_IFACES)


_nets_cache: Tuple[float, Optional[HostNetworks]] = (0.0, None)


async def host_networks(max_age: float = 30.0) -> HostNetworks:
    """Schnittstellen, Gateways und Routen des Hosts. Kurz zwischengespeichert,
    weil die Oberflaeche waehrend einer Suche im Sekundentakt nachfragt."""
    global _nets_cache
    stamp, cached = _nets_cache
    if cached is not None and time.monotonic() - stamp < max_age:
        return cached
    result = await _read_host_networks()
    _nets_cache = (time.monotonic(), result)
    return result


async def _net_info() -> Optional[dict]:
    """Schnittstellen, Routen, resolv.conf und ARP-Tabelle des Hosts (rimperio-hostd)."""
    if not hostexec.host_available():
        return None
    try:
        return await hostd.call("net.info", timeout=20.0) or {}
    except hostd.HostdError as exc:
        logger.warning("Netz des Hosts nicht lesbar: %s", exc)
        return None


async def _read_host_networks() -> HostNetworks:
    info = await _net_info()
    result = HostNetworks(host_access=info is not None)
    if info is None:
        return result

    try:
        for link in info.get("addr") or []:
            name = link.get("ifname", "")
            if _iface_ignored(name):
                continue
            for addr in link.get("addr_info", []):
                if addr.get("family") != "inet" or addr.get("scope") != "global":
                    continue
                prefix = int(addr.get("prefixlen", 32))
                if prefix >= 31:
                    continue                    # Punkt-zu-Punkt, kein Netz zum Absuchen
                net = ipaddress.IPv4Network(f"{addr['local']}/{prefix}", strict=False)
                result.interfaces.append({"iface": name, "address": addr["local"],
                                          "network": str(net)})
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("Schnittstellen des Hosts nicht lesbar: %s", exc)

    try:
        local = {i["network"] for i in result.interfaces}
        for entry in info.get("route") or []:
            dev = entry.get("dev", "")
            if _iface_ignored(dev):
                continue
            dst = entry.get("dst", "")
            gateway = entry.get("gateway")
            if dst == "default":
                if gateway and gateway not in result.gateways:
                    result.gateways.append(gateway)
                continue
            if not gateway:
                continue
            net = str(ipaddress.IPv4Network(dst if "/" in dst else f"{dst}/32", strict=False))
            if net not in local and net not in result.routes and not net.endswith("/32"):
                result.routes.append(net)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        logger.warning("Routingtabelle des Hosts nicht lesbar: %s", exc)

    resolv = info.get("resolv")
    if isinstance(resolv, dict):
        result.resolv = {str(k): str(v) for k, v in resolv.items()}
    return result


def parse_arp(text: str) -> Dict[str, str]:
    """/proc/net/arp lesen: IP -> MAC. Nur vollstaendige Eintraege."""
    table: Dict[str, str] = {}
    for line in (text or "").splitlines()[1:]:
        parts = line.split()
        if len(parts) < 6:
            continue
        ip, flags, mac, dev = parts[0], parts[2], parts[3].lower(), parts[5]
        if _iface_ignored(dev) or mac == "00:00:00:00:00:00":
            continue
        try:
            if not int(flags, 16) & 0x2:           # ATF_COM: Eintrag ist aufgeloest
                continue
        except ValueError:
            continue
        table[ip] = mac
    return table


async def _read_arp_table() -> Dict[str, str]:
    """ARP-Tabelle des Hosts (frisch - nach dem Abtasten steht dort mehr)."""
    info = await _net_info()
    return parse_arp(str((info or {}).get("arp") or ""))


# =============================================================================
# Abtasten
# =============================================================================
class IcmpPinger:
    """Ping ohne externes Programm - ein Socket fuer alle Ziele.

    Braucht CAP_NET_RAW (hat der Backend-Container im Standardbetrieb). Ohne
    das Recht versucht er den unprivilegierten Ping-Socket, sonst gibt es eben
    keinen Ping und die Suche verlaesst sich auf TCP und ARP.
    """

    def __init__(self) -> None:
        self.sock: Optional[socket.socket] = None
        self.raw = False
        self.waiting: Dict[str, asyncio.Future] = {}
        self.ident = os.getpid() & 0xFFFF
        self.seq = 0
        for kind, raw in ((socket.SOCK_RAW, True), (socket.SOCK_DGRAM, False)):
            try:
                self.sock = socket.socket(socket.AF_INET, kind, socket.IPPROTO_ICMP)
                self.raw = raw
                break
            except (PermissionError, OSError):
                continue
        if self.sock:
            self.sock.setblocking(False)
            asyncio.get_running_loop().add_reader(self.sock.fileno(), self._readable)

    @property
    def available(self) -> bool:
        return self.sock is not None

    def close(self) -> None:
        if self.sock:
            with contextlib.suppress(Exception):
                asyncio.get_running_loop().remove_reader(self.sock.fileno())
            self.sock.close()
            self.sock = None

    @staticmethod
    def _checksum(data: bytes) -> int:
        if len(data) % 2:
            data += b"\x00"
        total = sum(struct.unpack(f"!{len(data) // 2}H", data))
        total = (total >> 16) + (total & 0xFFFF)
        total += total >> 16
        return ~total & 0xFFFF

    def _readable(self) -> None:
        while self.sock:
            try:
                data, addr = self.sock.recvfrom(2048)
            except (BlockingIOError, InterruptedError):
                return
            except OSError:
                return
            if self.raw:
                data = data[(data[0] & 0x0F) * 4:]   # IP-Kopf ueberspringen
            if len(data) < 8 or data[0] != 0:       # 0 = Echo Reply
                continue
            if self.raw and struct.unpack("!H", data[4:6])[0] != self.ident:
                continue                            # Antwort an jemand anderen
            future = self.waiting.pop(addr[0], None)
            if future and not future.done():
                future.set_result(True)

    async def ping(self, ip: str, timeout: float = 0.9, attempts: int = 2) -> bool:
        if not self.sock:
            return False
        for _ in range(attempts):
            self.seq = (self.seq + 1) & 0xFFFF
            header = struct.pack("!BBHHH", 8, 0, 0, self.ident, self.seq)
            payload = b"rimperio-discovery"
            packet = struct.pack("!BBHHH", 8, 0, self._checksum(header + payload),
                                 self.ident, self.seq) + payload
            future = asyncio.get_running_loop().create_future()
            self.waiting[ip] = future
            try:
                self.sock.sendto(packet, (ip, 0))
                await asyncio.wait_for(future, timeout)
                return True
            except (asyncio.TimeoutError, OSError):
                self.waiting.pop(ip, None)
        return False


async def tcp_probe(ip: str, port: int, timeout: float = CONNECT_TIMEOUT) -> Optional[str]:
    """"open", "closed" (Host lebt, Port zu) oder None (keine Antwort)."""
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(ip, port), timeout)
    except ConnectionRefusedError:
        return "closed"
    except (asyncio.TimeoutError, OSError):
        return None
    writer.close()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(writer.wait_closed(), 0.5)
    return "open"


async def ssh_banner(ip: str, timeout: float = 2.5) -> str:
    """Die erste Zeile des SSH-Servers, z.B. "SSH-2.0-OpenSSH_9.2p1 Debian-2+deb12u3"."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(ip, 22), timeout)
    except (asyncio.TimeoutError, OSError):
        return ""
    try:
        line = await asyncio.wait_for(reader.readline(), timeout)
        return line.decode("utf-8", "replace").strip()[:200]
    except (asyncio.TimeoutError, OSError):
        return ""
    finally:
        writer.close()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(writer.wait_closed(), 0.5)


async def lan_dns_servers(nets: HostNetworks) -> List[str]:
    """Die Nameserver des LANs: die des Hosts und das Standard-Gateway.

    Der Container selbst fragt Dockers eingebauten DNS - der kennt die Namen,
    die der Router per DHCP vergeben hat, oft nicht. Der Host und der Router
    kennen sie.
    """
    servers: List[str] = []
    if nets.host_access:
        # systemd-resolved: /etc/resolv.conf nennt nur den Stub 127.0.0.53,
        # die echten Server stehen in der ersten Datei.
        for path in ("/run/systemd/resolve/resolv.conf", "/etc/resolv.conf"):
            text = nets.resolv.get(path)
            for server in hostnames.parse_resolv_conf(text or ""):
                if server not in servers:
                    servers.append(server)
    for gateway in nets.gateways:
        if gateway not in servers:
            servers.append(gateway)
    # Nur Server im eigenen Netz: ein oeffentlicher Resolver (8.8.8.8) kennt
    # keine LAN-Namen, und die Anfragen sollen das LAN nicht verlassen.
    return [s for s in servers if ipaddress.IPv4Address(s).is_private][:4]


# =============================================================================
# Erkennen
# =============================================================================
_PRINTER = ("laserjet", "officejet", "deskjet", "pagewide", "jetdirect", "printer",
            "drucker", "brother", "epson", "kyocera", "lexmark", "xerox", "ricoh",
            "konica", "bizhub", "imagerunner")
_NETWORK = ("cisco ios", "cisco nx-os", "junos", "routeros", "mikrotik", "procurve",
            "aruba", "unifi", "edgeos", "edgeswitch", "fortigate", "fortios", "pfsense",
            "opnsense", "ubiquiti", "netgear", "tp-link", "zyxel", "lancom", "sophos",
            "draytek", "fritz!box", "fritz.box", "fritzbox", "openwrt", "dd-wrt",
            "juniper", "officeconnect", "omada", "sonicwall", "watchguard", "meraki",
            "speedport", "easybox", "fritz!repeater", "fritz!powerline")
_NAS = ("synology", "diskstation", "qnap", "truenas", "freenas", "unraid", "asustor",
        "terramaster", "readynas")
_IOT = ("shelly", "tasmota", "sonoff", "espressif", "esp32", "esp8266", "esp_", "esp-",
        "sonos", "chromecast", "homematic", "ccu3", "hue-bridge", "philips-hue", "tradfri")
_MOBILE = ("android", "iphone", "ipad", "galaxy", "pixel", "xiaomi", "redmi", "oneplus",
           "oppo", "realme", "huawei-p", "moto-g", "motorola")
_APPLIANCE = ("vmware esxi", "dropbear")


def _contains(text: str, needles: Iterable[str]) -> Optional[str]:
    for needle in needles:
        if needle in text:
            return needle
    return None


def _os_from_banner(banner: str) -> str:
    low = banner.lower()
    if not low:
        return ""
    if "windows" in low:
        return "Windows (OpenSSH)"
    match = re.search(r"deb(\d+)u", low)
    if "debian" in low:
        return f"Debian {match.group(1)}" if match else "Debian"
    if "ubuntu" in low:
        return "Ubuntu"
    if "raspbian" in low:
        return "Raspberry Pi OS"
    if "freebsd" in low:
        return "FreeBSD"
    if "dropbear" in low:
        return "Embedded Linux (Dropbear)"
    if "openssh" in low:
        return "Linux/Unix (OpenSSH)"
    return ""


def is_random_mac(mac: Optional[str]) -> bool:
    """Lokal verwaltete MAC - so tarnen sich aktuelle Smartphones in jedem WLAN."""
    if not mac:
        return False
    try:
        return bool(int(mac.split(":")[0], 16) & 0x02)
    except ValueError:
        return False


def classify(ports: Iterable[int], *, ssh: str = "", sys_descr: str = "", sys_name: str = "",
             hostname: str = "", mac: Optional[str] = None, is_gateway: bool = False,
             is_self: bool = False) -> Tuple[str, str]:
    """Rät die Geräteart. Gibt (kind, Beschreibung) zurück.

    Reihenfolge: was das Gerät *über sich selbst sagt* (SNMP, SSH-Kennung,
    Name) schlägt, was man an offenen Ports *vermutet*.
    """
    ports = set(ports)
    if is_self:
        return "rimperio", "Dieser Server"

    descr = sys_descr.lower()
    # Nur der Kurzname zaehlt: hinter einer FRITZ!Box heisst *jedes* Geraet
    # "irgendwas.fritz.box" - die Domaene sagt nichts ueber das Geraet.
    host = hostname.lower().rstrip(".")
    if host in ("fritz.box", "fritz.nas", "fritz.repeater", "speedport.ip"):
        return "network", "FRITZ!Box" if host.startswith("fritz") else "Speedport"
    names = f"{sys_name} {host.split('.')[0]}".lower().strip()
    banner_os = _os_from_banner(ssh)
    said = f"{descr} {names}"

    # 1. Selbstauskunft
    if _contains(said, _PRINTER) or names.startswith("brn") or " brn" in names:
        return "printer", sys_descr[:80] or "Drucker"
    hit = _contains(said, _NETWORK)
    if hit:
        return "network", sys_descr[:80] or hit
    hit = _contains(said, _NAS)
    if hit:
        return "nas", sys_descr[:80] or hit
    hit = _contains(said, _IOT)
    if hit:
        return "iot", hit
    hit = _contains(names, _MOBILE)
    if hit:
        return "mobile", hit
    # Raspberry Pi an der Hersteller-Kennung der MAC: ein Linux-Rechner, auf dem
    # der Agent laeuft (Pi OS 32/64 Bit, Ubuntu, DietPi …).
    if mac and mac.lower()[:8] in ("b8:27:eb", "dc:a6:32", "e4:5f:01", "28:cd:c1", "d8:3a:dd", "2c:cf:67", "88:a2:9e"):
        return "linux", "Raspberry Pi" + (f" · {banner_os}" if banner_os else "")
    if _contains(f"{descr} {ssh.lower()}", _APPLIANCE):
        return "appliance", banner_os or sys_descr[:80]
    if "windows" in descr or banner_os.startswith("Windows"):
        return "windows", banner_os or sys_descr[:80] or "Windows"

    # 2. Ports
    if 62078 in ports:
        return "mobile", "iPhone / iPad"
    if 5555 in ports and 22 not in ports:
        return "mobile", "Android (ADB)"
    if ports & {9100, 631, 515}:
        return "printer", "Drucker"
    if ports & {8291, 8728}:
        return "network", "MikroTik"
    if 49000 in ports:
        return "network", "FRITZ!Box"
    if ports & {135, 3389, 5985, 5986}:
        return "windows", "Windows"
    if 8006 in ports:
        return "linux", "Proxmox VE"
    if 22 in ports:
        return "linux", banner_os or "Linux/Unix"
    if ports & {139, 445}:
        return "windows", "Windows (SMB)"
    if ports & {5000, 5001}:
        return "nas", "Synology DSM"
    if is_gateway:
        return "network", "Router (Standard-Gateway)"
    if descr.startswith("linux"):
        return "appliance", "Linux-basiertes Gerät"
    if not ports and is_random_mac(mac):
        return "mobile", "wahrscheinlich Smartphone (zufällige MAC)"
    if ports & {80, 443, 8080, 8443}:
        return "unknown", "Gerät mit Weboberfläche"
    return "unknown", ""


# =============================================================================
# Ablauf
# =============================================================================
@dataclass
class ScanState:
    """Was gerade passiert - fuer die Fortschrittsanzeige."""
    running: bool = False
    trigger: str = ""
    actor: str = ""
    phase: str = ""
    done: int = 0
    total: int = 0
    found: int = 0
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
    notes: List[str] = field(default_factory=list)
    error: str = ""

    def as_dict(self) -> dict:
        return {
            "running": self.running, "trigger": self.trigger, "actor": self.actor,
            "phase": self.phase, "done": self.done, "total": self.total,
            "found": self.found, "started_at": self.started_at,
            "finished_at": self.finished_at, "notes": list(self.notes),
            "error": self.error,
        }


STATE = ScanState()
_lock = asyncio.Lock()


@dataclass
class Found:
    ip: str
    mac: Optional[str] = None
    ports: Set[int] = field(default_factory=set)
    alive_by: Set[str] = field(default_factory=set)   # icmp, tcp, arp, router
    network: str = ""
    hostname: str = ""
    hostname_source: str = ""
    names: Dict[str, str] = field(default_factory=dict)   # Quelle -> gemeldeter Name
    ssh: str = ""
    snmp: Optional[dict] = None


def is_running() -> bool:
    return STATE.running


async def start_scan(trigger: str, actor: str) -> bool:
    """Startet eine Suche im Hintergrund. False, wenn schon eine laeuft."""
    if STATE.running or _lock.locked():
        return False
    STATE.running = True            # sofort, damit die Oberflaeche es sieht
    task = asyncio.create_task(run_scan(trigger, actor))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


_tasks: set = set()


async def run_scan(trigger: str = "manual", actor: str = "system") -> dict:
    from .database import async_session

    async with _lock:
        started = time.monotonic()
        now = datetime.utcnow()
        STATE.__init__()
        STATE.running = True
        STATE.trigger, STATE.actor = trigger, actor
        STATE.started_at = now.isoformat()
        try:
            async with async_session() as session:
                cfg = await load_config(session)
                candidates = await snmp_candidates(session, cfg)
            found, nets, summary = await _discover(cfg, candidates)
            STATE.phase = "Speichern"
            async with async_session() as session:
                new_count = await _store(session, found, nets, now)
                summary["new"] = new_count
                # NAS mit Weboberflaeche (Synology DSM, TrueNAS) erkennen und
                # Raspberry Pis markieren (app/nas.py).
                STATE.phase = "NAS erkennen"
                try:
                    from . import nas
                    summary["nas"] = await nas.annotate_discovered(session)
                except Exception as exc:                            # defensiv
                    logger.warning("NAS-Erkennung nach der Suche: %s", exc)
                summary["duration_s"] = round(time.monotonic() - started, 1)
                summary["finished_at"] = datetime.utcnow().isoformat()
                summary["trigger"] = trigger
                await _put_setting(session, STATE_KEY, summary, "Letzte Netzwerksuche")
                await journal.record(
                    session, category="discovery", event="discovery.scan",
                    message=(f"Netzwerksuche: {summary['alive']} Systeme in "
                             f"{summary['addresses']} Adressen gefunden, davon {new_count} neu."),
                    actor=actor, ok=True,
                    duration_ms=int((time.monotonic() - started) * 1000),
                    detail={k: v for k, v in summary.items() if k != "finished_at"})
            return summary
        except Exception as exc:
            logger.exception("Netzwerksuche fehlgeschlagen")
            STATE.error = str(exc)
            await journal.write(category="discovery", event="discovery.scan", level="error",
                                message=f"Netzwerksuche fehlgeschlagen: {exc}", actor=actor,
                                ok=False)
            return {"error": str(exc)}
        finally:
            STATE.running = False
            STATE.phase = ""
            STATE.finished_at = datetime.utcnow().isoformat()


# ------------------------------------------------------------------------------
# SNMP-Erkennung
# ------------------------------------------------------------------------------
# Vorher wurde jedes Geraet genau einmal gefragt: Community "public", nur v2c,
# 1 Sekunde, keine Wiederholung - und nur, wenn es vorher auf Ping oder einen
# TCP-Port geantwortet hatte. Damit fielen durch:
#   * Geraete mit eigener Community oder SNMPv3 (die unter "SNMP-Geraete ->
#     Zugangsdaten" hinterlegten Daten wurden gar nicht benutzt),
#   * Geraete, die nur SNMPv1 sprechen (USV-Karten, alte Drucker) - sie
#     verwerfen v2c-Pakete stumm,
#   * langsame Geraete, deren SNMP-Dienst beim ersten Paket > 1 s braucht,
#   * Geraete, die Ping sperren und keinen der Schnell-Ports offen haben -
#     typisch fuer USV-Netzwerkkarten und Switches ohne Weboberflaeche.
# Jetzt wird jede Zieladresse mit allen bekannten Zugangsdaten gefragt
# (Communities als v2c UND v1, v3-Benutzer), mit Wiederholung. Wer antwortet,
# gilt als gefunden - auch ohne Ping.
SNMP_TIMEOUT = 1.5
SNMP_RETRIES = 1
MAX_SNMP_CANDIDATES = 8
_SERVER_AUTH = ("none", "md5", "sha", "sha224", "sha256", "sha384", "sha512")
_SERVER_PRIV = ("none", "des", "aes")


def _communities(cfg: dict) -> List[str]:
    """Die Community-Einstellung darf mehrere, durch Komma getrennte Werte haben."""
    out = [c.strip() for c in str(cfg.get("snmp_community") or "public").split(",") if c.strip()]
    return out or ["public"]


async def snmp_candidates(session: AsyncSession, cfg: dict) -> List[dict]:
    """Alle Zugangsdaten, mit denen Geraete gefragt werden - ohne Doppelte."""
    out: List[dict] = []
    seen: Set[tuple] = set()

    def add(kw: dict, cred_id: Optional[int], label: str) -> None:
        key = tuple(sorted((k, str(v)) for k, v in kw.items()))
        if key in seen or len(out) >= MAX_SNMP_CANDIDATES:
            return
        seen.add(key)
        out.append({"kw": kw, "credential_id": cred_id, "label": label})

    creds: list = []
    try:
        creds = list((await session.execute(select(SnmpCredential).order_by(SnmpCredential.id))).scalars())
    except Exception as exc:                     # Tabelle fehlt noch - dann eben nur Communities
        logger.debug("SNMP-Zugangsdaten nicht lesbar: %s", exc)
    # Hinterlegte Zugangsdaten zuerst - dann merkt sich die Suche gleich,
    # welche passen, und der Assistent waehlt sie vor.
    for c in creds:
        port = c.port or 161
        if (c.version or "2c") == "3":
            if (c.auth_proto or "none") in _SERVER_AUTH and (c.priv_proto or "none") in _SERVER_PRIV:
                add({"version": "3", "port": port, "user": c.username or "",
                     "auth_proto": c.auth_proto or "none", "auth_pass": c.auth_pass or "",
                     "priv_proto": c.priv_proto or "none", "priv_pass": c.priv_pass or "",
                     "context": c.context or ""}, c.id, c.name)
        else:
            add({"version": c.version or "2c", "port": port, "community": c.community or "public"}, c.id, c.name)
    for community in _communities(cfg):
        add({"version": "2c", "port": 161, "community": community}, None, f"v2c „{community}“")
        add({"version": "1", "port": 161, "community": community}, None, f"v1 „{community}“")
    # Wer v2c hinterlegt hat, hat oft auch v1-Geraete mit derselben Community.
    for c in creds:
        if (c.version or "2c") == "2c":
            add({"version": "1", "port": c.port or 161, "community": c.community or "public"},
                c.id, f"{c.name} (als v1)")
    return out


async def _snmp_try(ip: str, cand: dict, timeout: float) -> Optional[dict]:
    kw = cand["kw"]
    try:
        async with snmp.SnmpClient(ip, timeout=timeout, retries=SNMP_RETRIES, **kw) as client:
            if kw.get("version") == "1":
                # v1: eine fehlende OID verdirbt die ganze Anfrage - einzeln fragen.
                values: dict = {}
                for oid in (snmp.SYS_DESCR, snmp.SYS_NAME, snmp.SYS_OBJECT_ID):
                    with contextlib.suppress(snmp.SnmpError):
                        values.update(await client.get(oid))
            else:
                values = await client.get(snmp.SYS_DESCR, snmp.SYS_NAME, snmp.SYS_OBJECT_ID)
    except (snmp.SnmpError, OSError, ValueError):
        return None
    values = {k: v for k, v in (values or {}).items() if v is not snmp.END}
    if not values:
        return None
    return {
        "sys_descr": snmp.as_text(values.get(snmp.SYS_DESCR))[:500],
        "sys_name": snmp.as_text(values.get(snmp.SYS_NAME))[:255],
        "sys_object_id": snmp.as_text(values.get(snmp.SYS_OBJECT_ID)),
        "version": kw.get("version"),
        "credential_id": cand.get("credential_id"),
        "credential": cand.get("label"),
    }


async def snmp_identify(ip: str, candidates: List[dict], timeout: float = SNMP_TIMEOUT) -> Optional[dict]:
    """Fragt ein Geraet mit allen Zugangsdaten gleichzeitig. Gewinnt der erste
    Treffer in der Reihenfolge der Kandidaten (hinterlegte vor "public")."""
    if not candidates:
        return None
    results = await asyncio.gather(*(_snmp_try(ip, c, timeout) for c in candidates))
    return next((r for r in results if r), None)


async def _none() -> None:
    return None


# ------------------------------------------------------------------------------
# Weitere Netze: eintragen, erst testen, dann suchen
# ------------------------------------------------------------------------------
# VMs hinter einem anderen Router, ein Server-VLAN, ein Aussenstandort per VPN:
# Netze, die der Server nicht selbst an einer Schnittstelle hat. Bevor so ein
# Netz in die Suche aufgenommen wird, fragt RIMPERIO eine Stichprobe ab -
# Gateway, die ueblichen Adressen (.1, .254) und ein paar verteilte - per Ping,
# TCP und SNMP. Antwortet niemand, fehlt fast immer die Route oder eine
# Firewall-Freigabe; das sagt der Test, statt eine leere Suche abzuliefern.
TEST_SAMPLE = 48


def _sample(addresses: List[ipaddress.IPv4Address], gateway: str) -> List[str]:
    if not addresses:
        return []
    picks: List[str] = []

    def take(ip: str) -> None:
        if ip and ip not in picks:
            picks.append(ip)

    take(gateway)
    take(str(addresses[0]))
    take(str(addresses[-1]))
    step = max(1, len(addresses) // TEST_SAMPLE)
    for a in addresses[::step]:
        if len(picks) >= TEST_SAMPLE:
            break
        take(str(a))
    return picks


async def test_network(text: str, gateway: str = "", candidates: Optional[List[dict]] = None) -> dict:
    """Ist das Netz vom Server aus erreichbar? Stichprobe per Ping, TCP und SNMP."""
    size = range_size(text)
    if size > 65536:
        raise ValueError("Bereich zu groß (mehr als 65.536 Adressen).")
    addresses = parse_range(text)
    gateway = (gateway or "").strip()
    if gateway:
        ipaddress.IPv4Address(gateway)
    sample = _sample(addresses, gateway)
    nets = await host_networks()
    local = next((i for i in nets.interfaces
                  if addresses and ipaddress.IPv4Address(addresses[0]) in ipaddress.IPv4Network(i["network"])), None)

    pinger = IcmpPinger()
    cands = candidates or []
    gate = asyncio.Semaphore(16)
    answers: List[dict] = []

    async def one(ip: str) -> None:
        async with gate:
            checks = [pinger.ping(ip)] + [tcp_probe(ip, p) for p in QUICK_PORTS]
            checks.append(snmp_identify(ip, cands) if cands else _none())
            res = await asyncio.gather(*checks)
            by = []
            if res[0]:
                by.append("Ping")
            ports = [p for p, a in zip(QUICK_PORTS, res[1:-1]) if a]
            if ports:
                by.append("TCP " + ", ".join(str(p) for p in ports[:4]))
            if res[-1]:
                by.append("SNMP")
            if by:
                answers.append({"ip": ip, "by": by, "gateway": ip == gateway,
                                "name": (res[-1] or {}).get("sys_name", "")})

    try:
        await asyncio.gather(*(one(ip) for ip in sample))
    finally:
        pinger.close()

    answers.sort(key=lambda a: ipaddress.IPv4Address(a["ip"]))
    ok = bool(answers)
    if ok:
        message = (f"Erreichbar: {len(answers)} von {len(sample)} Stichproben-Adressen antworten. "
                   f"Die Suche kann starten ({size} Adressen).")
    elif gateway:
        message = (f"Keine Antwort aus {text} — auch das Gateway {gateway} nicht. Prüfen: Hat der "
                   f"RIMPERIO-Server eine Route in dieses Netz, und lässt die Firewall Ping/TCP/SNMP "
                   f"(UDP 161) von {', '.join(i['address'] for i in nets.interfaces) or 'diesem Server'} durch?")
    else:
        message = (f"Keine der {len(sample)} Stichproben-Adressen in {text} antwortet. Route und Firewall "
                   f"prüfen oder das Gateway des Netzes angeben.")
    if not pinger.available:
        message += " Hinweis: Ping steht diesem Server nicht zur Verfügung, getestet wurde über TCP/SNMP."
    return {"ok": ok, "range": text, "size": size, "tested": len(sample), "answers": answers,
            "local": bool(local), "message": message}


async def _discover(cfg: dict, snmp_cands: Optional[List[dict]] = None) -> Tuple[Dict[str, Found], HostNetworks, dict]:
    if snmp_cands is None:
        snmp_cands = [{"kw": {"version": "2c", "community": c}, "credential_id": None, "label": c}
                      for c in _communities(cfg)]
    sweep = bool(cfg.get("snmp_probe_hosts"))
    STATE.phase = "Netze ermitteln"
    nets = await host_networks(max_age=0)
    if not nets.host_access:
        STATE.notes.append("Kein Zugriff auf das Netz des Hosts (gehärteter Betrieb?) — "
                           "eigene Subnetze und ARP-Tabelle sind nicht sichtbar. "
                           "Es werden nur eingetragene Bereiche und Router abgesucht.")

    # --- Bereiche sammeln -----------------------------------------------------
    ranges: List[Tuple[str, str]] = []          # (Bereich, Herkunft)
    if cfg.get("scan_local"):
        for item in nets.interfaces:
            net = ipaddress.IPv4Network(item["network"])
            if not net.is_private:
                # Ein gemieteter Server mit oeffentlicher IP haengt in einem
                # Netz voller fremder Kunden - das wird nicht von selbst abgesucht.
                STATE.notes.append(f"{net} ist ein öffentliches Netz und wird nicht automatisch "
                                   f"abgesucht. Wer das wirklich will, trägt es als Bereich ein.")
                continue
            if net.prefixlen < AUTO_MAX_PREFIX:
                narrowed = ipaddress.IPv4Network(f"{item['address']}/{AUTO_MAX_PREFIX}", strict=False)
                STATE.notes.append(f"{net} ist groß — abgesucht wird nur {narrowed} rund um den "
                                   f"Server. Mehr über „Weitere Bereiche“.")
                net = narrowed
            ranges.append((str(net), f"lokal ({item['iface']})"))

    for text in cfg.get("extra_ranges") or []:
        ranges.append((text, "eingetragen"))
    for net_entry in cfg.get("networks") or []:
        if not isinstance(net_entry, dict) or not net_entry.get("enabled", True) or not net_entry.get("range"):
            continue
        ranges.append((net_entry["range"], net_entry.get("name") or "eingetragen"))

    # --- Router fragen ----------------------------------------------------------
    found: Dict[str, Found] = {}
    routers: List[Tuple[str, str]] = []
    # Das Gateway eines eingetragenen Netzes kennt per SNMP seine Nachbarn -
    # auch VMs, die Ping und alle Ports sperren.
    for net_entry in cfg.get("networks") or []:
        if isinstance(net_entry, dict) and net_entry.get("enabled", True) and net_entry.get("gateway"):
            routers.append((net_entry["gateway"], _communities(cfg)[0]))
    if cfg.get("query_gateway"):
        # Nur ein Gateway im eigenen, privaten Netz - nicht den Router des Providers.
        routers += [(gw, _communities(cfg)[0]) for gw in nets.gateways
                    if ipaddress.IPv4Address(gw).is_private]
    for entry in cfg.get("routers") or []:
        host = (entry or {}).get("host", "").strip()
        if host and host not in [r[0] for r in routers]:
            routers.append((host, (entry.get("community") or _communities(cfg)[0])))

    router_report: List[dict] = []
    for host, community in routers:
        STATE.phase = f"Router {host} fragen"
        try:
            tables = await snmp.router_tables(host, community)
        except (snmp.SnmpError, OSError) as exc:
            router_report.append({"host": host, "ok": False, "error": str(exc)})
            continue
        router_report.append({"host": host, "ok": True, "name": tables["system"]["sys_name"],
                              "neighbors": len(tables["neighbors"]),
                              "subnets": tables["subnets"], "routes": tables["routes"]})
        for neighbor in tables["neighbors"]:
            # Die ARP-Tabelle eines Routers kennt auch die WAN-Seite - die
            # Nachbarn beim Provider gehen uns nichts an.
            if not ipaddress.IPv4Address(neighbor["ip"]).is_private:
                continue
            item = found.setdefault(neighbor["ip"], Found(ip=neighbor["ip"]))
            item.mac = item.mac or neighbor["mac"]
            item.alive_by.add("router")
            item.network = item.network or f"Router {host}"
        if cfg.get("scan_router_subnets"):
            for net in tables["subnets"] + tables["routes"]:
                if not ipaddress.IPv4Network(net).is_private:
                    continue                        # WAN-Netz des Routers
                if ipaddress.IPv4Network(net).prefixlen < AUTO_MAX_PREFIX:
                    STATE.notes.append(f"Router {host} meldet {net} — zu groß für die "
                                       f"automatische Suche, bei Bedarf als Bereich eintragen.")
                    continue
                ranges.append((net, f"Router {host}"))

    # --- Zieladressen ausrollen ------------------------------------------------
    targets: Dict[str, str] = {}
    budget = int(cfg.get("max_hosts") or DEFAULT_CONFIG["max_hosts"])
    for text, origin in ranges:
        try:
            size = range_size(text)
        except ValueError as exc:
            STATE.notes.append(f"Bereich „{text}“ ignoriert: {exc}")
            continue
        if size > budget:
            STATE.notes.append(f"Bereich {text} übersprungen — größer als die Obergrenze von "
                               f"{budget} Adressen (Einstellung „Höchstzahl Adressen“).")
            continue
        # Meldet der Router das eigene Subnetz noch einmal, zaehlt nur, was neu ist.
        fresh = [str(a) for a in parse_range(text) if str(a) not in targets]
        if len(targets) + len(fresh) > budget:
            STATE.notes.append(f"Bereich {text} übersprungen — Obergrenze von {budget} "
                               f"Adressen erreicht (Einstellung „Höchstzahl Adressen“).")
            continue
        label = text if origin == "eingetragen" else f"{text} · {origin}"
        for addr in fresh:
            targets[addr] = label
    for ip in found:                                # vom Router gemeldete Nachbarn
        targets.setdefault(ip, found[ip].network)

    # --- Abtasten ---------------------------------------------------------------
    STATE.phase = "Systeme suchen"
    STATE.total = len(targets)
    pinger = IcmpPinger()
    icmp_ok = pinger.available
    if not icmp_ok:
        STATE.notes.append("Ping steht nicht zur Verfügung (fehlendes Recht) — gesucht wird "
                           "nur über TCP und die ARP-Tabelle.")
    gate = asyncio.Semaphore(_parallelism())
    alive_count = 0

    async def probe(ip: str) -> None:
        nonlocal alive_count
        async with gate:
            item = found.get(ip) or Found(ip=ip)
            item.network = item.network or targets[ip]
            checks = [pinger.ping(ip)] + [tcp_probe(ip, port) for port in QUICK_PORTS]
            checks.append(snmp_identify(ip, snmp_cands) if sweep else _none())
            results = await asyncio.gather(*checks)
            if results[0]:
                item.alive_by.add("icmp")
            if results[-1]:
                item.snmp = results[-1]
                item.alive_by.add("snmp")
            for port, answer in zip(QUICK_PORTS, results[1:-1]):
                if answer:
                    item.alive_by.add("tcp")
                if answer == "open":
                    item.ports.add(port)
            if item.alive_by:
                found[ip] = item
                alive_count += 1
            STATE.done += 1
            STATE.found = alive_count

    try:
        await asyncio.gather(*(probe(ip) for ip in targets))
    finally:
        pinger.close()

    # Die ARP-Tabelle des Hosts kennt jetzt jeden, der im eigenen Subnetz
    # geantwortet hat - auch auf Anfragen, die er ansonsten verworfen hat.
    if nets.host_access:
        arp = await _read_arp_table()
        for ip, mac in arp.items():
            if ip not in targets:
                continue
            item = found.setdefault(ip, Found(ip=ip, network=targets[ip]))
            item.mac = item.mac or mac
            item.alive_by.add("arp")

    alive = {ip: f for ip, f in found.items() if f.alive_by}

    # --- Details ------------------------------------------------------------------
    STATE.phase = "Details lesen"
    STATE.done, STATE.total = 0, len(alive)
    rest_ports = [p for p in PORTS if p not in QUICK_PORTS]
    name_servers = await lan_dns_servers(nets)

    async def details(item: Found) -> None:
        async with gate:
            answers = await asyncio.gather(*(tcp_probe(item.ip, p) for p in rest_ports))
            item.ports.update(p for p, a in zip(rest_ports, answers) if a == "open")
            jobs = [hostnames.resolve(item.ip, name_servers)]
            jobs.append(ssh_banner(item.ip) if 22 in item.ports else _empty())
            # Wer im ersten Durchgang nicht per SNMP geantwortet hat (etwa ein
            # langsamer Drucker), bekommt eine zweite Chance mit laengerer Frist.
            if sweep and not item.snmp:
                jobs.append(snmp_identify(item.ip, snmp_cands, timeout=3.0))
            results = await asyncio.gather(*jobs)
            item.hostname, item.hostname_source, item.names = results[0]
            item.ssh = results[1]
            if len(results) > 2 and results[2]:
                item.snmp = results[2]
            STATE.done += 1

    await asyncio.gather(*(details(item) for item in alive.values()))

    summary = {
        "addresses": len(targets),
        "alive": len(alive),
        "ranges": [r[0] for r in ranges],
        "routers": router_report,
        "notes": list(STATE.notes),
        "icmp": icmp_ok,
        "host_access": nets.host_access,
        "name_servers": name_servers,
        "named": sum(1 for f in alive.values() if f.hostname or (f.snmp or {}).get("sys_name")),
        "snmp": sum(1 for f in alive.values() if f.snmp),
        "snmp_credentials": [c["label"] for c in snmp_cands],
    }
    return alive, nets, summary


async def _empty() -> str:
    return ""


def _parallelism() -> int:
    """Gleichzeitige Adressen, passend zum Dateilimit.

    Docker gibt Containern meist ein grosszuegiges Limit, manche Systeme aber
    nur 1024. Das weiche Limit wird so weit angehoben, wie das harte erlaubt;
    reicht es trotzdem nicht, wird langsamer gesucht statt mit "Too many open
    files" abzubrechen.
    """
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        if hard == resource.RLIM_INFINITY or hard > soft:
            target = 65536 if hard == resource.RLIM_INFINITY else min(hard, 65536)
            with contextlib.suppress(ValueError, OSError):
                resource.setrlimit(resource.RLIMIT_NOFILE, (target, hard))
                soft = target
    except ImportError:
        return 16
    return max(8, min(MAX_PARALLEL, (soft - 200) // 32))


async def _store(session: AsyncSession, found: Dict[str, Found], nets: HostNetworks,
                 now: datetime) -> int:
    """Ergebnis in `discovered_devices` schreiben. Gibt die Zahl neuer Systeme zurueck.

    Wiedererkannt wird ein System zuerst an der MAC - ein Rechner, der per DHCP
    eine neue IP bekommen hat, ist derselbe Rechner. Ohne MAC (andere Subnetze,
    wenn kein Router fragbar war) an der IP.
    """
    rows = (await session.execute(select(DiscoveredDevice))).scalars().all()
    by_ip = {r.ip_address: r for r in rows}
    by_mac = {r.mac_address: r for r in rows if r.mac_address}
    own = nets.addresses
    gateways = set(nets.gateways)
    new_count = 0

    for ip, item in found.items():
        row = by_mac.get(item.mac) if item.mac else None
        if row is None:
            row = by_ip.get(ip)
            # Gleiche IP, aber nachweislich ein anderes Geraet: alter Eintrag
            # ist ueberholt, das neue Geraet bekommt eine eigene Zeile.
            if row is not None and item.mac and row.mac_address and row.mac_address != item.mac:
                await session.delete(row)
                await session.flush()
                by_ip.pop(ip, None)
                row = None
        elif row.ip_address != ip:
            other = by_ip.get(ip)
            if other is not None and other is not row:
                await session.delete(other)
                await session.flush()
            by_ip.pop(row.ip_address, None)

        if row is None:
            row = DiscoveredDevice(ip_address=ip, first_seen=now, details={})
            session.add(row)
            new_count += 1

        snmp_info = item.snmp or {}
        kind, os_guess = classify(
            item.ports, ssh=item.ssh, sys_descr=snmp_info.get("sys_descr", ""),
            sys_name=snmp_info.get("sys_name", ""), hostname=item.hostname,
            mac=item.mac, is_gateway=ip in gateways, is_self=ip in own)

        row.ip_address = ip
        row.mac_address = item.mac or row.mac_address
        # Ein Name aus dieser Suche schlaegt einen alten; findet die Suche
        # keinen, bleibt der zuletzt bekannte stehen.
        details = dict(row.details or {})
        sys_name = hostnames.clean(snmp_info.get("sys_name", ""), ip, "snmp")
        if item.hostname:
            row.hostname, details["hostname_source"] = item.hostname, item.hostname_source
        elif sys_name:
            row.hostname, details["hostname_source"] = sys_name, "snmp"
        names = dict(item.names)
        if sys_name:
            names["snmp"] = sys_name
        if names:
            details["names"] = names
        row.kind = kind
        row.os_guess = (os_guess or "")[:120]
        row.open_ports = sorted(item.ports)
        row.network = (item.network or "")[:100]
        row.same_subnet = nets.local_address_for(ip) is not None if nets.interfaces else None
        row.last_seen = now
        details.update({
            "ssh_banner": item.ssh,
            "snmp": snmp_info or None,
            "alive_by": sorted(item.alive_by),
            "random_mac": is_random_mac(item.mac),
        })
        row.details = details
        by_ip[ip] = row
        if row.mac_address:
            by_mac[row.mac_address] = row

    await session.commit()
    return new_count


# =============================================================================
# Lesen fuer die Oberflaeche
# =============================================================================
def _norm_mac(mac: Optional[str]) -> str:
    return (mac or "").lower().replace("-", ":")


def _short(name: Optional[str]) -> str:
    return (name or "").lower().split(".")[0]


def match_agents(devices: Iterable[DiscoveredDevice], agents: Iterable[Agent]) -> Dict[int, Tuple[Agent, str]]:
    """Welches gefundene System ist welches Geraet? ``{device.id: (agent, "mac"|"ip"|"hostname")}``."""
    # Gibt es mehrere Eintraege fuer dieselbe MAC oder IP (Geraet neu
    # angelegt, alte Karte nie geloescht), zaehlt der zuletzt aktive.
    agents = sorted(agents, key=lambda a: a.last_seen or datetime.min)
    by_mac = {_norm_mac(a.mac_address): a for a in agents if a.mac_address}
    by_ip = {a.ip_address: a for a in agents if a.ip_address}
    by_name: Dict[str, List[Agent]] = {}
    for agent in agents:
        if agent.hostname:
            by_name.setdefault(_short(agent.hostname), []).append(agent)

    result: Dict[int, Tuple[Agent, str]] = {}
    for device in devices:
        agent = by_mac.get(_norm_mac(device.mac_address)) if device.mac_address else None
        matched_by = "mac" if agent else ""
        if agent is None and device.ip_address in by_ip:
            agent, matched_by = by_ip[device.ip_address], "ip"
        if agent is None:
            # Jeder gemeldete Name zaehlt - der NetBIOS-Name ist oft genau
            # der, den auch der Agent meldet, waehrend DNS etwas anderes sagt.
            known = [device.hostname] + list(((device.details or {}).get("names") or {}).values())
            for name in filter(None, known):
                candidates = by_name.get(_short(name), [])
                if len(candidates) == 1:
                    agent, matched_by = candidates[0], "hostname"
                    break
        if agent is not None:
            result[device.id] = (agent, matched_by)
    return result


async def list_devices(session: AsyncSession, nets: Optional[HostNetworks] = None) -> List[dict]:
    """Alle gefundenen Systeme mit Status - der Abgleich mit `agents` passiert hier.

    Bewusst beim Lesen und nicht beim Suchen: ob ein Geraet liefert, aendert
    sich mit jeder Logzeile, nicht mit jedem Suchlauf.
    """
    devices = (await session.execute(
        select(DiscoveredDevice).order_by(DiscoveredDevice.ip_address))).scalars().all()
    agents = (await session.execute(select(Agent).options(*AGENT_SLIM))).scalars().all()

    matches = match_agents(devices, agents)

    last_scan = max((d.last_seen for d in devices if d.last_seen), default=None)
    now = datetime.utcnow()
    result = []
    for device in devices:
        agent, matched_by = matches.get(device.id, (None, ""))
        delivering = bool(agent and agent.last_seen and now - agent.last_seen <= DELIVERING_WINDOW)
        kind = device.kind or "unknown"
        if kind == "rimperio":
            status = "self"
        elif delivering:
            status = "delivering"
        elif agent:
            status = "stale"
        elif METHOD_BY_KIND.get(kind) == "unsupported":
            status = "unsupported"
        else:
            status = "open"

        # Hat die Suche keinen Namen gefunden, das System liefert aber schon
        # ueber einen Agent, ist dessen Name der richtige.
        hostname = device.hostname
        hostname_source = (device.details or {}).get("hostname_source") or ""
        if not hostname and agent and agent.hostname:
            hostname, hostname_source = agent.hostname, "agent"

        syslog_target = None
        if nets and nets.interfaces:
            syslog_target = nets.local_address_for(device.ip_address) or nets.interfaces[0]["address"]

        result.append({
            "id": device.id,
            "ip_address": device.ip_address,
            "mac_address": device.mac_address,
            "hostname": hostname,
            "hostname_source": hostname_source,
            "hostname_source_label": hostnames.SOURCE_LABELS.get(hostname_source, ""),
            "kind": kind,
            "kind_label": KIND_LABELS.get(kind, kind),
            "os_guess": device.os_guess,
            "open_ports": [{"port": p, "name": PORTS.get(p, str(p))} for p in (device.open_ports or [])],
            "network": device.network,
            "same_subnet": device.same_subnet,
            "first_seen": device.first_seen.isoformat() if device.first_seen else None,
            "last_seen": device.last_seen.isoformat() if device.last_seen else None,
            # Beim letzten Lauf nicht mehr gesehen -> vermutlich aus oder weg.
            "present": bool(last_scan and device.last_seen and device.last_seen >= last_scan),
            "ignored": bool(device.ignored),
            "note": device.note,
            "details": device.details or {},
            "status": status,
            "method": _method(status, kind, device.os_guess, logs_only=bool(agent and not agent.agent_uid)),
            "syslog_target": syslog_target,
            "agent": ({
                "id": agent.id, "hostname": agent.hostname, "device_type": agent.device_type,
                "last_seen": agent.last_seen.isoformat() if agent.last_seen else None,
                "matched_by": matched_by,
                # Fernwartung (RIMPERIO-Agent) da - oder schickt das Geraet nur Logs?
                "rmm": bool(agent.agent_uid), "agent_uid": agent.agent_uid,
            } if agent else None),
        })
    return result


def _method(status: str, kind: str, os_guess: Optional[str], logs_only: bool = False) -> str:
    if status == "self":
        return "none"
    if status == "delivering":
        # Logs kommen an, aber ohne RIMPERIO-Agent gibt es weder Updates noch
        # Checks oder Konsole: Linux und Windows lassen sich nachruesten.
        method = METHOD_BY_KIND.get(kind, "")
        return method if logs_only and method.startswith("agent_") else "none"
    # Die FRITZ!Box spricht kein Syslog - RIMPERIO fragt sie ueber einen Agent
    # im selben Netz als Sonde ab (app/fritzprobe.py); ohne Agent bleibt der
    # n8n-Sammler (server/n8n/rimperio.json).
    if kind == "network" and (os_guess or "").startswith("FRITZ!"):
        return "collector"
    return METHOD_BY_KIND.get(kind, "check")


async def forget_missing(session: AsyncSession, older_than_days: int) -> int:
    """Systeme entfernen, die seit `older_than_days` Tagen keine Suche mehr gefunden hat."""
    cutoff = datetime.utcnow() - timedelta(days=older_than_days)
    result = await session.execute(
        delete(DiscoveredDevice).where(DiscoveredDevice.last_seen < cutoff,
                                       DiscoveredDevice.ignored.is_(False)))
    await session.commit()
    return result.rowcount or 0


# =============================================================================
# Zeitplan
# =============================================================================
async def watch_task() -> None:
    """Sucht von selbst: einmal kurz nach dem ersten Start, danach im eingestellten Takt."""
    from . import modules
    from .database import async_session

    await asyncio.sleep(STARTUP_DELAY)
    while True:
        await modules.wait_active("rmm")
        try:
            async with async_session() as session:
                cfg = await load_config(session)
                state = await load_state(session)
            if cfg.get("auto_scan") and not STATE.running:
                last = state.get("finished_at")
                interval = float(cfg.get("interval_hours") or 0) * 3600
                due = not last
                if last and interval > 0:
                    due = (datetime.utcnow() - datetime.fromisoformat(last)).total_seconds() >= interval
                if due:
                    logger.info("Automatische Netzwerksuche startet")
                    await run_scan(trigger="auto", actor="system")
        except Exception as exc:
            logger.warning("Zeitplan der Netzwerksuche: %s", exc)
        await asyncio.sleep(WATCH_INTERVAL)
