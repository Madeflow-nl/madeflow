"""Bloemkiezer (docs/features/winkelpaginas.md, "Bloemkiezer").

Wat hier vastligt: producten volgen uit de kenmerken Graan en Type; alleen zichtbare producten
van deze bakkerij; een gearchiveerd product verschijnt nooit; een keuze zonder passend product
geeft een lege lijst (nette lege staat); recepten volgen de receptcategorie.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import RequestFactory, override_settings

from products.models import Product
from products.services.kennis import zet_kenmerken
from shop.services.bloemkiezer import (
    KEUZES,
    bloemadvies,
    bloemadvies_voor,
    heeft_bloemkiezer,
    keuze_van,
    knopfoto,
)
from shop.services.productpagina import NietGevonden
from shop.tests_winkelpagina import WinkelpaginaBasis


class BloemkiezerBasis(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        zet_kenmerken(
            self.lennox,
            [{"sleutel": "Type", "waarde": "T55"}, {"sleutel": "Graan", "waarde": "Tarwe"}],
        )
        self.rogge = Product.objects.create(
            tenant=self.tenant, name="Roggemeel", is_active=True, vat_category=self.laag
        )
        self.rogge.categories.add(self.meel)
        zet_kenmerken(
            self.rogge,
            [{"sleutel": "Type", "waarde": "T150"}, {"sleutel": "Graan", "waarde": "Rogge"}],
        )


class BloemkiezerTests(BloemkiezerBasis):
    def test_producten_uit_kenmerken_met_laagste_prijs(self) -> None:
        desem = bloemadvies_voor(self.tenant, "desembrood")
        self.assertEqual([p for p, _, _ in desem.producten], [self.lennox, self.rogge])
        lennox = desem.producten[0]
        self.assertEqual((lennox[1], lennox[2]), (Decimal("3.75"), True))
        self.assertEqual(
            [p for p, _, _ in bloemadvies_voor(self.tenant, "desem-onderhouden").producten],
            [self.rogge],
        )
        self.assertEqual(
            [p for p, _, _ in bloemadvies_voor(self.tenant, "volkoren").producten], [self.rogge]
        )

    def test_keuze_zonder_passend_product_is_leeg(self) -> None:
        self.assertEqual(
            bloemadvies_voor(self.tenant, "koek-en-gebak").producten,
            [(self.lennox, Decimal("3.75"), True)],
        )
        self.lennox.is_archived = True
        self.lennox.save()
        self.assertEqual(bloemadvies_voor(self.tenant, "pizza").producten, [])

    def test_andere_bakkerij_en_vinkje(self) -> None:
        self.assertEqual(len(bloemadvies(self.tenant)), len(KEUZES))
        with self.assertRaises(NietGevonden):
            keuze_van("bestaat-niet")
        self.assertTrue(heeft_bloemkiezer(self.tenant))
        self.tenant.winkelpaginas_aan = False
        self.assertFalse(heeft_bloemkiezer(self.tenant))
        with self.assertRaises(NietGevonden):
            bloemadvies(self.tenant)

    def test_recepten_volgen_de_categorie(self) -> None:
        recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True, is_active=True
        )
        Product.objects.filter(pk=recept.pk).update(
            recept_inhoud={"versie": 1, "categorie": "Brood"}
        )
        self.assertEqual(bloemadvies_voor(self.tenant, "desembrood").recepten, [recept])
        self.assertEqual(bloemadvies_voor(self.tenant, "pizza").recepten, [])

    def test_keuzes_heten_naar_wat_je_bakt(self) -> None:
        """9 nov: wit brood, volkoren brood, speltbrood, pizzadeeg; slugs blijven gelijk."""
        namen = [k.naam for k in KEUZES]
        self.assertEqual(namen[:3], ["Wit brood", "Volkoren brood", "Speltbrood"])
        self.assertIn("Pizzadeeg", namen)
        self.assertEqual(keuze_van("pizza").naam, "Pizzadeeg")
        self.assertEqual(keuze_van("volkoren").naam, "Volkoren brood")

    def test_speltbrood_toont_alleen_speltrecepten(self) -> None:
        recepten = []
        for naam in ("Speltbrood, recept", "Masteluin, recept"):
            r = Product.objects.create(
                tenant=self.tenant, name=naam, is_digitaal=True, is_active=True
            )
            Product.objects.filter(pk=r.pk).update(
                recept_inhoud={"versie": 1, "categorie": "Brood"}
            )
            recepten.append(r)
        self.assertEqual(bloemadvies_voor(self.tenant, "speltbrood").recepten, [recepten[0]])
        self.assertEqual(len(bloemadvies_voor(self.tenant, "wit-brood").recepten), 2)


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class BloemkiezerFotoTests(BloemkiezerBasis):
    """Geen emoji maar foto's van de melen (DESIGN_SYSTEM: geen emoji in UI-tekst)."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_keuze_krijgt_de_foto_van_het_eerste_meel_met_foto(self) -> None:
        self.assertIsNone(bloemadvies_voor(self.tenant, "desembrood").foto)
        Product.objects.filter(pk=self.rogge.pk).update(image="products/rogge.jpg")
        with patch("products.services.thumbnails.thumbnail_url", return_value="/m/rogge-klein.jpg"):
            self.assertEqual(bloemadvies_voor(self.tenant, "desembrood").foto, "/m/rogge-klein.jpg")

    def test_keuzetegel_toont_het_brood_van_de_keuze(self) -> None:
        """9 nov: een broodfoto per keuze (Keuze.beeld), niet het meel."""
        brood = Product.objects.create(
            tenant=self.tenant, name="Bon Chou", slug="bon-chou", is_active=True
        )
        Product.objects.filter(pk=brood.pk).update(image="products/bon-chou.jpg")
        Product.objects.filter(pk=self.rogge.pk).update(image="products/rogge.jpg")
        with patch("products.services.thumbnails.thumbnail_url", side_effect=lambda f: f"/m/{f}"):
            advies = bloemadvies_voor(self.tenant, "desembrood")
            self.assertEqual(advies.beeld, brood)
            self.assertEqual(advies.foto, "/m/products/bon-chou.jpg")

    def test_knopfoto_een_query_per_tien_minuten(self) -> None:
        self.assertIsNone(knopfoto(self.tenant))
        cache.clear()
        Product.objects.filter(pk=self.rogge.pk).update(image="products/rogge.jpg")
        with patch("products.services.thumbnails.thumbnail_url", return_value="/m/rogge-klein.jpg"):
            self.assertEqual(knopfoto(self.tenant), "/m/rogge-klein.jpg")
            with self.assertNumQueries(0):
                self.assertEqual(knopfoto(self.tenant), "/m/rogge-klein.jpg")

    @override_settings(ROOT_URLCONF="shop.urls")
    def test_knop_toont_de_foto_en_geen_emoji(self) -> None:
        Product.objects.filter(pk=self.rogge.pk).update(image="products/rogge.jpg")
        request = RequestFactory().get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        with patch("products.services.thumbnails.thumbnail_url", return_value="/m/rogge-klein.jpg"):
            html = render_to_string(
                "webshop/includes/_bloemkiezer_knop.html",
                {"tenant": self.tenant, "request": request},
            )
        self.assertIn('class="bk-knop__foto"', html)
        self.assertIn('src="/m/rogge-klein.jpg"', html)
        self.assertNotIn("\U0001f33e", html)
