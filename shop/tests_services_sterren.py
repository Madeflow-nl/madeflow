"""Echte sterren op de winkelpagina (docs/features/winkelpaginas.md, "Beoordelingen").

Wat hier vastligt: vanaf 3 beoordelingen staat het gemiddelde met het aantal op de pagina en
als aggregateRating in de markup, met hetzelfde getal; daaronder niets; de feedbacktekst komt
nooit op de pagina; een product zonder prijs met sterren blijft een geldig Product.
"""

from __future__ import annotations

import json
import re
from decimal import Decimal
from typing import Any

from django.utils import timezone

from customers.models import Customer
from orders.models import Order
from products.models import Product, ProductRating
from shop.services.productpagina import beoordeling_van
from shop.tests_winkelpagina import WinkelpaginaBasis


class SterrenTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        self.klant = Customer.objects.create(tenant=self.tenant, name="Klant", email="k@x.nl")

    def _stem(self, product: Product, sterren: int, nummer: int) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.klant,
            order_number=f"KRS-T-{product.pk}-{nummer}",
            order_date=timezone.now(),
            total=Decimal("5"),
            fulfilment_type="pickup",
        )
        ProductRating.objects.create(
            product=product, order=order, customer=self.klant, stars=sterren, feedback="geheim"
        )

    def _jsonld(self, html: str) -> dict[str, Any]:
        blok = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
        assert blok is not None
        data: dict[str, Any] = json.loads(blok.group(1))
        return data

    def test_vanaf_drie_stemmen_op_pagina_en_in_markup(self) -> None:
        self._stem(self.lennox, 5, 1)
        self._stem(self.lennox, 4, 2)
        self.assertIsNone(beoordeling_van(self.lennox))
        self.assertNotIn("pp__sterren", self._get().content.decode())
        self._stem(self.lennox, 5, 3)
        self.assertEqual(beoordeling_van(self.lennox), {"gemiddelde": Decimal("4.7"), "aantal": 3})
        html = self._get().content.decode()
        self.assertIn("4,7 · 3 beoordelingen van klanten", html)
        self.assertNotIn("geheim", html)
        rating = self._jsonld(html)["@graph"][0]["aggregateRating"]
        self.assertEqual((rating["ratingValue"], rating["ratingCount"]), ("4.7", 3))

    def test_zonder_prijs_met_sterren_blijft_product(self) -> None:
        brood = Product.objects.create(tenant=self.tenant, name="Masteluin", is_active=True)
        for i in range(3):
            self._stem(brood, 5, i)
        graaf = self._jsonld(self._get(f"/winkel/{brood.slug}/").content.decode())["@graph"]
        self.assertEqual(graaf[0]["@type"], "Product")
        self.assertNotIn("offers", graaf[0])
        self.assertEqual(graaf[0]["aggregateRating"]["ratingCount"], 3)
