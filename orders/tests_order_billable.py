"""Tests voor ``Order.objects.billable()`` - de single source voor te-factureren orders.

Dekt de bug-klassen uit PLAN_FACTURATIE_SINGLE_SOURCE_QUEUE: bezorg-orders mogen
niet stil wegvallen (``pickup_date IS NULL`` -> ``delivery_date``), er is geen
period_start-venster meer, split-parents zijn uitgesloten, en de selectie is
tenant-gescopet. Vaste datums (geen live klok): ``billable()`` filtert niet op datum,
dus determinisme vraagt enkel expliciete waarden.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.models import Invoice, Order


class OrderBillableTests(TwoTenantTestCase):
    """De canonieke selectie van te-factureren orders."""

    def _make_order(
        self,
        *,
        tenant: Tenant | None = None,
        customer: Customer | None = None,
        status: str = "completed",
        payment_method: str = "on_account",
        pickup_date: date | None = date(2026, 1, 10),
        delivery_date: date | None = None,
        invoice: Invoice | None = None,
        is_split_parent: bool = False,
    ) -> Order:
        return Order.objects.create(
            tenant=tenant or self.tenant,
            customer=customer or self.customer,
            status=status,
            payment_method=payment_method,
            order_date=timezone.make_aware(datetime(2026, 1, 1, 12, 0)),
            pickup_date=pickup_date,
            delivery_date=delivery_date,
            total=Decimal("25.00"),
            invoice=invoice,
            is_split_parent=is_split_parent,
        )

    def _make_invoice(self) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="TST-2026-0001",
            invoice_date=date(2026, 1, 5),
            due_date=date(2026, 1, 19),
            total_excl_vat=Decimal("22.94"),
            total_vat=Decimal("2.06"),
            total_incl_vat=Decimal("25.00"),
        )

    def test_bezorg_order_zit_in_billable(self) -> None:
        """Bezorg-order (pickup_date=None, delivery_date gezet) telt mee."""
        order = self._make_order(pickup_date=None, delivery_date=date(2026, 1, 10))
        self.assertIn(order, Order.objects.billable(self.tenant))

    def test_oude_afhaal_order_zit_in_billable(self) -> None:
        """Afhaal-order ouder dan elk venster telt mee (geen period_start)."""
        order = self._make_order(pickup_date=date(2020, 1, 1))
        self.assertIn(order, Order.objects.billable(self.tenant))

    def test_split_parent_zit_niet_in_billable(self) -> None:
        """Split-parent is uitgesloten (behoudt zijn echte status, telt vals mee)."""
        order = self._make_order(is_split_parent=True)
        self.assertNotIn(order, Order.objects.billable(self.tenant))

    def test_andere_tenant_zit_niet_in_billable(self) -> None:
        """Tenant-isolatie: order van een andere tenant is onzichtbaar."""
        other = self._make_order(tenant=self.other_tenant, customer=self.other_customer)
        self.assertNotIn(other, Order.objects.billable(self.tenant))

    def test_gefactureerde_order_zit_niet_in_billable(self) -> None:
        """Reeds gefactureerde order (invoice gezet) valt buiten de selectie."""
        order = self._make_order(invoice=self._make_invoice())
        self.assertNotIn(order, Order.objects.billable(self.tenant))

    def test_geen_omzet_met_reden_komt_op_geen_factuur(self) -> None:
        """Een gift aan een vaste klant: vastgelegd als geen omzet, dus niet te factureren."""
        from orders.models import OrderNoRevenue

        gift = self._make_order()
        gewoon = self._make_order()
        OrderNoRevenue.objects.create(tenant=self.tenant, order=gift, reason_label="Gift")
        billable = Order.objects.billable(self.tenant)
        self.assertNotIn(gift, billable)
        self.assertIn(gewoon, billable)

    def test_niet_voltooid_of_niet_on_account_valt_af(self) -> None:
        """Alleen completed + on_account; andere statussen/methodes vallen af."""
        processing = self._make_order(status="processing")
        cod = self._make_order(payment_method="cod")
        billable = Order.objects.billable(self.tenant)
        self.assertNotIn(processing, billable)
        self.assertNotIn(cod, billable)

    def test_customer_argument_filtert_op_een_klant(self) -> None:
        """Optioneel customer= beperkt tot één klant."""
        andere_klant = Customer.objects.create(
            tenant=self.tenant, name="Cafe de Hoek", email="hoek@example.com"
        )
        mine = self._make_order()
        theirs = self._make_order(customer=andere_klant)
        result = Order.objects.billable(self.tenant, customer=self.customer)
        self.assertIn(mine, result)
        self.assertNotIn(theirs, result)

    def test_billable_sorteert_op_effective_date(self) -> None:
        """Sortering op Coalesce(pickup_date, delivery_date): bezorg + afhaal door elkaar."""
        laat = self._make_order(pickup_date=date(2026, 3, 1))
        vroeg_bezorg = self._make_order(pickup_date=None, delivery_date=date(2026, 1, 15))
        midden = self._make_order(pickup_date=date(2026, 2, 1))
        self.assertEqual(
            list(Order.objects.billable(self.tenant)),
            [vroeg_bezorg, midden, laat],
        )
