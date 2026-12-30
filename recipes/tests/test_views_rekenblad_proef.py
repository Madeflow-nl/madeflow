"""Rekenblad en voorbeeld van een open proef via de API (ADR-0027)."""

from __future__ import annotations

from typing import Any, cast

from django.urls import reverse

from recipes.models_versie import RecipeVersionStatus
from recipes.services.recept_proef import versie_in_gebruik
from recipes.services.recept_versie import bouw_snapshot
from recipes.tests.test_services_recept_versie import VersieBasis
from recipes.tests.test_views_recept_proef import ProefApiTests


class RekenbladProefApiTests(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])

    def _post(self, naam: str, args: list[int], body: dict[str, Any]) -> Any:
        return ProefApiTests._post(cast(Any, self), naam, args, body)

    def _structuur(self, water: str) -> dict[str, Any]:
        return dict(ProefApiTests._structuur(cast(Any, self), water))

    def _proef(self) -> dict[str, Any]:
        r = self._post("api_proef_maken", [self.brood.pk], {"naam": "meer water"})
        self.assertEqual(r.status_code, 200, r.content)
        return dict(r.json())

    def _blad(self, versie: int | None = None) -> Any:
        query = f"?versie={versie}" if versie else ""
        url = reverse("recipes:api_recipe_rekenblad", args=[self.brood.pk])
        return self.client.get(url + query)

    def _voorbeeld(self, body: dict[str, Any]) -> Any:
        return self._post("api_recipe_rekenblad_voorbeeld", [self.brood.pk], body)

    def _water(self, blad: dict[str, Any]) -> float:
        regels = blad["regels"][f"0/{self.brood.pk}"]
        return float([r for r in regels if r["naam"] == "V-water"][0]["gram"])

    def test_voorbeeld_van_een_proef_is_wat_opslaan_en_openen_daarna_tonen(self) -> None:
        proef = self._proef()
        live = bouw_snapshot(self.brood)
        body = {"structuur": self._structuur("80"), "productie": {"batch_g": "7000"}}

        voorbeeld = self._voorbeeld({"versie": proef["id"], **body})
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        r = self._post(
            "api_proef_opslaan",
            [self.brood.pk, proef["id"]],
            {**body, "geladen_bijgewerkt": proef["bijgewerkt"]},
        )
        self.assertEqual(r.status_code, 200, r.content)

        geopend = self._blad(proef["id"])
        self.assertEqual(geopend.status_code, 200, geopend.content)
        self.assertEqual(voorbeeld.json(), geopend.json())
        self.assertNotEqual(self._water(geopend.json()), self._water(self._blad().json()))
        self.assertEqual(bouw_snapshot(self.brood), live)

    def test_versie_van_een_ander_recept_of_zonder_versies_is_niet_gevonden(self) -> None:
        proef = self._proef()
        self.assertEqual(self._blad(999999).status_code, 404)
        onbekend = {"versie": 999999, "structuur": self._structuur("80")}
        self.assertEqual(self._voorbeeld(onbekend).status_code, 404)

        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        self.assertEqual(self._blad(proef["id"]).status_code, 404)
        self.assertEqual(self._blad().status_code, 200)

    def test_alleen_een_open_proef_krijgt_een_voorbeeld(self) -> None:
        in_gebruik = versie_in_gebruik(self.brood)
        self.assertEqual(in_gebruik.status, RecipeVersionStatus.IN_GEBRUIK)
        r = self._voorbeeld({"versie": in_gebruik.pk, "structuur": self._structuur("80")})
        self.assertEqual(r.status_code, 404)
        self.assertEqual(self._blad(in_gebruik.pk).json(), self._blad().json())

    def test_een_proef_maakt_geen_nieuwe_categorie_ook_niet_in_het_voorbeeld(self) -> None:
        proef = self._proef()
        structuur = self._structuur("80") | {"category": "Bestaat niet"}
        r = self._voorbeeld({"versie": proef["id"], "structuur": structuur})
        self.assertEqual(r.status_code, 400, r.content)

    def test_andere_bakkerij_ziet_de_proef_niet(self) -> None:
        proef = self._proef()
        url = reverse("recipes:api_recipe_rekenblad", args=[self.brood.pk])
        r = self.other_client.get(f"{url}?versie={proef['id']}")
        self.assertIn(r.status_code, (403, 404))
        self.assertNotIn(b"regels", r.content)

    # Stuks en gewicht per product in een proef (PLAN_RECEPT_STUK_OF_BATCH, B+C): voorbeeld,
    # opslaan en openen tonen hetzelfde; live niet.
    def test_gewicht_per_stuk_gaat_mee_met_de_proef(self) -> None:
        from products.models import Product

        product = Product.objects.create(
            tenant=self.tenant,
            name="V-brood heel",
            sku="VPA-heel",
            vat_category=self.vat_laag,
            recipe=self.brood,
            weight_grams=650,
        )
        proef = self._proef()
        body = {
            "structuur": self._structuur("70"),
            "producten": [{"product_id": product.pk, "weight_grams": 700}],
        }
        voorbeeld = self._voorbeeld({"versie": proef["id"], **body})
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        self.assertEqual(voorbeeld.json()["producten"][0]["gewicht"], 700.0)
        r = self._post(
            "api_proef_opslaan",
            [self.brood.pk, proef["id"]],
            {**body, "geladen_bijgewerkt": proef["bijgewerkt"]},
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("weight_grams", [w["veld"] for w in r.json()["wijzigingen"]])
        self.assertEqual(self._blad(proef["id"]).json()["producten"][0]["gewicht"], 700.0)
        product.refresh_from_db()
        self.assertEqual(product.weight_grams, 650)

    def test_vreemd_product_geeft_een_nette_weigering(self) -> None:
        proef = self._proef()
        r = self._post(
            "api_proef_opslaan",
            [self.brood.pk, proef["id"]],
            {
                "structuur": self._structuur("70"),
                "producten": [{"product_id": 999999, "weight_grams": 700}],
                "geladen_bijgewerkt": proef["bijgewerkt"],
            },
        )
        self.assertEqual(r.status_code, 400, r.content)

    def test_kostprijs_loopt_mee_met_een_nieuw_ingredient_in_de_proef(self) -> None:
        """Filmopname 7 dec 2026: pecannoten in een proef erbij, de kostprijs bleef gelijk."""
        from decimal import Decimal

        from recipes.models import Ingredient

        Ingredient.objects.filter(tenant=self.tenant, name="V-bloem").update(
            cost_per_kg=Decimal("1.20")
        )
        Ingredient.objects.create(
            tenant=self.tenant, name="Pecannoten", cost_per_kg=Decimal("16.50")
        )
        proef = self._proef()
        structuur = self._structuur("70")
        zonder = self._voorbeeld(
            {"versie": proef["id"], "structuur": structuur, "productie": {"batch_g": "7000"}}
        ).json()["kostprijs"]
        structuur["ingredients"].append(
            {"ingredient_name": "Pecannoten", "amount_grams": "470", "display_order": 2}
        )
        met = self._voorbeeld(
            {"versie": proef["id"], "structuur": structuur, "productie": {"batch_g": "7000"}}
        ).json()["kostprijs"]
        self.assertFalse(met["geen_kostprijs"])
        self.assertGreater(Decimal(met["batch_cost"]), Decimal(zonder["batch_cost"]))
        # Zonder wijziging: dezelfde kostprijs als het detail-antwoord.
        blad = self._blad().json()
        detail = self.client.get(f"/recipes/api/recipes/{self.brood.pk}/").json()
        self.assertEqual(blad["kostprijs"], detail["cost_summary"])
