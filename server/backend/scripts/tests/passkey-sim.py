#!/usr/bin/env python3
# ---------------------------------------------------------------------------
# Datei:        server/backend/scripts/tests/passkey-sim.py
# Projekt:      RIMPERIO
# Autor:        Phydran6
# Version:      2027.01.01.20.00.00
# Beschreibung: Nachgebauter Passkey für test-release-trust.sh (python3, openssl).
#                 new DATEI       neuer Schlüssel, gibt den Code für die Konsole aus
#                 approve DATEI   Manifest auf stdin, Freigabe auf stdout
# ---------------------------------------------------------------------------
import base64
import hashlib
import json
import os
import subprocess
import sys

RP = "r.example.org"


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def openssl(*args, data=None):
    return subprocess.run(["openssl", *args], input=data, capture_output=True, check=True).stdout


mode, path = sys.argv[1:]
if mode == "new":
    ident = b64(os.urandom(32))
    openssl("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", path)
    with open(path + ".id", "w") as f:
        f.write(ident)
    spki = openssl("pkey", "-in", path, "-pubout", "-outform", "DER")
    print(b64(json.dumps({"id": ident, "key": b64(spki), "rp": RP, "origin": f"https://{RP}", "name": "test"}).encode()))
else:
    with open(path + ".id") as f:
        ident = f.read()
    manifest = sys.stdin.read()
    challenge = hashlib.sha256(b"rimperio-release-approval-1\n" + manifest.encode()).digest()
    client = json.dumps({"type": "webauthn.get", "challenge": b64(challenge), "origin": f"https://{RP}"}).encode()
    auth = hashlib.sha256(RP.encode()).digest() + b"\x05\0\0\0\0"
    sig = openssl("dgst", "-sha256", "-sign", path, data=auth + hashlib.sha256(client).digest())
    print(json.dumps({"manifest": manifest, "id": ident, "client_data": b64(client),
                      "authenticator_data": b64(auth), "signature": b64(sig)}))
