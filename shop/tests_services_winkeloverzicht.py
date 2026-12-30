"""Winkeloverzicht en categoriepagina's (docs/features/winkelpaginas.md, "Overzicht")."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

from django.test import TestCase, override_settings

from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory
from shop.seo_winkel import overzicht_beschrijving
from shop.services.productpagina import NietGevonden
from shop.services.winkeloverzicht import (
    categoriepagina,
    kaarten,
    overzicht,
    verwant,
    zichtbare_categorieen,
    zichtbare_producten,
)

HOST = "winkeloverzicht.test"


@override_settings(ALLOWED_HOSTS=["*"])
class WinkeloverzichtTests(TestCase):
    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="KRS",
            slug="korenschoof",
            domain=HOST,
            domain_verified=True,
            winkelpaginas_aan=True,
        )
        self.laag = VatCategory.objects.create(
            tenant=self.tenant, name="Laag", slug="laag", rate=Decimal("0.09")
        )
        self.retail = PriceCategory.objects.create(
            tenant=self.tenant, slug="retail", name="Retail", is_default=True, display_incl_vat=True
        )
        self.meel = ProductCategory.objects.create(
            tenant=self.tenant, name="Meel & bloem", slug="meel"
        )
        self.kassa = ProductCategory.objects.create(
            tenant=self.tenant, name="Alleen kassa", slug="kassa", hide_products_from_webshop=True
        )
        self.lennox = self._product(
            "Lennox", self.meel, [("1 kg", 1000, "3.440367"), ("5 kg", 5000, "12.155963")]
        )
        self.rogge = self._product("Roggemeel", self.meel, [], prijs="3.211009")
        self.koek = self._product("Kassakoek", self.kassa, [], prijs="1.00")

    def _product(
        self, naam: str, categorie: ProductCategory, varianten: list[Any], prijs: str = ""
    ) -> Product:
        p = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.laag
        )
        p.categories.add(categorie)
        if prijs:
            ProductPrice.objects.create(product=p, category=self.retail, price=Decimal(prijs))
        for label, gram, bedrag in varianten:
            v = Product.objects.create(
                tenant=self.tenant,
                name=f"{naam} {label}",
                parent=p,
                variant_name=label,
                weight_grams=gram,
                is_active=True,
                vat_category=self.laag,
            )
            ProductPrice.objects.create(product=v, category=self.retail, price=Decimal(bedrag))
        return p

    def test_zichtbaar(self) -> None:
        # Kassakoek zit alleen in een verborgen categorie: niet zichtbaar (visible_for_customer).
        self.assertEqual(set(zichtbare_producten(self.tenant)), {self.lennox, self.rogge})
        self.assertEqual(list(zichtbare_categorieen(self.tenant)), [self.meel])

    def test_alleen_zakelijk_valt_af(self) -> None:
        # Zelfde regel als de webshop: retailprijs niet beschikbaar = alleen voor zakelijke klanten.
        groot = PriceCategory.objects.create(tenant=self.tenant, slug="wholesale", name="Groot")
        zak = self._product("Broodzakken", self.meel, [], prijs="0.00")
        ProductPrice.objects.filter(product=zak).update(is_available=False)
        ProductPrice.objects.create(product=zak, category=groot, price=Decimal("0.00"))
        recept = self._product("Recept", self.meel, [])
        Product.objects.filter(pk=recept.pk).update(is_digitaal=True, download_bestand="r.pdf")
        # Lennox: alleen de varianten hebben een retailprijs, dus voor iedereen.
        ProductPrice.objects.create(product=self.lennox, category=groot, price=Decimal("3.00"))
        ProductPrice.objects.create(product=recept, category=groot, price=Decimal("1.00"))
        zonder_prijs = self._product("Nog geen prijs", self.meel, [])
        self.assertEqual(
            set(zichtbare_producten(self.tenant)), {self.lennox, self.rogge, recept, zonder_prijs}
        )
        resp = self.client.get("/winkel/meel/", HTTP_HOST=HOST)
        self.assertNotContains(resp, "Broodzakken")

    def test_kaarten_met_vanaf_prijs(self) -> None:
        rij = {k.product.name: k for k in kaarten(self.tenant, [self.lennox, self.rogge])}
        self.assertEqual((rij["Lennox"].vanaf, rij["Lennox"].prijs), (True, Decimal("3.75")))
        self.assertEqual((rij["Roggemeel"].vanaf, rij["Roggemeel"].prijs), (False, Decimal("3.50")))

    def test_kaart_zoals_in_het_assortiment(self) -> None:
        """Kiloprijs, "Kies" en afbreekpunten volgen de kaart in het assortiment."""
        rij = {k.product.name: k for k in kaarten(self.tenant, [self.lennox, self.rogge])}
        self.assertEqual(rij["Lennox"].kilo, "1 kg \u00b7 \u20ac 3,75/kg")
        self.assertTrue(rij["Lennox"].keuze)
        self.assertEqual((rij["Roggemeel"].kilo, rij["Roggemeel"].keuze), ("", False))
        lang = self._product("Zondagsbrood", self.meel, [], prijs="5.045872")
        [kaart] = kaarten(self.tenant, [lang])
        self.assertEqual(kaart.naam_afbreek.replace("\u00ad", ""), "Zondagsbrood")
        self.assertIn("\u00ad", kaart.naam_afbreek)
        self.assertFalse(kaart.vanaf)

    def test_overzicht_zonder_grens_voor_de_schuifrij(self) -> None:
        for i in range(5):
            self._product(f"Meel {i}", self.meel, [], prijs="1.00")
        [(_, vier)] = overzicht(self.tenant)
        [(_, alle)] = overzicht(self.tenant, per_rij=None)
        self.assertEqual((len(vier), len(alle)), (4, 7))

    def test_overzicht_en_categorie(self) -> None:
        [(categorie, rij)] = overzicht(self.tenant)
        self.assertEqual(categorie, self.meel)
        self.assertEqual({k.product for k in rij}, {self.lennox, self.rogge})
        cat, pagina, rij = categoriepagina(self.tenant, "meel")
        self.assertEqual(cat, self.meel)
        self.assertEqual(len(rij), 2)

    def test_verborgen_categorie_en_vinkje_uit(self) -> None:
        with self.assertRaises(NietGevonden):
            categoriepagina(self.tenant, "kassa")
        self.tenant.winkelpaginas_aan = False
        with self.assertRaises(NietGevonden):
            overzicht(self.tenant)

    def test_paginas_via_http(self) -> None:
        resp = self.client.get("/winkel/", HTTP_HOST=HOST)
        self.assertContains(resp, "Meel &amp; bloem")
        self.assertContains(resp, "Vanaf")  # webshopkaart (winkel/_kaart.html)
        self.assertContains(resp, f'href="/winkel/{self.lennox.slug}/"')
        resp = self.client.get("/winkel/meel/", HTTP_HOST=HOST)
        self.assertContains(resp, "Roggemeel")
        self.assertNotContains(resp, "Kassakoek")
        self.assertEqual(self.client.get("/winkel/kassa/", HTTP_HOST=HOST).status_code, 404)

    def test_overzicht_heeft_collectiemarkup_en_beschrijving(self) -> None:
        html = self.client.get("/winkel/", HTTP_HOST=HOST).content.decode()
        blok = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        assert blok is not None
        pagina, kruimels = json.loads(blok.group(1))["@graph"]
        self.assertEqual(pagina["@type"], "CollectionPage")
        [item] = pagina["mainEntity"]["itemListElement"]
        self.assertEqual(item["name"], "Meel & bloem")
        self.assertTrue(item["url"].endswith("/winkel/meel/"))
        self.assertNotIn("Alleen kassa", html.split("</head>")[0])
        self.assertEqual(kruimels["@type"], "BreadcrumbList")
        self.assertIn(
            'content="De winkel van KRS: meel &amp; bloem. Met herkomst, prijzen en recepten."',
            html,
        )

    def test_beschrijving_zonder_categorieen(self) -> None:
        self.assertEqual(
            overzicht_beschrijving("KRS", []),
            "De winkel van KRS, met herkomst, prijzen en recepten.",
        )
        lang = overzicht_beschrijving("KRS", ["A", "B", "C", "D", "E"])
        self.assertIn(": a, b, c, d.", lang)

    def test_productslug_wint_van_categorieslug(self) -> None:
        Product.objects.filter(pk=self.rogge.pk).update(slug="meel")
        resp = self.client.get("/winkel/meel/", HTTP_HOST=HOST)
        self.assertContains(resp, "Kies je zak", count=0)
        self.assertContains(resp, "<h1>Roggemeel</h1>", html=True)

    def test_ongeldige_pagina_valt_terug(self) -> None:
        resp = self.client.get("/winkel/meel/", {"pagina": "abc"}, HTTP_HOST=HOST)
        self.assertEqual(resp.status_code, 200)

    def test_andere_tenant_ziet_niets(self) -> None:
        ander = Tenant.objects.create(
            name="Ander", slug="ander", domain="ander.test", winkelpaginas_aan=True
        )
        self.assertEqual(list(zichtbare_producten(ander)), [])
        with self.assertRaises(NietGevonden):
            categoriepagina(ander, "meel")

    def test_verwant(self) -> None:
        rij = verwant(self.tenant, self.lennox, self.meel)
        self.assertEqual([k.product for k in rij], [self.rogge])
        self.assertEqual(verwant(self.tenant, self.lennox, None), [])

    def test_querybudget(self) -> None:
        self.client.get("/winkel/meel/", HTTP_HOST=HOST)
        # Elk +1 voor de certificaten ("biologisch" in titel en beschrijving, docs "Zoektekst").
        with self.assertNumQueries(16):
            self.client.get("/winkel/meel/", HTTP_HOST=HOST)
        with self.assertNumQueries(15):
            self.client.get("/winkel/", HTTP_HOST=HOST)
        # Vast aantal: meer producten geeft geen extra queries (alles geprefetcht).
        for i in range(5):
            self._product(f"Extra {i}", self.meel, [("1 kg", 1000, "1.00")])
        with self.assertNumQueries(16):
            self.client.get("/winkel/meel/", HTTP_HOST=HOST)
