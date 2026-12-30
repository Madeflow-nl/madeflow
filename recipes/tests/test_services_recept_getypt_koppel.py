"""Een subrecept erbij en productgetallen van een nieuwe proef als getypte wijziging (COMMIT_R9d).

``nieuw_koppel`` bewaart hetzelfde als de oude invoer met een nieuwe koppeling; de getypte
productgetallen van een nieuwe proef die nog niet is opgeslagen gaan mee in het voorbeeld op live
(zoals de oude invoer met ``producten``); misbruik bewaart niets.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.batch_vullen import vul_batch_g
from recipes.services.recept_getypt import sla_getypt_op, voorbeeld_getypt
from recipes.services.recipe_create import ComponentInput
from recipes.services.rekenblad import rekenblad
from recipes.tests.harnas.hulp import staat
from recipes.tests.harnas.typen import structuur, voorbeeld_en_opslaan
from recipes.tests.test_services_recept_versie import VersieBasis

D = Decimal


def _w(
    veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any
) -> dict[str, Any]:
    return {"veld": veld, "sleutel": str(sleutel), "waarde": waarde, "eenheid": eenheid, **extra}


class _Terug(Exception):
    def __init__(self, uit: Any) -> None:
        super().__init__("terug")
        self.uit = uit


def _rond(stap: Callable[[], Any]) -> Any:
    """*stap* in een transactie die teruggaat; geeft wat *stap* gaf."""
    try:
        with transaction.atomic():
            raise _Terug(stap())
    except _Terug as klaar:
        return klaar.uit


def _zonder_koppel_pk(stand: dict[str, Any]) -> dict[str, Any]:
    """*stand* zonder de id van de koppels: een nieuw koppel krijgt in elke teruggedraaide ronde
    een nieuwe id (een Postgres-sequence gaat niet terug), de inhoud is wat telt."""
    return {
        **stand,
        "koppels": [
            {
                **{k: v for k, v in kp.items() if k != "pk"},
                "inhoud": _zonder_koppel_pk(kp["inhoud"]),
            }
            for kp in stand["koppels"]
        ],
    }


class NieuwKoppelBasis(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.poolish = Recipe.objects.create(tenant=self.tenant, name="V-poolish")
        RecipeIngredient.objects.create(
            recipe=self.poolish,
            ingredient=self.bloem,
            percentage=D("100"),
            amount_grams=D("200"),
            is_flour=True,
        )
        RecipeIngredient.objects.create(
            recipe=self.poolish,
            ingredient=self.water,
            percentage=D("100"),
            amount_grams=D("200"),
            display_order=1,
        )
        vul_batch_g(self.poolish)
        self.brood.refresh_from_db()

    def _vers(self) -> Recipe:
        return Recipe.objects.get(pk=self.brood.pk)

    def _nieuw(self, getypt: list[dict[str, Any]]) -> Any:
        def stap() -> Any:
            vooraf = voorbeeld_getypt(self._vers(), self.tenant, getypt)
            vers = self._vers()
            sla_getypt_op(vers, self.tenant, getypt, loaded_updated_at=vers.updated_at)
            return (
                vooraf["regels"],
                _zonder_koppel_pk(staat(self._vers())),
                rekenblad(self._vers())["regels"],
            )

        return _rond(stap)


class NieuwKoppelTests(NieuwKoppelBasis):
    def test_zelfde_als_de_oude_invoer(self) -> None:
        def oud() -> Any:
            invoer = structuur(self._vers())
            invoer["component_inputs"].append(
                ComponentInput(
                    child_recipe_id=self.poolish.pk,
                    role="voorbereiding",
                    display_order=len(invoer["component_inputs"]),
                    amount_grams=D("300"),
                    percentage=None,
                )
            )
            vooraf, na = voorbeeld_en_opslaan(self._vers(), self.tenant, structuur_invoer=invoer)
            return vooraf["regels"], _zonder_koppel_pk(staat(self._vers())), na["regels"]

        nieuw = self._nieuw([_w("nieuw_koppel", "nieuw-1", "300", "g", kind=self.poolish.pk)])
        self.assertEqual(nieuw, _rond(oud))
        vooraf, _staat, na = nieuw
        self.assertEqual(vooraf, na)
        self.assertIn(f"{self.brood.pk}/{self.poolish.pk}", na)

    def test_opnieuw_typen_op_dezelfde_sleutel_is_hetzelfde_koppel(self) -> None:
        twee = [
            _w("nieuw_koppel", "nieuw-1", "200", "g", kind=self.poolish.pk),
            _w("regel", self.waterregel.pk, "72", "pct"),
            _w("nieuw_koppel", "nieuw-1", "300", "g", kind=self.poolish.pk),
        ]
        vooraf, na_staat, na = self._nieuw(twee)
        self.assertEqual(vooraf, na)
        self.assertEqual([k["kind"] for k in na_staat["koppels"]], ["V-desem", "V-poolish"])

    def test_misbruik_bewaart_niets(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="V-vreemd")
        kring = Recipe.objects.create(tenant=self.tenant, name="V-kring")
        RecipeComposition.objects.create(
            parent_recipe=kring, child_recipe=self.brood, role="voorbereiding", amount_grams=D(10)
        )
        voor = staat(self._vers())
        for kind in (vreemd.pk, self.desem.pk, kring.pk, 999999):
            getypt = [_w("nieuw_koppel", "nieuw-1", "300", "g", kind=kind)]
            with self.subTest(kind=kind):
                with self.assertRaises(ValidationError):
                    voorbeeld_getypt(self._vers(), self.tenant, getypt)
                with self.assertRaises(ValidationError):
                    sla_getypt_op(
                        self._vers(), self.tenant, getypt, loaded_updated_at=self._vers().updated_at
                    )
        self.assertEqual(staat(self._vers()), voor)


class ProductenInEenNieuweProefTests(NieuwKoppelBasis):
    def setUp(self) -> None:
        super().setUp()
        from products.models import Product

        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="V-brood heel",
            sku="VGK-heel",
            vat_category=self.vat_laag,
            recipe=self.brood,
            weight_grams=650,
        )

    def _post(self, body: dict[str, Any]) -> Any:
        self.client.force_login(self.user)
        url = reverse("recipes:api_recipe_rekenblad_voorbeeld", args=[self.brood.pk])
        return self.client.post(url, json.dumps(body), content_type="application/json")

    def test_voorbeeld_met_lijst_en_producten_zoals_de_oude_invoer(self) -> None:
        producten = [{"product_id": self.product.pk, "weight_grams": 700}]
        lijst = self._post({"wijzigingen": [], "producten": producten})
        oud = self._post({"structuur": None, "producten": producten})
        self.assertEqual(lijst.status_code, 200, lijst.content)
        self.assertEqual(oud.status_code, 200, oud.content)
        self.assertEqual(lijst.json(), oud.json())
        self.assertEqual(lijst.json()["producten"][0]["gewicht"], 700.0)
        getypt = [_w("regel", self.waterregel.pk, "72", "pct")]
        met = self._post({"wijzigingen": getypt, "producten": producten})
        self.assertEqual(met.status_code, 200, met.content)
        self.assertEqual(met.json()["producten"][0]["gewicht"], 700.0)
        self.assertNotEqual(met.json()["regels"], lijst.json()["regels"])
        # Niets bewaard: het product en het recept staan nog zoals ze stonden.
        self.product.refresh_from_db()
        self.assertEqual(self.product.weight_grams, 650)
        self.waterregel.refresh_from_db()
        self.assertEqual(self.waterregel.percentage, D("70"))

    def test_zonder_receptversies_tellen_de_producten_niet(self) -> None:
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        body = {
            "wijzigingen": [],
            "producten": [{"product_id": self.product.pk, "weight_grams": 700}],
        }
        r = self._post(body)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertNotEqual((r.json().get("producten") or [{}])[0].get("gewicht"), 700.0)

    def test_onbekende_sleutel_of_ander_product_is_400(self) -> None:
        self.assertEqual(self._post({"wijzigingen": [], "zomaar": 1}).status_code, 400)
        r = self._post(
            {"wijzigingen": [], "producten": [{"product_id": 999999, "weight_grams": 700}]}
        )
        self.assertEqual(r.status_code, 400, r.content)
