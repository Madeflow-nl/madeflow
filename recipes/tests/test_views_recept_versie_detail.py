"""Detail-API in de stand van een versie of proef (ADR-0023, scherm B8a)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse

from recipes.models import Recipe
from recipes.services.recept_proef import maak_proef
from recipes.services.recept_versie_dag import versie_op_de_oude_weg
from recipes.tests.test_services_recept_versie import VersieBasis


class VersieDetailTests(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.proef = maak_proef(self.brood, "meer water")
        for regel in self.proef.snapshot["regels"]:
            if regel["naam"] == "V-water":
                regel["percentage"] = "72"
        self.proef.snapshot["recept"]["final_weight"] = "660"
        self.proef.save()
        self.url = reverse("recipes:api_recipe_detail", args=[self.brood.pk])

    def _water(self, data: dict[str, Any]) -> float:
        return float(next(i["percentage"] for i in data["ingredients"] if i["name"] == "V-water"))

    def test_versie_laadt_als_gewoon_recept_en_live_blijft(self) -> None:
        live = self.client.get(self.url).json()
        proef = self.client.get(self.url, {"versie": self.proef.pk}).json()

        self.assertEqual((self._water(live), self._water(proef)), (70.0, 72.0))
        self.assertEqual(proef["final_weight"], "660.00")
        self.assertEqual(proef["versie"]["naam"], "meer water")
        self.assertTrue(live["receptversies_aan"])
        self.assertNotIn("versie", live)
        self.assertEqual(Recipe.objects.get(pk=self.brood.pk).final_weight, Decimal("650.00"))

    def test_schakelaar_uit_vreemde_of_onzin_versie_geeft_404(self) -> None:
        ander = maak_proef(self.desem, "ander recept")
        for waarde in (str(ander.pk), "abc", "999999"):
            self.assertEqual(self.client.get(self.url, {"versie": waarde}).status_code, 404, waarde)
        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        self.assertEqual(self.client.get(self.url, {"versie": self.proef.pk}).status_code, 404)
        self.assertFalse(self.client.get(self.url).json()["receptversies_aan"])

    def test_versie_op_de_oude_weg_in_gebruik_is_de_live_stand(self) -> None:
        v1 = self.proef.basis
        assert v1 is not None
        self.assertEqual(versie_op_de_oude_weg(v1, lambda: 42), 42)
        notitie = versie_op_de_oude_weg(
            self.proef, lambda: Recipe.objects.get(pk=self.brood.pk).final_weight
        )
        self.assertEqual(notitie, Decimal("660.00"))

    def test_proef_kent_de_productgetallen_van_de_versie_in_gebruik(self) -> None:
        # B+C (6 dec 2026): "was 650 g in v1" komt met het rekenblad van de proef mee (COMMIT_15:
        # het detail-antwoord draagt geen maak_producten meer).
        import copy

        from products.models import Product
        from recipes.services.recept_proef import maak_proef

        product = Product.objects.create(
            tenant=self.tenant,
            name="V-brood heel",
            sku="VD-heel",
            vat_category=self.vat_laag,
            recipe=self.brood,
            weight_grams=650,
        )
        proef = maak_proef(self.brood, "zwaarder")
        snapshot = copy.deepcopy(proef.snapshot)
        snapshot["producten"][0]["weight_grams"] = 700
        proef.snapshot = snapshot
        proef.save(update_fields=["snapshot"])
        blad_url = reverse("recipes:api_recipe_rekenblad", args=[self.brood.pk])
        rij = self.client.get(f"{blad_url}?versie={proef.pk}").json()["producten"][0]
        self.assertEqual(rij["gewicht"], 700.0)
        self.assertEqual(rij["in_gebruik"]["weight_grams"], 650)
        product.refresh_from_db()
        self.assertEqual(product.weight_grams, 650)
