"""De gedeelde noemer van de takken (``pas_toe.som``) en het lezen van een vorm met kindvormen,
vaste gewichten en ``kind_info`` (COMMIT_R6c). Verzonnen vormen en recepten."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal as D

from django.test import SimpleTestCase

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe import som
from recipes.services.calc.pas_toe.lezen import kind_info, vorm_van
from recipes.services.calc.pas_toe.vorm import BasisdeegInfo, KoppelVorm, RegelVorm, Vorm

ROZIJN, BASIS, VULLING = 1, 2, 3
# Basisdeeg: meel 100 %, water 80 %, zout 2 % -> 1000 g meel per 1820 g deeg.
MEEL_PER_GRAM = D(1000) / D(1820)


def variantvorm(meel_per_gram: D | None = MEEL_PER_GRAM, batch: str = "2120") -> Vorm:
    """Rozijnen 20 % en vulling 10 % van 1000 g basisdeegmeel: 200 + 100 + 1820 = 2120 g."""
    return Vorm(
        recept_id=7,
        tenant_id=1,
        rekenwijze="pct",
        regels=(RegelVorm(ROZIJN, 20, D("20"), False),),
        koppels=(
            KoppelVorm(BASIS, 70, "basisdeeg", "rest", None, hoofd=True),
            KoppelVorm(VULLING, 71, "afwerking", "pct", D("10"), volgorde=1),
        ),
        batch_g=D(batch),
        stuk=None,
        aantal=1,
        productieverlies=None,
        bakverlies=None,
        standaardverlies=(D("0"), D("0")),
        per_batch=False,
        basisdeeg=BasisdeegInfo(70, meel_per_gram),
    )


class SomTests(SimpleTestCase):
    def test_som_kent_de_noemer_van_een_variant(self) -> None:
        vorm = variantvorm()
        self.assertEqual(som.noemer(vorm).quantize(D("0.01")), D("1000.00"))
        self.assertEqual(som.rest_pct(vorm).quantize(D("0.01")), D("182.00"))
        self.assertEqual(som.som_pct(vorm), D("30"))
        self.assertEqual(som.vast_gram(vorm), D("0"))
        self.assertEqual(som.batch_uit(vorm, D(1000)), D("2120.00"))
        self.assertTrue(som.is_procent(vorm) and som.is_rest(vorm.koppels[0]))
        self.assertFalse(som.koppel_vast(vorm.koppels[1]))
        self.assertEqual(som.gram(D("1.005")), D("1.01"))
        self.assertEqual(som.pct(D("1.00005")), D("1.0001"))

    def test_vaste_vulling_wordt_een_pct_van_de_noemer(self) -> None:
        vast = replace(
            variantvorm(batch="2170"),
            koppels=(
                variantvorm().koppels[0],
                KoppelVorm(VULLING, 71, "afwerking", "gram", D("150"), volgorde=1),
            ),
        )
        uit = som.normaliseer(vast)
        self.assertEqual((uit.koppels[1].rekenwijze, uit.koppels[1].getal), ("pct", D("15.0000")))
        self.assertEqual(som.gram(som.koppel_grammen(uit)[VULLING]), D("150.00"))
        self.assertEqual(som.normaliseer(uit), uit)


class LezenTests(TwoTenantTestCase):
    """Kindvormen, vaste gewichten, ``kind_info`` en G7 uit de database."""

    def setUp(self) -> None:
        super().setUp()
        maak = Ingredient.objects.create
        self.bloem = maak(tenant=self.tenant, name="Bloem")
        self.water = maak(tenant=self.tenant, name="Water")
        self.rozijn = maak(tenant=self.tenant, name="Rozijn")
        self.basis = Recipe.objects.create(tenant=self.tenant, name="Wit", rekenwijze="pct")
        RecipeIngredient.objects.create(
            recipe=self.basis, ingredient=self.bloem, percentage=100, is_flour=True
        )
        RecipeIngredient.objects.create(recipe=self.basis, ingredient=self.water, percentage=60)
        Recipe.objects.filter(pk=self.basis.pk).update(
            final_weight=1600, default_quantity=1, batch_g=1600
        )
        self.basis.refresh_from_db()
        self.variant = Recipe.objects.create(
            tenant=self.tenant, name="Rozijnenbol", rekenwijze="pct", batch_g=1800
        )
        RecipeComposition.objects.create(
            parent_recipe=self.variant, child_recipe=self.basis, role="basisdeeg", rekenwijze="rest"
        )
        RecipeIngredient.objects.create(recipe=self.variant, ingredient=self.rozijn, percentage=20)

    def test_G7_basisdeeg_wijzigt_pct_van_de_extra_blijft(self) -> None:
        voor = vorm_van(self.variant)
        RecipeIngredient.objects.filter(recipe=self.basis, ingredient=self.water).update(
            percentage=70
        )
        na = vorm_van(self.variant)
        self.assertEqual(voor.regels[0].getal, na.regels[0].getal)
        assert voor.basisdeeg is not None and na.basisdeeg is not None
        self.assertNotEqual(voor.basisdeeg.meel_per_gram, na.basisdeeg.meel_per_gram)

    def test_kind_info_kent_variant_en_nakomelingen(self) -> None:
        info = kind_info(self.variant)
        self.assertEqual((info.naam, info.variant_van), ("Rozijnenbol", "Wit"))
        self.assertEqual(info.nakomelingen, frozenset({self.basis.pk}))
        self.assertIsNone(kind_info(self.basis).variant_van)

    def test_vast_gewicht_en_kindvormen_lezen(self) -> None:
        RecipeIngredient.objects.create(recipe=self.variant, ingredient=self.water, amount_grams=50)
        vorm = vorm_van(self.variant)
        self.assertEqual([(r.getal, r.vast) for r in vorm.regels], [(D(20), False), (D(50), True)])
        ouder = Recipe.objects.create(tenant=self.tenant, name="Ouder", rekenwijze="pct", batch_g=1)
        RecipeIngredient.objects.create(
            recipe=ouder, ingredient=self.bloem, percentage=100, is_flour=True
        )
        RecipeComposition.objects.create(
            parent_recipe=ouder, child_recipe=self.variant, rekenwijze="pct", percentage=10
        )
        self.assertEqual(vorm_van(ouder).kinderen, ())
        kinderen = vorm_van(ouder, met_kinderen=True).kinderen
        self.assertEqual([k.recept_id for k in kinderen], [self.variant.pk])
