"""Service achter de winkelpagina (docs/features/winkelpaginas.md, "Productpagina")."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory
from shop.services.productpagina import (
    NietGevonden,
    Verdwenen,
    bouw_productpagina,
    bron_regel,
    herkomst_regel,
    zak_sleutel,
)
from sourcing.models import Supplier
from sourcing.models_certificaat import BioCertificaat


class ZakSleutelTests(TestCase):
    def test_sleutels(self) -> None:
        self.assertEqual(zak_sleutel(Product(weight_grams=5000)), "5kg")
        self.assertEqual(zak_sleutel(Product(weight_grams=500)), "500g")
        self.assertEqual(zak_sleutel(Product(variant_name="Grote Zak!")), "grotezak")


class BouwProductpaginaTests(TestCase):
    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Korenschoof",
            slug="korenschoof",
            domain="korenschoof.test",
            winkelpaginas_aan=True,
        )
        laag = VatCategory.objects.create(
            tenant=self.tenant, name="Laag", slug="laag", rate=Decimal("0.09")
        )
        retail = PriceCategory.objects.create(
            tenant=self.tenant, slug="retail", name="Retail", is_default=True, display_incl_vat=True
        )
        self.landgoud = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.meel = ProductCategory.objects.create(
            tenant=self.tenant, name="Meel & bloem", slug="meel"
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Lennox",
            is_active=True,
            vat_category=laag,
            biologisch=True,
            supplier=self.landgoud,
        )
        self.product.categories.add(self.meel)
        ProductPrice.objects.create(
            product=self.product, category=retail, price=Decimal("3.440367")
        )

    def test_basis(self) -> None:
        pagina = bouw_productpagina(self.tenant, self.product.slug or "")
        self.assertEqual(pagina.gekozen.prijs if pagina.gekozen else None, Decimal("3.75"))
        self.assertFalse(pagina.bio)
        self.assertTrue(pagina.t_typen)

    def test_bio_met_beide_certificaten(self) -> None:
        for supplier, nummer in ((self.landgoud, "A"), (None, "B")):
            BioCertificaat.objects.create(
                tenant=self.tenant,
                supplier=supplier,
                nummer=nummer,
                geldig_van=date(2020, 1, 1),
                geldig_tot=date(2099, 1, 1),
            )
        pagina = bouw_productpagina(self.tenant, self.product.slug or "")
        self.assertTrue(pagina.bio)
        assert pagina.certificaat_leverancier is not None
        self.assertEqual(pagina.certificaat_leverancier.nummer, "A")

    def test_vinkje_uit_en_onbekend(self) -> None:
        with self.assertRaises(NietGevonden):
            bouw_productpagina(self.tenant, "bestaat-niet")
        self.tenant.winkelpaginas_aan = False
        with self.assertRaises(NietGevonden):
            bouw_productpagina(self.tenant, self.product.slug or "")

    def test_alleen_zakelijk_geeft_geen_pagina(self) -> None:
        groot = PriceCategory.objects.create(tenant=self.tenant, slug="wholesale", name="Groot")
        ProductPrice.objects.create(product=self.product, category=groot, price=Decimal("3"))
        ProductPrice.objects.filter(product=self.product, category__is_default=True).update(
            is_available=False
        )
        with self.assertRaises(NietGevonden):
            bouw_productpagina(self.tenant, self.product.slug or "")

    def test_verborgen_categorie_en_alleen_kassa(self) -> None:
        self.meel.hide_products_from_webshop = True
        self.meel.save()
        with self.assertRaises(NietGevonden):
            bouw_productpagina(self.tenant, self.product.slug or "")
        self.meel.hide_products_from_webshop = False
        self.meel.save()
        self.product.hide_from_webshop = True
        self.product.save()
        with self.assertRaises(Verdwenen):
            bouw_productpagina(self.tenant, self.product.slug or "")


class RegelTests(TestCase):
    def test_herkomst_regel(self) -> None:
        p = Product(herkomst="Spelt uit de Noordoostpolder")
        self.assertEqual(
            herkomst_regel(p, {"naam": "Landgoud", "plaats": "Kloosterburen"}),
            "Landgoud, Kloosterburen",
        )
        self.assertEqual(herkomst_regel(p, {"naam": "Landgoud", "plaats": ""}), "Landgoud")
        self.assertEqual(herkomst_regel(p, None), "Spelt uit de Noordoostpolder")

    def test_bron_regel(self) -> None:
        a = {
            "lab": "SPNA",
            "rapportdatum": date(2026, 9, 4),
            "partij": "Tarwe B2",
            "leverancier": "Landgoud",
        }
        self.assertEqual(
            bron_regel(a), "SPNA, rapport van 4 september 2026, partij Tarwe B2 van Landgoud."
        )
        a.update(lab="", partij="")
        self.assertEqual(bron_regel(a), "rapport van 4 september 2026 van Landgoud.")
