"""Regressie-vangnet: shop bestellingen-pagina toont order_date, niet created_at.

WooCommerce-migratie zet created_at op de importdatum, terwijl order_date de
oorspronkelijke besteldatum bevat. Voor de fix toonde de shop-pagina alle
geimporteerde orders op de importdatum (bij een bakkerij: 6-4-2026 voor
1425 orders), wat verwarrend was voor klanten met historische bestellingen.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal

from django.test import override_settings

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine
from products.models import Product, ProductPrice, VatCategory


@override_settings(ROOT_URLCONF="shop.urls")
class BestellingenDateDisplayTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )
        self.client.force_login(self.user)  # login na het toekennen van klantrechten
        self.vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="laag",
            defaults={"name": "Laag", "rate": Decimal("0.0900")},
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Croissant",
            sku="CR-001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,
            price=Decimal("2.50"),
        )

    def _make_order(self, order_date: datetime, total: str = "10.00") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="mollie",
            total=Decimal(total),
            total_tax=Decimal("0.83"),
            fulfilment_type="pickup",
            order_date=order_date,
        )

    def test_order_date_shown_not_created_at(self) -> None:
        order = self._make_order(datetime(2025, 4, 25, 10, 0, tzinfo=UTC))
        # Pickup_date is wat de klant ziet in het card-header (effective_date).
        Order.objects.filter(pk=order.pk).update(
            pickup_date=date(2025, 4, 25),
            created_at=datetime(2026, 4, 6, 9, 44, tzinfo=UTC),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("2.50"),
            total_price=Decimal("2.50"),
        )
        response = self.client.get("/account/bestellingen/")
        # Past-card toont 'Afgehaald op 25 april 2025' (effective_date).
        self.assertContains(response, "25 april 2025")
        # Created_at-datum (importdatum) mag nergens voorkomen.
        self.assertNotContains(response, "06-04-2026")
        self.assertNotContains(response, "6 april 2026")

    def test_orders_sorted_by_order_date_desc(self) -> None:
        """WOO-batch met dezelfde import-created_at moet op order_date sorteren.

        Voorheen sorteerde de view op -created_at: alle WOO-orders deelden de
        importdatum, dus de klant zag binnen die batch de chronologisch
        omgekeerde volgorde (oudste bovenaan).
        """
        import_date = datetime(2026, 4, 6, 9, 44, tzinfo=UTC)
        oud = self._make_order(datetime(2025, 2, 10, 10, 0, tzinfo=UTC), total="5.00")
        nieuw = self._make_order(datetime(2025, 9, 24, 10, 0, tzinfo=UTC), total="30.00")
        # Pickup-datums conform order_date zodat past-sortering klopt (op effective_date).
        Order.objects.filter(pk=oud.pk).update(
            pickup_date=date(2025, 2, 10), created_at=import_date
        )
        Order.objects.filter(pk=nieuw.pk).update(
            pickup_date=date(2025, 9, 24), created_at=import_date
        )
        response = self.client.get("/account/bestellingen/")
        past = response.context["overview"].past
        self.assertEqual(past[0].order.pk, nieuw.pk, "nieuwste bovenaan")
        self.assertEqual(past[1].order.pk, oud.pk, "oudste daaronder")
