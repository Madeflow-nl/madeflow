"""Kleur per keuze voor de stip in de kassa (PLAN_KASSA_ZOALS_DE_DEMO, COMMIT_09, besloten 3)."""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from products.models import Keuzelijst, Product, ProductKeuzelijst, ProductOption
from products.services.keuzes import keuzelijsten_json, keuzes_voor


class KeuzeKleurTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ijs = Product.objects.create(tenant=self.tenant, name="IJs 2 bollen")
        smaken = Keuzelijst.objects.create(tenant=self.tenant, naam="Smaken K")
        self.pistache = ProductOption.objects.create(lijst=smaken, name="Pistache")
        ProductKeuzelijst.objects.create(
            tenant=self.tenant, product=self.ijs, lijst=smaken, min=2, max=2, volgorde=1
        )

    def test_kleur_is_standaard_leeg(self) -> None:
        self.assertEqual(ProductOption.objects.get(pk=self.pistache.pk).kleur, "")

    def test_geldige_kleur_wordt_bewaard(self) -> None:
        self.pistache.kleur = "#93C47D"
        self.pistache.full_clean()
        self.pistache.save()
        self.assertEqual(ProductOption.objects.get(pk=self.pistache.pk).kleur, "#93C47D")

    def test_ongeldige_kleur_geweigerd(self) -> None:
        for fout in ("93C47D", "#93C47", "#GGGGGG", "rood", "#93C47D;"):
            with self.subTest(fout=fout):
                self.pistache.kleur = fout
                with self.assertRaises(ValidationError):
                    self.pistache.full_clean()

    def test_keuzelijsten_json_geeft_kleur_mee(self) -> None:
        self.pistache.kleur = "#93C47D"
        self.pistache.save()
        lijsten = keuzes_voor([self.ijs], self.price_category)[self.ijs.pk]
        smaken = keuzelijsten_json(lijsten, Decimal("0.09"))[0]
        kleuren = {k["naam"]: k["kleur"] for k in smaken["keuzes"]}
        self.assertEqual(kleuren["Pistache"], "#93C47D")
