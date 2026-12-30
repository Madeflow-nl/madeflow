"""Keuzelijst als sjabloon kopiëren (PLAN_KEUZELIJSTEN COMMIT_32, ADR-0025 Regel 7)."""

from __future__ import annotations

from decimal import Decimal
from io import StringIO

from django.core.management import CommandError, call_command

from core.test_base import TwoTenantTestCase
from products.models import (
    Keuzelijst,
    PriceCategory,
    Product,
    ProductKeuzelijst,
    ProductOption,
    ProductOptionPrice,
)
from products.services.keuzes_sjabloon import kopieer_keuzelijst


class KeuzelijstSjabloonTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken")
        self.pistache = ProductOption.objects.create(
            lijst=self.smaken, name="Pistache", price_adjustment=Decimal("0.50"), getal=None
        )
        ProductOption.objects.create(lijst=self.smaken, name="Mango", is_active=False)
        horeca = PriceCategory.objects.create(tenant=self.tenant, name="Horeca", slug="horeca-b")
        ProductOptionPrice.objects.create(
            option=self.pistache, category=horeca, price_adjustment=Decimal("0.40")
        )
        ijs = Product.objects.create(tenant=self.tenant, name="IJs")
        ProductKeuzelijst.objects.create(tenant=self.tenant, product=ijs, lijst=self.smaken)

    def test_kopie_met_keuzes_prijzen_zonder_koppelingen(self) -> None:
        PriceCategory.objects.create(tenant=self.other_tenant, name="Horeca", slug="horeca-o")
        kopie = kopieer_keuzelijst(self.smaken, self.other_tenant)
        self.assertEqual(kopie.tenant, self.other_tenant)
        self.assertNotEqual(kopie.pk, self.smaken.pk)
        self.assertEqual(
            sorted(kopie.keuzes.values_list("name", "is_active")),
            [("Mango", False), ("Pistache", True)],
        )
        prijs = ProductOptionPrice.objects.get(option__lijst=kopie)
        self.assertEqual(
            (prijs.category.tenant_id, prijs.price_adjustment),
            (self.other_tenant.pk, Decimal("0.400000")),
        )
        self.assertFalse(ProductKeuzelijst.objects.for_tenant(self.other_tenant).exists())

    def test_zonder_gelijke_categorie_geldt_vast_bedrag(self) -> None:
        kopie = kopieer_keuzelijst(self.smaken, self.other_tenant)
        self.assertFalse(ProductOptionPrice.objects.filter(option__lijst=kopie).exists())

    def test_dubbele_naam_krijgt_kopie(self) -> None:
        Keuzelijst.objects.create(tenant=self.other_tenant, naam="Smaken")
        self.assertEqual(kopieer_keuzelijst(self.smaken, self.other_tenant).naam, "Smaken (kopie)")

    def test_zelfde_zaak_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            kopieer_keuzelijst(self.smaken, self.tenant)

    def test_command(self) -> None:
        uit = StringIO()
        call_command(
            "kopieer_keuzelijst",
            van=self.tenant.slug,
            lijst="Smaken",
            naar=self.other_tenant.slug,
            stdout=uit,
        )
        self.assertIn("2 keuzes", uit.getvalue())
        with self.assertRaises(CommandError):
            call_command(
                "kopieer_keuzelijst",
                van=self.tenant.slug,
                lijst="Bestaat niet",
                naar=self.other_tenant.slug,
            )
