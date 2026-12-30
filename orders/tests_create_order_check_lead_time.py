"""create_order(check_lead_time=False): besteltermijn per product overslaan (reserveer direct).

Een brood dat al in de winkel ligt, mag vandaag gereserveerd worden, ook als het
een eigen besteltermijn heeft. De kalenderdag van het product blijft gelden.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import Product, ProductPrice

# FrozenTimeMixin: woensdag 6 mei 2026 12:00.
VANDAAG = date(2026, 5, 6)


class CreateOrderCheckLeadTimeTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )

    def _product(self, **fields: Any) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name="Desem",
            sku="DESEM-LT",
            is_active=True,
            vat_category=self.vat_laag,
            **fields,
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("5.00")
        )
        return product

    def _bestel(self, product: Product, **kwargs: Any) -> Order:
        order, _token = create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=product.pk, quantity=1)],
            fulfilment_type="pickup",
            payment_method="cod",
            tenant=self.tenant,
            pickup_date=VANDAAG,
            pickup_location=self.location,
            skip_capacity_check=True,
            **kwargs,
        )
        return order

    def test_besteltermijn_weigert_vandaag_standaard(self) -> None:
        with self.assertRaisesMessage(ValueError, "Desem"):
            self._bestel(self._product(min_order_cutoff_days=1))

    def test_besteltermijn_overslaan_laat_vandaag_toe(self) -> None:
        order = self._bestel(self._product(min_order_cutoff_days=1), check_lead_time=False)
        self.assertEqual(order.pickup_date, VANDAAG)

    def test_kalenderdag_blijft_gelden_zonder_besteltermijn(self) -> None:
        alleen_vrijdag = self._product(available_days=[5])
        with self.assertRaisesMessage(ValueError, "Desem"):
            self._bestel(alleen_vrijdag, check_lead_time=False)
