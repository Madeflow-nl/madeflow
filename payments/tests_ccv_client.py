"""De CCV-client (CCV_2a): wat er de deur uit gaat en met welke sleutel.

Geen netwerk: een nep-transport legt elke aanroep vast. Sleutel, terminal en referenties
zijn verzonnen. Wat een antwoord betekent staat in ``tests_ccv_wire.py``.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase, override_settings

from core.test_base import TwoTenantTestCase
from payments.ccv_client import CcvClient, client_for_tenant
from payments.ccv_wire import CcvError, CcvResponse, CcvTransportError
from payments.models import TenantPaymentSettings

_SLEUTEL = "t_nepsleutel-voor-de-clienttest"  # noqa: S105
_REFERENTIE = "TESTREF-0001.1"
_UUID = "0b9f6c1e-7d2a-4c53-9a41-5e1f0c7d2b10"


class NepTransport:
    """Legt aanroepen vast en geeft het klaargezette antwoord (of gooit de fout)."""

    def __init__(self, antwoord: CcvResponse | Exception | None = None) -> None:
        self.antwoord: CcvResponse | Exception = antwoord or CcvResponse(
            200, {"reference": _REFERENTIE, "status": "pending"}
        )
        self.aanroepen: list[dict[str, Any]] = []

    def __call__(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        json_body: dict[str, Any] | None,
        params: Mapping[str, str] | None,
        timeout: float,
    ) -> CcvResponse:
        self.aanroepen.append(
            {
                "method": method,
                "url": url,
                "headers": dict(headers),
                "json": json_body,
                "params": dict(params) if params else None,
                "timeout": timeout,
            }
        )
        if isinstance(self.antwoord, Exception):
            raise self.antwoord
        return self.antwoord


def _start(client: CcvClient, **afwijkend: Any) -> Any:
    velden: dict[str, Any] = {
        "amount": Decimal("12.50"),
        "idempotency_reference": _UUID,
        "terminal_id": "T-0001",
        "management_system_id": "MS-0001",
    }
    velden.update(afwijkend)
    return client.start_terminal_payment(**velden)


class _ClientTestCase(SimpleTestCase):
    def client_met(self, antwoord: CcvResponse | Exception | None = None) -> CcvClient:
        self.transport = NepTransport(antwoord)
        return CcvClient(_SLEUTEL, transport=self.transport)

    @property
    def aanroep(self) -> dict[str, Any]:
        self.assertEqual(len(self.transport.aanroepen), 1)
        return self.transport.aanroepen[0]


class BetalingStartenTests(_ClientTestCase):
    def test_start_gaat_als_terminalbetaling_naar_het_betaalpad(self) -> None:
        transactie = _start(self.client_met(), merchant_order_reference="KRS-1", description="Bon")

        self.assertEqual(self.aanroep["method"], "POST")
        self.assertEqual(self.aanroep["url"], "https://api.psp.ccv.eu/api/v1/payment")
        self.assertEqual(self.aanroep["timeout"], 10)
        self.assertEqual(
            self.aanroep["json"],
            {
                "amount": 12.5,
                "currency": "eur",
                "method": "terminal",
                "language": "nld",
                "merchantOrderReference": "KRS-1",
                "description": "Bon",
                "details": {
                    "terminalId": "T-0001",
                    "managementSystemId": "MS-0001",
                    "accessProtocol": "OPI_NL",
                    "operatingEnvironment": "ATTENDED",
                    "merchantLanguage": "NLD",
                },
            },
        )
        self.assertEqual((transactie.reference, transactie.status), (_REFERENTIE, "pending"))

    def test_sleutel_gaat_als_gebruikersnaam_met_leeg_wachtwoord(self) -> None:
        _start(self.client_met())

        soort, token = self.aanroep["headers"]["Authorization"].split(" ")
        self.assertEqual(soort, "Basic")
        self.assertEqual(base64.b64decode(token).decode(), f"{_SLEUTEL}:")

    def test_idempotentiesleutel_gaat_ongewijzigd_mee_in_de_kop(self) -> None:
        _start(self.client_met())

        self.assertEqual(self.aanroep["headers"]["Idempotency-Reference"], _UUID)

    def test_met_notificatieadres_worden_status_en_terminalmeldingen_aangevraagd(self) -> None:
        adres = "https://kassa.clienttest.example/api/ccv/notificatie/"
        _start(self.client_met(), notification_url=adres)

        self.assertEqual(
            self.aanroep["json"]["notificationRequests"],
            [
                {"eventType": "StatusChanged", "notificationUrl": adres},
                {"eventType": "TerminalMessageUpdate", "notificationUrl": adres},
            ],
        )

    def test_zonder_notificatieadres_wordt_er_niets_aangevraagd(self) -> None:
        _start(self.client_met())

        self.assertNotIn("notificationRequests", self.aanroep["json"])

    def test_ip_en_poort_gaan_alleen_samen_mee(self) -> None:
        _start(self.client_met(), ip="192.0.2.10", port=4100)
        self.assertEqual(self.aanroep["json"]["details"]["ip"], "192.0.2.10")
        self.assertEqual(self.aanroep["json"]["details"]["port"], 4100)

        _start(self.client_met(), ip="192.0.2.10")
        self.assertNotIn("ip", self.aanroep["json"]["details"])

    def test_bedrag_gaat_als_getal_zonder_duizendtalscheiding(self) -> None:
        """Dossiercases C1F en S1C: de terminal krijgt het bedrag zoals het is."""
        for bedrag, verwacht in (
            ("12.50", '"amount": 12.5,'),
            ("1234.56", '"amount": 1234.56,'),
            ("0.01", '"amount": 0.01,'),
            ("99999.99", '"amount": 99999.99,'),
        ):
            with self.subTest(bedrag=bedrag):
                _start(self.client_met(), amount=Decimal(bedrag))

                tekst = json.dumps(self.aanroep["json"])
                self.assertIn(verwacht, tekst)
                self.assertEqual(Decimal(str(self.aanroep["json"]["amount"])), Decimal(bedrag))

    def test_nul_en_negatief_worden_geweigerd_voor_de_terminal(self) -> None:
        """Dossiercases S1A en S1B."""
        for bedrag in ("0", "0.00", "-1.00"):
            with self.subTest(bedrag=bedrag):
                client = self.client_met()

                with self.assertRaises(CcvError) as ctx:
                    _start(client, amount=Decimal(bedrag))

                self.assertIs(ctx.exception.definitive, True)
                self.assertEqual(self.transport.aanroepen, [])

    def test_bedrag_met_meer_dan_twee_decimalen_wordt_niet_afgerond_verstuurd(self) -> None:
        client = self.client_met()

        with self.assertRaises(CcvError) as ctx:
            _start(client, amount=Decimal("12.505"))

        self.assertIs(ctx.exception.definitive, True)
        self.assertEqual(self.transport.aanroepen, [])

    def test_te_lange_of_lege_idempotentiesleutel_gaat_de_deur_niet_uit(self) -> None:
        for sleutel in ("", "x" * 51):
            with self.subTest(lengte=len(sleutel)):
                client = self.client_met()

                with self.assertRaises(CcvError):
                    _start(client, idempotency_reference=sleutel)

                self.assertEqual(self.transport.aanroepen, [])

    def test_aangenomen_zonder_referentie_is_onzeker(self) -> None:
        """Zonder kenmerk kan de betaling bestaan maar is hij niet na te vragen."""
        client = self.client_met(CcvResponse(200, {"status": "pending"}))

        with self.assertRaises(CcvError) as ctx:
            _start(client)

        self.assertIs(ctx.exception.definitive, False)

    @override_settings(CCV_API_BASE_URL="https://ccv-test.example/vpos/")
    def test_basisadres_komt_uit_de_instelling(self) -> None:
        _start(self.client_met())

        self.assertEqual(self.aanroep["url"], "https://ccv-test.example/vpos/api/v1/payment")


class FoutenBijStartenTests(_ClientTestCase):
    def start_met(self, antwoord: CcvResponse | Exception) -> CcvError:
        with self.assertRaises(CcvError) as ctx:
            _start(self.client_met(antwoord))
        return ctx.exception

    def test_elk_antwoord_buiten_200_wordt_de_vertaalde_fout(self) -> None:
        with self.assertLogs("payments", "WARNING"):
            fout = self.start_met(CcvResponse(500, {"message": "TERMINAL_ALREADY_IN_USE"}))

        self.assertEqual((fout.definitive, fout.busy, fout.status_code), (True, True, 500))

    def test_geen_antwoord_is_onzeker(self) -> None:
        with self.assertLogs("payments", "WARNING"):
            fout = self.start_met(CcvTransportError("ReadTimeout"))

        self.assertIs(fout.definitive, False)
        self.assertIsNone(fout.status_code)
        self.assertIsInstance(fout.__cause__, CcvTransportError)

    def test_sleutel_staat_in_geen_enkele_foutmelding_of_logregel(self) -> None:
        antwoorden: list[CcvResponse | Exception] = [
            CcvResponse(401, {"type": "process_error", "message": "bad credentials"}),
            CcvResponse(500, None),
            CcvTransportError("ConnectionError"),
        ]
        for antwoord in antwoorden:
            with self.subTest(antwoord=antwoord), self.assertLogs("payments", "WARNING") as log:
                client = self.client_met(antwoord)
                fout = self.start_met(antwoord)

                tekst = " ".join([str(fout), repr(fout), repr(client), *log.output])
                self.assertNotIn(_SLEUTEL, tekst)
                self.assertNotIn(base64.b64encode(f"{_SLEUTEL}:".encode()).decode(), tekst)


class TransactieLezenTests(_ClientTestCase):
    def test_lezen_vraagt_de_transactie_op_referentie(self) -> None:
        client = self.client_met(
            CcvResponse(200, {"reference": _REFERENTIE, "status": "success", "amount": 12.5})
        )

        transactie = client.get_transaction(_REFERENTIE)

        self.assertEqual(self.aanroep["method"], "GET")
        self.assertEqual(
            self.aanroep["url"], f"https://api.psp.ccv.eu/api/v1/transaction/{_REFERENTIE}"
        )
        self.assertIsNone(self.aanroep["json"])
        self.assertEqual(transactie.status, "success")
        self.assertEqual(transactie.amount, Decimal("12.5"))

    def test_onleesbaar_antwoord_is_onzeker_en_nooit_mislukt(self) -> None:
        for body in (None, "geen json", ["lijst"]):
            with self.subTest(body=body):
                client = self.client_met(CcvResponse(200, body))

                with self.assertRaises(CcvError) as ctx:
                    client.get_transaction(_REFERENTIE)

                self.assertIs(ctx.exception.definitive, False)

    def test_onbekende_referentie_bij_ccv_is_een_fout_met_status_404(self) -> None:
        client = self.client_met(CcvResponse(404, {"type": "input_error"}))

        with self.assertRaises(CcvError) as ctx:
            client.get_transaction(_REFERENTIE)

        self.assertEqual(ctx.exception.status_code, 404)

    def test_referentie_met_vreemde_tekens_kan_het_pad_niet_verlaten(self) -> None:
        for referentie in ("", "..", "../payment", "a/b", "a?b=c", "a b", "a%2Fb", "x" * 101):
            with self.subTest(referentie=referentie):
                client = self.client_met()

                with self.assertRaises(CcvError):
                    client.get_transaction(referentie)
                with self.assertRaises(CcvError):
                    client.cancel(referentie)

                self.assertEqual(self.transport.aanroepen, [])


class IntrekkenTests(_ClientTestCase):
    def test_intrekken_gaat_met_de_referentie_als_parameter(self) -> None:
        toegestaan = self.client_met(CcvResponse(200, None)).cancel(_REFERENTIE)

        self.assertIs(toegestaan, True)
        self.assertEqual(self.aanroep["method"], "POST")
        self.assertEqual(self.aanroep["url"], "https://api.psp.ccv.eu/api/v1/cancel")
        self.assertEqual(self.aanroep["params"], {"reference": _REFERENTIE})

    def test_geweigerde_intrekking_is_onwaar_en_geen_fout(self) -> None:
        geweigerd = self.client_met(CcvResponse(400, {"type": "process_error"})).cancel(_REFERENTIE)

        self.assertIs(geweigerd, False)

    def test_elk_ander_antwoord_op_intrekken_is_een_fout(self) -> None:
        for antwoord in (CcvResponse(401, {}), CcvResponse(500, {}), CcvTransportError("Timeout")):
            with self.subTest(antwoord=antwoord):
                client = self.client_met(antwoord)

                with self.assertRaises(CcvError):
                    client.cancel(_REFERENTIE)


class SleutelVanDeBakkerijTests(TwoTenantTestCase):
    def geef_sleutel(self, tenant: Any, sleutel: str) -> None:
        TenantPaymentSettings.objects.filter(tenant=tenant).update(ccv_api_key=sleutel)

    def test_client_gebruikt_de_sleutel_van_deze_bakkerij(self) -> None:
        self.geef_sleutel(self.tenant, _SLEUTEL)
        self.geef_sleutel(self.other_tenant, "t_sleutel-van-de-andere-bakkerij")
        transport = NepTransport()

        _start(client_for_tenant(self.tenant, transport=transport))

        token = transport.aanroepen[0]["headers"]["Authorization"].split(" ")[1]
        self.assertEqual(base64.b64decode(token).decode(), f"{_SLEUTEL}:")

    def test_zonder_eigen_sleutel_geen_client_en_geen_aanroep(self) -> None:
        """Fail-closed: de sleutel van een andere bakkerij of van Mollie is geen terugval."""
        self.geef_sleutel(self.other_tenant, _SLEUTEL)
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])

        with self.assertRaises(ImproperlyConfigured):
            client_for_tenant(self.tenant, transport=NepTransport())

    def test_live_sleutel_geeft_geen_client_zolang_het_slot_erop_zit(self) -> None:
        """Ook een sleutel die buiten de instellingen om in de database kwam start niets."""
        for sleutel in ("l_echte-sleutel", "zonder-voorvoegsel"):
            with self.subTest(sleutel=sleutel):
                self.geef_sleutel(self.tenant, sleutel)

                with self.assertRaises(ImproperlyConfigured) as fout:
                    client_for_tenant(self.tenant, transport=NepTransport())
                self.assertNotIn(sleutel, str(fout.exception))

    @override_settings(CCV_LIVE_KEYS_ALLOWED=True)
    def test_live_sleutel_geeft_een_client_zodra_het_slot_eraf_is(self) -> None:
        self.geef_sleutel(self.tenant, "l_echte-sleutel")

        self.assertIsInstance(client_for_tenant(self.tenant, transport=NepTransport()), CcvClient)

    def test_lege_sleutel_is_geen_client(self) -> None:
        with self.assertRaises(ImproperlyConfigured):
            CcvClient("", transport=NepTransport())
