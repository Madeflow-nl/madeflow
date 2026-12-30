"""Kleine foto's in de kassakiezer, geen img bij teksttegels (PLAN_KASSA_HANDHELD, COMMIT_6).

De kiezer toont alleen tegels; de volle foto (800 px) is daar verspilde decodeertijd op de
handheld. ``picker_query`` geeft de kleine versie (360 px) met terugval op de volle, zonder
extra queries. Met uitstraling "tekst" staat er geen ``<img>`` in de tegel.
"""

from __future__ import annotations

import posixpath
import re
from decimal import Decimal
from typing import Any

from django.core.files.storage import default_storage
from django.db import connection
from django.template import Context, Template
from django.test.utils import CaptureQueriesContext

from kassa.services.uitstraling import Uitstraling
from orders.services.picker_query import get_picker_products_page
from products.models import PriceCategory, Product, ProductPrice
from products.services import thumbnails
from products.tests_services_thumbnails import ThumbnailTestCase, _photo


class KiezerKleineFotoTests(ThumbnailTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_order": 0, "is_default": True},
        )

    def _product(self, naam: str, foto: bool = True) -> Product:
        product = Product.objects.create(tenant=self.tenant, name=naam, sku=naam[:6])
        if foto:
            product.image = _photo()
            product.save()
        ProductPrice.objects.create(
            product=product, category=self.retail, price=Decimal("2.00"), is_available=True
        )
        return product

    def _records(self) -> dict[str, dict[str, Any]]:
        page = get_picker_products_page(self.tenant, "", 1, 50, None)
        return {r["name"]: r for r in page["products"]}

    def test_kiezer_geeft_de_kleine_foto(self) -> None:
        product = self._product("Brood")
        klein = default_storage.url(thumbnails.thumbnail_name(product.image.name))
        self.assertEqual(self._records()["Brood"]["image_url"], klein)
        self.assertNotEqual(klein, product.image.url)

    def test_zonder_kleine_versie_de_volle_foto(self) -> None:
        product = self._product("Brood")
        default_storage.delete(thumbnails.thumbnail_name(product.image.name))
        self.assertEqual(self._records()["Brood"]["image_url"], product.image.url)

    def test_zonder_foto_geen_url(self) -> None:
        self._product("Kaal", foto=False)
        self.assertIsNone(self._records()["Kaal"]["image_url"])

    def test_variant_zonder_eigen_foto_krijgt_de_kleine_van_het_product(self) -> None:
        product = self._product("Taart")
        Product.objects.create(
            tenant=self.tenant, name="Taart groot", variant_name="Groot", parent=product
        )
        record = self._records()["Taart"]
        self.assertEqual([v["image_url"] for v in record["variants"]], [record["image_url"]])

    def test_kleine_foto_blijft_in_de_map_van_de_tenant(self) -> None:
        product = self._product("Brood")
        map_volle = posixpath.dirname(posixpath.dirname(product.image.name))
        self.assertTrue(
            thumbnails.thumbnail_name(product.image.name).startswith(map_volle + "/thumbs/")
        )

    def test_query_aantal_gelijk_met_en_zonder_fotos(self) -> None:
        for i in range(3):
            self._product(f"Kaal {i}", foto=False)
        with CaptureQueriesContext(connection) as zonder:
            get_picker_products_page(self.tenant, "Kaal", 1, 50, None)
        for i in range(3):
            self._product(f"Foto {i}")
        with CaptureQueriesContext(connection) as met:
            get_picker_products_page(self.tenant, "Foto", 1, 50, None)
        self.assertEqual(len(met), len(zonder))


def _tegel(tegels: str | None) -> str:
    bron = '{% include "orders/_product_picker.html" with kassa_tegel=True %}'
    context = {} if tegels is None else {"uitstraling": Uitstraling(tegels=tegels)}
    html = Template(bron).render(Context(context))
    begin = html.index('<template x-for="p in kgTegels"')  # de platte kassalijst (C10b)
    eind = html.index('class="pos-tile-expanded"', begin)
    return re.sub(r"\s+", " ", html[begin:eind])


class TegelUitstralingTests(ThumbnailTestCase):
    def test_teksttegels_hebben_geen_img(self) -> None:
        self.assertNotIn("<img", _tegel("tekst"))
        self.assertIn("pos-tile-name", _tegel("tekst"))

    def test_variantfoto_alleen_in_de_dom_bij_open_uitklapvak(self) -> None:
        bron = '{% include "orders/_product_picker.html" with kassa_tegel=True %}'
        html = Template(bron).render(Context({"uitstraling": Uitstraling(tegels="tekst")}))
        sjabloon = html.index('<template x-if="expandedProduct === p.id">')
        img = html.index("pos-variant-img", sjabloon)
        self.assertIn('class="pos-tile-expanded"', html[sjabloon:img])

    def test_fototegel_laadt_lui_met_vaste_maat(self) -> None:
        for tegel in (_tegel("foto"), _tegel(None)):
            self.assertIn("<img", tegel)
            for attr in ('loading="lazy"', 'decoding="async"', 'width="360"', 'height="360"'):
                self.assertIn(attr, tegel)
