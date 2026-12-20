# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.18.12.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Weboberflaeche einer FRITZ!Box im Browser, ueber
#               RIMPERIO und die Sonde (jede Einstellung, die die Box kennt)
# ==============================================================================
"""
Die komplette Weboberflaeche der FRITZ!Box - aus RIMPERIO heraus, ohne
offenen Port, ohne MyFRITZ!, ohne VPN.

Ablauf
------
1. Ein Administrator klickt *Oberflaeche der Box oeffnen*. RIMPERIO meldet sich
   mit dem hinterlegten Benutzer an der Box an (``login_sid.lua``) und legt eine
   **Sitzung** an: ein zufaelliger Schluessel in der Adresse
   (``/api/fritzbox/web/<schluessel>/``) und ein Einmal-Code zum Start.
2. Der Browser oeffnet ``…/__rimperio/start?code=…``. Dort tauscht er den Code
   gegen ein Cookie, das nur fuer diesen einen Pfad gilt (HttpOnly,
   SameSite=Strict). Ohne das Cookie ist die Adresse wertlos - auch wenn sie
   im Verlauf oder in einem Protokoll steht.
3. Ein kleiner Service Worker (``__rimperio/sw.js``) setzt jede Anfrage der
   Box-Seiten, die mit ``/`` beginnt (``/data.lua``, ``/api/v0/…``, Bilder,
   Skripte), vor den Sitzungspfad. Zusaetzlich schreibt RIMPERIO Verweise in
   HTML, CSS und Skripten um - fuer Seitenwechsel, die kein Service Worker sieht.
4. Jede Anfrage geht ueber die Sonde (``app/relay.py``) an die Box. Cookies der
   Box bleiben in der Sitzung am Server, Weiterleitungen (``Location``) zeigen
   zurueck in den Sitzungspfad.

Sitzungen leben im Speicher des Backend-Prozesses (wie ``relay``): 30 Minuten
ohne Anfrage oder 8 Stunden insgesamt, dann ist Schluss und RIMPERIO meldet sich
an der Box ab. Statische Dateien (Skripte, Bilder, Schriften) haelt RIMPERIO je
Box und FRITZ!OS-Stand kurz vor - der Weg ueber die Sonde kostet je Anfrage
einen Umlauf.

Sicherheit: Die Seiten der Box laufen im Browser auf einer **eigenen Adresse**
(eigener Port, siehe ``app/fritzweb_site.py``) - nicht unter der von RIMPERIO.
Eine manipulierte Box kommt so nicht an die Anmeldung von RIMPERIO im Browser.
Dazu: nur fuer Administratoren, nur fuer Boxen, die sie ohnehin sehen
(Mandant), jede Sitzung im Systemtagebuch, und eine CSP, die Verbindungen nur
zurueck zur eigenen Adresse zulaesst.
"""

from __future__ import annotations

import logging
import re
import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import httpx

from .fritzprobe import FritzBox, FritzError

logger = logging.getLogger("rimperio.fritzweb")

BASE = "/api/fritzbox/web/"
COOKIE = "rimperio_fritzweb"
IDLE_SECONDS = 30 * 60
MAX_SECONDS = 8 * 3600
CODE_SECONDS = 60
MAX_SESSIONS = 50
# Zwischenspeicher fuer statische Dateien (je Box und FRITZ!OS-Stand)
CACHE_BYTES = 64 * 1024 * 1024
CACHE_ITEM = 4 * 1024 * 1024
CACHE_SECONDS = 3600
STATIC_RE = re.compile(r"\.(?:js|css|png|gif|jpe?g|svg|ico|woff2?|ttf|eot|webp)$", re.I)

# Kopfzeilen, die zur Box durchgehen (alles andere bleibt bei RIMPERIO)
REQUEST_HEADERS = ("accept", "accept-language", "content-type", "x-requested-with", "authorization",
                   "if-none-match", "if-modified-since", "range", "cache-control", "pragma")
# Kopfzeilen der Box, die zum Browser durchgehen
RESPONSE_HEADERS = ("content-type", "cache-control", "expires", "last-modified", "etag", "content-disposition",
                    "content-range", "accept-ranges", "pragma")

# CSP fuer die Seiten der Box: Skripte der Box ja (die Oberflaeche braucht
# Inline-Skripte und eval), aber Verbindungen und Formulare nur zurueck zu RIMPERIO.
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; frame-src 'self' blob:; "
       "worker-src 'self' blob:; form-action 'self'; frame-ancestors 'self'; object-src 'none'; base-uri 'self'")


class WebError(Exception):
    """Sitzung unbekannt, abgelaufen oder nicht von diesem Browser."""


@dataclass
class WebSession:
    key: str
    bind: str
    code: str
    code_until: float
    fritz_id: int
    fritz_name: str
    firmware: str
    host: str
    web_port: Optional[int]
    via_agent_id: Optional[int]
    username: str
    password: str
    actor: str
    sid: str = ""
    created: float = field(default_factory=time.time)
    last: float = field(default_factory=time.time)
    jar: Dict[str, str] = field(default_factory=dict)
    requests: int = 0
    box: Optional[FritzBox] = None

    @property
    def prefix(self) -> str:
        return f"{BASE}{self.key}/"

    def expired(self, now: Optional[float] = None) -> bool:
        now = now or time.time()
        return now - self.last > IDLE_SECONDS or now - self.created > MAX_SECONDS


_sessions: Dict[str, WebSession] = {}
_cache: "OrderedDict[Tuple[int, str, str], Tuple[float, int, Dict[str, str], bytes]]" = OrderedDict()
_cache_size = 0


# =============================================================================
# Sitzungen
# =============================================================================
async def open_session(*, fritz_id: int, fritz_name: str, firmware: str, host: str, web_port: Optional[int],
                       tr064_port: Optional[int], via_agent_id: Optional[int], username: str, password: str,
                       actor: str) -> WebSession:
    """Bei der Box anmelden und eine Sitzung anlegen."""
    await cleanup()
    if len(_sessions) >= MAX_SESSIONS:
        oldest = min(_sessions.values(), key=lambda s: s.last)
        await close(oldest.key)
    box = FritzBox(host, username, password, via_agent=via_agent_id, web_port=web_port, tr064_port=tr064_port)
    await box.__aenter__()
    try:
        sid = await box.login()
    except Exception:
        await box.__aexit__(None, None, None)
        raise
    s = WebSession(key=secrets.token_urlsafe(24), bind=secrets.token_urlsafe(32), code=secrets.token_urlsafe(24),
                   code_until=time.time() + CODE_SECONDS, fritz_id=fritz_id, fritz_name=fritz_name,
                   firmware=firmware or "", host=host, web_port=web_port, via_agent_id=via_agent_id,
                   username=box.username, password=password, actor=actor, sid=sid, box=box)
    _sessions[s.key] = s
    return s


def get(key: str, bind: str) -> WebSession:
    s = _sessions.get(key)
    if s is None or s.expired():
        raise WebError("Die Sitzung ist abgelaufen – bitte in RIMPERIO neu öffnen.")
    if not bind or not secrets.compare_digest(bind, s.bind):
        raise WebError("Diese Sitzung gehört zu einem anderen Browser – bitte in RIMPERIO neu öffnen.")
    s.last = time.time()
    return s


def redeem(key: str, code: str) -> WebSession:
    """Einmal-Code gegen das Cookie tauschen (Schritt 2)."""
    s = _sessions.get(key)
    if s is None or s.expired():
        raise WebError("Die Sitzung ist abgelaufen – bitte in RIMPERIO neu öffnen.")
    if not s.code or not code or time.time() > s.code_until or not secrets.compare_digest(code, s.code):
        raise WebError("Der Startcode ist verbraucht oder abgelaufen – bitte in RIMPERIO neu öffnen.")
    s.code = ""
    s.last = time.time()
    return s


async def close(key: str) -> bool:
    s = _sessions.pop(key, None)
    if s is None:
        return False
    if s.box is not None:
        try:
            await s.box.__aexit__(None, None, None)            # meldet die SID an der Box ab
        except Exception as exc:                                  # defensiv
            logger.debug("FRITZ!Box-Sitzung %s: Abmelden: %s", s.fritz_name, exc)
    return True


async def close_for(fritz_id: int) -> int:
    keys = [k for k, s in _sessions.items() if s.fritz_id == fritz_id]
    for k in keys:
        await close(k)
    return len(keys)


async def cleanup() -> None:
    now = time.time()
    for k in [k for k, s in _sessions.items() if s.expired(now)]:
        await close(k)


def active(fritz_id: Optional[int] = None) -> List[dict]:
    now = time.time()
    return [{"fritz_id": s.fritz_id, "by": s.actor, "since": int(now - s.created), "idle": int(now - s.last),
             "requests": s.requests}
            for s in _sessions.values() if not s.expired(now) and (fritz_id is None or s.fritz_id == fritz_id)]


# =============================================================================
# Umschreiben: Verweise der Box zeigen in den Sitzungspfad
# =============================================================================
_HTML_ATTR = re.compile(r"""(\s(?:href|src|action|formaction|data-src|poster|background)\s*=\s*["']?)/(?![/\\])""",
                        re.I)
_CSS_URL = re.compile(r"""(url\(\s*["']?)/(?![/\\])""", re.I)
_JS_NAV = re.compile(r"""((?:\b(?:window|document|top|self|parent)\.)?\blocation(?:\.href)?\s*=\s*["'`])/(?![/\\])""")
_JS_CALL = re.compile(r"""(\blocation\.(?:assign|replace)\(\s*["'`]|\bwindow\.open\(\s*["'`])/(?![/\\])""")
_HEAD = re.compile(rb"<head[^>]*>", re.I)


def _prefixed(m: "re.Match[str]", prefix: str, text: str) -> str:
    # Schon umgeschrieben? (z. B. ein Verweis, der selbst den Sitzungspfad enthaelt)
    end = m.end()
    if text.startswith(prefix[1:], end):
        return m.group(1) + "/"
    return m.group(1) + prefix


def rewrite_text(text: str, kind: str, prefix: str) -> str:
    """``kind``: html | css | js. Nur Verweise, die mit genau einem ``/`` beginnen."""
    def sub(rx: "re.Pattern[str]", s: str) -> str:
        return rx.sub(lambda m: _prefixed(m, prefix, s), s)
    if kind == "html":
        text = sub(_HTML_ATTR, text)
        text = sub(_CSS_URL, text)
        text = sub(_JS_NAV, text)
        text = sub(_JS_CALL, text)
    elif kind == "css":
        text = sub(_CSS_URL, text)
    elif kind == "js":
        text = sub(_JS_NAV, text)
        text = sub(_JS_CALL, text)
    return text


def rewrite_body(body: bytes, content_type: str, prefix: str) -> bytes:
    ct = (content_type or "").lower()
    if "html" in ct:
        kind = "html"
    elif "css" in ct:
        kind = "css"
    elif "javascript" in ct or "ecmascript" in ct:
        kind = "js"
    else:
        return body
    # latin-1 bildet jedes Byte 1:1 ab - die Muster und der Pfad sind reines ASCII,
    # UTF-8 der Box bleibt damit unberuehrt.
    out = rewrite_text(body.decode("latin-1"), kind, prefix).encode("latin-1")
    if kind == "html":
        tag = f'<script src="{prefix}__rimperio/shim.js"></script>'.encode()
        m = _HEAD.search(out)
        out = out[:m.end()] + tag + out[m.end():] if m else tag + out
    return out


def rewrite_location(loc: str, s: WebSession) -> str:
    """``Location`` der Box -> in den Sitzungspfad."""
    if not loc:
        return loc
    u = httpx.URL(loc)
    if u.is_absolute_url:
        if (u.host or "").strip("[]").lower() not in (s.host.strip("[]").lower(), "fritz.box", "localhost",
                                                       "127.0.0.1"):
            return loc                                            # fremde Adresse: so lassen
        path = u.raw_path.decode("latin-1")
    elif loc.startswith("/"):
        path = loc
    else:
        return loc                                                # relativ: passt von selbst
    if path.startswith(s.prefix):
        return path
    return s.prefix + path.lstrip("/")


def start_path(s: WebSession) -> str:
    """Erste Seite: die Startseite der Box mit der Sitzung von RIMPERIO."""
    return f"{s.prefix}?sid={s.sid}"


# =============================================================================
# Weiterleiten
# =============================================================================
def _cache_get(s: WebSession, path: str) -> Optional[Tuple[int, Dict[str, str], bytes]]:
    k = (s.fritz_id, s.firmware, path)
    hit = _cache.get(k)
    if hit is None:
        return None
    if time.time() - hit[0] > CACHE_SECONDS:
        _cache_drop(k)
        return None
    _cache.move_to_end(k)
    return hit[1], hit[2], hit[3]


def _cache_drop(k) -> None:
    global _cache_size
    hit = _cache.pop(k, None)
    if hit is not None:
        _cache_size -= len(hit[3])


def _cache_put(s: WebSession, path: str, status: int, headers: Dict[str, str], body: bytes) -> None:
    global _cache_size
    if len(body) > CACHE_ITEM:
        return
    k = (s.fritz_id, s.firmware, path)
    _cache_drop(k)
    _cache[k] = (time.time(), status, headers, body)
    _cache_size += len(body)
    while _cache_size > CACHE_BYTES and _cache:
        _cache_drop(next(iter(_cache)))


def clear_cache(fritz_id: Optional[int] = None) -> None:
    for k in [k for k in _cache if fritz_id is None or k[0] == fritz_id]:
        _cache_drop(k)


async def forward(s: WebSession, method: str, path: str, query: str, headers: Dict[str, str],
                  body: bytes) -> Tuple[int, List[Tuple[str, str]], bytes]:
    """Eine Anfrage des Browsers an die Box. Liefert (Status, Kopfzeilen, Inhalt)."""
    if s.box is None or s.box._c is None:
        raise WebError("Die Sitzung ist beendet.")
    s.requests += 1
    full = "/" + path.lstrip("/") + (f"?{query}" if query else "")
    static = method == "GET" and bool(STATIC_RE.search(path.split("?", 1)[0])) and "sid=" not in query
    if static:
        hit = _cache_get(s, full)
        if hit is not None:
            status, hdr, raw = hit
            return status, _out_headers(hdr, s), rewrite_body(raw, hdr.get("content-type", ""), s.prefix)
    send = {k: v for k, v in headers.items() if k.lower() in REQUEST_HEADERS}
    if s.jar:
        send["Cookie"] = "; ".join(f"{k}={v}" for k, v in s.jar.items())
    origin = s.box.web
    if "origin" in {k.lower() for k in headers}:
        send["Origin"] = origin
    if "referer" in {k.lower() for k in headers}:
        send["Referer"] = origin + "/"
    try:
        r = await s.box._c.request(method, origin + full, content=body or None, headers=send,
                                   timeout=60.0 if method != "GET" else 30.0)
    except httpx.HTTPError as exc:
        text = str(exc) or exc.__class__.__name__
        raise FritzError(f"Box nicht erreichbar: {text}") from exc
    for raw in r.headers.get_list("set-cookie"):
        name, _, rest = raw.partition("=")
        value = rest.split(";", 1)[0]
        if name.strip():
            if value and "max-age=0" not in raw.lower():
                s.jar[name.strip()] = value
            else:
                s.jar.pop(name.strip(), None)
    hdr = {k.lower(): v for k, v in r.headers.items() if k.lower() in RESPONSE_HEADERS}
    loc = r.headers.get("location")
    if loc:
        hdr["location"] = rewrite_location(loc, s)
    if static and r.status_code == 200:
        _cache_put(s, full, r.status_code, hdr, r.content)
    return r.status_code, _out_headers(hdr, s), rewrite_body(r.content, hdr.get("content-type", ""), s.prefix)


def _out_headers(hdr: Dict[str, str], s: WebSession) -> List[Tuple[str, str]]:
    out = [(k, v) for k, v in hdr.items()]
    if "html" in (hdr.get("content-type") or "").lower():
        out.append(("Content-Security-Policy", CSP))
    out.append(("X-Frame-Options", "SAMEORIGIN"))
    out.append(("Referrer-Policy", "same-origin"))
    return out


# =============================================================================
# Eigene Dateien der Sitzung (__rimperio/…)
# =============================================================================
def start_page(s: WebSession) -> str:
    """Zwischenseite: Service Worker einrichten, dann zur Box."""
    name = s.fritz_name.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
    return f"""<!DOCTYPE html>
<html lang="de" data-prefix="{s.prefix}" data-start="{start_path(s)}">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>FRITZ!Box {name} – RIMPERIO</title>
<style>body{{font:15px system-ui,sans-serif;margin:3rem auto;max-width:34rem;color:#222;padding:0 1rem}}
.muted{{color:#666;font-size:.9rem}}</style>
<script src="{s.prefix}__rimperio/boot.js"></script></head>
<body><h1>FRITZ!Box „{name}“</h1>
<p id="msg">Verbinde über RIMPERIO …</p>
<p class="muted">Die Oberfläche der Box läuft über die Sonde. Seiten laden darum etwas langsamer als im
eigenen Netz. Erscheint die Anmeldeseite der Box: Benutzer „{s.username.replace('<', '&lt;')}“, das Kennwort
steht in RIMPERIO im Tresor.</p></body></html>"""


BOOT_JS = r"""(function () {
  var root = document.documentElement;
  var prefix = root.getAttribute('data-prefix');
  var start = root.getAttribute('data-start');
  try { sessionStorage.setItem('rimperioFritzWeb', prefix); } catch (e) { /* privat */ }
  function go() { location.replace(start); }
  if (!('serviceWorker' in navigator) || !window.isSecureContext) { go(); return; }
  navigator.serviceWorker.register(prefix + '__rimperio/sw.js', { scope: prefix })
    .then(function () { return navigator.serviceWorker.ready; })
    .then(function () { setTimeout(go, 50); })
    .catch(function (e) {
      var m = document.getElementById('msg');
      if (m) m.textContent = 'Hinweis: ohne Service Worker (' + e + ') – manche Seiten der Box laden evtl. nicht.';
      setTimeout(go, 1500);
    });
})();
"""

SW_JS = r"""// RIMPERIO: Anfragen der FRITZ!Box-Seiten in den Sitzungspfad legen.
var PREFIX = new URL(self.registration.scope).pathname;
self.addEventListener('install', function () { self.skipWaiting(); });
self.addEventListener('activate', function (e) { e.waitUntil(self.clients.claim()); });
self.addEventListener('fetch', function (e) {
  var u = new URL(e.request.url);
  if (u.origin !== self.location.origin || u.pathname.indexOf(PREFIX) === 0) return;
  e.respondWith(forward(e.request, u));
});
function forward(req, u) {
  var target = PREFIX + u.pathname.replace(/^\/+/, '') + u.search;
  var init = { method: req.method, headers: req.headers, credentials: 'same-origin', redirect: 'follow',
               cache: req.cache === 'only-if-cached' ? 'default' : req.cache };
  if (req.method === 'GET' || req.method === 'HEAD') return fetch(new Request(target, init));
  return req.blob().then(function (b) { init.body = b; return fetch(new Request(target, init)); });
}
"""

SHIM_JS = r"""// RIMPERIO: Verweise der FRITZ!Box-Seiten in den Sitzungspfad legen
// (fuer Wege, die der Service Worker nicht sieht, und Browser ohne ihn).
(function () {
  var m = (document.currentScript && document.currentScript.src || '').match(/(\/api\/fritzbox\/web\/[^/]+\/)/);
  if (!m) return;
  var P = m[1];
  try { sessionStorage.setItem('rimperioFritzWeb', P); } catch (e) { /* privat */ }
  function fix(url) {
    if (typeof url !== 'string') return url;
    if (url.charAt(0) === '/' && url.charAt(1) !== '/' && url.indexOf(P) !== 0) return P + url.slice(1);
    try {
      var u = new URL(url, location.href);
      if (u.origin === location.origin && u.pathname.indexOf(P) !== 0)
        return P + u.pathname.replace(/^\/+/, '') + u.search + u.hash;
    } catch (e) { /* keine Adresse */ }
    return url;
  }
  var open = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url) {
    arguments[1] = fix(url);
    return open.apply(this, arguments);
  };
  if (window.fetch) {
    var f = window.fetch;
    window.fetch = function (input, init) {
      if (typeof input === 'string') input = fix(input);
      return f.call(this, input, init);
    };
  }
  var wopen = window.open;
  window.open = function (url) { arguments[0] = fix(url); return wopen.apply(this, arguments); };
  document.addEventListener('click', function (e) {
    var a = e.target && e.target.closest ? e.target.closest('a[href]') : null;
    if (a) { var h = a.getAttribute('href'); var n = fix(h); if (n !== h) a.setAttribute('href', n); }
  }, true);
  document.addEventListener('submit', function (e) {
    var fm = e.target;
    if (fm && fm.getAttribute) { var x = fm.getAttribute('action'); if (x) { var n = fix(x); if (n !== x) fm.setAttribute('action', n); } }
  }, true);
})();
"""
