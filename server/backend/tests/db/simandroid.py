# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.28.19.01.00
# Beschreibung: RIMPERIO - Nachgebautes Android-Gerät und kleine Test-Pakete (.apk)
# ==============================================================================
"""Spricht dieselbe Schnittstelle wie android-agent/ in RIMPERIO-App. Wer dort etwas ändert, zieht es hier nach."""
import hashlib
import io
import struct
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


# --- Test-Paket ---------------------------------------------------------------
def _pool(texts):
    data, offsets = b"", []
    for text in texts:
        offsets.append(len(data))
        raw = text.encode("utf-16-le")
        data += struct.pack("<H", len(text)) + raw + b"\0\0"
    data += b"\0" * (-len(data) % 4)
    start = 28 + 4 * len(texts)
    return struct.pack("<HHIIIIII", 1, 28, start + len(data), len(texts), 0, 0, start, 0) \
        + b"".join(struct.pack("<I", o) for o in offsets) + data


def _element(name, attributes):
    body = struct.pack("<IIHHHHHH", 0xFFFFFFFF, name, 20, 20, len(attributes), 0, 0, 0)
    for key, kind, value in attributes:
        body += struct.pack("<IIIHBBI", 0xFFFFFFFF, key, value if kind == 3 else 0xFFFFFFFF, 8, 0, kind, value)
    return struct.pack("<HHIII", 0x0102, 16, 16 + len(body), 1, 0xFFFFFFFF) + body


_signers = {}


def _certificate(name):
    if name not in _signers:
        key, subject = ec.generate_private_key(ec.SECP256R1()), x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
        now = datetime.now(timezone.utc)
        _signers[name] = x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key()) \
            .serial_number(1).not_valid_before(now).not_valid_after(now + timedelta(days=9999)) \
            .sign(key, hashes.SHA256()).public_bytes(serialization.Encoding.DER)
    return _signers[name]


def apk(package="com.example.lager", version="1.0", code=1, label="Lager", signer="Firma", min_sdk=26):
    """So klein wie möglich, aber echt aufgebaut: Binär-Manifest und Signaturblock (Fassung 2)."""
    texts = ["versionCode", "versionName", "minSdkVersion", "label", "package", "manifest", "uses-sdk", "application",
             package, version, label]
    ids = [0x0101021B, 0x0101021C, 0x0101020C, 0x01010001]
    body = _pool(texts) + struct.pack("<HHI", 0x0180, 8, 8 + 4 * len(ids)) + b"".join(struct.pack("<I", i) for i in ids)
    body += _element(5, [(0, 0x10, code), (1, 3, 9), (4, 3, 8)]) + _element(6, [(2, 0x10, min_sdk)]) + _element(7, [(3, 3, 10)])
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("AndroidManifest.xml", struct.pack("<HHI", 3, 8, 8 + len(body)) + body)
    raw = out.getvalue()

    def sized(value):
        return struct.pack("<I", len(value)) + value

    signed = sized(b"") + sized(sized(_certificate(signer))) + sized(b"")
    value = sized(sized(sized(signed) + sized(b"") + sized(b"")))
    pair = struct.pack("<QI", 4 + len(value), 0x7109871A) + value
    size = len(pair) + 24
    block = struct.pack("<Q", size) + pair + struct.pack("<Q", size) + b"APK Sig Block 42"
    end = raw.rindex(b"PK\x05\x06")
    directory = struct.unpack_from("<I", raw, end + 16)[0]
    tail = bytearray(raw[directory:])
    struct.pack_into("<I", tail, end - directory + 16, directory + len(block))
    return raw[:directory] + block + bytes(tail)


# --- Gerät ----------------------------------------------------------------------
class SimAndroid:
    def __init__(self, http, *, mode="owner", serial=None, os_version="16", model="Pixel 10", **info):
        self.http, self.mode, self.ident = http, mode, uuid.uuid4().hex
        self.serial = serial if serial is not None else ("R" + uuid.uuid4().hex[:10].upper() if mode == "owner" else "")
        self.info = {"manufacturer": "Google", "model": model, "product": "frankel", "os_version": os_version, "sdk": 36,
                     "security_patch": datetime.utcnow().strftime("%Y-%m-01"), "agent_version": "1.0.0", "battery": 80,
                     "storage_total": 128.0, "storage_free": 60.5, "serial": self.serial, "imei": "350000000000001",
                     "security": {"PasscodePresent": True, "PasscodeCompliant": True, "encrypted": True, "rooted": False,
                                  "play_protect": True}, **info}
        self.token, self.policy, self.results, self.seen = "", {}, [], []
        self.fail, self.apps, self.states, self.location = {}, {}, {}, {"lat": 52.5, "lon": 13.4, "accuracy": 12.0}
        self.released, self.family = False, None                    # family: Meldung zur Kindersicherung (ab 1.1.0)
        self.controls, self.done = None, {}                         # Einstellungen des Handys (ab 1.9.0)
        self.saves = None                                           # Kontakte, Kalender ...: ok, grant, off (ab 1.10.0)

    async def post(self, path, body=None, status=200):
        response = await self.http.post(f"/api/mdm/android/{path}", json=body if body is not None else {},
                                        headers={"Authorization": f"Bearer {self.token}"} if self.token else {})
        assert status is None or response.status_code == status, f"{path}: {response.status_code} {response.text[:500]}"
        return response

    async def enroll(self, code, status=200):
        out = (await self.post("enroll", {"code": code, "mode": self.mode, "ident": self.ident, "info": self.info}, status)).json()
        if status == 200:
            self.token = out["token"]
        return out

    def keys(self):
        """Alle Teile des Soll-Zustands, so wie die App sie meldet."""
        policy, out = self.policy, []
        out += [f"restriction:{n}" for n in policy.get("restrictions") or []] + [f"off:{n}" for n in policy.get("off") or []]
        out += [f"wifi:{w['id']}" for w in policy.get("wifi") or []] + [f"ca:{c['id']}" for c in policy.get("ca") or []]
        out += [f"cert:{c['id']}" for c in policy.get("certs") or []]
        out += [f"setting:{s['where']}/{s['name']}" for s in policy.get("settings") or []]
        out += [f"device:{n}" for n in policy.get("device") or {}]
        return out + [k for k in ("passcode", "frp", "dns", "vpn", "proxy", "app_rules", "chrome", "kiosk", "updates", "backup") if k in policy]

    async def checkin(self, *, apps=False):
        body = {"mode": self.mode, "info": self.info, "results": self.results, "app_states": self.states}
        if self.policy:
            body.update(policy=self.policy["token"], applied=self.policy.get("again") or "",
                        report={k: self.fail.get(k, "") for k in self.keys()})
        if apps:
            body["apps"] = [{"package": p, **a} for p, a in self.apps.items()]
        if self.family is not None:
            body["family"] = self.family
        if self.controls is not None:
            self.steer()
            body["controls"] = {**self.controls, "done": self.done}
        if self.saves is not None:
            body["saves"] = self.saves
        self.results = []
        response = await self.post("checkin", body, None)
        if response.status_code == 410:
            self.released = True
            return []
        assert response.status_code == 200, response.text[:500]
        out = response.json()
        if out.get("released"):
            self.released = True
            return []
        fresh = "policy" in out
        if fresh:
            self.policy = out["policy"]
            await self.install()
        done = [c["kind"] for c in out["commands"]]
        for command in out["commands"]:
            self.seen.append(command)
            result = {"uuid": command["uuid"], "error": self.fail.get(command["kind"], "")}
            if command["kind"] == "locate":
                result["result"] = self.location
            elif command["kind"] == "logs":
                result["result"] = {"text": "Zeile 1\nZeile 2"}
            self.results.append(result)
        if fresh or done or "apps" in (out.get("want") or []):
            done += await self.checkin(apps="apps" in (out.get("want") or []) or fresh)
        return done

    def steer(self):
        """Einstellungen umstellen wie Controls.kt: einmal je Stempel, „hold“ jedes Mal."""
        mine, access = self.controls, self.controls["access"]
        steps = (self.policy.get("controls") or {}).get("set") or []
        self.done = {k: v for k, v in self.done.items() if k in {s["key"] for s in steps}}
        for step in steps:
            before = self.done.get(step["key"]) or {}
            if before.get("stamp") == step["stamp"] and not before["error"] and not step["hold"]:
                continue
            error = self.fail.get(f"control:{step['key']}", "")
            for where, name, value in step.get("write") or []:
                need = "write" if where == "system" else "secure"
                error = error or ("" if access[need] or self.mode == "owner" else f"need:{need}")
                if not error:
                    mine["raw"][f"{where}/{name}"] = value
            if "value" in step and not error:
                mine["own"][step["key"]] = step["value"]
            self.done[step["key"]] = {"stamp": step["stamp"], "error": error}

    async def raw(self, method, path, status=200, **more):
        response = await self.http.request(method, f"/api/mdm/android/backup{path}", headers={"Authorization": f"Bearer {self.token}"}, **more)
        assert status is None or response.status_code == status, f"{path}: {response.status_code} {response.text[:500]}"
        return response

    async def save(self, package, apks, *, data=None, mark="m1", version="1.0", code="1", permissions=(), status=200):
        """Eine App sichern, wie Backup.kt es tut. Rückgabe: Zahl der hochgeladenen Dateien."""
        def part(content):
            return {"size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
        body = {"package": package, "name": package.split(".")[-1], "version": version, "version_code": code, "mark": mark,
                "permissions": list(permissions), "apks": [{"name": n, **part(c)} for n, c in apks.items()],
                "data": {**part(data), "count": 2, "roots": [f"Android/media/{package}"]} if data else None}
        out = (await self.raw("POST", "", status, json=body)).json()
        if status != 200:
            return out
        known = {part(c)["sha256"]: c for c in [*apks.values(), *([data] if data else [])]}
        for sha256 in out["missing"]:
            await self.raw("PUT", f"/files/{sha256}", content=known[sha256])
        await self.raw("POST", f"/{out['id']}/done")
        return len(out["missing"])

    async def call(self, method, path, status=200, **more):
        response = await self.http.request(method, f"/api/mdm/android/{path}", headers={"Authorization": f"Bearer {self.token}"}, **more)
        assert status is None or response.status_code == status, f"{path}: {response.status_code} {response.text[:500]}"
        return response

    async def keep(self, kind, content, *, count=1, note="", status=200):
        """Kontakte, Kalender ... sichern, wie Records.kt es tut. Rückgabe: Musste der Stand hochgeladen werden?"""
        body = {"kind": kind, "size": len(content), "sha256": hashlib.sha256(content).hexdigest(), "count": count, "note": note}
        out = (await self.call("POST", "data", status, json=body)).json()
        if status == 200 and out["missing"]:
            await self.call("PUT", f"data/{out['id']}/content", content=content)
        return out["missing"] if status == 200 else out

    async def install(self):
        self.states = {}
        for app in self.policy.get("apps") or []:
            name = app["package"]
            if app["intent"] == "remove":
                self.apps.pop(name, None)
                self.states[name] = {"state": "missing"}
            elif app["kind"] == "enterprise":
                if self.apps.get(name, {}).get("version_code") != str(app["version_code"]):
                    response = await self.http.get(app["url"], headers={"Authorization": f"Bearer {self.token}"})
                    assert response.status_code == 200, response.text[:300]
                    assert hashlib.sha256(response.content).hexdigest() == app["sha256"]
                    self.apps[name] = {"name": app["name"], "version": app["version"], "version_code": str(app["version_code"]),
                                       "managed": True}
                self.apps[name]["config"] = app.get("config")
                self.states[name] = {"state": "installed", "version": app["version"], "version_code": str(app["version_code"])}
            else:
                self.states[name] = {"state": "installed" if name in self.apps else "prompting"}
