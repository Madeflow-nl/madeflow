"""Read-side: de gratis regel van een actiecode landt overal als gewone regel van € 0,00.

Factuur, pakbon, bevestigingsmail, dagomzet, herroeping en retour ("alles terug")
hoeven niets te weten van actiecodes; deze tests borgen dat dat zo blijft.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.context._helpers import _build_order_lines
from orders.models import OrderLine, PickupLocation, Retour, RetourRegel, RetourStatus
from orders.packing_slip_context import drop_zero_shipping_lines
from orders.services.daily_revenue import _aggregate_revenue
from orders.services.herroeping import _stukprijs_incl
from orders.services.invoice_service import create_invoice_for_order
from orders.services.order_create import OrderLineInput, create_order
from orders.services.retour_terugbetalen import _hele_bestelling_terug
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice
from promotions.models import PromoCode
from promotions.services.redemption import prepare_promo_redemption


class PromoReadSideTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        t = self.tenant
        t.promo_codes_enabled = True
        t.kvk_number, t.btw_number, t.iban = "12345678", "NL000000000B01", "NL91ABNA0417164300"
        t.save()
        self.reward = self._product("Tarwebloem", "13.25", variant_name="5 kg")
        self.mandje = self._product("Rijsmandje", "25.00")
        PromoCode.objects.create(
            tenant=t,
            code="GRAANBROEDERS5",
            reward_product=self.reward,
            min_amount_incl=Decimal("50.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
        )
        promo = prepare_promo_redemption(t, "GRAANBROEDERS5", "anne@example.com")
        self.order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.mandje.pk, quantity=2)],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=t,
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=PickupLocation.objects.create(tenant=t, name="Winkel"),
            promo=promo,
        )
        self.gratis = self.order.lines.get(product=self.reward)

    def _product(self, naam: str, incl: str, **velden: object) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag, **velden
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=incl_to_excl(Decimal(incl), self.vat_laag.rate),
        )
        return product

    def test_invoice_has_free_line_and_same_total(self) -> None:
        invoice = create_invoice_for_order(self.order, self.tenant)
        items = [i for i in invoice.line_items if i.get("product_id") == self.reward.pk]
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["product_name"], "Tarwebloem (5 kg)")
        self.assertEqual((items[0]["line_total"], items[0]["line_tax"]), ("0.00", "0.00"))
        self.assertEqual(invoice.total_incl_vat, self.order.total)

    def test_packing_slip_keeps_free_product(self) -> None:
        lines = list(self.order.lines.select_related("product"))
        self.assertIn(self.gratis, drop_zero_shipping_lines(lines))

    def test_confirmation_mail_shows_zero_line(self) -> None:
        rows = [r for r in _build_order_lines(self.order) if r["line_id"] == self.gratis.pk]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["variant_name"], "5 kg")
        self.assertIn("0,00", rows[0]["line_total"])

    def test_daily_revenue_adds_nothing(self) -> None:
        lines = list(self.order.lines.select_related("product"))
        with_free = _aggregate_revenue([self.order], lines)[2]
        without = _aggregate_revenue([self.order], [ln for ln in lines if ln != self.gratis])[2]
        self.assertEqual(with_free, without)
        self.assertEqual(with_free, Decimal("50.00"))

    def test_withdrawal_refunds_nothing_for_the_gift(self) -> None:
        self.assertEqual(_stukprijs_incl(self.gratis), Decimal("0.00"))

    def test_return_all_paid_products_counts_as_whole_order(self) -> None:
        betaald = self.order.lines.get(product=self.mandje)
        retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, status=RetourStatus.ONTVANGEN
        )
        RetourRegel.objects.create(retour=retour, orderregel=betaald, aantal=2, ontvangen_aantal=2)
        regels: list[OrderLine] = list(self.order.lines.select_related("product"))
        self.assertTrue(_hele_bestelling_terug(retour, regels))
