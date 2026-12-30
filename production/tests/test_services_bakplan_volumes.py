"""bakplan_volumes: broodaantallen per productiedag voor het bakplan (PLAN_BEHEERTOEGANG COMMIT_3).

Moet hetzelfde tellen als de oude query in electra's bakplan_sync.py: statussen uit
PRODUCTION_OVERVIEW_STATUSES, alleen categorie "brood" (variant via de ouder), geen
split-ouder, geen verzendkosten of uitgesloten producten, plus voorraadproductie.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, OrderLine
from production.models import StockProduction
from production.services.bakplan_volumes import bakplan_volumes
from products.models import Product, ProductCategory


class BakplanVolumesTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.dag = timezone.localdate()
        self.brood_cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood"
        )
        self.koek_cat = ProductCategory.objects.create(tenant=self.tenant, name="Koek", slug="koek")
        self.brood = self._product("Desem", self.brood_cat)
        self.koek = self._product("Makroon", self.koek_cat)

    def _product(self, naam: str, categorie: ProductCategory | None, **extra: object) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, sku=f"BV-{naam}", vat_category=self.vat_laag, **extra
        )
        if categorie is not None:
            product.categories.set([categorie])
        return product

    def _regel(
        self,
        product: Product,
        aantal: int,
        dag_offset: int = 0,
        status: str = "processing",
        is_split_parent: bool = False,
    ) -> None:
        dag = self.dag + timedelta(days=dag_offset)
        o = Order.objects.create(
            tenant=product.tenant,
            customer=self.customer if product.tenant == self.tenant else self.other_customer,
            order_date=timezone.now(),
            production_date=dag,
            pickup_date=dag,
            status=status,
            is_split_parent=is_split_parent,
            total=Decimal(aantal),
        )
        OrderLine.objects.create(
            order=o,
            product=product,
            quantity=aantal,
            unit_price=Decimal("1"),
            total_price=Decimal(aantal),
        )

    def _vandaag(self) -> int:
        return dict(bakplan_volumes(self.tenant, "brood", 14)).get(self.dag, 0)

    def test_brood_telt_koek_niet(self) -> None:
        self._regel(self.brood, 4)
        self._regel(self.koek, 100)
        self.assertEqual(self._vandaag(), 4)

    def test_variant_telt_via_de_ouder(self) -> None:
        variant = self._product("Desem 800", None, parent=self.brood)
        self._regel(variant, 3)
        self.assertEqual(self._vandaag(), 3)

    def test_pending_telt_niet(self) -> None:
        self._regel(self.brood, 5, status="pending")
        self.assertEqual(self._vandaag(), 0)

    def test_split_ouder_telt_niet(self) -> None:
        self._regel(self.brood, 6, is_split_parent=True)
        self.assertEqual(self._vandaag(), 0)

    def test_verzendkosten_en_uitgesloten_tellen_niet(self) -> None:
        self._regel(self._product("Verzending", self.brood_cat, is_shipping_fee=True), 1)
        self._regel(self._product("Proefbrood", self.brood_cat, exclude_from_production=True), 2)
        self.assertEqual(self._vandaag(), 0)

    def test_voorraadproductie_telt_mee(self) -> None:
        self._regel(self.brood, 2)
        StockProduction.objects.create(
            tenant=self.tenant, product=self.brood, production_date=self.dag, quantity=10
        )
        self.assertEqual(self._vandaag(), 12)

    def test_andere_bakkerij_telt_niet(self) -> None:
        vreemd_cat = ProductCategory.objects.create(
            tenant=self.other_tenant, name="Brood", slug="brood"
        )
        vreemd = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            sku="BV-VREEMD",
            vat_category=self.other_vat_laag,
        )
        vreemd.categories.set([vreemd_cat])
        self._regel(vreemd, 50)
        self.assertEqual(self._vandaag(), 0)

    def test_alleen_vandaag_tot_horizon(self) -> None:
        self._regel(self.brood, 1, dag_offset=-1)
        self._regel(self.brood, 2, dag_offset=13)
        self._regel(self.brood, 4, dag_offset=14)
        uit = dict(bakplan_volumes(self.tenant, "brood", 14))
        self.assertEqual(uit, {self.dag + timedelta(days=13): 2})

    def test_command_print_planregel(self) -> None:
        self._regel(self.brood, 7)
        uit = StringIO()
        call_command(
            "bakplan_volumes", "--tenant-slug", self.tenant.slug, "--categorie", "brood", stdout=uit
        )
        self.assertEqual(uit.getvalue().strip(), f'PLAN[["{self.dag.isoformat()}", 7]]')

    def test_command_onbekende_bakkerij(self) -> None:
        with self.assertRaises(CommandError):
            call_command("bakplan_volumes", "--tenant-slug", "bestaat-niet", stdout=StringIO())
