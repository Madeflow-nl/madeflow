"""Invariant-test voor revenue exactly-once bij splits (COMMIT_4).

De €X van een betaalde, gesplitste order telt in de dagomzet **precies 1x**,
ongeacht of de split vóór of ná de nachtelijke ``generate_daily_revenue`` valt.
Mechanisme: de betaalde split-parent blijft de omzet-drager (matcht het mollie-
pad), de ``paid_via_split_parent``-kinderen worden uitgesloten, en het bestaande
``daily_revenue__isnull``-filter borgt dat de parent maar één keer boekt.

Deze test zet ``paid_via_split_parent`` direct (de echte overerving in de split-
service komt in COMMIT_5; end-to-end via de split-flow wordt dáár getest).
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from products.models import Product, ProductCategory


def _aware(d: date) -> datetime:
    return timezone.make_aware(datetime.combine(d, datetime.min.time()))


class SplitRevenueExactlyOnceTests(MadeFlowTestCase):
    """sum(dagomzet) == ordertotaal, ongeacht split-timing of betaalstatus."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop"
        )
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        category = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", ledger_category="8001"
        )
        self.product.categories.add(category)
        self.target_date = date(2026, 3, 15)

    def _order(
        self,
        *,
        payment_method: str,
        status: str,
        incl: Decimal,
        is_split_parent: bool = False,
        paid_via_split_parent: bool = False,
        split_parent: Order | None = None,
        completed: bool = False,
    ) -> Order:
        """Maak een order met één regel waarvan de incl-som == ``incl``."""
        order_dt = _aware(self.target_date)
        tax = (incl * Decimal("0.09") / Decimal("1.09")).quantize(Decimal("0.01"))
        excl = incl - tax
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=order_dt,
            completed_at=order_dt if completed else None,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=incl,
            total_tax=tax,
            payment_method=payment_method,
            is_split_parent=is_split_parent,
            paid_via_split_parent=paid_via_split_parent,
            split_parent=split_parent,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=excl,
            total_price=excl,
            total_tax=tax,
            tax_rate=Decimal("0.0900"),
        )
        return order

    def _dagomzet_sum(self) -> Decimal:
        return sum(
            (
                dr.total_incl_vat
                for dr in DailyRevenue.objects.filter(
                    tenant=self.tenant, date=self.target_date, is_correction=False
                )
            ),
            Decimal("0.00"),
        )

    def test_a_betaalde_split_voor_nachtrun_telt_een_keer(self) -> None:
        """Split vóór de eerste run: parent draagt, kinderen uitgesloten -> 1x €10."""
        parent = self._order(
            payment_method="mollie",
            status="processing",
            incl=Decimal("10.00"),
            is_split_parent=True,
        )
        kind1 = self._order(
            payment_method="mollie",
            status="completed",
            incl=Decimal("5.01"),
            paid_via_split_parent=True,
            split_parent=parent,
            completed=True,
        )
        kind2 = self._order(
            payment_method="mollie",
            status="completed",
            incl=Decimal("4.99"),
            paid_via_split_parent=True,
            split_parent=parent,
            completed=True,
        )

        generate_daily_revenue(self.tenant, self.target_date)

        self.assertEqual(self._dagomzet_sum(), Decimal("10.00"))
        parent.refresh_from_db()
        kind1.refresh_from_db()
        kind2.refresh_from_db()
        self.assertIsNotNone(parent.daily_revenue_id)  # parent = drager
        self.assertIsNone(kind1.daily_revenue_id)  # kinderen uitgesloten
        self.assertIsNone(kind2.daily_revenue_id)

    def test_b_betaalde_split_na_nachtrun_geen_dubbel(self) -> None:
        """Split ná de eerste run: parent al geboekt -> isnull-filter voorkomt dubbel."""
        parent = self._order(payment_method="mollie", status="processing", incl=Decimal("10.00"))
        # Eerste nachtrun boekt de (nog ongesplitste) order.
        generate_daily_revenue(self.tenant, self.target_date)
        self.assertEqual(self._dagomzet_sum(), Decimal("10.00"))

        # Daarna pas gesplitst (parent al geboekt; kinderen erven de betaalstatus).
        parent.is_split_parent = True
        parent.save(update_fields=["is_split_parent"])
        self._order(
            payment_method="mollie",
            status="completed",
            incl=Decimal("5.01"),
            paid_via_split_parent=True,
            split_parent=parent,
            completed=True,
        )
        self._order(
            payment_method="mollie",
            status="completed",
            incl=Decimal("4.99"),
            paid_via_split_parent=True,
            split_parent=parent,
            completed=True,
        )

        generate_daily_revenue(self.tenant, self.target_date)

        self.assertEqual(self._dagomzet_sum(), Decimal("10.00"))

    def test_c_onbetaalde_split_kind_betaalt_contant_telt_een_keer(self) -> None:
        """Onbetaalde split: parent telt niet, het betalende kind wel -> 1x €10."""
        parent = self._order(
            payment_method="not_paid",
            status="processing",
            incl=Decimal("10.00"),
            is_split_parent=True,
        )
        # Kinderen rekenen aan de balie contant af (geen vlag: moeder was onbetaald).
        kind1 = self._order(
            payment_method="contant",
            status="completed",
            incl=Decimal("5.00"),
            split_parent=parent,
            completed=True,
        )
        kind2 = self._order(
            payment_method="contant",
            status="completed",
            incl=Decimal("5.00"),
            split_parent=parent,
            completed=True,
        )

        generate_daily_revenue(self.tenant, self.target_date)

        self.assertEqual(self._dagomzet_sum(), Decimal("10.00"))
        parent.refresh_from_db()
        kind1.refresh_from_db()
        kind2.refresh_from_db()
        self.assertIsNone(parent.daily_revenue_id)  # onbetaalde parent telt niet
        self.assertIsNotNone(kind1.daily_revenue_id)
        self.assertIsNotNone(kind2.daily_revenue_id)


class SplitRevenueTenantIsolationTests(TwoTenantTestCase):
    """De gewijzigde dagomzet-selectie blijft strikt tenant-gescoped."""

    def setUp(self) -> None:
        super().setUp()
        self.target_date = date(2026, 3, 15)

    def _order_for(self, tenant: Tenant, customer: Customer, incl: Decimal) -> Order:
        loc = PickupLocation.objects.create(tenant=tenant, name="Winkel", type="shop")
        product = Product.objects.create(tenant=tenant, name="Brood", vat_category=self.vat_laag)
        cat = ProductCategory.objects.create(tenant=tenant, name="Brood", ledger_category="8001")
        product.categories.add(cat)
        tax = (incl * Decimal("0.09") / Decimal("1.09")).quantize(Decimal("0.01"))
        order = Order.objects.create(
            tenant=tenant,
            customer=customer,
            status="processing",
            order_date=_aware(self.target_date),
            pickup_date=self.target_date,
            pickup_location=loc,
            total=incl,
            total_tax=tax,
            payment_method="mollie",
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=incl - tax,
            total_price=incl - tax,
            total_tax=tax,
            tax_rate=Decimal("0.0900"),
        )
        return order

    def test_tenant_b_order_lekt_niet_in_tenant_a_dagomzet(self) -> None:
        """Tenant B's order mag nooit in tenant A's dagomzet sluipen."""
        self._order_for(self.tenant, self.customer, Decimal("10.00"))
        b_order = self._order_for(self.other_tenant, self.other_customer, Decimal("99.00"))

        generate_daily_revenue(self.tenant, self.target_date)

        a_sum = sum(
            (
                dr.total_incl_vat
                for dr in DailyRevenue.objects.filter(tenant=self.tenant, date=self.target_date)
            ),
            Decimal("0.00"),
        )
        self.assertEqual(a_sum, Decimal("10.00"))  # alleen A's €10, niet B's €99
        b_order.refresh_from_db()
        self.assertIsNone(b_order.daily_revenue_id)
