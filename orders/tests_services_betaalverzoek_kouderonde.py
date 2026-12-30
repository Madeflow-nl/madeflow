"""Koude blik 11 dec 2026 op betaalverzoek opnieuw: elk scenario nagespeeld.

HOOG 1: link en auto-annulering lopen gelijk af; betaling na annulering geeft een alert.
HOOG 2: not_paid-order betaald via de link is echt betaald; dubbel geld geeft een alert.
MIDDEL 4: betaling op een al gearchiveerde link geeft een alert, niet alleen Sentry.
Mollie is gemockt; de cron en de webhook draaien echt.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from core.models import ActivityLog
from core.test_base import FrozenTimeMixin
from orders.models import Order
from orders.services import order_payment_link_opnieuw as opnieuw
from orders.services.order_payment_link import link_vervalt_op
from orders.tests_services_betaalverzoek_opnieuw import _Basis, _mollie
from payments.models import Payment

_ALERT = "payment_without_order_activation"


def _betaalde_link(bedrag: str = "110.00") -> dict[str, object]:
    return {"paidAt": "2026-12-11T10:00:00+00:00", "amount": {"currency": "EUR", "value": bedrag}}


class _Kouderonde(_Basis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.order_expiry_days = 3
        self.tenant.save(update_fields=["order_expiry_days"])
        # Mail-wachtrij isoleren: de annulering en de betaling sturen klantmails.
        for doel in (
            "orders.services._order_confirmation_email.enqueue_klantmail",
            "orders.services._order_status_email.enqueue_new_order_notification",
        ):
            p = patch(doel, return_value=True)
            p.start()
            self.addCleanup(p.stop)

    def _ouder_maken(self, order: Order, **delta: float) -> Order:
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(**delta))
        order.refresh_from_db()
        return order

    def _webhook(self, client: MagicMock, link_id: str) -> None:
        with patch("mollie.api.client.Client", return_value=client):
            response = Client().post(reverse("api:payments-order-webhook"), {"id": link_id})
        self.assertEqual(response.status_code, 200)

    def _alerts(self, order: Order) -> int:
        return Alert.objects.filter(
            alert_type=_ALERT, related_object_type="order", related_object_id=order.pk
        ).count()


class LooptijdSluitAanOpAnnuleringTests(_Kouderonde):
    """HOOG 1."""

    def test_link_vervalt_op_aanmaak_plus_termijn_bij_pending(self) -> None:
        self._ouder_maken(self.order, days=1)
        self.assertEqual(link_vervalt_op(self.order), self.order.created_at + timedelta(days=3))

    def test_link_vervalt_op_nu_plus_termijn_bij_afgeronde_not_paid(self) -> None:
        order = self._ouder_maken(
            self._order(status="completed", payment_method="not_paid"), days=10
        )
        verschil = link_vervalt_op(order) - (timezone.now() + timedelta(days=3))
        self.assertLess(abs(verschil.total_seconds()), 5)

    def test_opnieuw_sturen_geeft_link_tot_het_annuleermoment(self) -> None:
        self._ouder_maken(self.order, days=1)
        client = _mollie()
        uitkomst, _enqueue = self._stuur(client)

        self.assertEqual(uitkomst.status, opnieuw.VERSTUURD)
        verwacht = (self.order.created_at + timedelta(days=3)).replace(microsecond=0)
        payload = client.payment_links.create.call_args.args[0]
        self.assertEqual(payload["expiresAt"], verwacht.isoformat())

    def test_te_laat_vlak_voor_annulering_verandert_niets(self) -> None:
        self._ouder_maken(self.order, days=3, minutes=-30)  # vervalt over 30 minuten
        client = _mollie()
        uitkomst, enqueue = self._stuur(client)

        self.assertEqual(uitkomst.status, opnieuw.TE_LAAT)
        client.payment_links.get.assert_not_called()
        client.perform_http_call.assert_not_called()
        client.payment_links.create.assert_not_called()
        enqueue.assert_not_called()
        self.order.refresh_from_db()
        self.assertEqual(self.order.mollie_payment_link_id, "pl_oud")

    def test_betaling_na_auto_annulering_geeft_alert(self) -> None:
        """Cron annuleert, daarna komt de betaling van de link toch binnen."""
        self._ouder_maken(self.order, days=4)
        call_command("cancel_expired_orders", stdout=StringIO())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")

        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link()
        self._webhook(client, "pl_oud")

        self.assertEqual(self._alerts(self.order), 1)
        self.assertTrue(Payment.objects.filter(order=self.order, status="paid").exists())
        self.order.refresh_from_db()
        self.assertEqual(self.order.status, "cancelled")


class NotPaidBetaaldViaLinkTests(_Kouderonde):
    """HOOG 2."""

    def setUp(self) -> None:
        super().setUp()
        self.order = self._order(
            status="processing",
            payment_method="not_paid",
            payment_link_url="",
            mollie_payment_link_id=None,
        )

    def test_betaling_via_link_zet_order_op_betaald(self) -> None:
        uitkomst, _enqueue = self._stuur(_mollie())
        self.assertEqual(uitkomst.status, opnieuw.VERSTUURD)
        self.order.refresh_from_db()
        self.assertFalse(self.order.is_paid)

        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link()
        self._webhook(client, "pl_nieuw")

        order = Order.objects.get(pk=self.order.pk)
        self.assertEqual(order.payment_method, "not_paid")  # omzet blijft op het afronddag-pad
        self.assertTrue(order.is_paid)
        self.assertEqual(order.outstanding_balance, Decimal("0"))
        self.assertEqual(order.packing_slip_payment_text, "Betaald")
        self.assertEqual(self._alerts(order), 0)

    def test_eerst_balie_dan_link_geeft_alert_en_boekt_niets(self) -> None:
        self._stuur(_mollie())
        from payments.counter_payment_service import record_counter_payment

        record_counter_payment(order=self.order, method="contant", amount=self.order.total)

        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link()
        self._webhook(client, "pl_nieuw")

        dubbel = Alert.objects.get(
            alert_type="payment_double_paid", related_object_id=self.order.pk
        )
        self.assertIn("terugbetalen", dubbel.title)
        self.assertIn("Stort EUR 110,00 terug", dubbel.message)
        self.assertTrue(
            ActivityLog.objects.filter(action="betaling_dubbel", target_id=self.order.pk).exists()
        )
        self.assertEqual(Payment.objects.filter(order=self.order, status="paid").count(), 1)
        self.assertEqual(Order.objects.get(pk=self.order.pk).payment_method, "contant")

    def test_webhook_herhaling_na_betaling_geeft_geen_alert(self) -> None:
        self._stuur(_mollie())
        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link()
        self._webhook(client, "pl_nieuw")
        client.payment_links.get.reset_mock()

        self._webhook(client, "pl_nieuw")

        client.payment_links.get.assert_not_called()
        self.assertEqual(self._alerts(self.order), 0)
        self.assertEqual(Payment.objects.filter(order=self.order, status="paid").count(), 1)


class GearchiveerdeLinkAlertTests(_Kouderonde):
    """MIDDEL 4: betaling tussen paidAt-controle en archiveren."""

    def test_betaling_op_gearchiveerde_link_geeft_alert(self) -> None:
        self._stuur(_mollie())  # pl_oud gearchiveerd, pl_nieuw actief
        self.assertTrue(
            ActivityLog.objects.filter(
                action=opnieuw.ACTIE_OPNIEUW, changes__oude_link_id="pl_oud"
            ).exists()
        )

        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link("45.00")
        with self.assertLogs("orders.services.order_payment_link_opnieuw", level="ERROR"):
            self._webhook(client, "pl_oud")

        alert = Alert.objects.get(alert_type=_ALERT, related_object_id=self.order.pk)
        self.assertIn("45,00", alert.message)
        self.assertFalse(Payment.objects.filter(order=self.order).exists())


class OmzetNaBetalingViaLinkTests(FrozenTimeMixin, _Kouderonde):
    """Hertest 11 dec 2026: link gestuurd en afgerond op dag 1, betaald op dag 12.

    De order houdt ``not_paid``, dus de omzet hoort bij de afronddag (paid_later in
    revenue_selection) en staat nooit "nergens": de thuis-controle ziet hem tot hij
    geboekt is, en een (her)boeking van dag 1 neemt hem op.
    """

    def test_omzet_landt_op_de_afronddag(self) -> None:
        from datetime import datetime, time

        from orders.models import OrderLine
        from orders.services.accounting_home_check import paid_without_home
        from orders.services.daily_revenue import generate_daily_revenue, orders_for_day
        from products.models import Product

        dag1 = timezone.localdate() - timedelta(days=11)
        dag12 = timezone.localdate()
        afgerond = timezone.make_aware(datetime.combine(dag1, time(12, 0)))
        order = self._order(
            status="processing",
            payment_method="not_paid",
            payment_link_url="",
            mollie_payment_link_id=None,
        )
        product = Product.objects.create(
            tenant=self.tenant,
            name="Speculaas",
            sku="SPEC1",
            is_active=True,
            vat_category=self.vat_laag,
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("110.00"),
            total_price=Decimal("110.00"),
            total_tax=Decimal("9.08"),
            tax_rate=Decimal("0.0900"),
        )
        # Dag 1: betaalverzoek gestuurd terwijl de order open is, daarna afgerond.
        self.order = order
        self._stuur(_mollie())
        Order.objects.filter(pk=order.pk).update(
            status="completed", completed_at=afgerond, order_date=afgerond, created_at=afgerond
        )
        self.order = Order.objects.get(pk=order.pk)

        # Dag 1 zonder betaling: niet in de dagomzet (de bakker koos nog niets).
        self.assertNotIn(self.order, orders_for_day(self.tenant, dag1))

        # Dag 12: de klant betaalt de link.
        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link()
        self._webhook(client, "pl_nieuw")
        self.order = Order.objects.get(pk=self.order.pk)
        self.assertEqual(self.order.payment_method, "not_paid")
        self.assertTrue(self.order.is_paid)

        # De omzet hoort bij dag 1, niet bij dag 12, en is zichtbaar tot hij geboekt is.
        self.assertIn(self.order, orders_for_day(self.tenant, dag1))
        self.assertNotIn(self.order, orders_for_day(self.tenant, dag12))
        self.assertIn(self.order, paid_without_home(self.tenant))

        # Herboeking van dag 1 neemt hem op; daarna is hij thuis.
        generate_daily_revenue(self.tenant, dag1)
        self.order.refresh_from_db()
        dagomzet = self.order.daily_revenue
        assert dagomzet is not None
        self.assertEqual(dagomzet.date, dag1)
        self.assertNotIn(self.order, paid_without_home(self.tenant))
