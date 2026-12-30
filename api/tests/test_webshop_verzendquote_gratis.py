"""Verzendquote met de cadeauregel van een actiecode: wel gewicht, geen bedrag (actiecodes COMMIT_06)."""

from __future__ import annotations

from django.test import override_settings

from api.tests.test_webshop_verzendquote import _Opzet
from core.models import Tenant
from products.models import Product


@override_settings(RATELIMIT_ENABLE=False)
class VerzendquoteGratisRegelTests(_Opzet):
    def setUp(self) -> None:
        super().setUp()
        self.zak = self._product("Tarwebloem 5 kg", "13.25", weight_grams=5000)
        self.mand = [{"product_id": self.koffie.pk, "quantity": 2}]  # 21,50, past in brievenbus

    def test_free_bag_makes_it_a_parcel_without_changing_the_amounts(self) -> None:
        zonder = self._post(self.mand).json()
        met = self._post(self.mand, gratis_lines=[{"product_id": self.zak.pk, "quantity": 1}])
        self.assertEqual(met.status_code, 200)
        self.assertEqual(zonder["soort"], "brievenbuspakje")
        self.assertEqual(met.json()["soort"], "pakket")
        self.assertEqual(met.json()["prijs"], "7.95")
        self.assertEqual(met.json()["nog_tot_gratis"], zonder["nog_tot_gratis"])

    def test_free_line_never_reaches_the_free_shipping_threshold(self) -> None:
        duur = self._product("Duur", "60.00", weight_grams=100)
        body = self._post(self.mand, gratis_lines=[{"product_id": duur.pk, "quantity": 1}]).json()
        self.assertFalse(body["gratis"])
        self.assertEqual(body["nog_tot_gratis"], "53.50")

    def test_free_line_of_other_tenant_is_400(self) -> None:
        other = Tenant.objects.create(name="Ander", slug="ander")
        vreemd = Product.objects.create(tenant=other, name="Vreemd", is_active=True)
        response = self._post(self.mand, gratis_lines=[{"product_id": vreemd.pk, "quantity": 1}])
        self.assertEqual(response.status_code, 400)

    def test_more_than_one_free_line_is_refused(self) -> None:
        regel = {"product_id": self.zak.pk, "quantity": 1}
        self.assertEqual(self._post(self.mand, gratis_lines=[regel, regel]).status_code, 400)
