"""Productfeed voor Merchant Center (docs/features/winkelpaginas.md, "Feed").

Eén regel per zak die per post kan, met prijs boven nul en een echte foto; dezelfde prijs als
de pagina; verzendkosten uit de checkout; bio alleen met beide certificaten; geen andere tenant.
"""

from __future__ import annotations

import datetime
import xml.etree.ElementTree as ET  # noqa: S405 - eigen uitvoer in een test
from decimal import Decimal

from django.utils import timezone

from core.models import Tenant
from products.models import Product, ProductPrice
from shop.services.productpagina import bouw_productpagina, zak_van
from shop.services.winkelfeed import G, feed_xml, feedregels
from shop.tests_winkelpagina import HOST, WinkelpaginaBasis


class WinkelfeedTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        self._verzending(brievenbus=True)
        Product.objects.filter(pk=self.lennox.pk).update(image="tenants/1/lennox.webp")

    def _items(self) -> list[dict[str, str]]:
        resp = self.client.get("/winkel/feed.xml", HTTP_HOST=HOST)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp["Content-Type"].startswith("application/xml"))
        kanaal = ET.fromstring(resp.content).find("channel")  # noqa: S314 - eigen uitvoer
        assert kanaal is not None
        items = []
        for item in kanaal.findall("item"):
            velden = {kind.tag.replace(f"{{{G}}}", ""): (kind.text or "") for kind in item}
            verzending = item.find(f"{{{G}}}shipping")
            assert verzending is not None
            velden["shipping"] = " ".join(k.text or "" for k in verzending)
            items.append(velden)
        return items

    def test_regel_per_zak_met_groep_link_prijs_en_eenheid(self) -> None:
        een, vijf = self._items()
        self.assertEqual(een["item_group_id"], vijf["item_group_id"])
        self.assertTrue(een["link"].endswith(f"/winkel/{self.lennox.slug}/?gewicht=1kg"))
        self.assertEqual((een["price"], vijf["price"]), ("3.75 EUR", "13.25 EUR"))
        self.assertEqual(
            (vijf["unit_pricing_measure"], vijf["unit_pricing_base_measure"]), ("5000g", "1kg")
        )
        self.assertEqual((een["price"].split()[1], een["identifier_exists"]), ("EUR", "no"))
        self.assertIn("Flours", een["google_product_category"])
        self.assertTrue(een["image_link"].endswith("/media/tenants/1/lennox.webp"))
        # Verzendkosten volgen de checkout: 1 kg door de brievenbus, 5 kg te zwaar.
        self.assertEqual((een["price"], een["shipping"]), ("3.75 EUR", "NL 4.25 EUR"))
        self.assertEqual(vijf["shipping"], "NL 8.95 EUR")

    def test_voorbestelling_met_startdatum(self) -> None:
        """Kerststol vanaf 1 december: tot die dag "preorder" met datum, daarna "in_stock"."""
        vanaf = timezone.localdate() + datetime.timedelta(days=20)
        Product.objects.filter(pk=self.lennox.pk).update(available_from=vanaf)
        een, vijf = self._items()
        self.assertEqual((een["availability"], vijf["availability"]), ("preorder", "preorder"))
        self.assertTrue(een["availability_date"].startswith(f"{vanaf.isoformat()}T00:00+0"))
        Product.objects.filter(pk=self.lennox.pk).update(available_from=timezone.localdate())
        een, _ = self._items()
        self.assertEqual(een["availability"], "in_stock")
        self.assertNotIn("availability_date", een)

    def test_pagina_en_feed_noemen_dezelfde_prijs(self) -> None:
        pagina = bouw_productpagina(self.tenant, self.lennox.slug or "")
        feed = {r.link.rsplit("=", 1)[1]: r.prijs for r in feedregels(self.tenant)}
        self.assertEqual(feed, {z.sleutel: z.prijs for z in pagina.zakken})

    def test_zak_van_geeft_prijs_en_prijs_per_kilo(self) -> None:
        vijf = self.lennox.variants.get(weight_grams=5000)
        zak = zak_van(vijf, self.retail)
        self.assertEqual(
            (zak.sleutel, zak.prijs, zak.per_kg), ("5kg", Decimal("13.25"), Decimal("2.65"))
        )

    def test_tekst_kan_de_xml_niet_breken(self) -> None:
        Product.objects.filter(pk=self.lennox.pk).update(name="Bloem & <zout>")
        xml = feed_xml(self.tenant)
        self.assertTrue(xml.startswith(b"<?xml"))
        self.assertIn(b"Bloem &amp; &lt;zout&gt;", xml)

    def test_titel_alleen_bio_met_beide_certificaten(self) -> None:
        self.assertEqual(feedregels(self.tenant)[0].titel, "Tarwebloem Lennox van Landgoud 1 kg")
        self._certificaten()
        self.assertEqual(
            feedregels(self.tenant)[0].titel, "Bio Tarwebloem Lennox van Landgoud 1 kg"
        )

    def test_niet_per_post_zonder_foto_of_zonder_prijs_valt_af(self) -> None:
        ProductPrice.objects.filter(product__parent=self.lennox, product__weight_grams=5000).update(
            price=Decimal("0")
        )
        self.assertEqual(len(feedregels(self.tenant)), 1)
        Product.objects.filter(pk=self.lennox.pk).update(image="")
        self.assertEqual(feedregels(self.tenant), [])
        Product.objects.filter(pk=self.lennox.pk).update(image="x.webp", niet_per_post=True)
        self.assertEqual(feedregels(self.tenant), [])

    def test_vinkje_uit_404_en_andere_tenant_leeg(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander", domain="ander.test")
        self.assertEqual(feedregels(ander), [])
        Tenant.objects.filter(pk=self.tenant.pk).update(winkelpaginas_aan=False)
        self.assertEqual(self.client.get("/winkel/feed.xml", HTTP_HOST=HOST).status_code, 404)

    def test_vast_aantal_queries(self) -> None:
        self._items()
        with self.assertNumQueries(13):
            self._items()
