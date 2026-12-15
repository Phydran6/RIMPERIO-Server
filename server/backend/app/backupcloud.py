# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Backup-Orte in der Cloud: SharePoint, OneDrive for
#               Business, OneDrive (privat), Google Drive und Dropbox - Ablegen,
#               Holen, Loeschen, freier Platz (blockierend, fuer asyncio.to_thread)
# ==============================================================================
"""
Cloud-Speicher als Backup-Ort.

Alle fuenf Arten haben dieselbe Schnittstelle wie die anderen Orte in
``backupjobs.Store`` (put, get, delete, free, describe) und werden von dort
aufgerufen. Eingerichtet werden sie ausschliesslich ueber den Assistenten
(``app/backupcloud_setup.py``): Er legt die Zugangsdaten an, waehlt bzw. legt den
Ort an und speichert alles, was hier gebraucht wird, in ``target.options``.

=============  =====================================  =================================
Art            Anmeldung                              Ort (``options``)
=============  =====================================  =================================
sharepoint     eigene Entra-App, App-Token            drive_id (Bibliothek), site_id
               (Client-Geheimnis)
onedrive_biz   eigene Entra-App, App-Token            drive_id (OneDrive des Benutzers)
onedrive       eigene Entra-App (oeffentlicher        drive_id, Konto per Refresh-Token
               Client), privates Microsoft-Konto
gdrive         OAuth-Client (Geraetecode) oder        folder_id, drive_id (geteilte
               Dienstkonto (JSON-Schluessel)          Ablage)
dropbox        App-Key (PKCE), Refresh-Token          root_ns (Team-Bereich, optional)
=============  =====================================  =================================

``target.path`` ist der Ordner am Ort (Microsoft, Dropbox) bzw. nur die Anzeige
(Google: dort zaehlt die Ordner-ID). Je Auftrag entsteht darunter ein
Unterordner wie bei allen Orten.

Die geheimen Teile (Client-Geheimnis, Refresh-Token, Dienstkonto-Schluessel)
stehen als JSON im Passwort des Zugangs (Vaultwarden bzw. lokal verschluesselt),
der Benutzer des Zugangs ist das Konto bzw. die App-ID.

Grosse Dateien gehen in Stuecken (Microsoft: Upload-Sitzung, Google: fortsetzbarer
Upload, Dropbox: Upload-Sitzung) - nichts muss ganz in den Speicher. Microsoft
nimmt bis 250 GB je Datei, Google bis 5 TB, Dropbox bis 350 GB.
"""

from __future__ import annotations

import json
import logging
import posixpath
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional
from urllib.parse import quote

import httpx

logger = logging.getLogger("rimperio.backupcloud")

CLOUD_KINDS = ("sharepoint", "onedrive_biz", "onedrive", "gdrive", "dropbox")
# Anmeldung per Refresh-Token: Microsoft gibt bei jeder Erneuerung ein neues aus.
REFRESH_KINDS = ("onedrive", "gdrive", "dropbox")
LABELS = {"sharepoint": "SharePoint", "onedrive_biz": "OneDrive for Business", "onedrive": "OneDrive",
          "gdrive": "Google Drive", "dropbox": "Dropbox"}
URIS = {"sharepoint": "https://graph.microsoft.com", "onedrive_biz": "https://graph.microsoft.com",
        "onedrive": "https://onedrive.live.com", "gdrive": "https://drive.google.com",
        "dropbox": "https://www.dropbox.com"}

NOTES = ("Zugang eines Cloud-Backup-Orts, von RIMPERIO angelegt. Nicht von Hand ändern, sondern unter "
         "Backup → Orte den Assistenten neu laufen lassen.")

LOGIN = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com/v1.0"
MSA_SCOPES = "Files.ReadWrite offline_access User.Read"

GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GAPI = "https://www.googleapis.com/drive/v3"
GUPLOAD = "https://www.googleapis.com/upload/drive/v3"
GSCOPE_FULL = "https://www.googleapis.com/auth/drive"
FOLDER_MIME = "application/vnd.google-apps.folder"

DROPBOX_TOKEN = "https://api.dropboxapi.com/oauth2/token"
DAPI = "https://api.dropboxapi.com/2"
DCONTENT = "https://content.dropboxapi.com/2"

SMALL_GRAPH = 4 * 2**20            # bis hier ein einfaches PUT, darueber Upload-Sitzung
GRAPH_CHUNK = 320 * 1024 * 32      # 10 MiB, ein Vielfaches von 320 KiB (verlangt Microsoft)
GOOGLE_CHUNK = 256 * 1024 * 64     # 16 MiB, ein Vielfaches von 256 KiB (verlangt Google)
DROPBOX_SMALL = 140 * 2**20        # files/upload nimmt hoechstens 150 MB
DROPBOX_CHUNK = 32 * 2**20
CHUNK_RETRIES = (5, 20, 60)
TIMEOUT = httpx.Timeout(120.0, connect=20.0)


# Nur fuer Tests: httpx.MockTransport statt Netz.
TRANSPORT: Optional[httpx.BaseTransport] = None


def client(**kw) -> httpx.Client:
    return httpx.Client(timeout=kw.pop("timeout", TIMEOUT), follow_redirects=True, transport=TRANSPORT, **kw)


def _send(method: str, url: str, **kw) -> httpx.Response:
    with client(timeout=kw.pop("timeout", TIMEOUT)) as c:
        return c.request(method, url, **kw)


class CloudError(Exception):
    """Wird in backupjobs zu BackupError - eigene Klasse, damit es hier keinen Kreisimport gibt."""


def _join(*parts: str) -> str:
    return "/".join(p.strip("/") for p in parts if p and p.strip("/"))


def secret_blob(cred: Optional[dict]) -> dict:
    """Das Passwort eines Cloud-Zugangs ist JSON; ein leeres oder kaputtes ist {}."""
    raw = (cred or {}).get("password") or ""
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _err_text(r: httpx.Response) -> str:
    try:
        data = r.json()
    except ValueError:
        return (r.text or "").strip()[:300] or f"HTTP {r.status_code}"
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):                                   # Graph, Google
            return f"{err.get('code') or err.get('status') or r.status_code}: {err.get('message') or ''}".strip()
        if data.get("error_summary"):                               # Dropbox
            return str(data["error_summary"])
        if data.get("error_description"):                           # OAuth
            return str(data["error_description"]).splitlines()[0]
        if err:
            return str(err)
    return f"HTTP {r.status_code}"


def _file_chunks(path: Path, offset: int, length: int, size: int = 1024 * 1024) -> Iterator[bytes]:
    with open(path, "rb") as fh:
        fh.seek(offset)
        left = length
        while left > 0:
            block = fh.read(min(size, left))
            if not block:
                raise CloudError("Datei kürzer als erwartet.")
            left -= len(block)
            yield block


def _read(path: Path, offset: int, length: int) -> bytes:
    with open(path, "rb") as fh:
        fh.seek(offset)
        return fh.read(length)


# =============================================================================
# Gemeinsam: Token, Anfragen mit Wiederholung
# =============================================================================
class Cloud:
    label = "Cloud"

    def __init__(self, target: Any, cred: Optional[dict]) -> None:
        self.t = target
        self.o: Dict[str, Any] = dict(target.options or {})
        self.user = (cred or {}).get("username") or ""
        self.blob = secret_blob(cred)
        self.base = (target.path or "").strip().strip("/")
        self._token: Optional[str] = None
        self._token_until = 0.0
        # Neues Geheimnis (gedrehter Refresh-Token) - der Aufrufer speichert es.
        self.rotated: Optional[dict] = None

    # --- Token -----------------------------------------------------------
    def _fetch_token(self) -> tuple:
        raise NotImplementedError

    def token(self, force: bool = False) -> str:
        if not force and self._token and self._token_until > time.time() + 120:
            return self._token
        if not self.blob:
            raise CloudError(f"{self.label}: Zugang fehlt – Ort mit dem Assistenten neu einrichten.")
        tok, ttl = self._fetch_token()
        self._token, self._token_until = tok, time.time() + int(ttl or 3600)
        return tok

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token()}"}

    def request(self, method: str, url: str, ok=(200, 201, 202, 204), allow=(), auth: bool = True,
                **kw) -> httpx.Response:
        """Anfrage mit neuem Token bei 401 und Warten bei 429/5xx (Retry-After)."""
        headers = dict(kw.pop("headers", None) or {})
        last: Optional[httpx.Response] = None
        for attempt in range(4):
            h = {**(self._headers() if auth else {}), **headers}
            try:
                with client() as c:
                    r = c.request(method, url, headers=h, **kw)
            except httpx.HTTPError as exc:
                if attempt == 3:
                    raise CloudError(f"{self.label}: keine Verbindung ({exc.__class__.__name__}: {exc})") from exc
                time.sleep(CHUNK_RETRIES[min(attempt, 2)])
                continue
            if r.status_code in ok or r.status_code in allow:
                return r
            last = r
            if r.status_code == 401 and auth and attempt == 0:
                self.token(force=True)
                continue
            if r.status_code in (429, 500, 502, 503, 504) and attempt < 3:
                wait = r.headers.get("Retry-After", "")
                time.sleep(min(int(wait), 120) if wait.isdigit() else CHUNK_RETRIES[min(attempt, 2)])
                continue
            break
        raise self.error(last)

    def error(self, r: Optional[httpx.Response], what: str = "") -> CloudError:
        if r is None:
            return CloudError(f"{self.label}: keine Antwort")
        text = _err_text(r)
        hint = ""
        if r.status_code == 403:
            hint = " – keine Berechtigung am Ort. Ort mit dem Assistenten neu einrichten."
        elif r.status_code == 507 or "quota" in text.lower() or "insufficient_space" in text:
            hint = " – der Speicher ist voll."
        return CloudError(f"{self.label}{' ' + what if what else ''}: {text}{hint}")

    # --- Schnittstelle -----------------------------------------------------
    def describe(self, sub: str, name: str) -> str:
        place = self.o.get("label") or self.label
        rest = _join(self.base, sub, name)
        return f"{self.label}: {place}" + (f" › {rest}" if rest else "")

    def put(self, local: Path, sub: str, name: str) -> str:
        raise NotImplementedError

    def get(self, sub: str, name: str, local: Path) -> None:
        raise NotImplementedError

    def delete(self, sub: str, name: str) -> None:
        raise NotImplementedError

    def free(self) -> Optional[int]:
        return None


# =============================================================================
# Microsoft Graph: SharePoint, OneDrive for Business, OneDrive (privat)
# =============================================================================
class GraphDrive(Cloud):
    def __init__(self, target: Any, cred: Optional[dict]) -> None:
        super().__init__(target, cred)
        self.label = LABELS.get(target.kind, "OneDrive")
        self.drive = self.o.get("drive_id") or ""
        self._made: set = set()

    def _fetch_token(self) -> tuple:
        if self.t.kind == "onedrive":
            data = {"grant_type": "refresh_token", "client_id": self.o.get("client_id") or self.user,
                    "refresh_token": self.blob.get("refresh_token", ""), "scope": MSA_SCOPES}
            url = f"{LOGIN}/consumers/oauth2/v2.0/token"
        else:
            data = {"grant_type": "client_credentials", "client_id": self.o.get("client_id") or self.user,
                    "client_secret": self.blob.get("client_secret", ""),
                    "scope": "https://graph.microsoft.com/.default"}
            url = f"{LOGIN}/{self.o.get('tenant_id') or 'organizations'}/oauth2/v2.0/token"
        try:
            r = _send("POST", url, data=data, timeout=30)
        except httpx.HTTPError as exc:
            raise CloudError(f"{self.label}: Microsoft-Anmeldung nicht erreichbar ({exc})") from exc
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or not body.get("access_token"):
            text = _err_text(r)
            if "AADSTS7000222" in text:
                text = "Das Client-Geheimnis ist abgelaufen. Ort mit dem Assistenten neu einrichten."
            elif "AADSTS700016" in text or "AADSTS7000215" in text:
                text = "Die RIMPERIO-App fehlt in Entra oder das Geheimnis passt nicht. Ort neu einrichten. " + text
            elif body.get("error") == "invalid_grant":
                text = "Die Anmeldung am Microsoft-Konto ist abgelaufen oder wurde widerrufen. Ort neu einrichten. " + text
            raise CloudError(f"{self.label}: Anmeldung fehlgeschlagen – {text}")
        if body.get("refresh_token") and body["refresh_token"] != self.blob.get("refresh_token"):
            self.blob = {**self.blob, "refresh_token": body["refresh_token"]}
            self.rotated = dict(self.blob)
        return body["access_token"], body.get("expires_in", 3600)

    def _item(self, path: str) -> str:
        path = path.strip("/")
        if not path:
            return f"{GRAPH}/drives/{self.drive}/root"
        return f"{GRAPH}/drives/{self.drive}/root:/{quote(path, safe='/')}:"

    def mkdirs(self, path: str) -> None:
        cur = ""
        for seg in [s for s in path.strip("/").split("/") if s]:
            nxt = _join(cur, seg)
            if nxt not in self._made:
                r = self.request("GET", self._item(nxt) + "?$select=id,folder", allow=(404,))
                if r.status_code == 404:
                    self.request("POST", self._item(cur) + "/children",
                                 json={"name": seg, "folder": {}, "@microsoft.graph.conflictBehavior": "fail"},
                                 allow=(409,))
                elif "folder" not in (r.json() or {}):
                    raise CloudError(f"{self.label}: „{nxt}“ ist eine Datei, kein Ordner.")
                self._made.add(nxt)
            cur = nxt

    def put(self, local: Path, sub: str, name: str) -> str:
        folder = _join(self.base, sub)
        self.mkdirs(folder)
        full = _join(folder, name)
        size = local.stat().st_size
        if size <= SMALL_GRAPH:
            self.request("PUT", self._item(full) + "/content?@microsoft.graph.conflictBehavior=replace",
                         content=local.read_bytes(), headers={"Content-Type": "application/octet-stream"})
            return self.describe(sub, name)
        r = self.request("POST", self._item(full) + "/createUploadSession",
                         json={"item": {"@microsoft.graph.conflictBehavior": "replace"}})
        url = (r.json() or {}).get("uploadUrl")
        if not url:
            raise CloudError(f"{self.label}: keine Upload-Sitzung erhalten.")
        try:
            off = 0
            while off < size:
                length = min(GRAPH_CHUNK, size - off)
                self._chunk(url, local, off, length, size)
                off += length
        except Exception:
            try:
                _send("DELETE", url, timeout=30)
            except httpx.HTTPError:
                pass
            raise
        return self.describe(sub, name)

    def _chunk(self, url: str, local: Path, off: int, length: int, size: int) -> None:
        # Die Upload-Adresse traegt ihre eigene Berechtigung - kein Token mitschicken.
        for wait in (*CHUNK_RETRIES, None):
            try:
                r = _send("PUT", url, content=_read(local, off, length), timeout=TIMEOUT,
                              headers={"Content-Length": str(length),
                                       "Content-Range": f"bytes {off}-{off + length - 1}/{size}"})
                if r.status_code in (200, 201, 202):
                    return
                if r.status_code in (400, 404, 409, 413, 416) or wait is None:
                    raise self.error(r, "Upload")
            except httpx.HTTPError as exc:
                if wait is None:
                    raise CloudError(f"{self.label}: Upload abgebrochen ({exc})") from exc
            time.sleep(wait)

    def get(self, sub: str, name: str, local: Path) -> None:
        full = _join(self.base, sub, name)
        with client() as c:
            with c.stream("GET", self._item(full) + "/content", headers=self._headers()) as r:
                if r.status_code == 404:
                    raise CloudError(f"{self.label}: {name} liegt nicht (mehr) am Ort.")
                if r.status_code >= 400:
                    r.read()
                    raise self.error(r)
                with open(local, "wb") as out:
                    for block in r.iter_bytes(1024 * 1024):
                        out.write(block)

    def delete(self, sub: str, name: str) -> None:
        self.request("DELETE", self._item(_join(self.base, sub, name)), allow=(404,))

    def free(self) -> Optional[int]:
        r = self.request("GET", f"{GRAPH}/drives/{self.drive}?$select=quota", allow=(403, 404))
        rem = ((r.json() or {}).get("quota") or {}).get("remaining") if r.status_code == 200 else None
        return int(rem) if isinstance(rem, (int, float)) else None


# =============================================================================
# Google Drive: OAuth-Client (Geraetecode) oder Dienstkonto
# =============================================================================
def google_sa_token(sa: dict, scope: str = GSCOPE_FULL) -> tuple:
    """Token fuer ein Dienstkonto (JWT, RS256) - ohne Google-Bibliothek."""
    import jwt
    now = int(time.time())
    uri = sa.get("token_uri") or GOOGLE_TOKEN
    assertion = jwt.encode({"iss": sa.get("client_email"), "scope": scope, "aud": uri, "iat": now,
                            "exp": now + 3600}, sa.get("private_key", ""), algorithm="RS256",
                           headers={"kid": sa.get("private_key_id", "")})
    r = _send("POST", uri, data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                              "assertion": assertion}, timeout=30)
    body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if r.status_code != 200 or not body.get("access_token"):
        raise CloudError(f"Google Drive: Dienstkonto abgelehnt – {_err_text(r)}")
    return body["access_token"], body.get("expires_in", 3600)


def _gq(text: str) -> str:
    return text.replace("\\", "\\\\").replace("'", "\\'")


class GoogleDrive(Cloud):
    label = "Google Drive"

    def __init__(self, target: Any, cred: Optional[dict]) -> None:
        super().__init__(target, cred)
        self.folder = self.o.get("folder_id") or "root"
        self.drive = self.o.get("drive_id") or ""
        self._dirs: Dict[str, str] = {}

    def _fetch_token(self) -> tuple:
        if self.blob.get("service_account"):
            try:
                return google_sa_token(self.blob["service_account"])
            except (ValueError, TypeError) as exc:
                raise CloudError(f"Google Drive: Dienstkonto-Schlüssel unbrauchbar ({exc})") from exc
        try:
            r = _send("POST", GOOGLE_TOKEN, timeout=30, data={
                "grant_type": "refresh_token", "refresh_token": self.blob.get("refresh_token", ""),
                "client_id": self.blob.get("client_id", ""), "client_secret": self.blob.get("client_secret", "")})
        except httpx.HTTPError as exc:
            raise CloudError(f"Google Drive: Anmeldung nicht erreichbar ({exc})") from exc
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or not body.get("access_token"):
            text = _err_text(r)
            if body.get("error") == "invalid_grant":
                text = ("Die Freigabe für RIMPERIO ist abgelaufen oder wurde widerrufen (bei Google-Apps im "
                        "Status „Test“ nach 7 Tagen). App auf „In Produktion“ stellen und Ort neu einrichten. " + text)
            raise CloudError(f"Google Drive: Anmeldung fehlgeschlagen – {text}")
        return body["access_token"], body.get("expires_in", 3600)

    def _list_params(self, q: str) -> dict:
        p = {"q": q, "fields": "files(id,name,size,mimeType)", "pageSize": 100,
             "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if self.drive:
            p.update(corpora="drive", driveId=self.drive)
        return p

    def find(self, parent: str, name: str, folder: Optional[bool] = None) -> List[dict]:
        q = f"'{_gq(parent)}' in parents and name = '{_gq(name)}' and trashed = false"
        if folder is True:
            q += f" and mimeType = '{FOLDER_MIME}'"
        elif folder is False:
            q += f" and mimeType != '{FOLDER_MIME}'"
        r = self.request("GET", f"{GAPI}/files", params=self._list_params(q))
        return (r.json() or {}).get("files") or []

    def mkdir(self, parent: str, name: str) -> str:
        r = self.request("POST", f"{GAPI}/files", params={"supportsAllDrives": "true", "fields": "id"},
                         json={"name": name, "mimeType": FOLDER_MIME, "parents": [parent]})
        return r.json()["id"]

    def _dir(self, sub: str, create: bool) -> Optional[str]:
        cur = self.folder
        path = ""
        for seg in [s for s in sub.strip("/").split("/") if s]:
            path = _join(path, seg)
            if path in self._dirs:
                cur = self._dirs[path]
                continue
            hits = self.find(cur, seg, folder=True)
            if hits:
                cur = hits[0]["id"]
            elif create:
                cur = self.mkdir(cur, seg)
            else:
                return None
            self._dirs[path] = cur
        return cur

    def put(self, local: Path, sub: str, name: str) -> str:
        parent = self._dir(sub, True) or self.folder
        old = [f["id"] for f in self.find(parent, name, folder=False)]
        size = local.stat().st_size
        r = self.request("POST", f"{GUPLOAD}/files",
                         params={"uploadType": "resumable", "supportsAllDrives": "true"},
                         json={"name": name, "parents": [parent]},
                         headers={"X-Upload-Content-Type": "application/octet-stream",
                                  "X-Upload-Content-Length": str(size)})
        url = r.headers.get("Location")
        if not url:
            raise CloudError("Google Drive: keine Upload-Adresse erhalten.")
        off = 0
        if size == 0:
            self.request("PUT", url, content=b"", headers={"Content-Range": "bytes */0"})
        while off < size:
            length = min(GOOGLE_CHUNK, size - off)
            off = self._chunk(url, local, off, length, size)
        for fid in old:                                             # aeltere Datei gleichen Namens
            self._remove(fid)
        return self.describe(sub, name)

    def _chunk(self, url: str, local: Path, off: int, length: int, size: int) -> int:
        for wait in (*CHUNK_RETRIES, None):
            try:
                r = _send("PUT", url, content=_read(local, off, length), timeout=TIMEOUT,
                              headers={**self._headers(), "Content-Length": str(length),
                                       "Content-Range": f"bytes {off}-{off + length - 1}/{size}"})
                if r.status_code in (200, 201):
                    return size
                if r.status_code == 308:
                    rng = r.headers.get("Range", "")              # "bytes=0-1234"
                    return int(rng.rsplit("-", 1)[1]) + 1 if "-" in rng else off
                if r.status_code in (400, 403, 404, 410) or wait is None:
                    raise self.error(r, "Upload")
            except httpx.HTTPError as exc:
                if wait is None:
                    raise CloudError(f"Google Drive: Upload abgebrochen ({exc})") from exc
            time.sleep(wait)
        return off

    def get(self, sub: str, name: str, local: Path) -> None:
        parent = self._dir(sub, False)
        hits = self.find(parent, name, folder=False) if parent else []
        if not hits:
            raise CloudError(f"Google Drive: {name} liegt nicht (mehr) am Ort.")
        with client() as c:
            with c.stream("GET", f"{GAPI}/files/{hits[0]['id']}", headers=self._headers(),
                          params={"alt": "media", "supportsAllDrives": "true"}) as r:
                if r.status_code >= 400:
                    r.read()
                    raise self.error(r)
                with open(local, "wb") as out:
                    for block in r.iter_bytes(1024 * 1024):
                        out.write(block)

    def _remove(self, fid: str) -> None:
        r = self.request("DELETE", f"{GAPI}/files/{fid}", params={"supportsAllDrives": "true"}, allow=(403, 404))
        if r.status_code == 403:                                    # Inhaltsverwalter: nur Papierkorb
            self.request("PATCH", f"{GAPI}/files/{fid}", params={"supportsAllDrives": "true"},
                         json={"trashed": True}, allow=(404,))

    def delete(self, sub: str, name: str) -> None:
        parent = self._dir(sub, False)
        for f in (self.find(parent, name, folder=False) if parent else []):
            self._remove(f["id"])

    def free(self) -> Optional[int]:
        if self.drive:
            return None                                             # geteilte Ablage: Kontingent der Organisation
        r = self.request("GET", f"{GAPI}/about", params={"fields": "storageQuota"}, allow=(403,))
        q = (r.json() or {}).get("storageQuota") or {} if r.status_code == 200 else {}
        if not q.get("limit"):
            return None
        return max(0, int(q["limit"]) - int(q.get("usage") or 0))


# =============================================================================
# Dropbox: App-Key mit PKCE, Refresh-Token
# =============================================================================
def dropbox_arg(data: dict) -> str:
    """Dropbox-API-Arg: JSON, Zeichen ab 0x7F als \\uXXXX (verlangt Dropbox im Header)."""
    return json.dumps(data, ensure_ascii=True)


class Dropbox(Cloud):
    label = "Dropbox"

    def _fetch_token(self) -> tuple:
        data = {"grant_type": "refresh_token", "refresh_token": self.blob.get("refresh_token", ""),
                "client_id": self.blob.get("app_key") or self.o.get("app_key") or ""}
        if self.blob.get("app_secret"):
            data["client_secret"] = self.blob["app_secret"]
        try:
            r = _send("POST", DROPBOX_TOKEN, data=data, timeout=30)
        except httpx.HTTPError as exc:
            raise CloudError(f"Dropbox: Anmeldung nicht erreichbar ({exc})") from exc
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or not body.get("access_token"):
            text = _err_text(r)
            if body.get("error") == "invalid_grant":
                text = "Die Freigabe für RIMPERIO wurde in Dropbox widerrufen. Ort neu einrichten. " + text
            raise CloudError(f"Dropbox: Anmeldung fehlgeschlagen – {text}")
        return body["access_token"], body.get("expires_in", 14400)

    def _headers(self) -> dict:
        h = super()._headers()
        if self.o.get("root_ns"):
            h["Dropbox-API-Path-Root"] = json.dumps({".tag": "root", "root": str(self.o["root_ns"])})
        return h

    def path(self, sub: str, name: str = "") -> str:
        return "/" + _join(self.base, sub, name)

    def rpc(self, endpoint: str, args: Optional[dict] = None, allow=()) -> httpx.Response:
        return self.request("POST", f"{DAPI}/{endpoint}", allow=allow,
                            content=json.dumps(args).encode() if args is not None else b"null",
                            headers={"Content-Type": "application/json"})

    def put(self, local: Path, sub: str, name: str) -> str:
        dest = self.path(sub, name)
        size = local.stat().st_size
        commit = {"path": dest, "mode": "overwrite", "autorename": False, "mute": True}
        octet = {"Content-Type": "application/octet-stream"}
        if size <= DROPBOX_SMALL:
            self.request("POST", f"{DCONTENT}/files/upload", content=local.read_bytes(),
                         headers={**octet, "Dropbox-API-Arg": dropbox_arg(commit)})
            return self.describe(sub, name)
        first = min(DROPBOX_CHUNK, size)
        r = self.request("POST", f"{DCONTENT}/files/upload_session/start", content=_read(local, 0, first),
                         headers={**octet, "Dropbox-API-Arg": dropbox_arg({"close": False})})
        session = r.json()["session_id"]
        off = first
        while off < size:
            length = min(DROPBOX_CHUNK, size - off)
            cursor = {"session_id": session, "offset": off}
            self.request("POST", f"{DCONTENT}/files/upload_session/append_v2", content=_read(local, off, length),
                         headers={**octet, "Dropbox-API-Arg": dropbox_arg({"cursor": cursor, "close": False})})
            off += length
        self.request("POST", f"{DCONTENT}/files/upload_session/finish", content=b"",
                     headers={**octet, "Dropbox-API-Arg": dropbox_arg(
                         {"cursor": {"session_id": session, "offset": size}, "commit": commit})})
        return self.describe(sub, name)

    def get(self, sub: str, name: str, local: Path) -> None:
        with client() as c:
            with c.stream("POST", f"{DCONTENT}/files/download",
                          headers={**self._headers(), "Dropbox-API-Arg": dropbox_arg({"path": self.path(sub, name)})}) as r:
                if r.status_code == 409:
                    r.read()
                    raise CloudError(f"Dropbox: {name} liegt nicht (mehr) am Ort ({_err_text(r)}).")
                if r.status_code >= 400:
                    r.read()
                    raise self.error(r)
                with open(local, "wb") as out:
                    for block in r.iter_bytes(1024 * 1024):
                        out.write(block)

    def delete(self, sub: str, name: str) -> None:
        r = self.rpc("files/delete_v2", {"path": self.path(sub, name)}, allow=(409,))
        if r.status_code == 409 and "not_found" not in _err_text(r):
            raise self.error(r, "Löschen")

    def free(self) -> Optional[int]:
        r = self.rpc("users/get_space_usage", None, allow=(400, 401, 403))
        if r.status_code != 200:
            return None
        data = r.json() or {}
        alloc = data.get("allocation") or {}
        used = alloc.get("used") if alloc.get(".tag") == "team" else data.get("used")
        if not alloc.get("allocated"):
            return None
        return max(0, int(alloc["allocated"]) - int(used or 0))


def make(target: Any, cred: Optional[dict]) -> Cloud:
    if target.kind in ("sharepoint", "onedrive_biz", "onedrive"):
        return GraphDrive(target, cred)
    if target.kind == "gdrive":
        return GoogleDrive(target, cred)
    if target.kind == "dropbox":
        return Dropbox(target, cred)
    raise CloudError(f"Unbekannte Cloud-Art: {target.kind}")
