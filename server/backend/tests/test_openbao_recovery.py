# ==============================================================================
# Name:        Phydran6
# Kontakt:     Phydran6
# Version:     2026.12.22.18.00.00
# Changelog:   docs/changelog/backend.md
# Beschreibung: RIMPERIO - Tests: OpenBao versiegelt (Meldung ohne Datenbank),
#               Entsperren mit dem Wiederherstellungsschluessel und neuer
#               Wiederherstellungsschluessel ueber die API (Stufe 5a)
# ==============================================================================
"""python -m unittest discover -s tests (in server/backend)."""

import asyncio
import unittest
from unittest import mock

from fastapi import HTTPException
from pydantic import ValidationError

from app import alerts, bao, hostd
from app.routes import vault as vault_routes


class Admin:
    username = "admin"
    mfa_enabled = True


class SealedAlert(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        bao.forget()

    async def asyncTearDown(self):
        bao.forget()

    async def test_host_cannot_unseal_alerts_once_per_failure(self):
        sent = []

        async def dispatch(event, title, text, level="warning", key=None, detail=None):
            sent.append((event, level, text))
            return {}

        err = hostd.HostdError("Entsperr-Teile des Hosts nicht lesbar (host+tpm2): Operation not permitted - "
                               "mit dem Wiederherstellungsschlüssel entsperren (rimperio-hostd bao-unseal oder Oberfläche)")
        with mock.patch.object(bao, "ADDR", "http://openbao:8200"), \
                mock.patch.object(bao.hostd, "call", mock.AsyncMock(side_effect=err)), \
                mock.patch.object(alerts, "dispatch", dispatch):
            with self.assertRaises(bao.BaoError):
                await bao.login()
            await asyncio.sleep(0)
        self.assertEqual(len(sent), 1)
        event, level, text = sent[0]
        self.assertEqual((event, level), ("openbao_sealed", "critical"))
        self.assertIn("bao-unseal", text)
        self.assertIn("openbao_sealed", alerts.EVENTS)
        self.assertTrue(alerts.EVENTS["openbao_sealed"]["default"])

    async def test_other_errors_do_not_alert(self):
        dispatch = mock.AsyncMock()
        with mock.patch.object(bao, "ADDR", "http://openbao:8200"), \
                mock.patch.object(bao.hostd, "call", mock.AsyncMock(side_effect=hostd.HostdError("Socket weg"))), \
                mock.patch.object(alerts, "dispatch", dispatch):
            with self.assertRaises(bao.BaoError):
                await bao.login()
            await asyncio.sleep(0)
        dispatch.assert_not_called()

    async def test_dispatch_without_database_still_delivers(self):
        """Ist die Datenbank weg (versiegelt = keine Konten), scheitert der Weg in
        die App - Mail/Telegram/Webhook gehen trotzdem raus."""
        cfg = alerts._merge(alerts._defaults(), {})
        cfg["events"]["openbao_sealed"] = True
        alerts._last_sent.pop("openbao_sealed", None)
        deliver = mock.AsyncMock(return_value={"webhook": "ok"})
        with mock.patch.object(alerts, "current", return_value=cfg), \
                mock.patch.object(alerts, "_to_app", mock.AsyncMock(side_effect=RuntimeError("keine DB"))), \
                mock.patch.object(alerts, "_deliver", deliver):
            res = await alerts.dispatch("openbao_sealed", "t", "x", level="critical", key="openbao_sealed")
        self.assertEqual(res, {"webhook": "ok"})
        alerts._last_sent.pop("openbao_sealed", None)


class UnsealAndRecoveryRoutes(unittest.IsolatedAsyncioTestCase):
    def test_unseal_works_without_certificate(self):
        # Versiegelt gibt es kein Zertifikat aus der PKI in OpenBao.
        self.assertIn("bao.unseal", hostd.BOOTSTRAP)
        self.assertNotIn("bao.recovery", hostd.BOOTSTRAP)

    async def test_unseal_passes_all_parts_and_reports_rebind(self):
        call = mock.AsyncMock(return_value={"sealed": False, "rebound": True})
        with mock.patch.object(vault_routes.hostd, "call", call), mock.patch.object(vault_routes.journal, "fire"):
            out = await vault_routes.openbao_unseal.__wrapped__(
                request=None, data=vault_routes.BaoUnsealIn(keys=[" aaaa ", "bbbb"]), user=Admin())
        self.assertEqual(out, {"sealed": False, "rebound": True, "already": False})
        self.assertEqual(call.await_args.kwargs["keys"], ["aaaa", "bbbb"])
        self.assertEqual(call.await_args.args[0], "bao.unseal")

    async def test_unseal_error_is_422_and_journaled(self):
        call = mock.AsyncMock(side_effect=hostd.HostdError("es braucht 2 Teile, angegeben: 1"))
        fire = mock.Mock()
        with mock.patch.object(vault_routes.hostd, "call", call), mock.patch.object(vault_routes.journal, "fire", fire):
            with self.assertRaises(HTTPException) as cm:
                await vault_routes.openbao_unseal.__wrapped__(
                    request=None, data=vault_routes.BaoUnsealIn(keys=["aaaa"]), user=Admin())
        self.assertEqual(cm.exception.status_code, 422)
        self.assertIn("braucht 2", cm.exception.detail)
        self.assertEqual(fire.call_args.kwargs["event"], "openbao.unseal_failed")
        self.assertNotIn("aaaa", str(fire.call_args))

    async def test_recovery_needs_mfa_and_returns_parts_once(self):
        call = mock.AsyncMock(return_value={"scheme": "2of3", "threshold": 2, "shares": ["s1", "s2", "s3"],
                                            "ids": ["i1", "i2", "i3"], "created": "2026-12-22T00:00:00Z"})
        mfa = mock.AsyncMock()
        fire = mock.Mock()
        with mock.patch.object(vault_routes.hostd, "call", call), mock.patch.object(vault_routes, "_require_mfa", mfa), \
                mock.patch.object(vault_routes.journal, "fire", fire):
            out = await vault_routes.openbao_recovery.__wrapped__(
                request=None, data=vault_routes.BaoRecoveryIn(scheme="2of3", mfa_code="123456"), db=None, user=Admin())
        mfa.assert_awaited_once()
        self.assertEqual(out["shares"], ["s1", "s2", "s3"])
        self.assertEqual(len(out["qr"]), 3)
        self.assertTrue(out["qr"][0].startswith("data:image/png;base64,"))
        self.assertEqual(call.await_args.kwargs["scheme"], "2of3")
        # Im Protokoll nur die Kennungen, nie die Teile.
        self.assertIn("i1", fire.call_args.kwargs["message"])
        self.assertNotIn("s1", fire.call_args.kwargs["message"])

    async def test_recovery_mfa_failure_stops_before_hostd(self):
        call = mock.AsyncMock()
        with mock.patch.object(vault_routes.hostd, "call", call), \
                mock.patch.object(vault_routes, "_require_mfa", mock.AsyncMock(side_effect=HTTPException(401, "x"))):
            with self.assertRaises(HTTPException):
                await vault_routes.openbao_recovery.__wrapped__(
                    request=None, data=vault_routes.BaoRecoveryIn(scheme="1"), db=None, user=Admin())
        call.assert_not_called()

    def test_no_two_of_two(self):
        for bad in ("2of2", "4of7", ""):
            with self.assertRaises(ValidationError):
                vault_routes.BaoRecoveryIn(scheme=bad)
        with self.assertRaises(ValidationError):
            vault_routes.BaoUnsealIn(keys=[])


if __name__ == "__main__":
    unittest.main()
