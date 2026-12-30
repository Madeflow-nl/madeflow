"""Wezen en herstel bij een CCV-pin (CCV_5c).

Regel 5 van ADR-0020: wat bij de aanbieder nog leeft wordt lokaal nooit ingetrokken. Bij
CCV kan de klant op de terminal nog betalen nadat de kassa iets anders deed, dus een
weespin gaat opzij en de echte uitkomst landt later. Plus de dossiercases over
onderbreking (Q1G, H1B, H2A).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.core.management import call_command
from django.utils import timezone

from alerts.models import Alert
from kassa.tests_pin_ccv import _TRANSPORT, AntwoordKwijt, CcvKassaFixture
from orders.models import Order
from orders.services.order_cancel import OrderCancelService
from payments.ccv_cleanup import refresh_pending_ccv_payments
from payments.ccv_wire import CcvTransportError
from payments.models import Payment, PinAttemptEvent
from payments.pin_alerts import ALERT_DOUBLE_PAYMENT
from payments.services_terminal import cancel_orphan_pos_payments

_TIEN_SECONDEN = timedelta(seconds=10)


def _opruimronde() -> Any:
    return refresh_pending_ccv_payments(older_than=timezone.now() + timedelta(minutes=1), limit=50)


class WeespinTests(CcvKassaFixture):
    def test_weespin_van_ccv_gaat_opzij_en_wordt_niet_lokaal_ingetrokken(self) -> None:
        payment = self.gestart("9.00")

        gesloten = cancel_orphan_pos_payments(self.bestelling(payment))

        payment.refresh_from_db()
        self.assertEqual(gesloten, 0)
        self.assertEqual(payment.status, "pending")
        self.assertIsNotNone(payment.pos_set_aside_at)
        regel = PinAttemptEvent.objects.filter(payment_id=payment.pk).latest("pk")
        self.assertEqual(
            (regel.kind, regel.source, regel.detail),
            ("set_aside", "cleanup", {"reason": "order_settled"}),
        )

    def test_tweede_keer_opruimen_schrijft_geen_tweede_regel(self) -> None:
        payment = self.gestart("9.00")
        order = self.bestelling(payment)
        cancel_orphan_pos_payments(order)
        regels = PinAttemptEvent.objects.filter(payment_id=payment.pk).count()

        cancel_orphan_pos_payments(order)

        self.assertEqual(PinAttemptEvent.objects.filter(payment_id=payment.pk).count(), regels)

    def test_opzijgezette_weespin_blokkeert_geen_volgende_klant(self) -> None:
        payment = self.gestart("9.00")
        cancel_orphan_pos_payments(self.bestelling(payment))
        self.ccv.advance(_TIEN_SECONDEN)

        self.assertEqual(self.status(self.gestart("20.00")), "paid")

    def test_geannuleerde_bestelling_waarop_ccv_alsnog_betaalt_blijft_niet_stil(self) -> None:
        """De klant tikte toch nog; het geld is binnen op een geannuleerde bestelling."""
        payment = self.gestart("9.00")
        OrderCancelService().cancel(
            self.bestelling(payment), reason="Klant liep weg", notify_customer=False
        )
        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        self.ccv.advance(_TIEN_SECONDEN)

        _opruimronde()

        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="payment_without_order_activation", is_read=False
            ).exists()
        )

    def test_contant_afgerekend_en_daarna_toch_gepind_geeft_een_melding_dubbel_betaald(
        self,
    ) -> None:
        payment = self.gestart("9.00")
        order = self.bestelling(payment)
        Payment.objects.create(
            order=order, amount=order.total, status="paid", method="contant", paid_at=timezone.now()
        )
        Order.objects.filter(pk=order.pk).update(status="completed", payment_method="contant")
        cancel_orphan_pos_payments(order)
        self.ccv.advance(_TIEN_SECONDEN)

        _opruimronde()

        payment.refresh_from_db()
        self.assertEqual(payment.status, "paid")
        (melding,) = Alert.objects.filter(alert_type=ALERT_DOUBLE_PAYMENT, is_read=False)
        self.assertEqual(melding.tenant, self.tenant)
        self.assertIn("twee keer", melding.message)

    def test_gewone_betaalde_pin_geeft_geen_melding_dubbel_betaald(self) -> None:
        self.status(self.gestart("20.00"))

        self.assertFalse(Alert.objects.filter(alert_type=ALERT_DOUBLE_PAYMENT).exists())

    def test_weespin_die_bij_ccv_mislukt_wordt_alsnog_lokaal_dood(self) -> None:
        payment = self.gestart("10.00")
        cancel_orphan_pos_payments(self.bestelling(payment))
        self.ccv.advance(_TIEN_SECONDEN)

        _opruimronde()

        payment.refresh_from_db()
        self.assertEqual(payment.status, "failed")


class VerlatenBestellingTests(CcvKassaFixture):
    def ruim_op(self) -> str:
        uit = StringIO()
        call_command("opschonen_verlaten_pin_orders", "--older-than-minutes", "0", stdout=uit)
        return uit.getvalue()

    def test_verlaten_bestelling_met_betaalwijze_ccv_wordt_gevonden_en_de_pin_blijft_leven(
        self,
    ) -> None:
        payment = self.gestart("9.00")

        self.ruim_op()

        order = self.bestelling(payment)
        payment.refresh_from_db()
        self.assertEqual((order.payment_method, order.status), ("ccv", "cancelled"))
        self.assertEqual(payment.status, "pending")
        self.assertIsNotNone(payment.pos_set_aside_at)

    def test_bestelling_zonder_betaling_wordt_opgeruimd(self) -> None:
        """Pin gestart zonder CCV-sleutel: de bestelling bestaat, de betaling niet."""
        from payments.models import TenantPaymentSettings

        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(ccv_api_key="")
        with self.assertLogs("kassa", "ERROR"):
            self.assertEqual(self.start("20.00").status_code, 502)
        order = Order.objects.get(tenant=self.tenant, fulfilment_type="counter")
        self.assertFalse(order.payments.exists())

        self.ruim_op()

        order.refresh_from_db()
        self.assertEqual(order.status, "cancelled")

    def test_betaalde_bestelling_wordt_nooit_opgeruimd(self) -> None:
        payment = self.gestart("20.00")
        self.status(payment)

        self.ruim_op()

        self.assertEqual(self.bestelling(payment).status, "completed")


class OnzekerePogingTests(CcvKassaFixture):
    def onzeker(self) -> Payment:
        self.hang_in(AntwoordKwijt(self.ccv))
        with self.assertLogs("payments", "WARNING"):
            self.assertEqual(self.start("20.00", str(uuid4())).status_code, 400)
        payment = Payment.objects.get(method="pointofsale")
        self.assertEqual(payment.provider_creation_status, "ambiguous")
        return payment

    def maak_oud(self, payment: Payment, uren: int) -> None:
        Payment.objects.filter(pk=payment.pk).update(
            created_at=timezone.now() - timedelta(hours=uren)
        )

    def test_onzekere_poging_binnen_24_uur_blijft_leven_bij_een_volgende_klant(self) -> None:
        """CCV's venster is 24 uur; twee uur oud is bij Mollie al voorbij, hier niet."""
        payment = self.onzeker()
        self.maak_oud(payment, 2)

        self.gestart_volgende()

        payment.refresh_from_db()
        self.assertEqual(payment.status, "pending")
        self.assertIsNotNone(payment.pos_set_aside_at)

    def test_onzekere_poging_na_24_uur_wordt_afgewezen(self) -> None:
        payment = self.onzeker()
        self.maak_oud(payment, 25)

        self.gestart_volgende()

        payment.refresh_from_db()
        self.assertEqual((payment.status, payment.provider_creation_status), ("failed", "rejected"))

    def gestart_volgende(self) -> None:
        resp = self.start("30.00")
        self.assertEqual(resp.status_code, 200, resp.content)


class OnderbrekingTests(CcvKassaFixture):
    def test_terminal_antwoordt_niet_en_daarna_kan_er_gewoon_gepind_worden(self) -> None:
        """Dossiercase Q1G."""
        with (
            patch(_TRANSPORT, side_effect=CcvTransportError("ConnectTimeout")),
            self.assertLogs("payments", "WARNING"),
        ):
            self.assertEqual(self.start("20.00").status_code, 400)
        self.assertEqual(self.ccv.requests, [])
        hangend = Payment.objects.get(method="pointofsale")
        self.assertEqual(hangend.status, "pending")  # onzeker: niets geboekt, niet afgewezen

        self.assertEqual(self.status(self.gestart("30.00")), "paid")

    def test_kaart_blijft_zitten_na_vijf_minuten_haalt_de_statuscheck_de_uitkomst_op(self) -> None:
        """Dossiercase H1B: de kassa wacht en vraagt daarna de uitkomst op."""
        payment = self.gestart("9.00")
        self.assertEqual(self.status(payment), "waiting")

        self.ccv.advance(timedelta(seconds=300))

        self.assertEqual(self.status(payment), "paid")

    def test_kassa_dicht_tijdens_de_betaling_onthoudt_de_poging_en_start_geen_tweede(self) -> None:
        """Dossiercase H2A: de poging staat op de server, niet in de browser."""
        payment = self.gestart("9.00")
        self.client.logout()
        self.client.login(username="kassa1", password="pw")  # noqa: S106

        self.assertEqual(self.status(payment), "waiting")
        self.assertEqual(self.start("20.00").status_code, 400)
        self.assertEqual(self.aanroepen("/payment"), 1)

        self.ccv.advance(_TIEN_SECONDEN)
        self.assertEqual(self.status(payment), "paid")
        self.assertEqual(self.bestelling(payment).total, Decimal("9.00"))
