"""Markup van de winkelpagina (docs/features/winkelpaginas.md, "Markup").

Pagina en markup noemen dezelfde prijs per zak; elke zak een Offer (nooit AggregateOffer) met
prijs per kg; één zak = gewoon Product; bio staat niet in de markup; kenmerken als
additionalProperty; tekst kan niet uit het script-blok breken.
"""

from __future__ import annotations

import datetime
import json
import re
from decimal import Decimal
from typing import Any

from django.utils import timezone

from products.models import Product, ProductPrice
from products.services.kennis import zet_kenmerken
from shop.seo import offer_jsonld, voorbestelbaar_vanaf
from shop.tests_winkelpagina import WinkelpaginaBasis


def _markup(html: str) -> dict[str, Any]:
    gevonden = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert gevonden is not None
    return json.loads(gevonden.group(1))  # type: ignore[no-any-return]


class WinkelMarkupTests(WinkelpaginaBasis):
    def test_elke_zak_heeft_de_omschrijving(self) -> None:
        """Search Console "Missing field description" (9 nov) gold voor de zakken."""
        Product.objects.filter(pk=self.lennox.pk).update(description="Sterke tarwebloem.")
        groep, _ = _markup(self._get().content.decode())["@graph"]
        self.assertEqual({v["description"] for v in groep["hasVariant"]}, {"Sterke tarwebloem."})

    def test_voorbestelling_tot_de_eerste_besteldag(self) -> None:
        """Pas vanaf 1 december te bestellen: PreOrder met availabilityStarts, niet InStock."""
        vanaf = timezone.localdate() + datetime.timedelta(days=20)
        Product.objects.filter(pk=self.lennox.pk).update(available_from=vanaf)
        groep, _ = _markup(self._get().content.decode())["@graph"]
        for variant in groep["hasVariant"]:
            self.assertEqual(variant["offers"]["availability"], "https://schema.org/PreOrder")
            self.assertEqual(variant["offers"]["availabilityStarts"], vanaf.isoformat())

    def test_voorbestelbaar_vanaf_neemt_de_laatste_toekomstige_start(self) -> None:
        vandaag = datetime.date(2026, 11, 9)
        hoofd = Product(available_from=datetime.date(2026, 12, 1))
        zak = Product(available_from=datetime.date(2026, 12, 5))
        self.assertEqual(voorbestelbaar_vanaf(hoofd, zak, vandaag=vandaag), zak.available_from)
        self.assertIsNone(voorbestelbaar_vanaf(Product(available_from=vandaag), vandaag=vandaag))
        self.assertIsNone(voorbestelbaar_vanaf(Product(), vandaag=vandaag))
        uitverkocht = offer_jsonld(
            url="u", prijs="1", op_voorraad=False, vanaf=hoofd.available_from
        )
        self.assertEqual(uitverkocht["availability"], "https://schema.org/OutOfStock")
        self.assertNotIn("availabilityStarts", uitverkocht)

    def test_verzend_en_retourbeleid_per_zak(self) -> None:
        self._verzending(brievenbus=True)
        groep, _ = _markup(self._get().content.decode())["@graph"]
        offers = {v["name"]: v["offers"] for v in groep["hasVariant"]}
        een, vijf = offers[f"{self.lennox.name} 1 kg"], offers[f"{self.lennox.name} 5 kg"]
        self.assertEqual(een["shippingDetails"]["shippingRate"]["value"], "4.25")
        self.assertEqual(vijf["shippingDetails"]["shippingRate"]["value"], "8.95")  # te zwaar
        levertijd = een["shippingDetails"]["deliveryTime"]  # Google wil deliveryTime (9 nov)
        self.assertEqual(levertijd["@type"], "ShippingDeliveryTime")
        self.assertEqual(levertijd["transitTime"]["maxValue"], 2)
        retour = een["hasMerchantReturnPolicy"]
        self.assertEqual(retour["merchantReturnDays"], 14)
        self.assertEqual(retour["returnShippingFeesAmount"]["value"], "8.95")

    def test_niet_per_post_gaat_niet_per_post_en_retour_niet_mogelijk(self) -> None:
        """Search Console (13 nov) miste shippingDetails en hasMerchantReturnPolicy bij vers brood."""
        self._verzending()
        Product.objects.filter(pk=self.lennox.pk).update(niet_per_post=True)
        groep, _ = _markup(self._get().content.decode())["@graph"]
        for variant in groep["hasVariant"]:
            verzending = variant["offers"]["shippingDetails"]
            self.assertIs(verzending["doesNotShip"], True)
            self.assertNotIn("shippingRate", verzending)
            retour = variant["offers"]["hasMerchantReturnPolicy"]
            self.assertEqual(
                retour["returnPolicyCategory"], "https://schema.org/MerchantReturnNotPermitted"
            )
            self.assertNotIn("merchantReturnDays", retour)

    def test_productgroup_met_offer_per_zak(self) -> None:
        html = self._get().content.decode()
        groep, kruimels = _markup(html)["@graph"]
        self.assertEqual(groep["@type"], "ProductGroup")
        self.assertNotIn("AggregateOffer", html)
        prijzen = [v["offers"]["price"] for v in groep["hasVariant"]]
        self.assertEqual(prijzen, ["3.75", "13.25"])
        vijf = groep["hasVariant"][1]
        self.assertTrue(vijf["url"].endswith("?gewicht=5kg"))
        self.assertEqual(
            vijf["weight"], {"@type": "QuantitativeValue", "value": 5000, "unitCode": "GRM"}
        )
        self.assertEqual(vijf["offers"]["priceSpecification"]["price"], "2.65")
        self.assertEqual(groep["countryOfOrigin"]["name"], "NL")
        self.assertEqual(kruimels["@type"], "BreadcrumbList")
        self.assertEqual(kruimels["itemListElement"][-1]["name"], "Tarwebloem Lennox van Landgoud")

    def test_markupprijs_is_paginaprijs(self) -> None:
        html = self._get(gewicht="5kg").content.decode()
        self.assertIn("<span data-winkel-prijs>€ 13,25</span>", html)
        prijzen = [v["offers"]["price"] for v in _markup(html)["@graph"][0]["hasVariant"]]
        self.assertIn("13.25", prijzen)

    def test_geen_bio_certificering_in_markup(self) -> None:
        self._certificaten()
        html = self._get().content.decode()
        self.assertNotIn("hasCertification", html)
        self.assertNotIn("FAQPage", html)

    def test_kenmerken_als_eigenschap(self) -> None:
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        groep = _markup(self._get().content.decode())["@graph"][0]
        self.assertEqual(
            groep["additionalProperty"],
            [{"@type": "PropertyValue", "name": "Type", "value": "T55"}],
        )

    def test_een_zak_is_gewoon_product(self) -> None:
        enkel = Product.objects.create(
            tenant=self.tenant,
            name="Roggemeel",
            is_active=True,
            vat_category=self.laag,
            sku="ROG-1",
        )
        ProductPrice.objects.create(product=enkel, category=self.retail, price=Decimal("3.211009"))
        groep = _markup(self._get(f"/winkel/{enkel.slug}/").content.decode())["@graph"][0]
        self.assertEqual(groep["@type"], "Product")
        self.assertEqual(groep["offers"]["price"], "3.50")
        self.assertNotIn("hasVariant", groep)

    def test_zonder_prijs_geen_offer(self) -> None:
        kaal = Product.objects.create(tenant=self.tenant, name="Kale zak", is_active=True)
        groep = _markup(self._get(f"/winkel/{kaal.slug}/").content.decode())["@graph"][0]
        self.assertNotIn("offers", groep)
        self.assertNotIn("hasVariant", groep)

    def test_tekst_breekt_niet_uit_het_scriptblok(self) -> None:
        self.lennox.description = "</script><script>alert(1)</script>"
        self.lennox.save()
        html = self._get().content.decode()
        self.assertNotIn("<script>alert(1)", html)
        self.assertEqual(
            _markup(html)["@graph"][0]["description"], "</script><script>alert(1)</script>"
        )

    def test_offer_bouwer(self) -> None:
        offer = offer_jsonld(url="https://x/", prijs=Decimal("3.75"), op_voorraad=False)
        self.assertEqual(offer["@type"], "Offer")
        self.assertEqual(offer["availability"], "https://schema.org/OutOfStock")
        self.assertNotIn("priceSpecification", offer)


class ZonderPrijsGeenProductMarkup(WinkelpaginaBasis):
    def test_product_zonder_prijs_alleen_kruimelpad(self) -> None:
        kaal = Product.objects.create(tenant=self.tenant, name="Kale zak", is_active=True)
        html = self._get(f"/winkel/{kaal.slug}/").content.decode()
        blok = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        assert blok is not None
        typen = [g["@type"] for g in json.loads(blok.group(1))["@graph"]]
        self.assertEqual(typen, ["BreadcrumbList"])
