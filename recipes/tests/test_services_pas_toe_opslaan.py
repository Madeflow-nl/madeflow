"""Eén opslagverzoek voor structuur en productie (COMMIT_R12a): service ``sla_recept_op``, endpoint
``opslaan/``, volg standaard en per batch bij aanmaken. Verzonnen recepten."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from recipes.models import Recipe, RecipeIngredient
from recipes.services.calc.pas_toe.invoer import ProductieIn, wijzigingen_uit_productie
from recipes.services.calc.pas_toe.lezen import vorm_van
from recipes.services.calc.pas_toe.vorm import ZetVerlies
from recipes.services.recept_opslaan import Verouderd, sla_recept_op
from recipes.tests.test_services_recept_versie import VersieBasis


class OpslaanBasis(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)

    def _structuur(self, water: str = "70") -> dict[str, Any]:
        return {
            "name": "V-brood",
            "input_mode": "pct",
            "ingredients": [
                {"ingredient_name": "V-bloem", "percentage": "100", "is_flour": True},
                {"ingredient_name": "V-water", "percentage": water},
            ],
            "components": [
                {"child_recipe_id": self.desem.pk, "role": "voorbereiding", "percentage": "24.71"}
            ],
            "preparation_steps": [{"instruction": "Kneden", "duration_minutes": 10}],
            "loaded_updated_at": self.brood.updated_at.isoformat(),
        }

    def _post(self, body: dict[str, Any], recept: Recipe | None = None) -> Any:
        return self.client.post(
            f"/recipes/api/recipes/{(recept or self.brood).pk}/opslaan/",
            data=body,
            content_type="application/json",
        )

    def _water(self) -> Decimal | None:
        return RecipeIngredient.objects.get(recipe=self.brood, ingredient=self.water).percentage


class OpslaanTests(OpslaanBasis):
    def test_structuur_en_productie_samen_bewaard(self) -> None:
        antwoord = self._post(
            {"structuur": self._structuur("72"), "productie": {"default_quantity": 12}}
        )
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.brood.refresh_from_db()
        self.assertEqual(self._water(), Decimal("72"))
        self.assertEqual(self.brood.default_quantity, 12)
        self.assertIn("updated_at", antwoord.json())

    def test_K10_productie_geweigerd_dan_niets_van_de_structuur(self) -> None:
        antwoord = self._post({"structuur": self._structuur("72"), "productie": {"batch_g": "0"}})
        self.assertEqual(antwoord.status_code, 400)
        self.assertEqual(self._water(), Decimal("70"))

    def test_structuur_geweigerd_dan_niets_van_de_productie(self) -> None:
        structuur = self._structuur()
        structuur["components"][0]["child_recipe_id"] = self.brood.pk  # kring
        antwoord = self._post({"structuur": structuur, "productie": {"default_quantity": 12}})
        self.assertEqual(antwoord.status_code, 400)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.default_quantity, 10)

    def test_stale_write_409(self) -> None:
        structuur = self._structuur("72")
        structuur["loaded_updated_at"] = (self.brood.updated_at - timedelta(minutes=1)).isoformat()
        antwoord = self._post({"structuur": structuur})
        self.assertEqual(antwoord.status_code, 409)
        self.assertEqual(antwoord.json()["code"], "stale_write")
        self.assertEqual(self._water(), Decimal("70"))

    def test_G8_dezelfde_body_twee_keer_schrijft_de_tweede_keer_niets(self) -> None:
        self.assertEqual(self._post({"structuur": self._structuur("72")}).status_code, 200)
        self.brood.refresh_from_db()
        voor = self.brood.updated_at
        self.assertEqual(self._post({"structuur": self._structuur("72")}).status_code, 200)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.updated_at, voor)

    def test_alleen_productie_met_guard_op_het_hoogste_niveau(self) -> None:
        body = {
            "productie": {"default_quantity": 8},
            "loaded_updated_at": self.brood.updated_at.isoformat(),
        }
        self.assertEqual(self._post(body).status_code, 200)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.default_quantity, 8)
        self.assertEqual(self._post({"productie": {"default_quantity": 9}}).status_code, 400)

    # Volg standaard
    def test_Volg_standaard_leeg_verlies_wordt_de_standaard_van_de_bakkerij(self) -> None:
        vorm = vorm_van(self.brood)
        self.assertEqual(vorm.productieverlies, Decimal("15"))
        wijzigingen = wijzigingen_uit_productie(vorm, ProductieIn(productieverlies_standaard=True))
        self.assertEqual(wijzigingen, [ZetVerlies(None, vorm.bakverlies)])
        self.assertEqual(wijzigingen_uit_productie(vorm, ProductieIn()), [])

    def test_volg_standaard_door_het_endpoint(self) -> None:
        body = {
            "productie": {"production_loss": None},
            "loaded_updated_at": self.brood.updated_at.isoformat(),
        }
        self.assertEqual(self._post(body).status_code, 200)
        self.brood.refresh_from_db()
        self.assertIsNone(self.brood.production_loss)

    def test_zonder_verliessleutel_blijft_het_verlies(self) -> None:
        body = {"structuur": self._structuur("72"), "productie": {"default_quantity": 11}}
        self.assertEqual(self._post(body).status_code, 200)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.production_loss, Decimal("15"))

    # Misbruik
    def test_recept_van_een_andere_bakkerij_404(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="V-vreemd")
        self.assertEqual(self._post({"structuur": self._structuur()}, vreemd).status_code, 404)

    def test_onbekend_veld_400_ook_in_een_deel(self) -> None:
        self.assertEqual(self._post({"structuur": self._structuur(), "extra": 1}).status_code, 400)
        self.assertEqual(
            self._post(
                {
                    "productie": {"default_quantity": 3, "stiekem": 1},
                    "loaded_updated_at": self.brood.updated_at.isoformat(),
                }
            ).status_code,
            400,
        )

    def test_subrecept_van_een_andere_bakkerij_400_niets_bewaard(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="V-vreemd")
        structuur = self._structuur("72")
        structuur["components"][0]["child_recipe_id"] = vreemd.pk
        self.assertEqual(self._post({"structuur": structuur}).status_code, 400)
        self.assertEqual(self._water(), Decimal("70"))

    def test_final_weight_bij_per_batch_400_en_structuur_niet_bewaard(self) -> None:
        Recipe.objects.filter(pk=self.brood.pk).update(batch_invoer=True)
        self.brood.refresh_from_db()
        body = {"structuur": self._structuur("72"), "productie": {"final_weight": "500"}}
        self.assertEqual(self._post(body).status_code, 400)
        self.assertEqual(self._water(), Decimal("70"))

    def test_service_zonder_guard_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            sla_recept_op(
                self.brood, self.tenant, None, {"default_quantity": 3}, loaded_updated_at=None
            )

    def test_service_verouderd(self) -> None:
        with self.assertRaises(Verouderd):
            sla_recept_op(
                self.brood,
                self.tenant,
                None,
                {"default_quantity": 3},
                loaded_updated_at=self.brood.updated_at - timedelta(seconds=1),
            )

    def test_service_andere_bakkerij_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            sla_recept_op(
                self.brood,
                self.other_tenant,
                None,
                {"default_quantity": 3},
                loaded_updated_at=self.brood.updated_at,
            )


class AanmakenPerBatchTests(OpslaanBasis):
    def _maak(self, **extra: Any) -> Any:
        return self.client.post(
            "/recipes/api/recipes/create/",
            data={
                "name": "V-koek",
                "ingredients": [
                    {"ingredient_name": "V-bloem", "amount_grams": "1000", "input_mode": "gram"},
                    {"ingredient_name": "V-water", "amount_grams": "600", "input_mode": "gram"},
                ],
                "default_quantity": 8,
                "production_loss": "0",
                "bake_loss": "0",
                **extra,
            },
            content_type="application/json",
        )

    def test_per_batch_bij_aanmaken_het_stuk_volgt(self) -> None:
        antwoord = self._maak(batch_invoer=True)
        self.assertIn(antwoord.status_code, (200, 201), antwoord.content)
        koek = Recipe.objects.get(tenant=self.tenant, name="V-koek")
        self.assertTrue(koek.batch_invoer)
        # Het stuk volgt uit de batch (V-batch).
        self.assertEqual(koek.final_weight, Decimal("200.00"))  # 1600 g / 8, verlies 0

    def test_aanmaken_zonder_stuksgewicht_batch_uit_de_regels(self) -> None:
        """R16e: aanmaken neemt geen stuksgewicht meer (400, niets aangemaakt); zonder neemt het
        recept de batch uit de getypte regels (G2) en het stuk volgt eruit."""
        weg = self._maak(final_weight="150")
        self.assertEqual(weg.status_code, 400, weg.content)
        self.assertFalse(Recipe.objects.filter(tenant=self.tenant, name="V-koek").exists())
        self.assertIn(self._maak().status_code, (200, 201))
        koek = Recipe.objects.get(tenant=self.tenant, name="V-koek")
        self.assertEqual(koek.batch_g, Decimal("1600.00"))
        self.assertEqual(koek.final_weight, Decimal("200.00"))


class EenVerzoekTests(OpslaanBasis):
    """R12b: voorbeeld, proef en de oude endpoints draaien dezelfde ``sla_recept_op``."""

    def _voorbeeld(self, body: dict[str, Any], recept: Recipe | None = None) -> Any:
        return self.client.post(
            f"/recipes/api/recipes/{(recept or self.brood).pk}/rekenblad/voorbeeld/",
            data=body,
            content_type="application/json",
        )

    def test_voorbeeld_is_opslaan(self) -> None:
        from recipes.services.rekenblad import rekenblad

        body = {
            "structuur": self._structuur("72"),
            "productie": {"default_quantity": 12, "production_loss": None},
        }
        voor = self._voorbeeld(body)
        self.assertEqual(voor.status_code, 200, voor.content)
        self.assertEqual(self._water(), Decimal("70"))  # voorbeeld bewaart niets
        self.assertEqual(self._post(body).status_code, 200)
        self.brood.refresh_from_db()
        na = rekenblad(Recipe.objects.select_related("tenant").get(pk=self.brood.pk))
        self.assertEqual(voor.json()["doel"], na["doel"])
        self.assertEqual(voor.json()["regels"], na["regels"])

    def test_voorbeeld_van_een_andere_bakkerij_404(self) -> None:
        from core.models import Tenant

        ander = Tenant.objects.create(name="Ander", slug="ander-r12b")
        vreemd = Recipe.objects.create(tenant=ander, name="Vreemd")
        self.assertEqual(self._voorbeeld({"structuur": None}, vreemd).status_code, 404)

    def test_oude_productie_endpoint_zoals_opslaan_met_alleen_productie(self) -> None:
        antwoord = self.client.post(
            f"/recipes/api/recipes/{self.brood.pk}/production-update/",
            data={"default_quantity": 12},
            content_type="application/json",
        )
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.default_quantity, 12)
        self.assertIn("updated_at", antwoord.json())

    def test_oude_structuur_endpoint_zoals_opslaan_met_alleen_structuur(self) -> None:
        antwoord = self.client.post(
            f"/recipes/api/recipes/{self.brood.pk}/structure-update/",
            data=self._structuur("72"),
            content_type="application/json",
        )
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.assertEqual(self._water(), Decimal("72"))

    def test_oude_productie_endpoint_laat_een_leeg_verlies_staan(self) -> None:
        self.brood.production_loss = Decimal("7")
        self.brood.save(update_fields=["production_loss"])
        self.client.post(
            f"/recipes/api/recipes/{self.brood.pk}/production-update/",
            data={"default_quantity": 12, "production_loss": None},
            content_type="application/json",
        )
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.production_loss, Decimal("7"))


class BatchPerStukViaHetSchermTests(OpslaanBasis):
    """R16e: per stuk typt de bakker het batchgewicht in het zijpaneel (``batch_g`` in het ene
    opslagverzoek); het stuksgewicht is afgeleid en geen invoer meer."""

    def _per_stuk_zonder_product(self) -> Recipe:
        from recipes.constants import Rekenwijze

        # 10 stuks van 500 g, 0 % + 10 % verlies: batch 5500 g.
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="V-bol",
            final_weight=Decimal("500"),
            default_quantity=10,
            production_loss=Decimal("0"),
            bake_loss=Decimal("10"),
            rekenwijze=Rekenwijze.PCT,
            batch_g=Decimal("5500"),
        )
        for volgorde, (ing, pct, meel) in enumerate(
            ((self.bloem, "100", True), (self.water, "62", False))
        ):
            RecipeIngredient.objects.create(
                recipe=recept,
                ingredient=ing,
                percentage=Decimal(pct),
                is_flour=meel,
                display_order=volgorde,
            )
        return recept

    def test_per_stuk_zonder_product_zet_de_batch_via_het_scherm(self) -> None:
        recept = self._per_stuk_zonder_product()
        self.assertFalse(recept.products.exists())
        antwoord = self._post(
            {
                "productie": {"batch_g": "6600", "default_quantity": 10, "batch_invoer": False},
                "loaded_updated_at": recept.updated_at.isoformat(),
            },
            recept,
        )
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        recept.refresh_from_db()
        self.assertFalse(recept.batch_invoer)
        # G5: de batch zoals getypt, het stuk volgt (6600 x 0,90 / 10).
        self.assertEqual((recept.batch_g, recept.final_weight), (Decimal("6600"), Decimal("594")))

    def test_oud_open_scherm_met_stuksgewicht_400_en_niets_bewaard(self) -> None:
        recept = self._per_stuk_zonder_product()
        voor = (recept.batch_g, recept.final_weight, recept.updated_at)
        antwoord = self._post(
            {
                "structuur": {
                    **self._structuur("72"),
                    "loaded_updated_at": recept.updated_at.isoformat(),
                },
                "productie": {"final_weight": "600", "stuksgewicht_getypt": True},
            },
            recept,
        )
        self.assertEqual(antwoord.status_code, 400, antwoord.content)
        self.assertIn("herlaad", antwoord.json()["error"])
        recept.refresh_from_db()
        self.assertEqual((recept.batch_g, recept.final_weight, recept.updated_at), voor)
