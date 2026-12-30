"""De Pin Vandaag-client (PV_2b): aanroepen, bedragen, fouten en het slot.

Een nep-transport legt elke aanroep vast; er gaat niets over het netwerk. Sleutels,
terminal-ID's en referenties zijn verzonnen.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from core.test_base import TwoTenantTestCase
from payments.models import TenantPaymentSettings
from payments.pinvandaag_client import (
    BASE_URL,
    PinVandaagClient,
    amount_in_cents,
    client_for_tenant,
)
from payments.pinvandaag_wire import PinVandaagError, PvResponse, PvTransportError

_SLEUTEL = "pv-nepsleutel-0123456789"  # noqa: S105
_TERMINAL = "PV-TERM-1"
_REF = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
_CALLBACK = "https://kassa.voorbeeld.test/api/payments/pinvandaag/callback/geheim/"


class NepTransport:
    def __init__(self, *antwoorden: PvResponse | Exception) -> None:
        self.antwoorden = list(antwoorden)
        self.aanroepen: list[dict[str, Any]] = []

    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: dict[str, Any] | None,
        timeout: float,
    ) -> PvResponse:
        self.aanroepen.append(
            {"method": method, "url": url, "headers": dict(headers), "body": json_body}
        )
        antwoord = self.antwoorden.pop(0)
        if isinstance(antwoord, Exception):
            raise antwoord
        return antwoord


def _client(*antwoorden: PvResponse | Exception) -> tuple[PinVandaagClient, NepTransport]:
    transport = NepTransport(*antwoorden)
    return PinVandaagClient(_SLEUTEL, transport=transport), transport


def _start(client: PinVandaagClient, bedrag: str = "12.50") -> Any:
    return client.start(
        terminal_id=_TERMINAL, amount=Decimal(bedrag), own_reference=_REF, callback_url=_CALLBACK
    )


class StartTests(SimpleTestCase):
    def test_start_stuurt_de_juiste_aanroep(self) -> None:
        client, transport = _client(PvResponse(200, {"transactionId": "T-1", "status": "started"}))

        transactie = _start(client)

        self.assertEqual((transactie.transaction_id, transactie.status), ("T-1", "started"))
        aanroep = transport.aanroepen[0]
        self.assertEqual(aanroep["method"], "POST")
        self.assertEqual(aanroep["url"], f"{BASE_URL}/instore/transactions/start")
        self.assertEqual(aanroep["headers"]["X-API-KEY"], _SLEUTEL)
        self.assertEqual(
            aanroep["body"],
            {
                "terminal_id": _TERMINAL,
                "amount": 1250,
                "ownReference": _REF,
                "callbackUrl": _CALLBACK,
            },
        )

    def test_terminal_id_als_getal_gaat_als_tekst(self) -> None:
        client, transport = _client(PvResponse(200, {"transactionId": "T-1"}))
        client.start(
            terminal_id="100200", amount=Decimal("1"), own_reference=_REF, callback_url=_CALLBACK
        )
        self.assertEqual(transport.aanroepen[0]["body"]["terminal_id"], "100200")

    def test_bedragen_in_centen(self) -> None:
        for bedrag, centen in (("12.50", 1250), ("0.01", 1), ("1234.56", 123456), ("5", 500)):
            with self.subTest(bedrag=bedrag):
                self.assertEqual(amount_in_cents(Decimal(bedrag)), centen)

    def test_ongeldig_bedrag_gaat_niet_de_deur_uit(self) -> None:
        for bedrag in ("0", "-1.00", "1.005", "1000000.00"):
            with self.subTest(bedrag=bedrag):
                client, transport = _client()
                with self.assertRaises(PinVandaagError) as ctx:
                    _start(client, bedrag)
                self.assertTrue(ctx.exception.definitive)
                self.assertEqual(transport.aanroepen, [])

    def test_vreemde_tekens_in_referentie_of_terminal_gaan_niet_de_deur_uit(self) -> None:
        client, transport = _client()
        with self.assertRaises(PinVandaagError):
            client.start(
                terminal_id="../x", amount=Decimal("1"), own_reference=_REF, callback_url=_CALLBACK
            )
        with self.assertRaises(PinVandaagError):
            client.start(
                terminal_id=_TERMINAL,
                amount=Decimal("1"),
                own_reference="a b",
                callback_url=_CALLBACK,
            )
        self.assertEqual(transport.aanroepen, [])

    def test_2xx_met_bezet_in_tekst_is_definitief_en_bezet(self) -> None:
        client, _ = _client(PvResponse(200, {"status": "failed", "errorMsg": "Terminal busy"}))
        with self.assertRaises(PinVandaagError) as ctx:
            _start(client)
        self.assertTrue(ctx.exception.definitive)
        self.assertTrue(ctx.exception.busy)

    def test_2xx_zonder_transactie_is_onzeker(self) -> None:
        for body in ({"status": "started"}, None, "tekst"):
            with self.subTest(body=body):
                client, _ = _client(PvResponse(200, body))
                with self.assertRaises(PinVandaagError) as ctx:
                    _start(client)
                self.assertFalse(ctx.exception.definitive)


class FoutTests(SimpleTestCase):
    def test_4xx_definitief_5xx_en_geen_antwoord_onzeker(self) -> None:
        gevallen: list[tuple[PvResponse | Exception, bool, bool]] = [
            (PvResponse(400, {"errorMsg": "ongeldig"}), True, False),
            (PvResponse(401), True, False),
            (PvResponse(403), True, False),
            (PvResponse(404), True, False),
            (PvResponse(409), True, True),
            (PvResponse(500), False, False),
            (PvResponse(504), False, False),
            (PvTransportError("ReadTimeout"), False, False),
            (PvTransportError("ConnectionError"), False, False),
        ]
        for antwoord, definitief, bezet in gevallen:
            with self.subTest(antwoord=antwoord):
                client, transport = _client(antwoord)
                with self.assertRaises(PinVandaagError) as ctx:
                    _start(client)
                self.assertEqual(ctx.exception.definitive, definitief)
                self.assertEqual(ctx.exception.busy, bezet)
                # Nooit zelf herhalen, nooit naar een andere host.
                self.assertEqual(len(transport.aanroepen), 1)
                self.assertTrue(transport.aanroepen[0]["url"].startswith(BASE_URL))

    def test_sleutel_staat_in_geen_foutmelding_of_logregel(self) -> None:
        for antwoord in (PvResponse(401, {"errorMsg": "bad key"}), PvTransportError("Timeout")):
            with self.subTest(antwoord=antwoord), self.assertLogs("payments", "WARNING") as log:
                client, _ = _client(antwoord)
                with self.assertRaises(PinVandaagError) as ctx:
                    _start(client)
                self.assertNotIn(_SLEUTEL, str(ctx.exception))
                self.assertNotIn(_SLEUTEL, "\n".join(log.output))
        self.assertNotIn(_SLEUTEL, repr(PinVandaagClient(_SLEUTEL)))


class LezenEnAfbrekenTests(SimpleTestCase):
    def test_status_stop_en_laatste_transactie_raken_het_juiste_pad(self) -> None:
        client, transport = _client(
            PvResponse(200, {"transactionId": "T-1", "status": "success", "receipt": "BON"}),
            PvResponse(200, {"transactionId": "T-1", "status": "pending"}),
            PvResponse(200, {"transaction_id": "T-1", "own_reference": _REF, "status": "failed"}),
        )

        gelezen = client.status(terminal_id=_TERMINAL, transaction_id="T-1")
        client.stop(terminal_id=_TERMINAL, transaction_id="T-1")
        laatste = client.last_transaction(terminal_id=_TERMINAL)

        self.assertEqual((gelezen.status, gelezen.receipt), ("success", "BON"))
        assert laatste is not None
        self.assertEqual(laatste.own_reference, _REF)
        paden = [a["url"].removeprefix(BASE_URL) for a in transport.aanroepen]
        self.assertEqual(
            paden,
            [
                "/instore/transactions/status",
                "/instore/transactions/stop",
                "/instore/transactions/last_transaction",
            ],
        )
        self.assertEqual(
            transport.aanroepen[0]["body"], {"terminal_id": _TERMINAL, "transaction_id": "T-1"}
        )
        self.assertEqual(transport.aanroepen[2]["body"], {"terminal_id": _TERMINAL})

    def test_lege_terminal_heeft_geen_laatste_transactie(self) -> None:
        lege: list[Any] = [{}, [], {"data": None}, {"data": []}, {"status": ""}]
        for body in lege:
            with self.subTest(body=body):
                client, _ = _client(PvResponse(200, body))
                self.assertIsNone(client.last_transaction(terminal_id=_TERMINAL))

    def test_onleesbare_laatste_transactie_is_onzeker(self) -> None:
        client, _ = _client(PvResponse(200, "geen json"))
        with self.assertRaises(PinVandaagError) as ctx:
            client.last_transaction(terminal_id=_TERMINAL)
        self.assertFalse(ctx.exception.definitive)


class ClientVoorBakkerijTests(TwoTenantTestCase):
    def zet_sleutel(self, sleutel: str) -> None:
        instellingen, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        instellingen.pinvandaag_api_key = sleutel
        instellingen.save()

    def test_zonder_sleutel_geen_client(self) -> None:
        with override_settings(PINVANDAAG_LIVE_ALLOWED=True):
            with self.assertRaises(ImproperlyConfigured):
                client_for_tenant(self.tenant)

    def test_slot_dicht_geeft_geen_client_ook_met_sleutel(self) -> None:
        self.zet_sleutel(_SLEUTEL)
        with self.assertRaises(ImproperlyConfigured) as ctx:
            client_for_tenant(self.tenant)
        self.assertIn("PINVANDAAG_LIVE_ALLOWED", str(ctx.exception))
        self.assertNotIn(_SLEUTEL, str(ctx.exception))

    @override_settings(PINVANDAAG_LIVE_ALLOWED=True)
    def test_slot_open_met_sleutel_geeft_client(self) -> None:
        self.zet_sleutel(_SLEUTEL)
        transport = NepTransport(PvResponse(200, {"transactionId": "T-1"}))
        client = client_for_tenant(self.tenant, transport=transport)
        _start(client)
        self.assertEqual(transport.aanroepen[0]["headers"]["X-API-KEY"], _SLEUTEL)

    @override_settings(PINVANDAAG_LIVE_ALLOWED=True)
    def test_sleutel_van_een_andere_bakkerij_wordt_nooit_gebruikt(self) -> None:
        instellingen, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.other_tenant)
        instellingen.pinvandaag_api_key = _SLEUTEL
        instellingen.save()
        with self.assertRaises(ImproperlyConfigured):
            client_for_tenant(self.tenant)
