"""De catalogus geeft de link naar de eigen winkelpagina mee (ADR-0016, quick view "Alles over dit product").

Leeg als de bakkerij geen winkelpagina's heeft; geen extra query per product.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from core.test_base import MadeFlowTestCase
from products.models import Product, ProductPrice
from shop.services.winkeloverzicht import winkelpagina_ids


@override_settings(ROOT_URLCONF="shop.urls")
class CatalogusWinkelUrlTests(MadeFlowTestCase):
    def _product(self, naam: str) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.00")
        )
        return product

    def _lijst(self) -> tuple[dict[str, Any], int]:
        with CaptureQueriesContext(connection) as ctx:
            response = self.client.get("/api/products/")
        self.assertEqual(response.status_code, 200)
        return {p["name"]: p for p in response.json()}, len(ctx.captured_queries)

    def test_zonder_winkelpaginas_leeg(self) -> None:
        self._product("Lennox")
        lijst, _ = self._lijst()
        self.assertEqual(lijst["Lennox"]["winkel_url"], "")

    def test_met_winkelpaginas_de_link(self) -> None:
        self.tenant.winkelpaginas_aan = True
        self.tenant.save(update_fields=["winkelpaginas_aan"])
        lennox = self._product("Lennox")
        lijst, _ = self._lijst()
        self.assertEqual(lijst["Lennox"]["winkel_url"], f"/winkel/{lennox.slug}/")

    def test_geen_link_zonder_pagina(self) -> None:
        """Product dat in de catalogus staat maar geen pagina heeft (verborgen in de webshop-
        overzichten): geen link naar een 404. Het predicaat is zichtbare_producten."""
        self.tenant.winkelpaginas_aan = True
        self.tenant.save(update_fields=["winkelpaginas_aan"])
        lennox = self._product("Lennox")
        self.assertIn(lennox.pk, winkelpagina_ids(self.tenant))
        Product.objects.filter(pk=lennox.pk).update(is_archived=True)
        self.assertNotIn(lennox.pk, winkelpagina_ids(self.tenant))
        self.tenant.winkelpaginas_aan = False
        self.assertEqual(winkelpagina_ids(self.tenant), frozenset())

    def test_absoluut_op_het_domein_waar_de_pagina_staat(self) -> None:
        """Pagina's op het hoofddomein: de link gaat er direct heen, niet via een 301."""
        self.tenant.winkelpaginas_aan = True
        self.tenant.hosting_mode = "module"
        self.tenant.domain = "korenschoof.test"
        self.tenant.domain_verified = True
        self.tenant.save()
        lennox = self._product("Lennox")
        lijst, _ = self._lijst()
        self.assertEqual(
            lijst["Lennox"]["winkel_url"], f"https://korenschoof.test/winkel/{lennox.slug}/"
        )
        self.tenant.winkel_op_hoofddomein = False
        self.tenant.save()
        lijst, _ = self._lijst()
        self.assertEqual(
            lijst["Lennox"]["winkel_url"],
            f"https://{self.tenant.get_shop_domain()}/winkel/{lennox.slug}/",
        )

    def test_de_link_kost_een_query_per_verzoek(self) -> None:
        """Eén query voor alle id's met een pagina, niet één per product."""
        for naam in ("Lennox", "Rogge", "Spelt", "Haver"):
            self._product(naam)
        self._lijst()  # warme caches (tenant, branding)
        _, zonder = self._lijst()
        self.tenant.winkelpaginas_aan = True
        self.tenant.save(update_fields=["winkelpaginas_aan"])
        lijst, met = self._lijst()
        self.assertTrue(all(p["winkel_url"] for p in lijst.values()))
        self.assertEqual(met, zonder + 1)

    @override_settings(ROOT_URLCONF="bakery_backoffice.urls")
    def test_ook_op_de_backoffice_urlconf_geen_fout(self) -> None:
        """Dezelfde view hangt ook onder de backoffice-urls; de link komt uit shop.urls."""
        self.tenant.winkelpaginas_aan = True
        self.tenant.save(update_fields=["winkelpaginas_aan"])
        lennox = self._product("Lennox")
        lijst, _ = self._lijst()
        self.assertEqual(lijst["Lennox"]["winkel_url"], f"/winkel/{lennox.slug}/")
