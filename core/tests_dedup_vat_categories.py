"""Tests voor het dedup_vat_categories management command."""

from __future__ import annotations

import io
from decimal import Decimal

from django.core.management import call_command

from core.test_base import MadeFlowTestCase
from products.models import Product, VatCategory


class DedupVatCategoriesTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        # self.vat_laag bestaat al met slug "laag" (9%). Maak een duplicaat.
        self.dup = VatCategory.objects.create(
            tenant=self.tenant,
            slug="laag-9",
            name="Laag 9%",
            rate=Decimal("0.0900"),
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.dup,
        )

    def _run(self, *flags: str) -> str:
        out = io.StringIO()
        call_command("dedup_vat_categories", *flags, stdout=out)
        return out.getvalue()

    # 1
    def test_dedup_merges_products_to_canonical(self) -> None:
        self._run("--apply")
        self.product.refresh_from_db()
        self.assertEqual(self.product.vat_category, self.vat_laag)
        self.assertFalse(VatCategory.objects.filter(tenant=self.tenant, slug="laag-9").exists())
        self.assertEqual(
            VatCategory.objects.filter(tenant=self.tenant, rate=Decimal("0.0900")).count(),
            1,
        )

    # 2
    def test_dedup_dry_run_changes_nothing(self) -> None:
        self._run()  # geen --apply
        self.product.refresh_from_db()
        self.assertEqual(self.product.vat_category, self.dup)
        self.assertTrue(VatCategory.objects.filter(tenant=self.tenant, slug="laag-9").exists())

    # 3
    def test_dedup_keeps_canonical_slug(self) -> None:
        # "laag" is de voorkeurs-slug en moet de blijver zijn, niet "laag-9".
        self._run("--apply")
        self.assertTrue(VatCategory.objects.filter(tenant=self.tenant, slug="laag").exists())

    # 4
    def test_dedup_no_duplicates_is_noop(self) -> None:
        # Verwijder eerst de duplicaat (na verhuizen), dan nog een keer draaien.
        self._run("--apply")
        product_count_before = Product.objects.filter(tenant=self.tenant).count()
        out = self._run("--apply")
        self.assertEqual(Product.objects.filter(tenant=self.tenant).count(), product_count_before)
        self.assertIn("0 producten verplaatst", out)

    # 5
    def test_dedup_scoped_to_single_tenant(self) -> None:
        # Een andere tenant met eigen duplicaat blijft ongemoeid bij --tenant-id.
        from core.models import Tenant

        other = Tenant.objects.create(name="Andere", slug="andere")
        other_laag = VatCategory.objects.create(
            tenant=other, slug="laag", name="Laag", rate=Decimal("0.0900")
        )
        other_dup = VatCategory.objects.create(
            tenant=other, slug="laag-9", name="Laag 9%", rate=Decimal("0.0900")
        )
        self._run("--apply", "--tenant-id", str(self.tenant.pk))
        # other-tenant duplicaat staat er nog
        self.assertTrue(VatCategory.objects.filter(pk=other_dup.pk).exists())
        self.assertTrue(VatCategory.objects.filter(pk=other_laag.pk).exists())
