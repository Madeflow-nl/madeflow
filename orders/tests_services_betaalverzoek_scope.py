"""Tweede koude blik 11 dec 2026: de knop alleen bij een open bestelling (productowner "1a").

H1 factuur, H2 split, M3 klantkant, M4 afgerond/geen omzet, M5 bijbetaling. Elk scenario
wordt nagespeeld; Mollie is gemockt, de webhook en de split-validatie draaien echt.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from orders.models import Invoice, Order, OrderLine
from orders.models.no_revenue import OrderNoRevenue
from orders.services import order_payment_link_opnieuw as opnieuw
from orders.tests_services_betaalverzoek_opnieuw import _Basis, _mollie
from payments.models import Payment
from products.models import Product


def _betaalde_link(bedrag: str = "110.00") -> dict[str, object]:
    return {"paidAt": "2026-12-11T10:00:00+00:00", "amount": {"currency": "EUR", "value": bedrag}}


class _Scope(_Basis):
    def setUp(self) -> None:
        super().setUp()
        for doel in (
            "orders.services._order_confirmation_email.enqueue_klantmail",
            "orders.services._order_status_email.enqueue_new_order_notification",
        ):
            p = patch(doel, return_value=True)
            p.start()
            self.addCleanup(p.stop)

    def _not_paid_open(self) -> Order:
        return self._order(
            status="processing",
            payment_method="not_paid",
            payment_link_url="",
            mollie_payment_link_id=None,
        )

    def _webhook(self, client: MagicMock, link_id: str) -> None:
        with patch("mollie.api.client.Client", return_value=client):
            response = Client().post(reverse("api:payments-order-webhook"), {"id": link_id})
        self.assertEqual(response.status_code, 200)

    def _betaal_via_link(self) -> None:
        self._stuur(_mollie())
        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link()
        self._webhook(client, "pl_nieuw")
        self.order = Order.objects.get(pk=self.order.pk)

    def _niet_toegestaan(self) -> None:
        client = _mollie()
        uitkomst, enqueue = self._stuur(client)
        self.assertEqual(uitkomst.status, opnieuw.NIET_TOEGESTAAN)
        client.payment_links.create.assert_not_called()
        client.perform_http_call.assert_not_called()
        enqueue.assert_not_called()


class AlleenOpenBestellingTests(FrozenTimeMixin, _Scope):
    """Service-poort, niet alleen de template."""

    def test_open_not_paid_mag(self) -> None:
        self.order = self._not_paid_open()
        self.assertTrue(opnieuw.betaalverzoek_opnieuw_mogelijk(self.order))

    def test_h1_gefactureerd_niet(self) -> None:
        """Factuur: de klant betaalt via de factuurlink, anders dubbel betaalbaar."""
        self.order = self._not_paid_open()
        factuur = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-1",
            invoice_date=timezone.localdate(),
            due_date=timezone.localdate() + timedelta(days=14),
            total_excl_vat=Decimal("100.92"),
            total_vat=Decimal("9.08"),
            total_incl_vat=Decimal("110.00"),
            recipient_snapshot={"name": "Test Klant", "email": "test@example.com"},
        )
        Order.objects.filter(pk=self.order.pk).update(invoice=factuur)
        self.order = Order.objects.get(pk=self.order.pk)
        self.assertFalse(opnieuw.betaalverzoek_opnieuw_mogelijk(self.order))
        self._niet_toegestaan()

    def test_m4_afgerond_niet(self) -> None:
        self.order = self._order(status="completed", payment_method="not_paid")
        self._niet_toegestaan()

    def test_m4_geen_omzet_niet(self) -> None:
        self.order = self._not_paid_open()
        OrderNoRevenue.objects.create(tenant=self.tenant, order=self.order, note="Gift")
        self.order = Order.objects.get(pk=self.order.pk)
        self._niet_toegestaan()

    def test_h2_splitmoeder_en_kind_niet(self) -> None:
        moeder = self._not_paid_open()
        Order.objects.filter(pk=moeder.pk).update(is_split_parent=True)
        self.order = Order.objects.get(pk=moeder.pk)
        self._niet_toegestaan()

        self.order = self._order(
            status="processing", payment_method="not_paid", split_parent=moeder
        )
        self._niet_toegestaan()

    def test_detail_toont_geen_knop_bij_afgerond(self) -> None:
        self.order = self._order(status="completed", payment_method="not_paid")
        response = self.client.get(reverse("orders:detail", kwargs={"order_id": self.order.pk}))
        self.assertNotContains(response, 'data-testid="betaalverzoek-opnieuw"')


class SplitNaBetalingTests(_Scope):
    """H2, tweede helft: een via de link betaalde order niet stil splitsen."""

    def _split_fouten(self) -> list[str]:
        from orders.services.order_split import OrderSplitService

        product = Product.objects.create(
            tenant=self.tenant, name="Brood", sku="B1", is_active=True, vat_category=self.vat_laag
        )
        regel = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("55.00"),
            total_price=Decimal("110.00"),
            total_tax=Decimal("9.08"),
            tax_rate=Decimal("0.0900"),
        )
        uitslag = OrderSplitService().validate_split_allocation(
            self.order, 2, {regel.pk: {"0": 1, "1": 1}}
        )
        self.assertFalse(uitslag["valid"])
        return [str(e) for e in uitslag["errors"]]

    def test_betaald_via_link_niet_splitsen(self) -> None:
        self.order = self._not_paid_open()
        self._betaal_via_link()
        self.assertTrue(self.order.is_paid)
        self.assertIn("betaalverzoek", self._split_fouten()[0])

    def test_openstaande_link_niet_splitsen(self) -> None:
        self.order = self._not_paid_open()
        self._stuur(_mollie())
        self.order = Order.objects.get(pk=self.order.pk)
        self.assertIn("betaalverzoek", self._split_fouten()[0])


class KlantkantZelfdeBronTests(_Scope):
    """M3: mail, Mijn bestellingen en klantwijziging lezen dezelfde bron."""

    def test_mail_toont_voldaan(self) -> None:
        from notifications.context._helpers import _get_payment_display

        self.order = self._not_paid_open()
        self.assertFalse(_get_payment_display(self.order)["paid"])
        self._betaal_via_link()
        weergave = _get_payment_display(self.order)
        self.assertTrue(weergave["paid"])
        self.assertIn("Voldaan", str(weergave["value"]))

    def test_klant_mag_niet_verlagen(self) -> None:
        from orders.services.prepaid_edit import ensure_prepaid_edit_allowed, is_online_prepaid

        self.order = self._not_paid_open()
        self.assertFalse(is_online_prepaid(self.order))
        ensure_prepaid_edit_allowed(self.order, Decimal("-10.00"))  # nog niet betaald: mag

        self._betaal_via_link()
        self.assertTrue(is_online_prepaid(self.order))
        with self.assertRaises(ValueError):
            ensure_prepaid_edit_allowed(self.order, Decimal("-10.00"))

    def test_orderkaart_toont_betaald(self) -> None:
        from django.template.loader import render_to_string

        from orders.services.account_orders_overview import OrderCardData

        self.order = self._not_paid_open()

        def kaart() -> str:
            data = OrderCardData(
                order=self.order,
                effective_date=None,
                relative_label="",
                location_label="",
                location_value="",
                is_editable=False,
                cart_items=[],
                reorder_element_id="r1",
                reorder_skipped_count=0,
                is_past=False,
                past_line="",
                status_label="In behandeling",
                uit_vaste_bestelling=False,
            )
            with self.settings(ROOT_URLCONF="shop.urls"):
                html = render_to_string("shop/account/_order_card.html", {"data": data})
            return " ".join(html.split())

        self.assertIn('class="aoc-payment">Nog niet betaald<', kaart())
        self._betaal_via_link()
        self.assertIn('class="aoc-payment">Betaald<', kaart())


class BijbetalingTeltNietTests(_Scope):
    """M5: een betaalde bijbetaling (purpose=modification) is geen 'al betaald'."""

    def _bijbetaling(self) -> None:
        Payment.objects.create(
            order=self.order,
            status="paid",
            amount=Decimal("5.00"),
            method="mollie",
            purpose=Payment.PURPOSE_MODIFICATION,
        )

    def test_knop_blijft_mogelijk(self) -> None:
        self.order = self._not_paid_open()
        self._bijbetaling()
        self.assertTrue(opnieuw.betaalverzoek_opnieuw_mogelijk(self.order))

    def test_linkbetaling_wordt_geboekt_niet_dubbel(self) -> None:
        from alerts.models import Alert

        self.order = self._not_paid_open()
        self._stuur(_mollie())
        self._bijbetaling()
        client = _mollie()
        client.payment_links.get.return_value = _betaalde_link()
        self._webhook(client, "pl_nieuw")
        self.assertTrue(
            Payment.objects.filter(
                order=self.order, status="paid", purpose=Payment.PURPOSE_ORDER
            ).exists()
        )
        self.assertFalse(Alert.objects.filter(alert_type="payment_double_paid").exists())
        self.assertTrue(Order.objects.get(pk=self.order.pk).is_paid)
