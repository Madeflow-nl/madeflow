"""De kassa vraagt de laatste pinbon op en maakt een herdruk (CCV_9a; L1A, L1B, L2A, L2B, M2A, U1D)."""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import User
from django.test import Client

from core.models import ActivityLog, TenantStaff
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE
from kassa.tests_pin_ccv import CcvKassaFixture
from payments.models import Payment, PinReceipt

_BON = "/api/pin/receipt/"
_HERDRUK = "/api/pin/receipt/reprint/"


class _Bon(CcvKassaFixture):
    def betaald(self, bedrag: str = "20.00") -> Payment:
        payment = self.gestart(bedrag)
        self.status(payment)
        return payment

    def bon(self, client: Client | None = None, **query: str) -> Any:
        return (client or self.client).get(_BON, query, HTTP_HOST=self.kassa_host)

    def herdruk(self, soort: str = "customer") -> Any:
        return self._post(_HERDRUK, {"kind": soort})


class LaatsteBonTests(_Bon):
    def test_klantbon_van_de_laatste_pin_met_de_vlaggen(self) -> None:
        self.betaald()

        bon = self.bon().json()["receipt"]

        self.assertIn("KLANTBON", bon["text"])
        self.assertEqual((bon["kind"], bon["duplicate"]), ("customer", False))
        self.assertTrue(bon["print_customer_receipt"])
        self.assertFalse(bon["ask_customer_signature"])

    def test_winkelbon_en_journaalbon_zijn_apart_op_te_vragen(self) -> None:
        self.betaald()

        self.assertIn("WINKELBON", self.bon(kind="merchant").json()["receipt"]["text"])
        self.assertIn("JOURNAALBON", self.bon(kind="journal").json()["receipt"]["text"])

    def test_na_een_geweigerde_pin_is_de_klantbon_op_te_vragen(self) -> None:
        self.betaald("5.00")

        bon = self.bon().json()["receipt"]

        self.assertIn("KLANTBON", bon["text"])
        self.assertFalse(bon["print_customer_receipt"])

    def test_na_een_afgebroken_pin_is_het_antwoord_leeg_en_niet_de_bon_van_de_vorige(self) -> None:
        self.betaald()
        lopend = self.gestart("11.00")
        self.annuleer(lopend)

        resp = self.bon()

        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(resp.json()["receipt"])
        self.assertIsNone(self.herdruk().json()["receipt"])

    def test_zonder_eerdere_pin_is_het_antwoord_leeg(self) -> None:
        self.assertIsNone(self.bon().json()["receipt"])

    def test_onbekende_soort_wordt_geweigerd(self) -> None:
        self.betaald()

        self.assertEqual(self.bon(kind="alles").status_code, 400)
        self.assertEqual(self.herdruk("alles").status_code, 400)


class HerdrukTests(_Bon):
    def test_herdruk_zet_duplicaat_op_regel_een_en_laat_de_bon_ongewijzigd(self) -> None:
        payment = self.betaald()
        bewaard = PinReceipt.objects.get(payment_id=payment.pk).customer_receipt

        bon = self.herdruk().json()["receipt"]

        self.assertEqual(bon["text"].split("\n")[0], "DUPLICAAT")
        self.assertEqual(bon["text"].split("\n", 1)[1], bewaard)
        self.assertTrue(bon["duplicate"])
        self.assertEqual(PinReceipt.objects.get(payment_id=payment.pk).customer_receipt, bewaard)
        self.assertNotIn("DUPLICAAT", self.bon().json()["receipt"]["text"])

    def test_herdruk_van_de_winkelbon_en_na_een_geweigerde_pin(self) -> None:
        self.betaald()
        self.assertEqual(
            self.herdruk("merchant").json()["receipt"]["text"].split("\n")[0], "DUPLICAAT"
        )

        self.betaald("5.00")
        self.assertEqual(self.herdruk().json()["receipt"]["text"].split("\n")[0], "DUPLICAAT")
        self.assertIsNone(self.herdruk("merchant").json()["receipt"])  # geweigerd: geen winkelbon

    def test_herdruk_staat_in_het_activiteitenlog_zonder_de_bontekst(self) -> None:
        payment = self.betaald()

        self.herdruk()

        regel = ActivityLog.objects.get(tenant=self.tenant, action="kassa_pinbon_herdruk")
        self.assertEqual(regel.target_id, payment.pk)
        self.assertNotIn("KLANTBON", str(regel.changes))

    def test_get_op_herdruk_wordt_geweigerd(self) -> None:
        self.assertEqual(self.client.get(_HERDRUK, HTTP_HOST=self.kassa_host).status_code, 405)


class WieMagTests(_Bon):
    def test_zonder_vertrouwd_toestel_geen_bon(self) -> None:
        self.betaald()
        del self.client.cookies[DEVICE_TOKEN_COOKIE]

        self.assertEqual(self.bon().status_code, 400)
        self.assertEqual(self.herdruk().status_code, 400)

    def test_niet_ingelogd_geen_bon(self) -> None:
        self.betaald()

        resp = self.bon(Client())

        self.assertNotEqual(resp.status_code, 200)

    def test_andere_bakkerij_krijgt_deze_bon_niet(self) -> None:
        self.betaald()
        vreemde = User.objects.create_user(username="vreemde", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=vreemde, tenant=self.other_tenant, role=TenantStaff.ROLE_CASHIER
        )
        client = Client()
        client.login(username="vreemde", password="pw")  # noqa: S106
        client.cookies[DEVICE_TOKEN_COOKIE] = "device-token-ccv"

        resp = self.bon(client)

        self.assertNotIn("KLANTBON", resp.content.decode())
        self.assertNotEqual(resp.status_code, 200)
