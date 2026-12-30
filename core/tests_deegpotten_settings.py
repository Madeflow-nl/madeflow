"""Tests voor de inhoud van de Deegpotten-tab.

Wat het scherm laat zien: de bakdagen met hun kilo's, de leden met hun
deeggewicht, en vooral wat NIET gewogen kan worden. De zichtbaarheid van de tab
zelf staat in ``tests_settings_feature_tabs.py``.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import override_settings
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from products.models import DoughPool, DoughPoolMember, Product
from recipes.constants import ComponentRole
from recipes.models import Recipe, RecipeComposition


def _schema() -> dict[str, object]:
    schema: dict[str, object] = {
        str(i): {"bakes": False, "kilos": "0", "serves": []} for i in range(1, 8)
    }
    schema["3"] = {"bakes": True, "kilos": "80.000", "serves": [4, 5]}
    return schema


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class DeegpottenTabInhoudTests(TwoTenantTestCase):
    """Wat het scherm laat zien: de bakdagen, de leden en wat niet weegbaar is."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema()
        )
        self.url = reverse("core:settings_tab", kwargs={"tab": "deegpotten"})

    def _lid(self, naam: str, grams: Decimal | None, gewicht: int | None) -> Product:
        product = Product.objects.create(name=naam, tenant=self.tenant, weight_grams=gewicht)
        DoughPoolMember.objects.create(
            pool=self.pool, product=product, tenant=self.tenant, manual_dough_grams=grams
        )
        return product

    def test_de_bakdag_staat_er_met_zijn_kilos(self) -> None:
        resp = self.client.get(self.url)
        self.assertContains(resp, "Wit basisdeeg")
        self.assertContains(resp, "80 kg")
        self.assertContains(resp, "voor do, vr")

    def test_kilos_worden_niet_als_tachtigduizend_getoond(self) -> None:
        """80.000 leest in het Nederlands als tachtigduizend; dat is de valkuil."""
        resp = self.client.get(self.url)
        self.assertNotContains(resp, "80.000 kg")

    def test_het_scherm_noemt_de_bakdag_expliciet(self) -> None:
        """Anders vult de bakker de afhaaldag in en verandert hij de verkeerde bak."""
        resp = self.client.get(self.url)
        self.assertContains(resp, "bakdag")

    def test_weegbaar_lid_toont_zijn_deeggewicht(self) -> None:
        self._lid("Desembrood", Decimal("913.92"), None)
        resp = self.client.get(self.url)
        self.assertContains(resp, "Desembrood")
        self.assertContains(resp, "914 g deeg per stuk")

    def test_onweegbaar_lid_wordt_gemeld_en_niet_weggelaten(self) -> None:
        """Stil weglaten laat de bakker denken dat het product meetelt."""
        self._lid("Baguette", None, None)
        resp = self.client.get(self.url)
        self.assertContains(resp, "Baguette")
        self.assertContains(resp, "kan niet gewogen worden")
        self.assertContains(resp, "tellen nu niet mee in deze pot")

    def test_de_bijstel_regel_noemt_de_bakdag_expliciet(self) -> None:
        """Anders vult de bakker de afhaaldag in en stelt hij de verkeerde bak bij."""
        resp = self.client.get(self.url)
        self.assertContains(resp, "Deze dag anders")
        self.assertContains(resp, "bakdag")

    def test_het_weekschema_staat_als_json_in_de_pagina(self) -> None:
        """Het bijstellen stuurt het schema ongewijzigd terug; het moet leesbaar zijn."""
        resp = self.client.get(self.url)
        self.assertContains(resp, f'id="pot-schema-{self.pool.pk}"')

    def test_pot_van_een_andere_bakkerij_staat_er_niet(self) -> None:
        self.other_tenant.dough_pool_enabled = True
        self.other_tenant.save(update_fields=["dough_pool_enabled"])
        DoughPool.objects.create(
            name="Geheim deeg", tenant=self.other_tenant, bake_schedule=_schema()
        )
        resp = self.client.get(self.url)
        self.assertNotContains(resp, "Geheim deeg")


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class DeegpottenInrichtenTests(TwoTenantTestCase):
    """Het scherm moet een pot ook kunnen inrichten, niet alleen tonen."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.dough_pool_enabled = True
        self.tenant.save(update_fields=["dough_pool_enabled"])
        self.pool = DoughPool.objects.create(
            name="Wit basisdeeg", tenant=self.tenant, bake_schedule=_schema()
        )
        self.brood = Product.objects.create(name="Desembrood", tenant=self.tenant, is_active=True)
        self.url = reverse("core:settings_tab", kwargs={"tab": "deegpotten"})

    def _kiesbaar(self) -> list[dict[str, object]]:
        resp = self.client.get(self.url)
        return next(
            rij["kiesbaar"] for rij in resp.context["dough_pools"] if rij["pool"].pk == self.pool.pk
        )

    def test_te_koop_producten_zijn_kiesbaar(self) -> None:
        namen = {rij["naam"] for rij in self._kiesbaar()}
        self.assertIn("Desembrood", namen)

    def test_huidige_leden_staan_aangevinkt(self) -> None:
        DoughPoolMember.objects.create(pool=self.pool, product=self.brood, tenant=self.tenant)
        rij = next(r for r in self._kiesbaar() if r["naam"] == "Desembrood")
        self.assertTrue(rij["is_lid"])

    def test_een_product_uit_een_andere_pot_is_niet_kiesbaar(self) -> None:
        """Een product hoort bij hoogstens een pot; anders telt zijn deeg dubbel."""
        andere = DoughPool.objects.create(
            name="Volkoren", tenant=self.tenant, bake_schedule=_schema()
        )
        DoughPoolMember.objects.create(pool=andere, product=self.brood, tenant=self.tenant)
        self.assertNotIn("Desembrood", {rij["naam"] for rij in self._kiesbaar()})

    def test_het_recept_voorstel_is_gemarkeerd(self) -> None:
        deeg = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        self.pool.recipe = deeg
        self.pool.save(update_fields=["recipe"])
        self.brood.recipe = deeg
        self.brood.save(update_fields=["recipe"])
        rij = next(r for r in self._kiesbaar() if r["naam"] == "Desembrood")
        self.assertTrue(rij["voorgesteld"])

    def test_inactief_product_is_niet_kiesbaar(self) -> None:
        Product.objects.create(name="Uit de handel", tenant=self.tenant, is_active=False)
        self.assertNotIn("Uit de handel", {rij["naam"] for rij in self._kiesbaar()})

    def test_product_van_een_andere_bakkerij_is_niet_kiesbaar(self) -> None:
        Product.objects.create(name="Vreemd brood", tenant=self.other_tenant, is_active=True)
        self.assertNotIn("Vreemd brood", {rij["naam"] for rij in self._kiesbaar()})

    def test_het_scherm_biedt_beide_inricht_knoppen(self) -> None:
        """Zonder deze twee is een nieuwe pot niet aan de praat te krijgen."""
        resp = self.client.get(self.url)
        self.assertContains(resp, "Weekschema aanpassen")
        self.assertContains(resp, "Producten kiezen")

    def test_de_degen_uit_de_recepten_staan_in_de_keuzelijst(self) -> None:
        """Zonder deze lijst is een pot niet aan een deeg te koppelen."""
        deeg = Recipe.objects.create(name="Wit deeg", tenant=self.tenant)
        wrapper = Recipe.objects.create(name="Desembrood recept", tenant=self.tenant)
        RecipeComposition.objects.create(
            parent_recipe=wrapper, child_recipe=deeg, role=ComponentRole.BASISDEEG
        )
        resp = self.client.get(self.url)
        self.assertEqual(resp.context["degen"], [(deeg.pk, "Wit deeg")])
        self.assertContains(resp, "Welk deeg is dit")

    def test_zonder_basisdeeg_koppelingen_geen_keuzelijst(self) -> None:
        """Dan valt er niets te kiezen en zou een leeg veld alleen verwarren."""
        resp = self.client.get(self.url)
        self.assertEqual(resp.context["degen"], [])
        self.assertNotContains(resp, "Welk deeg is dit")

    def test_een_inactief_lid_blijft_kiesbaar(self) -> None:
        """Anders vliegt het bij de eerstvolgende opslag uit de pot.

        Het scherm stuurt de volledige ledenlijst terug; wat niet in de kiezer
        staat verdwijnt. Een seizoensproduct dat even op inactief staat zou dan
        zijn deegplafond verliezen en daarna onbeperkt verkopen.
        """
        self.brood.is_active = False
        self.brood.save(update_fields=["is_active"])
        DoughPoolMember.objects.create(pool=self.pool, product=self.brood, tenant=self.tenant)
        rij = next(r for r in self._kiesbaar() if r["naam"] == "Desembrood")
        self.assertTrue(rij["is_lid"])
        self.assertTrue(rij["inactief"])

    def test_inactief_product_dat_geen_lid_is_blijft_weg(self) -> None:
        Product.objects.create(name="Uit de handel", tenant=self.tenant, is_active=False)
        self.assertNotIn("Uit de handel", {rij["naam"] for rij in self._kiesbaar()})

    def test_een_gekoppeld_deeg_blijft_in_de_keuzelijst(self) -> None:
        """Ook als de laatste basisdeeg-koppeling weg is; anders is het niet los te maken."""
        deeg = Recipe.objects.create(name="Verweesd deeg", tenant=self.tenant)
        self.pool.recipe = deeg
        self.pool.save(update_fields=["recipe"])
        resp = self.client.get(self.url)
        rij = next(r for r in resp.context["dough_pools"] if r["pool"].pk == self.pool.pk)
        self.assertIn((deeg.pk, "Verweesd deeg"), rij["degen"])
