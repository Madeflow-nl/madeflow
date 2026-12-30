"""De endpoints met getypte wijzigingen (COMMIT_R9b1): voorbeeld en opslaan, misbruik, queries."""

from __future__ import annotations

import json
from typing import Any

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext

from core.models import ActivityLog, TenantStaff
from recipes.models import Recipe, RecipeIngredient
from recipes.serializers.wijziging import MAX_WIJZIGINGEN
from recipes.tests.harnas.hulp import staat
from recipes.tests.test_services_recept_getypt import _Basis, _w


class ReceptGetyptEndpointTests(_Basis):
    def setUp(self) -> None:
        super().setUp()
        self.user = User.objects.create_user(username="getypt", password="geheim-123")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client = Client()
        self.client.login(username="getypt", password="geheim-123")

    def _post(self, pad: str, body: Any) -> Any:
        return self.client.post(
            pad, data=json.dumps(body, default=str), content_type="application/json"
        )

    def _voorbeeld(self, recept_id: int, body: Any) -> Any:
        return self._post(f"/recipes/api/recipes/{recept_id}/rekenblad/voorbeeld/", body)

    def _opslaan(self, recept_id: int, body: Any) -> Any:
        return self._post(f"/recipes/api/recipes/{recept_id}/opslaan/", body)

    def test_voorbeeld_en_opslaan_rondgang(self) -> None:
        getypt = [_w("regel", self.water[1], "200", "g"), _w("aantal", "", 4)]
        voorbeeld = self._voorbeeld(self.recept.pk, {"wijzigingen": getypt})
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        body = {"wijzigingen": getypt, "loaded_updated_at": self.recept.updated_at.isoformat()}
        opgeslagen = self._opslaan(self.recept.pk, body)
        self.assertEqual(opgeslagen.status_code, 200, opgeslagen.content)
        vers = Recipe.objects.get(pk=self.recept.pk)
        self.assertEqual(vers.default_quantity, 4)
        na = self.client.get(f"/recipes/api/recipes/{self.recept.pk}/rekenblad/").json()
        self.assertEqual(na["regels"], voorbeeld.json()["regels"])
        self.assertTrue(
            ActivityLog.objects.filter(action="recipe_saved", target_id=vers.pk).exists()
        )

    def test_opslaan_meldt_de_producten_van_recepten_die_het_genest_gebruiken(self) -> None:
        """Koude blik 9453906d4, middel 4: gewoon opslaan van een live recept meldde niets bij de
        recepten die het gebruiken, en in gebruik nemen alleen één niveau hoger."""
        from decimal import Decimal

        from django.utils import timezone

        from alerts.models import Alert
        from products.models import Product
        from recipes.models import RecipeComposition

        ouder = Recipe.objects.create(tenant=self.tenant, name="E-speculaas")
        grootouder = Recipe.objects.create(tenant=self.tenant, name="E-sinterklaaszakje")
        RecipeComposition.objects.create(
            parent_recipe=ouder, child_recipe=self.recept, amount_grams=Decimal("100")
        )
        RecipeComposition.objects.create(
            parent_recipe=grootouder, child_recipe=ouder, amount_grams=Decimal("200")
        )
        Product.objects.create(
            tenant=self.tenant,
            name="E-zakje",
            recipe=grootouder,
            recipe_synced_at=timezone.now(),
        )
        self.recept.refresh_from_db()
        body = {
            "wijzigingen": [_w("regel", self.water[1], "200", "g")],
            "loaded_updated_at": self.recept.updated_at.isoformat(),
        }
        self.assertEqual(self._opslaan(self.recept.pk, body).status_code, 200)
        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="recipe_changed", related_object_id=grootouder.pk
            ).exists()
        )

    def test_wissel_naar_melk_zet_melk_in_de_declaratie_die_madeflow_schreef(self) -> None:
        """Koude blik 4d75c0e1a, H1: na water -> melk bleef de door het recept gemaakte declaratie
        staan als "eigen tekst"; het product kreeg melk bij de allergenen, de webshop niet."""
        from products.models import Product
        from recipes.models import Ingredient
        from recipes.services.sync_products import _build_ingredients_text, sync_recipe_to_products

        gevolgd = Product.objects.create(tenant=self.tenant, name="H1 gevolgd", recipe=self.recept)
        eigen = Product.objects.create(tenant=self.tenant, name="H1 eigen", recipe=self.recept)
        sync_recipe_to_products(self.recept)
        Product.objects.filter(pk=eigen.pk).update(ingredients_text="Mijn eigen tekst, met liefde.")
        melk = Ingredient.objects.create(tenant=self.tenant, name="H1-Melk", allergens=["milk"])
        self.recept.refresh_from_db()
        body = {
            "wijzigingen": [_w("wissel", w, None, "", ingredient=melk.pk) for w in self.water],
            "loaded_updated_at": self.recept.updated_at.isoformat(),
        }
        antwoord = self._opslaan(self.recept.pk, body)
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        gevolgd.refresh_from_db()
        eigen.refresh_from_db()
        self.assertIn("milk", gevolgd.allergens)
        self.assertIn("h1-melk", gevolgd.ingredients_text.lower())
        self.assertEqual(gevolgd.ingredients_text, _build_ingredients_text(self.recept))
        # Een tekst die de bakker zelf schreef, blijft staan (besluit productowner 10 dec, "1a").
        self.assertIn("milk", eigen.allergens)
        self.assertEqual(eigen.ingredients_text, "Mijn eigen tekst, met liefde.")

    def test_misbruik(self) -> None:
        ander = RecipeIngredient.objects.exclude(recipe=self.recept).first()
        assert ander is not None
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd")
        nu = self.recept.updated_at.isoformat()
        voor = staat(self.recept)
        for pad in (self._voorbeeld, self._opslaan):
            with self.subTest(pad=pad.__name__):
                body = {"wijzigingen": [_w("regel", ander.pk, "10", "g")], "loaded_updated_at": nu}
                self.assertEqual(pad(self.recept.pk, body).status_code, 400)
                self.assertEqual(
                    pad(vreemd.pk, {"wijzigingen": [], "loaded_updated_at": nu}).status_code, 404
                )
                teveel = {
                    "wijzigingen": [_w("aantal", "", 2)] * (MAX_WIJZIGINGEN + 1),
                    "loaded_updated_at": nu,
                }
                self.assertEqual(pad(self.recept.pk, teveel).status_code, 400)
                samen = {
                    "wijzigingen": [],
                    "productie": {"default_quantity": 3},
                    "loaded_updated_at": nu,
                }
                self.assertEqual(pad(self.recept.pk, samen).status_code, 400)
                for waarde in ("abc", "-5", "1e15"):
                    fout = {
                        "wijzigingen": [_w("regel", self.water[0], waarde, "g")],
                        "loaded_updated_at": nu,
                    }
                    self.assertEqual(pad(self.recept.pk, fout).status_code, 400)
        self.assertEqual(staat(self.recept), voor)

    def test_opslaan_leeg_en_verouderd(self) -> None:
        nu = self.recept.updated_at.isoformat()
        self.assertEqual(
            self._opslaan(self.recept.pk, {"wijzigingen": [], "loaded_updated_at": nu}).status_code,
            200,
        )
        self.assertEqual(self._opslaan(self.recept.pk, {"wijzigingen": []}).status_code, 400)
        oud = self.recept.updated_at.replace(year=2000).isoformat()
        antwoord = self._opslaan(
            self.recept.pk, {"wijzigingen": [_w("aantal", "", 3)], "loaded_updated_at": oud}
        )
        self.assertEqual(antwoord.status_code, 409)

    def test_proef_met_wijzigingen_zonder_versies_niet_gevonden(self) -> None:
        """Sinds R9c gaat ``versie`` met ``wijzigingen`` naar de proef; zonder versies: 404."""
        antwoord = self._voorbeeld(self.recept.pk, {"wijzigingen": [], "versie": 1})
        self.assertEqual(antwoord.status_code, 404)

    def test_query_telling_niet_hoger_dan_de_oude_invoer(self) -> None:
        def telling(body: dict[str, Any]) -> int:
            with CaptureQueriesContext(connection) as q:
                self.assertEqual(self._voorbeeld(self.recept.pk, body).status_code, 200)
            return len(q)

        oud = telling({"productie": {"default_quantity": 4}})
        nieuw = telling({"wijzigingen": [_w("aantal", "", 4)]})
        self.assertLessEqual(nieuw, oud)
