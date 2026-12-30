"""De statuscheck geeft de melding van de terminal en de vragen voor de kassier mee (CCV_10a)."""

from __future__ import annotations

from typing import Any

from kassa.tests_pin_ccv import CcvKassaFixture
from kassa.views_pin_terminal import _pin_feedback
from payments.ccv_fake import FakeCcv
from payments.ccv_wire import CcvResponse
from payments.models import Payment

_LEEG = {
    "terminal_message": "",
    "terminal_message_number": 0,
    "questions": None,
    "receipts": False,
}


class MetVragen:
    """De nagebootste CCV, maar een gelukte betaling komt terug met vragen voor de kassier."""

    def __init__(self, ccv: FakeCcv, **vlaggen: bool) -> None:
        self.ccv = ccv
        self.vlaggen = vlaggen

    def __call__(self, method: str, url: str, **kwargs: Any) -> CcvResponse:
        antwoord = self.ccv(method, url, **kwargs)
        body = antwoord.body
        if isinstance(body, dict) and body.get("status") == "success":
            body.setdefault("details", {}).update(self.vlaggen)
        return antwoord


class _Status(CcvKassaFixture):
    def antwoord(self, payment: Payment) -> dict[str, Any]:
        resp = self.client.get(
            "/api/pin/status/", {"order_id": int(payment.order_id or 0)}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(resp["Content-Type"], "application/json")
        data: dict[str, Any] = resp.json()
        return data

    def zet_melding(self, payment: Payment, tekst: str, nummer: int) -> None:
        Payment.objects.filter(pk=payment.pk).update(
            pos_terminal_message=tekst, pos_terminal_message_number=nummer
        )


class TerminalMeldingTests(_Status):
    def test_lopende_pin_geeft_melding_en_volgnummer(self) -> None:
        payment = self.gestart("11.00")
        self.zet_melding(payment, "Bied de kaart aan", 3)

        data = self.antwoord(payment)

        self.assertEqual(data["state"], "waiting")
        self.assertEqual(
            (data["terminal_message"], data["terminal_message_number"]), ("Bied de kaart aan", 3)
        )
        self.assertIsNone(data["questions"])

    def test_zonder_melding_zijn_de_velden_leeg_en_blijven_de_oude_velden(self) -> None:
        payment = self.gestart("11.00")

        data = self.antwoord(payment)

        self.assertEqual({k: data[k] for k in _LEEG}, {**_LEEG, "receipts": True})
        self.assertEqual(set(data), {"state", "order_number", *_LEEG})

    def test_na_de_uitkomst_is_de_melding_leeg(self) -> None:
        payment = self.gestart("20.00")
        self.zet_melding(payment, "Bied de kaart aan", 3)

        data = self.antwoord(payment)

        self.assertEqual(data["state"], "paid")
        self.assertEqual(data["terminal_message"], "")
        self.assertEqual(self.antwoord(payment)["terminal_message"], "")

    def test_melding_is_platte_tekst_en_gaat_onbewerkt_mee(self) -> None:
        payment = self.gestart("11.00")
        self.zet_melding(payment, "<b>PIN</b> & kaart", 1)

        self.assertEqual(self.antwoord(payment)["terminal_message"], "<b>PIN</b> & kaart")


class VragenTests(_Status):
    def vragen(self, **vlaggen: bool) -> tuple[Payment, dict[str, Any] | None]:
        self.hang_in(MetVragen(self.ccv, **vlaggen))
        payment = self.gestart("20.00")
        data = self.antwoord(payment)
        self.assertEqual(data["state"], "paid")
        return payment, data["questions"]

    def test_legitimatie(self) -> None:
        payment, vragen = self.vragen(askCustomerIdentification=True)

        self.assertEqual(
            vragen,
            {
                "key": str(payment.pk),
                "identification": True,
                "customer_signature": False,
                "merchant_signature": False,
            },
        )

    def test_handtekening_van_de_klant(self) -> None:
        _, vragen = self.vragen(askCustomerSignature=True)

        assert vragen is not None
        self.assertEqual((vragen["identification"], vragen["customer_signature"]), (False, True))

    def test_beide_en_de_handtekening_op_de_winkelbon(self) -> None:
        _, vragen = self.vragen(
            askCustomerIdentification=True, askCustomerSignature=True, askMerchantSignature=True
        )

        assert vragen is not None
        self.assertTrue(
            all(vragen[k] for k in ("identification", "customer_signature", "merchant_signature"))
        )

    def test_zonder_vragen_is_het_veld_leeg(self) -> None:
        _, vragen = self.vragen()

        self.assertIsNone(vragen)

    def test_de_bon_api_geeft_dezelfde_vragen_als_het_antwoord_verloren_ging(self) -> None:
        payment, vragen = self.vragen(askCustomerIdentification=True)

        bon = self.client.get("/api/pin/receipt/", HTTP_HOST=self.kassa_host).json()["receipt"]

        self.assertEqual(bon["questions"], vragen)
        self.assertEqual(bon["questions"]["key"], str(payment.pk))


class NotificatieEerstTests(_Status):
    def test_landt_de_uitkomst_buiten_de_statuscheck_dan_geeft_de_bon_api_de_vragen(self) -> None:
        """Koude blik 22 nov 2026: de vragen hingen aan de ene check die de pin liet landen."""
        from payments.terminal_providers import refresh_pos_payment

        self.hang_in(MetVragen(self.ccv, askCustomerSignature=True))
        payment = self.gestart("20.00")
        refresh_pos_payment(self.tenant, payment)  # zoals de notificatie: buiten de statuscheck om

        data = self.antwoord(payment)

        self.assertEqual(data["state"], "paid")
        self.assertIsNone(data["questions"])  # geen lopende pin meer: deze check weet het niet
        bon = self.client.get("/api/pin/receipt/", HTTP_HOST=self.kassa_host).json()["receipt"]
        self.assertTrue(bon["questions"]["customer_signature"])


class ZonderBonnenTests(_Status):
    def test_betaling_zonder_neutraal_kenmerk_geeft_lege_velden_zonder_query(self) -> None:
        """Mollie: geen melding, geen bonnen, en de statuscheck kost er niets bij."""
        payment = self.gestart("11.00")
        payment.pos_reference = ""

        with self.assertNumQueries(0):
            self.assertEqual(_pin_feedback(self.tenant, payment), _LEEG)
            self.assertEqual(_pin_feedback(self.tenant, None), _LEEG)

    def test_aanbieder_met_bonnen_kost_een_lezing(self) -> None:
        payment = self.gestart("11.00")

        with self.assertNumQueries(1):
            _pin_feedback(self.tenant, payment)
