"""Tests voor productiesoort en gang op een product (PLAN_BONPRINTERS C1, ADR-0024)."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from kassa.models import ProductieSoort
from products.models import Product


class ProductieSoortTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bar = ProductieSoort.objects.create(tenant=self.tenant, naam="Bar")
        self.product = Product.objects.create(
            tenant=self.tenant, name="Cappuccino", vat_category=self.vat_laag
        )

    def test_nieuw_product_heeft_geen_soort_en_gang_1(self) -> None:
        self.assertIsNone(self.product.productie_soort)
        self.assertEqual(self.product.gang, 1)

    def test_product_krijgt_soort_en_gang(self) -> None:
        self.product.productie_soort = self.bar
        self.product.gang = 3
        self.product.full_clean()
        self.product.save()
        self.product.refresh_from_db()
        self.assertEqual(self.product.productie_soort, self.bar)
        self.assertEqual(list(self.bar.products.all()), [self.product])

    def test_gang_buiten_1_tot_9_valt_af_in_validatie(self) -> None:
        for gang in (0, 10):
            self.product.gang = gang
            with self.assertRaises(ValidationError) as fout:
                self.product.full_clean()
            self.assertIn("gang", fout.exception.message_dict)

    def test_gang_buiten_1_tot_9_valt_af_in_de_database(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.filter(pk=self.product.pk).update(gang=10)

    def test_soort_van_andere_bakkerij_valt_af(self) -> None:
        vreemd = ProductieSoort.objects.create(tenant=self.other_tenant, naam="Bar")
        self.product.productie_soort = vreemd
        with self.assertRaises(ValidationError) as fout:
            self.product.full_clean()
        self.assertIn("productie_soort", fout.exception.message_dict)

    def test_naam_uniek_per_bakkerij(self) -> None:
        ProductieSoort.objects.create(tenant=self.other_tenant, naam="Bar")
        with self.assertRaises(IntegrityError), transaction.atomic():
            ProductieSoort.objects.create(tenant=self.tenant, naam="Bar")

    def test_soort_weg_laat_product_staan_zonder_soort(self) -> None:
        self.product.productie_soort = self.bar
        self.product.save()
        self.bar.delete()
        self.product.refresh_from_db()
        self.assertIsNone(self.product.productie_soort)

    def test_for_tenant_ziet_alleen_eigen_soorten(self) -> None:
        ProductieSoort.objects.create(tenant=self.other_tenant, naam="Keuken")
        namen = list(ProductieSoort.objects.for_tenant(self.tenant).values_list("naam", flat=True))
        self.assertEqual(namen, ["Bar"])
