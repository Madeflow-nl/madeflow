"""De poort "Herhaal automatisch" voor een klant met 100% korting (14 nov 2026).

Zonder rekening-vinkje en zonder incasso mag hij alleen als de bestelling echt
niets kost (afhalen, bedrag nul). Zonder bestelling (checkout, lijst) is dat
voorlopig: afhalen mag de knop tonen, bezorgen niet. Zie
``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.contrib.auth.models import User
from django.core.cache import cache
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from orders.models.order_line import OrderLine
from products.models import Product, ProductOption, ProductPrice
from recurring_orders.services.self_start import can_start_recurring, evaluate_recurring_start


class PoortVoorNulklantTests(MadeFlowTestCase):
    """Incasso staat uit bij de bakkerij; de klant heeft geen rekening."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.account = CustomerAccount.objects.create(
            user=User.objects.create_user(username="nul", password="pw"),
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
            discount_percentage=Decimal("100.00"),
        )
        location = PickupLocation.objects.create(tenant=self.tenant, name="Bakkerij", address="x")
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 1),
            pickup_location=location,
        )
        self.regel = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("0.00"),
            total_price=Decimal("0.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.0900"),
        )

    def _poort(self, **kwargs: object) -> bool:
        return evaluate_recurring_start(self.tenant, self.customer, self.account, **kwargs).allowed  # type: ignore[arg-type]

    def test_het_account_alleen_opent_niets(self) -> None:
        """Het percentage is geen bewijs: de account-poort zelf blijft dicht."""
        self.assertFalse(can_start_recurring(self.tenant, self.customer, self.account))

    def test_bestelling_van_nul_mag_starten(self) -> None:
        self.assertTrue(self._poort(order=self.order))

    def test_bestelling_met_optie_met_meerprijs_is_bij_volle_korting_gratis(self) -> None:
        optie = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        self.regel.selected_options = [{"id": str(optie.pk), "name": "Gesneden", "price": "0.50"}]
        self.regel.save(update_fields=["selected_options"])
        self.assertTrue(self._poort(order=self.order))

    def test_zonder_bestelling_mag_afhalen_voorlopig(self) -> None:
        self.assertTrue(self._poort(fulfilment_type="pickup"))
        self.assertTrue(self._poort())

    def test_zonder_bestelling_mag_bezorgen_niet(self) -> None:
        self.assertFalse(self._poort(fulfilment_type="delivery"))

    def test_gewone_klant_zonder_rekening_en_zonder_incasso_mag_niet(self) -> None:
        """Regressie: de uitzondering geldt alleen bij 100% korting."""
        self.account.discount_percentage = Decimal("50.00")
        self.account.save(update_fields=["discount_percentage"])
        self.assertFalse(self._poort(order=self.order))
        self.assertFalse(self._poort(fulfilment_type="pickup"))
