# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Changelog:   docs/changelog/backend.md
# Version:     2026.12.25.08.00.00
# Beschreibung: RIMPERIO - simuliertes iPhone und simulierter Apple-Push-Dienst für Tests
# ==============================================================================
"""
``SimPhone`` verhält sich wie ein iPhone: Es öffnet das Registrierungsprofil,
holt sich per SCEP ein Zertifikat, unterschreibt jede Nachricht und führt
Befehle aus. ``SimApns`` nimmt Pushs an wie Apple - HTTP/2 mit Client-Zertifikat.
"""
import asyncio
import base64
import hashlib
import json
import os
import plistlib
import secrets
import ssl
import uuid
from datetime import datetime, timedelta, timezone

import h2.config
import h2.connection
import h2.events
from asn1crypto import algos, cms
from asn1crypto import x509 as asn1_x509
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.x509.oid import AttributeOID, NameOID, ObjectIdentifier

from app.mdm import pki, scep

DAY = timedelta(days=1)


def make_cert(subject, issuer=None, issuer_key=None, key=None, ca=False, extra=()):
    key = key or rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    builder = (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer or subject)
               .public_key(key.public_key()).serial_number(x509.random_serial_number())
               .not_valid_before(now - DAY).not_valid_after(now + 300 * DAY)
               .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    for value, critical in extra:
        builder = builder.add_extension(value, critical=critical)
    return builder.sign(issuer_key or key, hashes.SHA256()), key


def name(common, uid=""):
    parts = [x509.NameAttribute(NameOID.COMMON_NAME, common)]
    if uid:
        parts.append(x509.NameAttribute(ObjectIdentifier("0.9.2342.19200300.100.1.1"), uid))
    return x509.Name(parts)


class SimApns:
    """Apples Push-Dienst: merkt sich jeden Push."""
    TOPIC = "com.apple.mgmt.External.00000000-1111-2222-3333-444444444444"

    def __init__(self, folder):
        self.folder, self.pushes, self.gone = folder, [], set()
        self.ca, self.ca_key = make_cert(name("Test-CA"), ca=True)

    def push_pem(self, csr_pem, topic=TOPIC):
        """Das Zertifikat, das identity.apple.com zu einer Anfrage ausgäbe."""
        csr = x509.load_pem_x509_csr(csr_pem.encode())
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name(f"APSP:{topic[-36:]}", uid=topic)).issuer_name(self.ca.subject)
                .public_key(csr.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - DAY).not_valid_after(now + 365 * DAY).sign(self.ca_key, hashes.SHA256()))
        return pki.pem(cert)

    async def start(self):
        cert, key = make_cert(name("localhost"), self.ca.subject, self.ca_key,
                              extra=[(x509.SubjectAlternativeName([x509.DNSName("localhost")]), False)])
        self.ca_path = os.path.join(self.folder, "apns-ca.pem")
        path = os.path.join(self.folder, "apns.pem")
        with open(self.ca_path, "w") as handle:
            handle.write(pki.pem(self.ca))
        with open(path, "w") as handle:
            handle.write(pki.pem(cert) + pki.key_pem(key))
        context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH, cafile=self.ca_path)
        context.verify_mode = ssl.CERT_REQUIRED
        context.load_cert_chain(path)
        context.set_alpn_protocols(["h2"])
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0, ssl=context)
        self.port = self.server.sockets[0].getsockname()[1]
        return f"https://localhost:{self.port}"

    async def stop(self):
        self.server.close()

    async def _serve(self, reader, writer):
        conn = h2.connection.H2Connection(h2.config.H2Configuration(client_side=False))
        conn.initiate_connection()
        writer.write(conn.data_to_send())
        streams = {}
        try:
            while data := await reader.read(65535):
                for event in conn.receive_data(data):
                    if isinstance(event, h2.events.RequestReceived):
                        streams[event.stream_id] = [{(k if isinstance(k, str) else k.decode()):
                                                     (v if isinstance(v, str) else v.decode())
                                                     for k, v in event.headers}, b""]
                    elif isinstance(event, h2.events.DataReceived):
                        streams[event.stream_id][1] += event.data
                        conn.acknowledge_received_data(event.flow_controlled_length, event.stream_id)
                    elif isinstance(event, h2.events.StreamEnded):
                        headers, body = streams.pop(event.stream_id)
                        self._answer(conn, event.stream_id, headers, body)
                writer.write(conn.data_to_send())
                await writer.drain()
        except (ConnectionError, asyncio.CancelledError):
            pass
        finally:
            writer.close()

    def _answer(self, conn, stream, headers, body):
        token = headers[":path"].rsplit("/", 1)[-1]
        status, reason = "200", ""
        if token == "0" * 64:
            status, reason = "400", "BadDeviceToken"
        elif token in self.gone:
            status, reason = "410", "Unregistered"
        else:
            self.pushes.append((token, headers, json.loads(body)))
        conn.send_headers(stream, [(":status", status)], end_stream=not reason)
        if reason:
            conn.send_data(stream, json.dumps({"reason": reason}).encode(), end_stream=True)


class SimPhone:
    def __init__(self, client, *, serial="C39SIM000001", product="iPhone17,1", version="26.1", supervised=False):
        self.client, self.serial, self.product, self.version = client, serial, product, version
        self.udid = str(uuid.UUID(bytes=hashlib.md5(serial.encode()).digest())).upper()
        self.supervised, self.lost, self.passcode = supervised, False, True
        self.token, self.magic = secrets.token_bytes(32), str(uuid.uuid4()).upper()
        self.profiles, self.apps, self.settings, self.log = {}, {}, {}, []
        self.declarations, self.states, self.reject, self.locked = {}, {}, {}, False
        self.managed, self.erased, self.token_ddm = False, False, ""
        self.enrollment_id = ""

    # --- Registrierung ------------------------------------------------------
    def open_profile(self, raw):
        """Signiertes Profil öffnen, wie es Einstellungen tut."""
        content, self.signer, _ = pki.open_signed(raw)
        return plistlib.loads(content)

    async def enroll(self, raw, **authenticate):
        self.profile = self.open_profile(raw)
        parts = {p["PayloadType"]: p for p in self.profile["PayloadContent"]}
        self.mdm = parts["com.apple.mdm"]
        await self.scep(parts["com.apple.security.scep"]["PayloadContent"])
        response = await self.checkin("Authenticate", Topic=self.mdm["Topic"], **authenticate)
        assert response.status_code == 200, (response.status_code, response.content)
        response = await self.send_token()
        assert response.status_code == 200, (response.status_code, response.content)
        self.managed = True

    async def send_token(self, **more):
        return await self.checkin("TokenUpdate", Topic=self.mdm["Topic"], Token=self.token, PushMagic=self.magic,
                                  UnlockToken=b"unlock", AwaitingConfiguration=False, **more)

    async def scep(self, payload):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=payload["Keysize"])
        csr = (x509.CertificateSigningRequestBuilder().subject_name(name("sim"))
               .add_attribute(AttributeOID.CHALLENGE_PASSWORD, payload["Challenge"].encode())
               .sign(self.key, hashes.SHA256()))
        ca_raw = (await self.client.get(payload["URL"], params={"operation": "GetCACert"})).content
        ca = x509.load_der_x509_certificate(ca_raw)
        interim, _ = make_cert(name("sim"), key=self.key)
        content = scep._envelope(csr.public_bytes(serialization.Encoding.DER), ca, "aes256_cbc")
        message = self._signed(content, interim, [
            scep._attr("scep_transaction_id", secrets.token_hex(8)), scep._attr("scep_message_type", scep.PKCS_REQ),
            scep._attr("scep_sender_nonce", os.urandom(16))], detached=False)
        response = await self.client.post(payload["URL"], params={"operation": "PKIOperation"}, content=message)
        assert response.status_code == 200, (response.status_code, response.content)
        inner, _, _ = pki.open_signed(response.content)
        if not inner:
            raise PermissionError("SCEP abgelehnt")
        plain, _ = scep._decrypt(cms.ContentInfo.load(inner)["content"], interim, self.key)
        found = cms.ContentInfo.load(plain)["content"]["certificates"][0].chosen.dump()
        self.cert = x509.load_der_x509_certificate(found)

    def _signed(self, content, cert, attrs=(), detached=True):
        attributes = cms.CMSAttributes([scep._attr("content_type", "data"),
                                        scep._attr("message_digest", hashlib.sha256(content).digest()), *attrs])
        signature = self.key.sign(b"\x31" + attributes.dump()[1:], padding.PKCS1v15(), hashes.SHA256())
        asn1 = asn1_x509.Certificate.load(pki.der(cert))
        digest = algos.DigestAlgorithm({"algorithm": "sha256"})
        signer = cms.SignerInfo({
            "version": "v1", "sid": cms.SignerIdentifier({"issuer_and_serial_number": cms.IssuerAndSerialNumber({
                "issuer": asn1.issuer, "serial_number": asn1.serial_number})}),
            "digest_algorithm": digest, "signed_attrs": attributes,
            "signature_algorithm": algos.SignedDigestAlgorithm({"algorithm": "rsassa_pkcs1v15"}), "signature": signature})
        encap = {"content_type": "data"} if detached else {"content_type": "data", "content": content}
        return cms.ContentInfo({"content_type": "signed_data", "content": cms.SignedData({
            "version": "v1", "digest_algorithms": [digest], "encap_content_info": encap,
            "certificates": [asn1], "signer_infos": [signer]})}).dump()

    # --- Gespräch mit dem Server --------------------------------------------
    def _who(self):
        return {"EnrollmentID": self.enrollment_id} if self.enrollment_id else {"UDID": self.udid}

    async def _put(self, url, message):
        raw = plistlib.dumps({k: v for k, v in {**self._who(), **message}.items() if v is not None})
        header = base64.b64encode(self._signed(raw, self.cert)).decode()
        return await self.client.put(url, content=raw, headers={"Mdm-Signature": header})

    async def checkin(self, kind, **values):
        if kind == "Authenticate":
            values = {"OSVersion": self.version, "BuildVersion": "23B85", "ProductName": self.product,
                      "DeviceName": "Simuliertes iPhone", "Model": "MG7K4ZD", "ModelName": "iPhone",
                      **({} if self.enrollment_id else {"SerialNumber": self.serial, "IMEI": "35 000000 000000 0"}), **values}
        return await self._put(self.mdm["CheckInURL"], {"MessageType": kind, **values})

    async def poll(self, limit=60):
        """Nach Befehlen fragen, bis nichts mehr kommt. Gibt die Arten der Befehle zurück."""
        done, message = [], {"Status": "Idle"}
        for _ in range(limit):
            response = await self._put(self.mdm["ServerURL"], message)
            if response.status_code == 403:
                self.managed = False
                return done
            assert response.status_code == 200, (response.status_code, response.content)
            if not response.content:
                return done
            order = plistlib.loads(response.content)
            command = order["Command"]
            kind = command["RequestType"]
            done.append(kind)
            self.log.append(command)
            message = {"CommandUUID": order["CommandUUID"], **await self.execute(kind, command)}
            if self.erased or not self.managed:
                await self._put(self.mdm["ServerURL"], message)
                return done
        raise AssertionError(f"Der Server hört nicht auf: {done[-12:]}")

    def ok(self, **values):
        return {"Status": "Acknowledged", **values}

    async def execute(self, kind, command):
        if self.locked and kind in ("InstallProfile", "InstallApplication", "RemoveProfile"):
            return {"Status": "NotNow"}
        if kind in self.reject:
            return {"Status": "Error", "ErrorChain": [{"ErrorCode": 4001, "ErrorDomain": "Sim",
                                                       "LocalizedDescription": self.reject[kind]}]}
        handler = getattr(self, f"do_{kind}", None)
        return await handler(command) if handler else self.ok()

    async def do_DeviceInformation(self, command):
        facts = {"UDID": self.udid, "DeviceName": "Simuliertes iPhone", "OSVersion": self.version, "BuildVersion": "23B85",
                 "ModelName": "iPhone", "Model": "MG7K4ZD", "ProductName": self.product, "SerialNumber": self.serial,
                 "DeviceCapacity": 256.0, "AvailableDeviceCapacity": 101.5, "BatteryLevel": 0.81,
                 "IsSupervised": self.supervised, "IsMDMLostModeEnabled": self.lost, "IsActivationLockEnabled": False,
                 "WiFiMAC": "aa:bb:cc:dd:ee:ff", "IsMultiUser": False, "TimeZone": "Europe/Berlin"}
        return self.ok(QueryResponses={k: v for k, v in facts.items() if k in command["Queries"]})

    async def do_SecurityInfo(self, command):
        return self.ok(SecurityInfo={
            "HardwareEncryptionCaps": 3, "PasscodePresent": self.passcode, "PasscodeCompliant": self.passcode,
            "PasscodeCompliantWithProfiles": self.passcode, "PasscodeLockGracePeriod": 0,
            "ManagementStatus": {"EnrolledViaDEP": self.supervised, "IsUserEnrollment": False}})

    async def do_ProfileList(self, command):
        return self.ok(ProfileList=[{"PayloadIdentifier": i, "PayloadUUID": p["PayloadUUID"], "IsManaged": True,
                                     "PayloadDisplayName": p.get("PayloadDisplayName", ""), "PayloadVersion": 1,
                                     "PayloadContent": []} for i, p in self.profiles.items()])

    async def do_InstallProfile(self, command):
        profile = self.open_profile(command["Payload"])
        if profile["PayloadIdentifier"] == self.profile["PayloadIdentifier"]:
            await self._renew(profile)
            return self.ok()
        self.profiles[profile["PayloadIdentifier"]] = profile
        return self.ok()

    async def _renew(self, profile):
        """Registrierung erneuern: neues Zertifikat, sonst darf sich nichts ändern - iOS lehnt es sonst ab."""
        parts = {p["PayloadType"]: p for p in profile["PayloadContent"]}
        for key in ("Topic", "ServerURL", "CheckInURL", "EnrollmentMode", "AssignedManagedAppleID"):
            assert parts["com.apple.mdm"].get(key) == self.mdm.get(key), key
        await self.scep(parts["com.apple.security.scep"]["PayloadContent"])
        self.renewed = True

    async def do_RemoveProfile(self, command):
        if command["Identifier"] == self.profile["PayloadIdentifier"]:
            self.managed = False
            return self.ok()
        if self.profiles.pop(command["Identifier"], None) is None:
            return {"Status": "Error", "ErrorChain": [{"ErrorCode": 12075, "ErrorDomain": "MCMDMErrorDomain",
                                                       "LocalizedDescription": "The profile is not installed."}]}
        return self.ok()

    async def do_InstalledApplicationList(self, command):
        return self.ok(InstalledApplicationList=[
            {"Identifier": i, "Name": a["name"], "ShortVersion": a["version"], "Version": a["version"], "Installing": False,
             "BundleSize": 1048576} for i, a in self.apps.items() if a["managed"] or not command.get("ManagedAppsOnly")])

    async def do_ManagedApplicationList(self, command):
        return self.ok(ManagedApplicationList={
            i: {"Status": "Managed", "HasConfiguration": bool(a.get("config")), "HasFeedback": False, "IsValidated": True,
                "ManagementFlags": 1} for i, a in self.apps.items() if a["managed"]})

    async def do_InstallApplication(self, command):
        identifier = command.get("Identifier") or {310633997: "net.whatsapp.WhatsApp"}.get(command.get("iTunesStoreID"))
        if command.get("ManifestURL"):
            response = await self.client.get(command["ManifestURL"])
            assert response.status_code == 200, response.content
            item = plistlib.loads(response.content)["items"][0]
            identifier = item["metadata"]["bundle-identifier"]
            package = await self.client.get(item["assets"][0]["url"])
            self.package = package.content
        self.apps[identifier] = {"name": identifier, "version": "1.0", "managed": True, "config": command.get("Configuration")}
        return self.ok(Identifier=identifier, State="Installing")

    async def do_RemoveApplication(self, command):
        self.apps.pop(command["Identifier"], None)
        return self.ok()

    async def do_Settings(self, command):
        out = []
        for item in command["Settings"]:
            self.settings[item["Item"]] = item
            out.append({"Item": item["Item"], "Status": "Acknowledged"})
        return self.ok(Settings=out)

    async def do_EnableLostMode(self, command):
        self.lost = True
        return self.ok()

    async def do_DisableLostMode(self, command):
        self.lost = False
        return self.ok()

    async def do_DeviceLocation(self, command):
        return self.ok(Latitude=52.520008, Longitude=13.404954, HorizontalAccuracy=12.0, Timestamp="2026-12-26T10:00:00Z")

    async def do_EraseDevice(self, command):
        self.erased = True
        return self.ok()

    async def do_DeclarativeManagement(self, command):
        await self.sync_ddm()
        return self.ok()

    # --- Deklarative Verwaltung ---------------------------------------------
    async def ddm(self, endpoint, data=None):
        response = await self._put(self.mdm["CheckInURL"], {
            "MessageType": "DeclarativeManagement", "Endpoint": endpoint,
            "Data": json.dumps(data).encode() if data is not None else None})
        assert response.status_code == 200, (endpoint, response.status_code, response.content)
        return json.loads(response.content) if response.content else None

    async def sync_ddm(self):
        manifest = await self.ddm("declaration-items")
        found = {}
        for kind, path in (("Activations", "activation"), ("Configurations", "configuration"), ("Assets", "asset"),
                           ("Management", "management")):
            for item in manifest["Declarations"].get(kind) or []:
                declaration = await self.ddm(f"declaration/{path}/{item['Identifier']}")
                assert declaration["ServerToken"] == item["ServerToken"], declaration
                found[item["Identifier"]] = (path, declaration)
        self.declarations, self.token_ddm = found, manifest["DeclarationsToken"]
        await self.report()

    async def report(self, **more):
        def rows(kind):
            return [{"identifier": i, "server-token": d["ServerToken"], "active": True, "valid": "valid", "reasons": [],
                     **self.states.get(d["Type"], {})} for i, (k, d) in self.declarations.items() if k == kind]
        await self.ddm("status", {"StatusItems": {
            "device": {"operating-system": {"version": self.version, "build-version": "23B85"}},
            "passcode": {"is-present": self.passcode, "is-compliant": self.passcode},
            "management": {"declarations": {"activations": rows("activation"), "configurations": rows("configuration"),
                                            "assets": rows("asset"), "management": rows("management")}}, **more},
            "Errors": []})
