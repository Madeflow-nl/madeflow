"""Variant met een extra: het basisdeeg blijft gelijk en de extra komt erbij (productowner 7 dec 2026)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.recipe_calc import calculate
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.variantgewicht import (
    basisdeeg_rest,
    basisdeel,
    gewicht_voorstel,
    leg_variantgewicht_vast,
    variant_stuksgewicht,
)


class _VariantBasis(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.noot = Ingredient.objects.create(tenant=self.tenant, name="Walnoot", category="overig")
        self.desem = Ingredient.objects.create(tenant=self.tenant, name="Desem", category="overig")
        self.basis = Recipe.objects.create(
            tenant=self.tenant,
            name="Broodje aap",
            final_weight=Decimal("800"),
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
            input_mode="gram",
        )
        for i, (ing, pct, gram, meel) in enumerate(
            [
                (self.bloem, 100, 500, True),
                (self.water, 66, 330, False),
                (self.desem, 16, 80, False),
                (self.zout, 2, 10, False),
            ]
        ):
            RecipeIngredient.objects.create(
                recipe=self.basis,
                ingredient=ing,
                percentage=Decimal(pct),
                amount_grams=Decimal(gram),
                input_mode="gram",
                is_flour=meel,
                display_order=i,
            )

    def _variant(self, stuk: str = "800", noten: bool = True) -> Recipe:
        variant = Recipe.objects.create(
            tenant=self.tenant,
            name="Broodje aap met noten",
            final_weight=Decimal(stuk),
            production_loss=Decimal("15"),
            bake_loss=Decimal("0"),
            input_mode="gram",
        )
        RecipeComposition.objects.create(
            parent_recipe=variant, child_recipe=self.basis, role=ComponentRole.BASISDEEG
        )
        if noten:
            RecipeIngredient.objects.create(
                recipe=variant,
                ingredient=self.noot,
                percentage=Decimal("20"),
                amount_grams=Decimal("100"),
                input_mode="pct",
                display_order=1,
            )
        return variant

    def _sla_op(self, variant: Recipe, regels: list[IngredientInput]) -> Recipe:
        update_recipe_structure(
            recipe=variant,
            tenant=self.tenant,
            name=variant.name,
            ingredient_inputs=regels,
            component_inputs=[ComponentInput(child_recipe_id=self.basis.id, role="basisdeeg")],
            loaded_updated_at=variant.updated_at,
        )
        variant.refresh_from_db()
        return variant

    def _noten(self) -> IngredientInput:
        return IngredientInput(
            ingredient_name="Walnoot", percentage=Decimal("20"), input_mode="pct", display_order=1
        )


class VariantgewichtTests(_VariantBasis):
    def test_extra_erbij_maakt_het_stuk_zwaarder(self) -> None:
        """Kopie van Broodje aap als variant (800 g), 20% noten erbij: 1.043 g afwegen."""
        variant = self._sla_op(self._variant(noten=False), [self._noten()])
        self.assertEqual(variant.final_weight, Decimal("886.96"))
        uit = calculate(variant, 10, Decimal("886.96"), Decimal("15"), Decimal("0"))
        noten = sum(
            (
                i.grams
                for c in uit.components
                for i in c.ingredients
                if i.ingredient_id == self.noot.id
            ),
            Decimal("0"),
        )
        # Werkvel 10 stuks: 10 x 886,96 / 0,85 = 10,43 kg, waarvan 1,02 kg noten.
        self.assertAlmostEqual(float(noten), 1023.02, delta=1)
        self.assertAlmostEqual(float(uit.total_dough_weight), 10434.82, delta=1)

    def test_extra_eraf_maakt_het_stuk_weer_lichter(self) -> None:
        variant = self._sla_op(self._variant("886.96"), [])
        self.assertEqual(variant.final_weight, Decimal("800.00"))

    def test_eigen_stukgewicht_blijft(self) -> None:
        """Zelfde deeg, kleiner broodje (500 g): de noten komen bij het deeg van dat broodje."""
        variant = self._sla_op(self._variant("500", noten=False), [self._noten()])
        deeg = Decimal("500") / Decimal("0.85")
        self.assertAlmostEqual(
            float(Decimal(variant.final_weight or 0) / Decimal("0.85")),
            float(deeg * Decimal("1.108696")),
            delta=0.5,
        )

    def test_ongewijzigd_opslaan_verandert_niets(self) -> None:
        variant = self._sla_op(self._variant("800"), [self._noten()])
        self.assertEqual(variant.final_weight, Decimal("800"))

    def test_rest_koppeling_herkennen(self) -> None:
        self.assertIsNotNone(basisdeeg_rest(self._variant()))
        self.assertIsNone(basisdeeg_rest(self.basis))

    def test_geen_variant_geen_gewicht(self) -> None:
        self.assertIsNone(basisdeel(self.basis))
        self.assertIsNone(variant_stuksgewicht(self.basis, Decimal("920")))

    def test_per_batch_niet(self) -> None:
        variant = self._variant()
        variant.batch_invoer = True
        self.assertIsNone(variant_stuksgewicht(variant, Decimal("920")))
        self.assertFalse(leg_variantgewicht_vast(variant, None))

    def test_voorstel_productgewicht_alleen_bij_variant(self) -> None:
        variant = self._sla_op(self._variant(noten=False), [self._noten()])
        self.assertEqual(
            gewicht_voorstel(variant), {"voorstel_gewicht": 887, "voorstel_afwegen": 1043}
        )
        self.assertEqual(
            gewicht_voorstel(self.basis), {"voorstel_gewicht": None, "voorstel_afwegen": None}
        )

    def test_recepten_zoeken_geeft_het_voorstel(self) -> None:
        """Product koppelen of aanmaken: het formulier krijgt het stuksgewicht van de variant."""
        from django.urls import reverse

        variant = self._sla_op(self._variant(noten=False), [self._noten()])
        antwoord = self.client.get(reverse("recipes:api_recipe_search"), {"q": "Broodje aap"})
        rijen = {r["id"]: r for r in antwoord.json()}
        self.assertEqual(rijen[variant.id]["voorstel_gewicht"], 887)
        self.assertEqual(rijen[variant.id]["voorstel_afwegen"], 1043)  # 886,96 / 0,85
        self.assertIsNone(rijen[self.basis.id]["voorstel_gewicht"])
        # Per stuk of per batch: het productscherm vraagt per stuk het gewicht (productowner 9 dec, 1a).
        self.assertIs(rijen[variant.id]["batch_invoer"], variant.batch_invoer)

    def test_kopie_naam_is_vrij(self) -> None:
        """Dupliceren van een basisdeeg waarvan de eerste kopie een variant werd."""
        from recipes.services.recipe_duplicate import kopie_naam

        self.assertEqual(kopie_naam(self.basis, self.tenant), "Kopie van Broodje aap")
        Recipe.objects.create(tenant=self.tenant, name="Kopie van Broodje aap", is_active=False)
        self.assertEqual(kopie_naam(self.basis, self.tenant), "Kopie van Broodje aap (2)")


class VariantgewichtRoutesTests(_VariantBasis):
    """Het oude stuksgewicht dat het scherm meestuurt zet een zwaardere variant niet terug.

    De structuur gaat bij opslaan, in een proef en in het voorbeeld vóór de productievelden.
    Lokaal naspelen (7 dec 2026): proef "noten" 20% gaf 451 g bloem + 90 g noten bij 920 g.
    """

    def _structuur(self, variant: Recipe) -> dict[str, object]:
        return {
            "name": variant.name,
            "ingredient_inputs": [self._noten()],
            "component_inputs": [ComponentInput(child_recipe_id=self.basis.id, role="basisdeeg")],
            "input_mode": "gram",
            "loaded_updated_at": variant.updated_at,
        }

    def test_teruggetypt_800_blijft_800(self) -> None:
        """Noten erbij (stuk groeit naar 886,96) en de bakker typt de batch van 800 g per stuk
        terug (10 x 800 / 0,85 = 9411,76 g; R16e: de batch is de invoer): 800 blijft staan.

        Regel de productowner: getypte grammen blijven staan (koude blik 7 dec 2026). Opslaan, voorbeeld en
        proef doen hetzelfde.
        """

        from recipes.services.recept_proef import maak_proef, proefstand
        from recipes.services.rekenblad_voorbeeld import voorbeeld

        # Voorbeeld: het scherm toont 800, niet 886,96.
        variant = self._variant(noten=False)
        blad = voorbeeld(
            variant,
            self.tenant,
            self._structuur(variant),
            {"batch_g": Decimal("9411.76"), "default_quantity": 10},
        )
        # 10 x 800 / 0,85 = 9,41 kg deeg.
        self.assertAlmostEqual(blad["doel"], 9411.76, delta=1)

        # Proef: de vlag komt in de productie-invoer mee en gaat niet naar de opslagservice.
        variant.default_quantity = 10
        variant.save(update_fields=["default_quantity"])
        proef = maak_proef(variant, "kleiner")
        structuur = self._structuur(variant)
        structuur.pop("loaded_updated_at")
        productie = {"batch_g": Decimal("9411.76"), "default_quantity": 10}

        class _Terug(Exception):
            pass

        try:
            with proefstand(proef, structuur, productie) as recept:
                recept.refresh_from_db()
                stuk = recept.final_weight
                raise _Terug
        except _Terug:
            pass
        self.assertEqual(stuk, Decimal("800"))
        proef.delete()

        # Opslaan via het scherm: structuur en productie met de vlag in één verzoek (R12b).
        variant.refresh_from_db()
        self._sla_op_via_scherm(variant, {"batch_g": "9411.76"})
        variant.refresh_from_db()
        self.assertEqual(variant.final_weight, Decimal("800"))

    def _sla_op_via_scherm(self, variant: Recipe, productie: dict[str, object]) -> None:
        import json

        from django.urls import reverse

        r = self.client.post(
            reverse("recipes:api_recipe_opslaan", args=[variant.id]),
            json.dumps(
                {
                    "structuur": {
                        "name": variant.name,
                        "ingredients": [
                            {"ingredient_name": "Walnoot", "percentage": "20", "input_mode": "pct"}
                        ],
                        "components": [{"child_recipe_id": self.basis.id, "role": "basisdeeg"}],
                        "input_mode": "gram",
                        "loaded_updated_at": variant.updated_at.isoformat(),
                    },
                    "productie": {"default_quantity": 10, **productie},
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200, r.content)

    def test_opslaan_met_productiewijziging(self) -> None:
        """Structuur en productie (aantal 10) in één verzoek: 886,96 blijft (R16e: het scherm
        stuurt geen stuksgewicht meer mee)."""
        variant = self._variant(noten=False)
        self._sla_op_via_scherm(variant, {})
        variant.refresh_from_db()
        self.assertEqual(variant.final_weight, Decimal("886.96"))
        self.assertEqual(variant.default_quantity, 10)

    def test_voorbeeld_toont_het_zwaardere_stuk(self) -> None:
        from recipes.services.rekenblad_voorbeeld import voorbeeld

        variant = self._variant(noten=False)
        blad = voorbeeld(
            variant,
            self.tenant,
            self._structuur(variant),
            {"default_quantity": 10},
        )
        # 10 x 886,96 / 0,85 = 10,43 kg deeg, waarvan 1,02 kg noten.
        self.assertAlmostEqual(blad["doel"], 10434.82, delta=1)
        variant.refresh_from_db()
        self.assertEqual(variant.final_weight, Decimal("800"))

    def test_proef_noten_houdt_het_basisdeeg(self) -> None:
        from recipes.services.recept_proef import maak_proef, proefstand

        variant = self._variant(noten=False)
        variant.default_quantity = 10
        variant.save(update_fields=["default_quantity"])
        proef = maak_proef(variant, "noten")
        structuur = self._structuur(variant)
        structuur.pop("loaded_updated_at")
        productie = {"default_quantity": 10}

        class _Terug(Exception):
            pass

        try:
            with proefstand(proef, structuur, productie) as recept:
                recept.refresh_from_db()
                stuk = recept.final_weight
                uit = calculate(recept, 10, Decimal(str(stuk)), Decimal("15"), Decimal("0"))
                raise _Terug
        except _Terug:
            pass
        self.assertEqual(stuk, Decimal("886.96"))
        bloem = sum(
            (
                i.grams
                for c in uit.components
                for i in c.ingredients
                if i.ingredient_id == self.bloem.id
            ),
            Decimal("0"),
        )
        # Het basisdeeg blijft: 800 / 0,85 = 941,18 g afwegen per stuk (511,51 g bloem), plus
        # 1,02 kg noten.
        self.assertAlmostEqual(float(bloem), 5115.11, delta=2)
        self.assertAlmostEqual(float(uit.total_dough_weight), 10434.82, delta=1)

    def test_kopie_wordt_variant_met_noten(self) -> None:
        """Kopie van Broodje aap (eigen regels, 920 g deeg) wordt basisdeeg + 20% noten: 1.020 g
        deeg, x 0,85 = 867 g per stuk (de regels van Broodje aap zijn 800 x 1,15, van vóór 10 dec).
        """
        from recipes.services.recipe_duplicate import duplicate_recipe

        kopie = duplicate_recipe(self.basis, tenant=self.tenant)
        kopie = self._sla_op(kopie, [self._noten()])
        self.assertEqual(kopie.final_weight, Decimal("867.00"))

    def test_gewoon_recept_blijft_gewoon(self) -> None:
        """Geen variant na de opslag: het stuksgewicht blijft wat het was."""
        update_recipe_structure(
            recipe=self.basis,
            tenant=self.tenant,
            name=self.basis.name,
            ingredient_inputs=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    amount_grams=Decimal("500"),
                    input_mode="gram",
                    display_order=0,
                )
            ],
            component_inputs=[],
            loaded_updated_at=self.basis.updated_at,
        )
        self.basis.refresh_from_db()
        # G3 (R6e): weg is gewicht 0; de bloem houdt zijn 500 g, de batch krimpt en het stuk volgt
        # (tot R16). Een gewoon recept wordt geen variant: geen basisdeeg erbij.
        self.assertEqual(self.basis.batch_g, Decimal("500.00"))
        self.assertEqual(self.basis.final_weight, Decimal("425.00"))  # 500 x 0,85
        self.assertFalse(self.basis.components.exists())

    def test_deeg_voor_opslag(self) -> None:
        """Gewoon recept: het hele deeg; variant: alleen het basisdeel; per batch: niets."""
        from recipes.services.variantgewicht import deeg_voor_opslag

        self.assertEqual(deeg_voor_opslag(self.basis), Decimal("941.18"))  # 800 / 0,85
        variant = self._variant("886.96")
        self.assertEqual(deeg_voor_opslag(variant), basisdeel(variant))
        self.basis.batch_invoer = True
        self.assertIsNone(deeg_voor_opslag(self.basis))
