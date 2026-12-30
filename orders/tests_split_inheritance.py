"""Tests voor betaalstatus-overerving bij order-splitsen (COMMIT_5).

Een split-kind erft de betaalwerkelijkheid van de moeder: ``payment_method`` =
die van de parent en ``paid_via_split_parent`` = ``parent.is_paid``. Een
NIET-betaalde Mollie-moeder valt terug op ``not_paid`` (een kind zonder eigen
Payment zou met ``mollie`` de pending->processing-grendel blokkeren).

Per overgeërfde methode wordt bewezen dat (a) de methode/vlag correct overgaan,
(b) de finalize-loop het kind naar ``processing`` brengt (grendel passeert) en
(c) er geen factuur per kind ontstaat (on_account loopt via de verzamelfactuur).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import DailyRevenue, Order, OrderLine, PickupLocation
from orders.services.daily_revenue import generate_daily_revenue
from orders.services.order_split import OrderSplitService
from payments.models import Payment
from products.models import Product, ProductCategory


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SplitInheritanceTests(MadeFlowTestCase):
    """Kinderen erven payment_method + paid_via_split_parent van de moeder."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-01",
            is_active=True,
            vat_category=self.vat_laag,
        )

    def _parent(self, payment_method: str, *, paid_mollie: bool = False) -> Order:
        parent = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date.today(),
            pickup_location=self.location,
            total=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            payment_method=payment_method,
        )
        OrderLine.objects.create(
            order=parent,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            tax_rate=Decimal("0.0900"),
        )
        if paid_mollie:
            Payment.objects.create(
                order=parent,
                amount=Decimal("10.00"),
                status="paid",
                mollie_payment_id="tr_split_paid",
            )
        return parent

    def _split(self, parent: Order) -> list[Order]:
        line = parent.lines.first()
        assert line is not None
        result = OrderSplitService().execute_split(
            order=parent,
            child_count=2,
            allocations={line.id: {"1": 1, "2": 1}},
            child_pickup_dates={"1": date.today().isoformat(), "2": date.today().isoformat()},
            actor=self.user,
        )
        self.assertTrue(result["split_ok"], f"Split mislukt: {result}")
        return list(Order.objects.filter(split_parent=parent).order_by("pk"))

    def _assert_finalized_without_invoice(self, children: list[Order]) -> None:
        for child in children:
            child.refresh_from_db()
            self.assertEqual(
                child.status,
                "processing",
                f"Child {child.pk} bleef hangen op {child.status} (grendel?)",
            )
            self.assertIsNone(child.invoice, f"Child {child.pk} kreeg een eigen factuur")

    # --- Betaalde moeders: kinderen erven methode + vlag, gelden als betaald ---

    def test_betaalde_mollie_kinderen_erven_betaald(self) -> None:
        parent = self._parent("mollie", paid_mollie=True)
        self.assertTrue(parent.is_paid)
        children = self._split(parent)
        self._assert_finalized_without_invoice(children)
        for child in children:
            self.assertEqual(child.payment_method, "mollie")
            self.assertTrue(child.paid_via_split_parent)
            self.assertTrue(child.is_paid)
            self.assertEqual(child.outstanding_balance, Decimal("0"))
            # De split legt het gedekte bedrag vast (= kind-totaal toen) zodat een
            # latere ophoging aan de balie een restbedrag oplevert (COMMIT_7a).
            self.assertEqual(child.split_covered_amount, child.total)

    def test_onbetaalde_kinderen_krijgen_geen_gedekt_bedrag(self) -> None:
        """Onbetaalde split: geen vlag -> split_covered_amount blijft None."""
        parent = self._parent("not_paid")
        children = self._split(parent)
        for child in children:
            self.assertFalse(child.paid_via_split_parent)
            self.assertIsNone(child.split_covered_amount)

    def test_contant_kinderen_erven_betaald(self) -> None:
        parent = self._parent("contant")
        self.assertTrue(parent.is_paid)
        children = self._split(parent)
        self._assert_finalized_without_invoice(children)
        for child in children:
            self.assertEqual(child.payment_method, "contant")
            self.assertTrue(child.paid_via_split_parent)
            self.assertTrue(child.is_paid)

    def test_pin_kinderen_erven_betaald(self) -> None:
        parent = self._parent("pin")
        children = self._split(parent)
        self._assert_finalized_without_invoice(children)
        for child in children:
            self.assertEqual(child.payment_method, "pin")
            self.assertTrue(child.paid_via_split_parent)

    # --- Onbetaalde moeders: methode erft, vlag blijft False ---

    def test_on_account_kinderen_erven_zonder_eigen_factuur(self) -> None:
        parent = self._parent("on_account")
        self.assertFalse(parent.is_paid)
        children = self._split(parent)
        self._assert_finalized_without_invoice(children)  # geen factuur per kind
        for child in children:
            self.assertEqual(child.payment_method, "on_account")
            self.assertFalse(child.paid_via_split_parent)

    def test_cod_kinderen_erven_onbetaald(self) -> None:
        parent = self._parent("cod")
        children = self._split(parent)
        self._assert_finalized_without_invoice(children)
        for child in children:
            self.assertEqual(child.payment_method, "cod")
            self.assertFalse(child.paid_via_split_parent)

    def test_not_paid_kinderen_blijven_onbetaald(self) -> None:
        parent = self._parent("not_paid")
        children = self._split(parent)
        self._assert_finalized_without_invoice(children)
        for child in children:
            self.assertEqual(child.payment_method, "not_paid")
            self.assertFalse(child.paid_via_split_parent)

    # --- Rand: onbetaalde Mollie valt terug op not_paid (grendel blijft open) ---

    def test_onbetaalde_mollie_valt_terug_op_not_paid(self) -> None:
        """Mollie-moeder zonder betaling: kind erft niet 'mollie' maar 'not_paid'.

        Anders zou de finalize-grendel (geen Payment, geen vlag) het kind op
        pending laten hangen. De vlag blijft False (moeder is niet betaald).
        """
        parent = self._parent("mollie")  # geen Payment -> is_paid False
        self.assertFalse(parent.is_paid)
        children = self._split(parent)
        self._assert_finalized_without_invoice(children)
        for child in children:
            self.assertEqual(child.payment_method, "not_paid")
            self.assertFalse(child.paid_via_split_parent)
            self.assertFalse(child.is_paid)


class SplitInheritanceMisbruikTests(MadeFlowTestCase):
    """Misbruik-/grenscontroles op de overerving."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-02",
            is_active=True,
            vat_category=self.vat_laag,
        )

    def test_kinderen_erven_tenant_van_moeder(self) -> None:
        """Kinderen blijven in de tenant van de moeder (geen cross-tenant)."""
        parent = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=date.today(),
            pickup_location=self.location,
            total=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            payment_method="not_paid",
        )
        line = OrderLine.objects.create(
            order=parent,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            tax_rate=Decimal("0.0900"),
        )
        result = OrderSplitService().execute_split(
            order=parent,
            child_count=2,
            allocations={line.id: {"1": 1, "2": 1}},
            child_pickup_dates={"1": date.today().isoformat(), "2": date.today().isoformat()},
            actor=self.user,
        )
        self.assertTrue(result["split_ok"], f"Split mislukt: {result}")
        children: list[Order] = list(Order.objects.filter(split_parent=parent))
        self.assertEqual(len(children), 2)
        for child in children:
            self.assertEqual(child.tenant_id, self.tenant.id)
            # Onbetaalde moeder -> geen kind krijgt onterecht de betaald-vlag.
            self.assertFalse(child.paid_via_split_parent)


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class SplitInheritanceRevenueE2ETests(MadeFlowTestCase):
    """End-to-end: een echt-gesplitste betaalde order telt 1x in de dagomzet.

    Sluit aan op de COMMIT_4-invariant, nu via de echte split-flow: na de split
    erven de kinderen de vlag (COMMIT_5) en sluit ``generate_daily_revenue`` ze
    uit; de betaalde parent blijft de drager.
    """

    def setUp(self) -> None:
        super().setUp()
        # date.today() spiegelt de andere split-tests (de split weigert een
        # pickup-datum in het verleden); de dagomzet-selectie matcht op dezelfde
        # order_date, dus de assert blijft datum-onafhankelijk geldig.
        self.target_date = date.today()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Bakkerij", type="shop", is_active=True
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR-E2E",
            is_active=True,
            vat_category=self.vat_laag,
        )
        category = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", ledger_category="8001"
        )
        self.product.categories.add(category)

    def test_echt_gesplitste_betaalde_order_telt_een_keer(self) -> None:
        order_dt = timezone.now()
        parent = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=order_dt,
            pickup_date=self.target_date,
            pickup_location=self.location,
            total=Decimal("10.00"),
            total_tax=Decimal("0.83"),
            payment_method="mollie",
        )
        line = OrderLine.objects.create(
            order=parent,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("9.17"),
            total_tax=Decimal("0.83"),
            tax_rate=Decimal("0.0900"),
        )
        Payment.objects.create(
            order=parent,
            amount=Decimal("10.00"),
            status="paid",
            mollie_payment_id="tr_e2e",
        )

        result = OrderSplitService().execute_split(
            order=parent,
            child_count=2,
            allocations={line.id: {"1": 1, "2": 1}},
            child_pickup_dates={
                "1": self.target_date.isoformat(),
                "2": self.target_date.isoformat(),
            },
            actor=self.user,
        )
        self.assertTrue(result["split_ok"], f"Split mislukt: {result}")

        generate_daily_revenue(self.tenant, self.target_date)

        dagomzet = sum(
            (
                dr.total_incl_vat
                for dr in DailyRevenue.objects.filter(
                    tenant=self.tenant, date=self.target_date, is_correction=False
                )
            ),
            Decimal("0.00"),
        )
        self.assertEqual(dagomzet, Decimal("10.00"))  # parent draagt, kinderen uit
        parent.refresh_from_db()
        self.assertIsNotNone(parent.daily_revenue_id)
        for child in Order.objects.filter(split_parent=parent):
            self.assertTrue(child.paid_via_split_parent)
            self.assertIsNone(child.daily_revenue_id)
