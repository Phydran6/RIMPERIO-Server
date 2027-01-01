# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2027.01.01.20.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Releases mit dem Passkey freigeben: Passkey anlegen,
#               Release pruefen und Manifest bauen, Freigabe an den Host geben
# ==============================================================================
"""
Die Freigabe ist eine Unterschrift: Der Passkey unterschreibt die Pruefsumme des
Manifests (Commit, Quellbaum, Pruefsummen der Dateien). Ob sie gilt, entscheidet
nicht dieses Backend, sondern der Host (agent/internal/hostd/passkey.go) - mit
Passkeys, die nur root auf der Konsole eintragen kann (rimperio-trust.sh passkey).

Der Passkey dafuer ist ein eigener, nicht der fuer die Anmeldung: andere Kennung,
immer mit Pruefung der Person. So kann eine Anmeldung nie als Freigabe gelten.
"""

import base64
import hashlib
import json
import re
import secrets
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit

import httpx

from . import hostd, provenance, releasetrust, updater
from .config import settings

TTL = 600
API = "https://api.github.com"
CHALLENGE_PREFIX = b"rimperio-release-approval-1\n"      # wie in passkey.go
AGENT_FILES = ("rimperio-agent.exe", "rimperio-tray.exe", "rimperio-agent.msi",
               *(f"rimperio-agent-linux-{a}" for a in releasetrust.LINUX))
REPO_FILES = ("agent/installer/linux/install-agent.sh", "agent/installer/windows/install-agent.ps1",
              "server/dbserver/rimperio-db.sh")
TAGS = {"rimperio-server": re.compile(r"v(\d{1,3}\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?)"),
        "rimperio-mdm": re.compile(r"mdm-v(\d+\.\d+\.\d+)")}
# Stellen, an denen eine Aenderung viel anrichten kann (wie in rimperio-sign.sh)
SENSITIVE = re.compile(
    r"^(\.github/|scripts/|install\.sh|docker-compose|server/backend/scripts/|server/cluster/|agent/hostd/|"
    r"agent/internal/hostd/|agent/installer/)|requirements[^/]*\.txt$|package-lock\.json|go\.(mod|sum)$|vuln|advisor|"
    r"selfupdate|agentupdate|releasetrust|releaseapprove|provenance|updater|auth|tenancy|passkey|\.gradle|Dockerfile", re.I)
_open: Dict[str, Dict[str, Any]] = {}
_mdm_cache: Dict[str, Any] = {"at": 0.0, "value": None}


class ApproveError(releasetrust.TrustError):
    """Klartext fuer die Oberflaeche (HTTP 409)."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _remember(**value: Any) -> str:
    now = time.time()
    for key in [k for k, v in _open.items() if v["until"] < now]:
        _open.pop(key, None)
    handle = secrets.token_urlsafe(24)
    _open[handle] = {**value, "until": now + TTL}
    return handle


def _take(handle: str, kind: str, user: str) -> Dict[str, Any]:
    entry = _open.pop(handle, None)
    if not entry or entry["until"] < time.time() or entry["kind"] != kind or entry["user"] != user:
        raise ApproveError("Die Anfrage ist abgelaufen – bitte noch einmal.")
    return entry


def challenge(manifest: str) -> bytes:
    return hashlib.sha256(CHALLENGE_PREFIX + manifest.encode("utf-8")).digest()


# -----------------------------------------------------------------------------
# Passkey anlegen
# -----------------------------------------------------------------------------
def _single_node() -> None:
    from . import cluster
    if cluster.ENABLED:
        raise ApproveError("Im Cluster gilt die Freigabe mit Passkey noch nicht – dort bitte am PC unterschreiben (rimperio-sign.sh).")


def register_options(user: str, origin: str, rp_id: str) -> Dict[str, Any]:
    from webauthn import generate_registration_options, options_to_json
    from webauthn.helpers.cose import COSEAlgorithmIdentifier
    from webauthn.helpers.structs import (AuthenticatorSelectionCriteria, ResidentKeyRequirement,
                                          UserVerificationRequirement)
    _single_node()
    if urlsplit(origin).scheme != "https" or not rp_id or re.fullmatch(r"[0-9.]+|.*:.*", rp_id):
        raise ApproveError("Passkeys brauchen https:// und einen Namen, keine IP-Adresse. Öffne RIMPERIO über seine Domäne.")
    options = generate_registration_options(
        rp_id=rp_id, rp_name="RIMPERIO Release-Freigabe",
        # Eigene, zufaellige Kennung: Mit der des Benutzers wuerde der Tresor
        # den Passkey fuer die Anmeldung ueberschreiben.
        user_id=secrets.token_bytes(32), user_name="Release-Freigabe", user_display_name="Release-Freigabe",
        supported_pub_key_algs=[COSEAlgorithmIdentifier.ECDSA_SHA_256],
        # Nicht bei der Anmeldung anbieten.
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.DISCOURAGED, user_verification=UserVerificationRequirement.REQUIRED))
    handle = _remember(kind="register", user=user, challenge=options.challenge, origin=origin, rp=rp_id)
    return {"handle": handle, "options": json.loads(options_to_json(options))}


def register_finish(user: str, handle: str, credential: dict) -> Dict[str, Any]:
    """Der oeffentliche Teil als eine Zeile fuer die Konsole. Gespeichert wird hier nichts."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from webauthn import verify_registration_response
    from webauthn.helpers import decode_credential_public_key
    entry = _take(handle, "register", user)
    try:
        done = verify_registration_response(credential=json.dumps(credential), expected_challenge=entry["challenge"],
                                            expected_origin=entry["origin"], expected_rp_id=entry["rp"],
                                            require_user_verification=True)
        key = decode_credential_public_key(done.credential_public_key)
        public = ec.EllipticCurvePublicNumbers(int.from_bytes(key.x, "big"), int.from_bytes(key.y, "big"),
                                               ec.SECP256R1()).public_key()
    except Exception as exc:
        raise ApproveError(f"Der Passkey passt nicht: {exc}") from exc
    spki = public.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    code = _b64(json.dumps({"id": _b64(done.credential_id), "key": _b64(spki), "rp": entry["rp"],
                            "origin": entry["origin"], "name": user}, separators=(",", ":")).encode())
    from . import hostexec
    script = f"{hostexec.host_paths()['install_dir']}/server/backend/scripts/rimperio-trust.sh"
    return {"fingerprint": "SHA256:" + base64.b64encode(hashlib.sha256(spki).digest()).rstrip(b"=").decode(),
            "command": f"sudo bash {script} passkey {code}"}


# -----------------------------------------------------------------------------
# Was wartet?
# -----------------------------------------------------------------------------
async def _releases_mdm() -> List[dict]:
    from .mdm import agentapk
    if _mdm_cache["value"] is None or time.monotonic() - _mdm_cache["at"] > 600:
        async with httpx.AsyncClient(timeout=20, headers=updater._github_headers()) as client:
            answer = await client.get(f"{API}/repos/{agentapk.REPO}/releases", params={"per_page": 50})
            answer.raise_for_status()
            _mdm_cache.update(at=time.monotonic(), value=answer.json())
    return _mdm_cache["value"]


async def pending() -> Dict[str, Optional[str]]:
    """{server, mdm}: Tag des neuesten Releases ohne Freigabe - oder None."""
    st = await releasetrust.state()
    out: Dict[str, Optional[str]] = {"server": None, "mdm": None}
    if not st["enforced"] or not st["passkeys"]:
        return out
    out["server"] = await updater.unsigned_release()
    try:
        releases = await _releases_mdm()
    except (httpx.HTTPError, ValueError):
        return out
    found = [(tuple(map(int, m[1].split("."))), m[1], r) for r in releases if not r.get("draft") and not r.get("prerelease")
             and (m := TAGS["rimperio-mdm"].fullmatch(str(r.get("tag_name") or "")))]
    if found:
        _, version, newest = max(found, key=lambda f: f[0])
        if not releasetrust.accepted(st, "rimperio-mdm", version, newest.get("assets")):
            out["mdm"] = f"mdm-v{version}"
    return out


# -----------------------------------------------------------------------------
# Release pruefen und Manifest bauen
# -----------------------------------------------------------------------------
async def _json(client: httpx.AsyncClient, path: str, missing: Any = None) -> Any:
    answer = await client.get(f"{API}/repos/{path}")
    if answer.status_code in (403, 429):
        raise ApproveError("GitHub beantwortet gerade keine Anfragen mehr (Limit). In einer Stunde noch einmal.")
    if answer.status_code == 404 and missing is not None:
        return missing
    if answer.status_code == 404:
        raise ApproveError("Das Release ist auf GitHub nicht vollständig. Wird es noch gebaut? In ein paar Minuten noch einmal.")
    answer.raise_for_status()
    return answer.json()


async def _file(client: httpx.AsyncClient, repo: str, commit: str, path: str) -> bytes:
    answer = await client.get(f"{API}/repos/{repo}/contents/{path}", params={"ref": commit},
                              headers={"Accept": "application/vnd.github.raw+json"})
    answer.raise_for_status()
    return answer.content


async def _proven(client: httpx.AsyncClient, repo: str, names: List[str], release: dict, **want: Any) -> Dict[str, str]:
    """Pruefsummen der Anhaenge, jede mit gueltigem Herkunftsnachweis."""
    assets = {str(a.get("name")): str(a.get("digest") or "").removeprefix("sha256:") for a in release.get("assets") or []}
    proven: Dict[str, str] = {}
    for name in names:
        digest = assets.get(name, "")
        if not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ApproveError(f"{name} fehlt noch im Release. Wird es noch gebaut? In ein paar Minuten noch einmal.")
        if proven.get(name) == digest:                       # ein Nachweis deckt oft mehrere Dateien ab
            continue
        reason = "keiner vorhanden"
        for item in (await _json(client, f"{repo}/attestations/sha256:{digest}", missing={})).get("attestations") or []:
            try:
                found = provenance.verify(item.get("bundle") or {}, repo=repo, **want)
            except provenance.ProvenanceError as exc:
                reason = str(exc)
                continue
            if found.get(name) == digest:
                proven.update(found)
                break
        else:
            raise ApproveError(f"{name}: kein gültiger Herkunftsnachweis ({reason}). Nicht freigeben, sondern das Release "
                               "und das GitHub-Konto ansehen.")
    return {n: assets[n] for n in names}


async def prepare(user: str, tag: str) -> Dict[str, Any]:
    """Prueft ein Release und liefert Aenderungen, Manifest und die Aufgabe fuer den Passkey."""
    from .mdm import agentapk
    _single_node()
    product = next((p for p, rx in TAGS.items() if rx.fullmatch(tag)), None)
    if not product:
        raise ApproveError("Dieses Release lässt sich nicht freigeben.")
    version = TAGS[product].fullmatch(tag)[1]
    st = await releasetrust.state()
    if not st["passkeys"]:
        raise ApproveError("Auf dem Server ist noch kein Passkey für Freigaben hinterlegt.")
    server = product == "rimperio-server"
    repo = releasetrust.REPO_SLUG if server else agentapk.REPO
    try:
        async with httpx.AsyncClient(timeout=30, headers=updater._github_headers()) as client:
            target = (await _json(client, f"{repo}/git/ref/tags/{tag}"))["object"]
            if target["type"] == "tag":
                target = (await _json(client, f"{repo}/git/tags/{target['sha']}"))["object"]
            commit = target["sha"]
            if target["type"] != "commit" or not re.fullmatch(r"[0-9a-f]{40}", commit):
                raise ApproveError(f"{tag} zeigt auf keinen Commit.")
            tree = (await _json(client, f"{repo}/git/commits/{commit}"))["tree"]["sha"]
            source = (await _file(client, repo, commit, "VERSION" if server else "android-agent/agent.properties")).decode()
            inside = source.strip() if server else "".join(re.findall(r"^version=(.*)$", source, re.M)).strip()
            if inside != version:
                raise ApproveError(f"{tag}, aber im Code steht Version {inside[:40]}. Nicht freigeben.")
            main = await _json(client, f"{repo}/compare/{commit}...main?per_page=1")
            if main.get("status") not in ("ahead", "identical"):
                raise ApproveError(f"{tag} liegt nicht auf main. Nicht freigeben, sondern nachsehen, woher es kommt.")
            release = await _json(client, f"{repo}/releases/tags/{tag}")
            names = list(AGENT_FILES) if server else [f"rimperio-mdm-{version}.apk"]
            files = await _proven(client, repo, names, release, commit=commit,
                                  workflow="agent-release.yml" if server else "ci.yml",
                                  refs=[f"refs/tags/{tag}"] if server else [f"refs/tags/{tag}", "refs/heads/main"])
            if server:
                for path in REPO_FILES:
                    files[path.rsplit("/", 1)[1]] = provenance.sha256(await _file(client, repo, commit, path))
            base = await _base(st, product, version, commit)
            changes = await _changes(client, repo, base, commit)
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise ApproveError(f"GitHub ist nicht erreichbar oder antwortet anders als erwartet ({type(exc).__name__}).") from exc
    manifest = "\n".join(["rimperio-release 1", f"product {product}", f"version {version}", f"commit {commit}",
                          f"tree {tree}", *(f"file {digest} {name}" for name, digest in files.items())]) + "\n"
    handle = _remember(kind="approve", user=user, manifest=manifest, product=product, version=version, tag=tag)
    keys = st["passkeys"]
    return {"handle": handle, "tag": tag, "product": product, "version": version, "commit": commit, "manifest": manifest,
            "url": release.get("html_url"), "notes": str(release.get("body") or "").strip()[:4000],
            "installed": server and version == settings.app_version,
            "changes": changes, "files": len(files), "origins": sorted({k["origin"] for k in keys}),
            "options": {"challenge": _b64(challenge(manifest)), "rpId": keys[0]["rp"], "timeout": 300000,
                        "userVerification": "required",
                        "allowCredentials": [{"type": "public-key", "id": k["id"]} for k in keys if k["rp"] == keys[0]["rp"]]}}


async def _base(st: Dict[str, Any], product: str, version: str, commit: str) -> Optional[str]:
    """Womit vergleichen: der installierte Stand bzw. die letzte freigegebene Fassung der App."""
    if product == "rimperio-server":
        local = await updater.local_state()
        installed = str(local.get("commit") or "").strip()
        if version == settings.app_version and installed and installed != commit:
            raise ApproveError(f"Installiert ist der Commit {installed[:7]}, das Release v{version} ist aber {commit[:7]}. "
                               "Bitte zuerst das Release einspielen (Kanal „Stabil“).")
        return installed or None
    done = [(tuple(map(int, v.split("."))), m.get("commit")) for (p, v), m in st["approved"].items()
            if p == product and re.fullmatch(r"\d+\.\d+\.\d+", v)]
    return max(done)[1] if done else None


async def _changes(client: httpx.AsyncClient, repo: str, base: Optional[str], commit: str) -> Dict[str, Any]:
    if not base or not re.fullmatch(r"[0-9a-f]{40}", base):
        return {"known": False, "url": f"https://github.com/{repo}/tree/{commit}", "commits": [], "sensitive": [], "total": 0}
    data = await _json(client, f"{repo}/compare/{base}...{commit}?per_page=100")
    files = data.get("files") or []
    return {"known": True, "url": f"https://github.com/{repo}/compare/{base}...{commit}",
            "total": int(data.get("total_commits") or 0), "files": len(files), "files_cut": len(files) >= 300,
            "commits_cut": int(data.get("total_commits") or 0) > len(data.get("commits") or []),
            "commits": [{"sha": c["sha"][:7], "title": c["commit"]["message"].split("\n")[0][:160],
                         "author": str((c["commit"].get("author") or {}).get("name") or "")[:60]}
                        for c in reversed(data.get("commits") or []) if len(c.get("parents") or []) < 2],
            "sensitive": [f["filename"] for f in files if SENSITIVE.search(f["filename"]) and not f["filename"].endswith(".md")][:60]}


# -----------------------------------------------------------------------------
# Freigeben
# -----------------------------------------------------------------------------
async def approve(user: str, handle: str, credential: dict) -> Dict[str, Any]:
    entry = _take(handle, "approve", user)
    answer = credential.get("response") or {}
    try:
        await hostd.call("release.approve", timeout=30.0, manifest=entry["manifest"], id=str(credential.get("id") or ""),
                         client_data=str(answer.get("clientDataJSON") or ""),
                         authenticator_data=str(answer.get("authenticatorData") or ""),
                         signature=str(answer.get("signature") or ""))
    except hostd.HostdError as exc:
        raise ApproveError(f"Der Server hat die Freigabe nicht angenommen: {exc}") from exc
    releasetrust.forget()
    out = {"product": entry["product"], "version": entry["version"], "tag": entry["tag"], "started": False, "error": ""}
    if entry["product"] == "rimperio-server" and updater.is_newer(entry["tag"], settings.app_version):
        run = await updater.start_run("apply", database_backup=True, ref=entry["tag"])
        out.update(started=bool(run.get("started")), error=str(run.get("error") or ""))
    return out
