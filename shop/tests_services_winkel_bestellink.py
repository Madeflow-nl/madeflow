"""Bestellen vanaf een winkelpagina houdt product en zak vast (docs/features/twee-deuren.md).

Wat hier vastligt: zonder deuren direct het productpaneel; met deuren brood door de deur Brood
en de rest door de postdeur, met het product (en de gekozen zak) erbij; na de deur Brood geeft
de ingang het product door aan de dagkeuze; een ongeldige zak valt weg.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore
from django.test import RequestFactory, override_settings

from core.test_base import TwoTenantTestCase
from products.models import Product
from shop.services.deur import winkel_bestellink, winkel_bestellinks


@override_settings(ROOT_URLCONF="shop.urls")
class WinkelBestellinkTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.price_category.is_default = True
        self.price_category.fulfilment_mode = "pickup_and_delivery"
        self.price_category.bezorgdag_kiezen = False
        self.price_category.save()
        self.meel = Product.objects.create(
            tenant=self.tenant, name="Lennox", is_active=True, vat_category=self.vat_laag
        )
        self.zak = Product.objects.create(
            tenant=self.tenant,
            name="Lennox 5 kg",
            parent=self.meel,
            variant_name="5 kg",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.brood = Product.objects.create(
            tenant=self.tenant,
            name="Masteluin",
            is_active=True,
            niet_per_post=True,
            vat_category=self.vat_laag,
        )

    def _get(self, url: str) -> Any:
        return self.client.get(url, HTTP_HOST=self.TENANT_DOMAIN)

    def _request(self) -> Any:
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        request.session = SessionStore()
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return request

    def test_met_deuren_meel_door_de_postdeur_met_zak(self) -> None:
        self.assertEqual(
            winkel_bestellink(self._request(), self.tenant, self.meel, self.zak),
            f"/bestellen/deur/post/?product={self.meel.pk}&variant={self.zak.pk}",
        )

    def test_zonder_variant_of_zelfde_product_geen_zak(self) -> None:
        self.assertEqual(
            winkel_bestellink(self._request(), self.tenant, self.meel, self.meel),
            f"/bestellen/deur/post/?product={self.meel.pk}",
        )

    def test_een_link_per_zak_in_dezelfde_volgorde(self) -> None:
        self.assertEqual(
            winkel_bestellinks(self._request(), self.tenant, self.meel, [self.meel, self.zak]),
            [
                f"/bestellen/deur/post/?product={self.meel.pk}",
                f"/bestellen/deur/post/?product={self.meel.pk}&variant={self.zak.pk}",
            ],
        )

    def test_brood_door_de_deur_brood(self) -> None:
        self.assertEqual(
            winkel_bestellink(self._request(), self.tenant, self.brood),
            f"/bestellen/deur/ophalen/?product={self.brood.pk}",
        )

    def test_zonder_deuren_direct_het_productpaneel(self) -> None:
        self.price_category.fulfilment_mode = "pickup_only"
        self.price_category.save()
        self.assertEqual(
            winkel_bestellink(self._request(), self.tenant, self.meel, self.zak),
            f"/assortiment/?product={self.meel.pk}&variant={self.zak.pk}",
        )

    def test_postdeur_geeft_product_en_zak_door(self) -> None:
        resp = self._get(f"/bestellen/deur/post/?product={self.meel.pk}&variant={self.zak.pk}")
        self.assertRedirects(
            resp,
            f"/assortiment/?product={self.meel.pk}&variant={self.zak.pk}",
            fetch_redirect_response=False,
        )

    def test_ongeldige_zak_valt_weg(self) -> None:
        resp = self._get(f"/bestellen/deur/post/?product={self.meel.pk}&variant=abc")
        self.assertRedirects(
            resp, f"/assortiment/?product={self.meel.pk}", fetch_redirect_response=False
        )

    def test_deur_brood_geeft_product_door_aan_de_dagkeuze(self) -> None:
        resp = self._get(f"/bestellen/deur/ophalen/?product={self.brood.pk}")
        self.assertRedirects(
            resp,
            f"/bestellen/start/?brood=1&product={self.brood.pk}",
            fetch_redirect_response=False,
        )
        pagina = self._get(f"/bestellen/start/?brood=1&product={self.brood.pk}")
        self.assertContains(pagina, f'data-product="{self.brood.pk}"')

    def test_ingang_zonder_deur_brood_geeft_geen_product_door(self) -> None:
        pagina = self._get(f"/bestellen/start/?product={self.brood.pk}")
        self.assertContains(pagina, 'data-product=""')

    def test_brood_met_zak_door_de_deur_brood_houdt_de_zak(self) -> None:
        bol = Product.objects.create(
            tenant=self.tenant,
            name="Masteluin groot",
            parent=self.brood,
            variant_name="groot",
            is_active=True,
            vat_category=self.vat_laag,
        )
        self.assertEqual(
            winkel_bestellink(self._request(), self.tenant, self.brood, bol),
            f"/bestellen/deur/ophalen/?product={self.brood.pk}&variant={bol.pk}",
        )

    def test_brooddeur_geeft_product_en_zak_door(self) -> None:
        resp = self._get(f"/bestellen/deur/ophalen/?product={self.brood.pk}&variant={self.zak.pk}")
        self.assertRedirects(
            resp,
            f"/bestellen/start/?brood=1&product={self.brood.pk}&variant={self.zak.pk}",
            fetch_redirect_response=False,
        )

    def test_landing_na_brooddeur_kent_product_en_zak(self) -> None:
        self._get(f"/bestellen/deur/ophalen/?product={self.brood.pk}")
        html = self._get(
            f"/bestellen/start/?brood=1&product={self.brood.pk}&variant={self.zak.pk}"
        ).content.decode()
        self.assertIn(f'data-product="{self.brood.pk}"', html)
        self.assertIn(f'data-variant="{self.zak.pk}"', html)
