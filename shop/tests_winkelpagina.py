"""Openbare productpagina /winkel/<slug>/ (docs/features/winkelpaginas.md).

Wat hier vastligt: zonder vinkje 404; onbekend of van een andere bakkerij 404; uit de winkel
410; de gewichtskeuze via ?gewicht= kiest de juiste zak en prijs zonder JavaScript; elk blok
verschijnt alleen met gegevens; de bio-regel volgt de certificaten; het querybudget ligt vast.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

from django.test import TestCase, override_settings

from core.models import Tenant
from core.test_utils import delete_all_tenants
from products.models import PriceCategory, Product, ProductCategory, ProductPrice, VatCategory
from products.services.kennis import zet_kenmerken, zet_vragen
from products.services.receptkoppeling import zet_receptproducten
from sourcing.models import Supplier
from sourcing.models_certificaat import BioCertificaat
from sourcing.services.analyse import zet_analyse
from sourcing.services.bio_claim import bio_claim_toegestaan

HOST = "winkelpagina.test"


@override_settings(ALLOWED_HOSTS=["*"])
class WinkelpaginaBasis(TestCase):
    """Gedeelde opzet (ook voor de markuptests); zelf zonder tests."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="De Korenschoof",
            slug="korenschoof",
            domain=HOST,
            domain_verified=True,
            winkelpaginas_aan=True,
        )
        self.laag = VatCategory.objects.create(
            tenant=self.tenant, name="Laag", slug="laag", rate=Decimal("0.09")
        )
        self.retail = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="retail",
            name="Retail",
            is_default=True,
            is_active=True,
            display_incl_vat=True,
        )
        self.meel = ProductCategory.objects.create(
            tenant=self.tenant, name="Meel & bloem", slug="meel"
        )
        self.landgoud = Supplier.objects.create(
            tenant=self.tenant,
            name="Landgoud",
            plaats="Kloosterburen",
            korte_tekst="Familie Havenga.",
            openbaar=True,
        )
        self.lennox = Product.objects.create(
            tenant=self.tenant,
            name="Tarwebloem Lennox van Landgoud",
            is_active=True,
            vat_category=self.laag,
            short_description="Het begin van een goed brood.",
            biologisch=True,
            bio_landbouw="nl",
            supplier=self.landgoud,
            gebruik="Voor wit brood en pizza.",
        )
        self.lennox.categories.add(self.meel)
        for gram, prijs in ((1000, "3.440367"), (5000, "12.155963")):
            variant = Product.objects.create(
                tenant=self.tenant,
                name=f"Lennox {gram // 1000} kg",
                parent=self.lennox,
                variant_name=f"{gram // 1000} kg",
                weight_grams=gram,
                is_active=True,
                vat_category=self.laag,
            )
            ProductPrice.objects.create(
                product=variant, category=self.retail, price=Decimal(prijs), is_available=True
            )
        self.url = f"/winkel/{self.lennox.slug}/"

    def _verzending(self, brievenbus: bool = False) -> None:
        """Verzendproducten zoals bij een echte bakkerij: pakket 8,95, brievenbuspakje 4,25, retourlabel 8,95."""
        for soort, excl in (
            ("pakket", "8.211009"),
            ("brievenbuspakje", "3.899083"),
            ("retourlabel", "8.211009"),
        ):
            p = Product.objects.create(
                tenant=self.tenant,
                name=soort,
                is_shipping_fee=True,
                shipping_kind=soort,
                is_active=True,
                vat_category=self.laag,
            )
            ProductPrice.objects.create(product=p, category=self.retail, price=Decimal(excl))
        if brievenbus:
            Tenant.objects.filter(pk=self.tenant.pk).update(
                brievenbuspakje_aan=True, brievenbus_max_gram=2000
            )
            self.tenant.refresh_from_db()
            Product.objects.filter(pk=self.lennox.pk).update(brievenbus_per_pakje=1)

    def _get(self, url: str | None = None, **params: str) -> Any:
        return self.client.get(url or self.url, params, HTTP_HOST=HOST)

    def _certificaten(self) -> None:
        for supplier, nummer in ((self.landgoud, "NL-BIO-LG"), (None, "XX-BIO-99.0001")):
            BioCertificaat.objects.create(
                tenant=self.tenant,
                supplier=supplier,
                nummer=nummer,
                geldig_van=date(2020, 1, 1),
                geldig_tot=date(2099, 1, 1),
            )


class WinkelpaginaTests(WinkelpaginaBasis):
    def test_vinkje_uit_geeft_404(self) -> None:
        self.tenant.winkelpaginas_aan = False
        self.tenant.save()
        self.assertEqual(self._get().status_code, 404)

    def test_onbekend_adres_geeft_404(self) -> None:
        self.assertEqual(self._get("/winkel/bestaat-niet/").status_code, 404)

    def test_gearchiveerd_geeft_410(self) -> None:
        self.lennox.is_archived = True
        self.lennox.save()
        self.assertEqual(self._get().status_code, 410)

    def test_product_van_andere_bakkerij_geeft_404(self) -> None:
        ander = Tenant.objects.create(
            name="Ander", slug="ander", domain="ander.test", winkelpaginas_aan=True
        )
        vreemd = Product.objects.create(tenant=ander, name="Geheime bloem", is_active=True)
        self.assertEqual(self._get(f"/winkel/{vreemd.slug}/").status_code, 404)

    def test_variant_heeft_geen_eigen_pagina(self) -> None:
        variant = self.lennox.variants.first()
        assert variant is not None
        self.assertIsNone(variant.slug)

    def test_eerste_zak_en_prijs_per_kg(self) -> None:
        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Tarwebloem Lennox van Landgoud", html)
        self.assertIn("€ 3,75", html)
        self.assertIn("€ 3,75 per kg", html)
        self.assertIn('value="1kg"', html)
        self.assertIn("In het mandje", html)

    def test_gewicht_kiest_de_zak_zonder_javascript(self) -> None:
        html = self._get(gewicht="5kg").content.decode()
        self.assertIn("<span data-winkel-prijs>€ 13,25</span>", html)
        self.assertIn("€ 2,65 per kg", html)

    def test_elke_zak_draagt_zijn_eigen_bestellink(self) -> None:
        """De knop wisselt mee met de zak (winkel.js); de server bouwt elke link."""
        zakken = {z.variant_name: z.pk for z in self.lennox.variants.all()}
        html = self._get(gewicht="5kg").content.decode()
        for naam, pk in zakken.items():
            sleutel = naam.replace(" ", "")
            radio = re.search(rf'<input[^>]*value="{sleutel}"[^>]*>', html, re.S)
            assert radio is not None
            self.assertIn(f"variant={pk}", radio.group(0))
        knop = re.search(r"<a[^>]*data-winkel-knop[^>]*>", html)
        assert knop is not None
        self.assertIn(f"variant={zakken['5 kg']}", knop.group(0))

    def test_ongeldig_gewicht_valt_terug_op_de_eerste(self) -> None:
        for waarde in ("<script>", "99kg"):
            html = self._get(gewicht=waarde).content.decode()
            self.assertIn("<span data-winkel-prijs>€ 3,75</span>", html)
            self.assertNotIn("<script>", html.split("</header>")[-1].split("<script src")[0])

    def test_canonical_zonder_querystring(self) -> None:
        html = self._get(gewicht="5kg").content.decode()
        self.assertIn(
            f'<link rel="canonical" href="https://{HOST}/winkel/{self.lennox.slug}/">', html
        )

    def test_bio_regel_alleen_met_geldige_certificaten(self) -> None:
        self.assertNotIn("gecontroleerd door", self._get().content.decode())
        self._certificaten()
        html = self._get().content.decode()
        self.assertIn("gecontroleerd door Skal Biocontrole", html)
        self.assertIn("NL-BIO-LG", html)
        self.assertIn("NL-landbouw", html)
        self.assertTrue(bio_claim_toegestaan(self.lennox))

    def test_blokken_alleen_met_gegevens(self) -> None:
        html = self._get().content.decode()
        self.assertIn("Waar je het voor gebruikt", html)
        self.assertIn("Familie Havenga.", html)
        self.assertIn('<p class="pp__herkomst">Landgoud, Kloosterburen</p>', html)
        self.assertIn("Vergelijkbaar met", html)
        for kop in ("Hiermee bakken wij", "gemeten", "Waarom wij dit gebruiken"):
            self.assertNotIn(kop, html)

    def test_kennis_analyse_vragen_en_recepten(self) -> None:
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        zet_vragen(self.lennox, [{"vraag": "Hoe bewaar ik bloem?", "antwoord": "Koel en droog."}])
        zet_analyse(
            supplier=self.landgoud,
            product=self.lennox,
            oogstjaar=2026,
            partij="Tarwe B2",
            lab="SPNA",
            rapportdatum=date(2026, 9, 4),
            waarden=[{"sleutel": "Eiwit", "waarde": "13,3", "eenheid": "%"}],
        )
        recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True, is_active=True
        )
        zet_receptproducten(recept, [self.lennox.pk])
        html = self._get().content.decode()
        self.assertIn('<tr class="dit">', html)
        self.assertIn("Hoe bewaar ik bloem?", html)
        self.assertIn("Oogst 2026, gemeten", html)
        self.assertIn(
            "Bron: SPNA, rapport van 4 september 2026, partij Tarwe B2 van Landgoud.", html
        )
        self.assertIn(f'href="/winkel/{recept.slug}/"', html)

    def test_product_zonder_prijs_is_niet_leverbaar(self) -> None:
        kaal = Product.objects.create(tenant=self.tenant, name="Kale zak", is_active=True)
        html = self._get(f"/winkel/{kaal.slug}/").content.decode()
        self.assertIn("Nu niet leverbaar", html)
        self.assertNotIn("In het mandje", html)

    def test_uit_hetzelfde_schap(self) -> None:
        self.assertNotIn("Uit hetzelfde schap", self._get().content.decode())
        rogge = Product.objects.create(
            tenant=self.tenant, name="Roggemeel", is_active=True, vat_category=self.laag
        )
        rogge.categories.add(self.meel)
        ProductPrice.objects.create(product=rogge, category=self.retail, price=Decimal("3.211009"))
        html = self._get().content.decode()
        self.assertIn("Uit hetzelfde schap", html)
        self.assertIn(f'href="/winkel/{rogge.slug}/"', html)
        self.assertIn("€ 3,50", html)

    def test_auteursregel(self) -> None:
        self.assertNotIn("Geschreven door", self._get().content.decode())
        self.tenant.winkelpaginas_auteur = "Sanne de Vries, bakker"
        self.tenant.save()
        self.assertIn("Geschreven door Sanne de Vries, bakker", self._get().content.decode())

    def test_querybudget(self) -> None:
        self._certificaten()
        self._verzending()
        self._get()  # warme caches (tenant, branding)
        # 26 plus de deur-check van de bestellink (standaardprijscategorie) en de vraagpagina's
        with self.assertNumQueries(28):
            self.assertEqual(self._get().status_code, 200)


class AdresVastTests(WinkelpaginaBasis):
    def test_eerste_bezoek_zet_het_adres_vast(self) -> None:
        oud = self.lennox.slug
        self.assertIsNone(self.lennox.slug_vastgezet_op)
        self.assertEqual(self._get().status_code, 200)
        self.lennox.refresh_from_db()
        self.assertIsNotNone(self.lennox.slug_vastgezet_op)
        self.lennox.name = "Andere naam"
        self.lennox.save()
        self.lennox.refresh_from_db()
        self.assertEqual(self.lennox.slug, oud)
        self.assertEqual(self._get(f"/winkel/{oud}/").status_code, 200)
