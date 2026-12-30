"""Modellen Keuzelijst en ProductKeuzelijst (PLAN_KEUZELIJSTEN COMMIT_01, ADR-0025)."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction

from core.test_base import TwoTenantTestCase
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption


class KeuzelijstModelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(tenant=self.tenant, name="IJs 4 bollen")
        self.lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken A")

    def _koppel(self, **kw: object) -> ProductKeuzelijst:
        velden: dict[str, object] = {
            "tenant": self.tenant,
            "product": self.product,
            "lijst": self.lijst,
        }
        velden.update(kw)
        return ProductKeuzelijst(**velden)

    def test_lijst_met_keuzes_en_getal(self) -> None:
        keuze = ProductOption.objects.create(
            product=self.product, lijst=self.lijst, name="Twee", getal=2
        )
        self.assertEqual(list(self.lijst.keuzes.all()), [keuze])
        self.assertEqual(keuze.getal, 2)

    def test_lijsten_in_volgorde(self) -> None:
        tweede = Keuzelijst.objects.create(tenant=self.tenant, naam="Extra's B", volgorde=0)
        self.lijst.volgorde = 5
        self.lijst.save()
        self.assertEqual(list(Keuzelijst.objects.for_tenant(self.tenant)), [tweede, self.lijst])

    def test_andere_zaak_ziet_lijst_niet(self) -> None:
        self.assertFalse(Keuzelijst.objects.for_tenant(self.other_tenant).exists())
        self.assertFalse(ProductKeuzelijst.objects.for_tenant(self.other_tenant).exists())

    def test_geldige_koppeling(self) -> None:
        koppeling = self._koppel(min=4, max=4, herhaling_mag=True)
        koppeling.full_clean()
        koppeling.save()
        self.assertEqual(list(self.product.keuzelijst_koppelingen.all()), [koppeling])

    def test_lijst_van_andere_zaak_geweigerd(self) -> None:
        vreemd = Keuzelijst.objects.create(tenant=self.other_tenant, naam="Smaken B")
        with self.assertRaises(ValidationError):
            self._koppel(lijst=vreemd).full_clean()

    def test_koppeling_onder_andere_tenant_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            self._koppel(tenant=self.other_tenant).full_clean()

    def test_min_boven_max_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            self._koppel(min=3, max=2).full_clean()

    def test_max_nul_geweigerd(self) -> None:
        with self.assertRaises(ValidationError):
            self._koppel(min=0, max=0).full_clean()

    def test_database_weigert_ook_min_boven_max(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._koppel(min=3, max=2).save()

    def test_lijst_maar_een_keer_per_product(self) -> None:
        self._koppel().save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._koppel().save()

    def test_standaardwaarden(self) -> None:
        koppeling = self._koppel()
        self.assertEqual((koppeling.min, koppeling.max), (0, 1))
        self.assertFalse(koppeling.herhaling_mag)
        self.assertTrue(koppeling.op_klantbon)
        self.assertFalse(koppeling.niet_aan_balie)
