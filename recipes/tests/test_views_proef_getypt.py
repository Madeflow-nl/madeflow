"""Open proef met getypte wijzigingen via de API (R9c): voorbeeld, opslaan, terugval, misbruik."""

from __future__ import annotations

import json
from typing import Any, cast

from django.urls import reverse

from recipes.models import Recipe, RecipeIngredient
from recipes.models_versie import RecipeVersion
from recipes.services.recept_proef import versie_in_gebruik
from recipes.services.recept_versie import bouw_snapshot
from recipes.tests.test_services_recept_versie import VersieBasis
from recipes.tests.test_views_recept_proef import ProefApiTests


def _w(veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any) -> Any:
    return {"veld": veld, "sleutel": str(sleutel), "waarde": waarde, "eenheid": eenheid, **extra}


class ProefGetyptApiTests(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])

    def _post(self, naam: str, args: list[int], body: dict[str, Any]) -> Any:
        return ProefApiTests._post(cast(Any, self), naam, args, body)

    def _proef(self) -> dict[str, Any]:
        r = self._post("api_proef_maken", [self.brood.pk], {"naam": "meer water"})
        self.assertEqual(r.status_code, 200, r.content)
        return dict(r.json())

    def _voorbeeld(self, body: dict[str, Any], recept: int | None = None) -> Any:
        return self._post("api_recipe_rekenblad_voorbeeld", [recept or self.brood.pk], body)

    def _opslaan(self, proef: dict[str, Any], body: dict[str, Any]) -> Any:
        body = {"geladen_bijgewerkt": proef["bijgewerkt"], **body}
        return self._post("api_proef_opslaan", [self.brood.pk, proef["id"]], body)

    def _blad(self, versie: int) -> Any:
        url = reverse("recipes:api_recipe_rekenblad", args=[self.brood.pk])
        return self.client.get(f"{url}?versie={versie}").json()

    def test_voorbeeld_opslaan_en_openen_gelijk_live_blijft(self) -> None:
        proef = self._proef()
        live = bouw_snapshot(self.brood)
        getypt = [_w("regel", self.waterregel.pk, "78", "pct"), _w("batch", "", "7000", "g")]
        voorbeeld = self._voorbeeld({"versie": proef["id"], "wijzigingen": getypt})
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        r = self._opslaan(proef, {"wijzigingen": getypt})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["wijzigingen"])
        geopend = self._blad(proef["id"])
        self.assertEqual(voorbeeld.json()["regels"], geopend["regels"])
        self.assertEqual(voorbeeld.json()["kop"], geopend["kop"])
        self.assertEqual(bouw_snapshot(self.brood), live)

    def test_producten_gaan_mee(self) -> None:
        from products.models import Product

        product = Product.objects.create(
            tenant=self.tenant,
            name="V-brood heel",
            sku="VPG-heel",
            vat_category=self.vat_laag,
            recipe=self.brood,
            weight_grams=650,
        )
        proef = self._proef()
        body = {"wijzigingen": [], "producten": [{"product_id": product.pk, "weight_grams": 700}]}
        voorbeeld = self._voorbeeld({"versie": proef["id"], **body})
        self.assertEqual(voorbeeld.status_code, 200, voorbeeld.content)
        self.assertEqual(voorbeeld.json()["producten"][0]["gewicht"], 700.0)
        self.assertEqual(self._opslaan(proef, body).status_code, 200)
        self.assertEqual(self._blad(proef["id"])["producten"][0]["gewicht"], 700.0)
        product.refresh_from_db()
        self.assertEqual(product.weight_grams, 650)

    def test_gedeeld_subrecept_live_weigert_in_een_proef_kan_het(self) -> None:
        """Sinds O3a geen terugval meer: live weigert een gedeeld subrecept met de melding, in een
        proef (voorbeeld en opslaan met de keuze per subrecept) gaat het door de lijst."""
        RecipeIngredient.objects.create(
            recipe=self.desem, ingredient=self.water, percentage=100, amount_grams=500
        )
        # Zoals na R3/R7c: het subrecept heeft een rekenwijze en een batch.
        Recipe.objects.filter(pk=self.desem.pk).update(rekenwijze="gram", batch_g=500)
        ander = Recipe.objects.create(tenant=self.tenant, name="V-ander")
        ander.components.create(child_recipe=self.desem, role="voorbereiding", amount_grams=100)
        regel = RecipeIngredient.objects.get(recipe=self.desem)
        getypt = [_w("kindregel", regel.pk, "450", "g", kind=self.desem.pk)]
        proef = self._proef()
        live = self._voorbeeld({"wijzigingen": getypt})
        self.assertEqual(live.status_code, 400, live.content)
        self.assertNotEqual(live.json().get("code"), "terugval")
        self.assertIn("ook in een ander recept", live.json()["error"])
        for antwoord in (
            self._voorbeeld({"versie": proef["id"], "wijzigingen": getypt}),
            self._opslaan(
                proef, {"wijzigingen": getypt, "subrecept_keuzes": {self.desem.pk: "alle"}}
            ),
        ):
            with self.subTest(antwoord=antwoord):
                self.assertEqual(antwoord.status_code, 200, antwoord.content)

    def test_gedeeld_subrecept_in_een_nieuwe_proef_die_nog_niet_bestaat(self) -> None:
        """Koude blik 7f7b4953d, M5: met versies aan en nog geen proef rekende het voorbeeld als
        live en weigerde ("maak er een proef van"); opslaan maakte dan een lege proef."""
        RecipeIngredient.objects.create(
            recipe=self.desem, ingredient=self.water, percentage=100, amount_grams=500
        )
        Recipe.objects.filter(pk=self.desem.pk).update(rekenwijze="gram", batch_g=500)
        ander = Recipe.objects.create(tenant=self.tenant, name="V-ander")
        ander.components.create(child_recipe=self.desem, role="voorbereiding", amount_grams=100)
        regel = RecipeIngredient.objects.get(recipe=self.desem)
        getypt = [_w("kindregel", regel.pk, "450", "g", kind=self.desem.pk)]
        live = bouw_snapshot(self.desem)
        antwoord = self._voorbeeld({"wijzigingen": getypt, "nieuwe_proef": True})
        self.assertEqual(antwoord.status_code, 200, antwoord.content)
        self.assertEqual(bouw_snapshot(self.desem), live)
        # Zonder versies blijft het live: weigeren.
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        zonder = self._voorbeeld({"wijzigingen": getypt, "nieuwe_proef": True})
        self.assertEqual(zonder.status_code, 400, zonder.content)

    def test_voorbeeld_op_een_oudere_versie_rekent_op_die_stand(self) -> None:
        """O5: een oudere versie wordt bij opslaan een nieuwe proef met die versie als basis; het
        voorbeeld met de lijst rekent op de stand van die versie. Een weggegooide versie niet."""
        from recipes.services.recept_proef import gooi_proef_weg

        in_gebruik = versie_in_gebruik(self.brood)
        getypt = [_w("aantal", "", 3)]
        r = self._voorbeeld({"versie": in_gebruik.pk, "wijzigingen": getypt})
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["kop"]["aantal"], 3)
        weg = self._proef()
        gooi_proef_weg(RecipeVersion.objects.get(pk=weg["id"]))
        r = self._voorbeeld({"versie": weg["id"], "wijzigingen": getypt})
        self.assertEqual(r.status_code, 404)

    def test_misbruik(self) -> None:
        proef = self._proef()
        ander = Recipe.objects.create(tenant=self.tenant, name="V-ander")
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="V-vreemd")
        getypt = [_w("aantal", "", 3)]
        for recept, versie in (
            (ander.pk, proef["id"]),
            (self.brood.pk, 999999),
        ):
            with self.subTest(recept=recept, versie=versie):
                r = self._voorbeeld({"versie": versie, "wijzigingen": getypt}, recept)
                self.assertEqual(r.status_code, 404)
        r = self._post(
            "api_proef_opslaan",
            [ander.pk, proef["id"]],
            {"wijzigingen": getypt, "geladen_bijgewerkt": proef["bijgewerkt"]},
        )
        self.assertEqual(r.status_code, 404)
        self.assertEqual(
            self._voorbeeld({"versie": proef["id"], "wijzigingen": getypt}, vreemd.pk).status_code,
            404,
        )
        r = self.other_client.post(
            reverse("recipes:api_proef_opslaan", args=[self.brood.pk, proef["id"]]),
            json.dumps({"wijzigingen": getypt, "geladen_bijgewerkt": proef["bijgewerkt"]}),
            content_type="application/json",
        )
        self.assertIn(r.status_code, (403, 404))
        samen = {"wijzigingen": getypt, "structuur": {"name": "x"}}
        self.assertEqual(self._opslaan(proef, samen).status_code, 400)
        vreemde_regel = RecipeIngredient.objects.create(
            recipe=ander, ingredient=self.water, percentage=10, amount_grams=10
        )
        fout = [_w("regel", vreemde_regel.pk, "10", "g")]
        self.assertEqual(self._opslaan(proef, {"wijzigingen": fout}).status_code, 400)
