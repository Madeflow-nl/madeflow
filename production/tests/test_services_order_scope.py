"""Regressietests voor de gedeelde relevante productie-orderregelscope."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import QuerySet
from django.utils import timezone

from core.constants import (
    ORDER_STATUS_CANCELLED,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_FAILED,
    ORDER_STATUS_PENDING,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
    ORDER_STATUS_REFUNDED,
)
from core.models import Tenant
from core.test_base import TwoTenantTestCase
from customers.models import Customer
from orders.models import Order, OrderLine
from production.services.order_scope import relevant_production_order_lines
from products.models import Product


class RelevantProductionOrderLinesTests(TwoTenantTestCase):
    """De helper bewaakt statussen, productregels, datums en tenantisolatie."""

    def setUp(self) -> None:
        super().setUp()
        self.day = date(2026, 9, 3)
        self.normal = self._product(self.tenant, "Desembrood", "OVEN-NORMAAL")
        self.excluded = self._product(
            self.tenant,
            "Verpakkingsmateriaal",
            "OVEN-UITGESLOTEN",
            exclude_from_production=True,
        )
        self.shipping_fee = self._product(
            self.tenant,
            "Verzendkosten",
            "OVEN-VERZENDKOSTEN",
            is_shipping_fee=True,
        )
        self.inactive = self._product(
            self.tenant,
            "Oud product",
            "OVEN-INACTIEF",
            is_active=False,
        )
        self.other_product = self._product(
            self.other_tenant,
            "Ander desembrood",
            "OVEN-ANDER",
        )

    def _product(
        self,
        tenant: Tenant,
        name: str,
        sku: str,
        *,
        is_active: bool = True,
        exclude_from_production: bool = False,
        is_shipping_fee: bool = False,
    ) -> Product:
        vat = self.vat_laag if tenant == self.tenant else self.other_vat_laag
        return Product.objects.create(
            tenant=tenant,
            name=name,
            sku=sku,
            vat_category=vat,
            is_active=is_active,
            exclude_from_production=exclude_from_production,
            is_shipping_fee=is_shipping_fee,
        )

    def _line(
        self,
        *,
        tenant: Tenant | None = None,
        customer: Customer | None = None,
        product: Product | None = None,
        status: str = ORDER_STATUS_PROCESSING,
        production_date: date | None = None,
        fulfilment_type: str = "pickup",
        at_open_table: bool = False,
        is_split_parent: bool = False,
    ) -> OrderLine:
        actual_tenant = tenant or self.tenant
        actual_customer = customer or self.customer
        actual_date = self.day if production_date is None else production_date
        order = Order.objects.create(
            tenant=actual_tenant,
            customer=actual_customer,
            status=status,
            order_date=timezone.now(),
            total=Decimal("1.00"),
            fulfilment_type=fulfilment_type,
            production_date=actual_date,
            pickup_date=actual_date if fulfilment_type == "pickup" else None,
            delivery_date=actual_date if fulfilment_type == "delivery" else None,
            at_open_table=at_open_table,
            is_split_parent=is_split_parent,
        )
        return OrderLine.objects.create(
            order=order,
            product=self.normal if product is None else product,
            quantity=1,
            unit_price=Decimal("1.000000"),
            total_price=Decimal("1.00"),
            total_tax=Decimal("0.09"),
        )

    def _ids(self, *, date_from: date | None = None, date_to: date | None = None) -> set[int]:
        return set(
            relevant_production_order_lines(
                tenant=self.tenant,
                date_from=date_from or self.day,
                date_to=date_to or self.day,
            ).values_list("pk", flat=True)
        )

    def test_helper_is_lui_en_evalueert_geen_query(self) -> None:
        with self.assertNumQueries(0):
            queryset = relevant_production_order_lines(
                tenant=self.tenant,
                date_from=self.day,
                date_to=self.day,
            )
            self.assertIsInstance(queryset, QuerySet)

    def test_ontbrekende_tenant_kan_geen_brede_queryset_geven(self) -> None:
        with self.assertRaises(TypeError):
            relevant_production_order_lines(  # type: ignore[call-arg]
                date_from=self.day,
                date_to=self.day,
            )

        with self.assertRaisesRegex(ValueError, "tenant is verplicht"):
            relevant_production_order_lines(
                tenant=None,  # type: ignore[arg-type]
                date_from=self.day,
                date_to=self.day,
            )

    def test_omgekeerd_datumbereik_faalt_gesloten(self) -> None:
        with self.assertNumQueries(0), self.assertRaisesRegex(ValueError, "date_from"):
            relevant_production_order_lines(
                tenant=self.tenant,
                date_from=self.day,
                date_to=self.day - timedelta(days=1),
            )

    def test_alleen_productieoverzichtstatussen_tellen(self) -> None:
        included_statuses = (
            ORDER_STATUS_PROCESSING,
            ORDER_STATUS_READY_PICKUP,
            ORDER_STATUS_READY_SHIPPING,
            ORDER_STATUS_COMPLETED,
        )
        excluded_statuses = (
            ORDER_STATUS_PENDING,
            ORDER_STATUS_CANCELLED,
            ORDER_STATUS_REFUNDED,
            ORDER_STATUS_FAILED,
        )
        included = {self._line(status=status).pk for status in included_statuses}
        excluded = {self._line(status=status).pk for status in excluded_statuses}

        result = self._ids()

        self.assertEqual(result, included)
        self.assertTrue(result.isdisjoint(excluded))

    def test_productieuitsluiting_en_verzendkosten_tellen_niet(self) -> None:
        normal = self._line(product=self.normal)
        excluded = self._line(product=self.excluded)
        shipping_fee = self._line(product=self.shipping_fee)

        result = self._ids()

        self.assertIn(normal.pk, result)
        self.assertNotIn(excluded.pk, result)
        self.assertNotIn(shipping_fee.pk, result)

    def test_productloze_en_inactieve_regels_tellen_niet(self) -> None:
        free_line = self._line(product=self.normal)
        free_line.product = None
        free_line.line_description = "Los bedrag"
        free_line.save(update_fields=["product", "line_description"])
        inactive = self._line(product=self.inactive)

        result = self._ids()

        self.assertNotIn(free_line.pk, result)
        self.assertNotIn(inactive.pk, result)

    def test_open_tafel_en_split_parent_tellen_niet(self) -> None:
        regular = self._line()
        open_table = self._line(at_open_table=True)
        split_parent = self._line(is_split_parent=True)

        result = self._ids()

        self.assertIn(regular.pk, result)
        self.assertNotIn(open_table.pk, result)
        self.assertNotIn(split_parent.pk, result)

    def test_alleen_regels_binnen_inclusief_productiedatumbereik(self) -> None:
        before = self._line(production_date=self.day - timedelta(days=1))
        first = self._line(production_date=self.day)
        last = self._line(production_date=self.day + timedelta(days=2))
        after = self._line(production_date=self.day + timedelta(days=3))
        missing = self._line()
        missing.order.production_date = None
        missing.order.save(update_fields=["production_date"])

        result = self._ids(date_from=self.day, date_to=self.day + timedelta(days=2))

        self.assertEqual(result, {first.pk, last.pk})
        self.assertNotIn(before.pk, result)
        self.assertNotIn(after.pk, result)
        self.assertNotIn(missing.pk, result)

    def test_andere_tenant_blijft_onzichtbaar(self) -> None:
        own = self._line()
        other = self._line(
            tenant=self.other_tenant,
            customer=self.other_customer,
            product=self.other_product,
        )

        result = self._ids()

        self.assertEqual(result, {own.pk})
        self.assertNotIn(other.pk, result)

    def test_bezorgorder_telt_maar_verzendkostenregel_niet(self) -> None:
        product_line = self._line(
            product=self.normal,
            status=ORDER_STATUS_READY_SHIPPING,
            fulfilment_type="delivery",
        )
        fee_line = self._line(
            product=self.shipping_fee,
            status=ORDER_STATUS_READY_SHIPPING,
            fulfilment_type="delivery",
        )

        result = self._ids()

        self.assertIn(product_line.pk, result)
        self.assertNotIn(fee_line.pk, result)
