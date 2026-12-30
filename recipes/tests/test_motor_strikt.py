"""De motor raadt niet (COMMIT_R7a, ADR-0028).

Een deeg rekent volgens zijn rekenwijze, een koppel volgens de rekenwijze van het koppel. Een
variant op een basisdeeg zonder meel leent het hele gewicht van het basisdeeg (V-variant-zm).
Alleen een deeg zonder rekenwijze leidt hem af op één plek (``payload_io.rekenwijze_tot_omzetting``)
en rekent, als het ook zo niet eenduidig is, zoals vóór R7a (tot de omzetting per vorm, R7c).
"""

from __future__ import annotations

from decimal import Decimal

from django.test import SimpleTestCase

from recipes.constants import ComponentRole
from recipes.services.calc.bereken import Batch, bereken
from recipes.services.calc.engine import calculate_components
from recipes.services.calc.errors import CalculationError
from recipes.services.calc.payload_io import (
    build_payload_from_recipe,
    rekenwijze_tot_omzetting,
    rijen_passen,
)
from recipes.services.calc.types import ComponentPayload, IngredientPayload, RecipePayload
from recipes.tests.harnas.k_vormen import _koppel, _recept, bouw_k_vormen
from recipes.tests.harnas.test_proefset_werkvel import WerkvelHulp

D = Decimal


def ing(naam: str, pct: str | None, gram: str | None, meel: bool = False) -> IngredientPayload:
    return IngredientPayload(
        ingredient_id=abs(hash(naam)) % 10_000,
        name=naam,
        percentage=D(pct) if pct is not None else None,
        amount_grams=D(gram) if gram is not None else None,
        is_flour=meel,
        category="overig",
        allergens=(),
        allergen_free=True,
    )


def kind(
    naam: str,
    regels: tuple[IngredientPayload, ...],
    *,
    koppel: str,
    pct: str | None = None,
    gram: str | None = None,
    rekenwijze: str = "gram",
    rol: str = "voorbereiding",
) -> ComponentPayload:
    return ComponentPayload(
        recipe_id=abs(hash(naam)) % 10_000 + 10_000,
        recipe_name=naam,
        role=rol,
        percentage=D(pct) if pct is not None else None,
        amount_grams=D(gram) if gram is not None else None,
        prep_time_hours=None,
        ingredients=regels,
        children=(),
        rekenwijze=rekenwijze,
        koppel_rekenwijze=koppel,
    )


def recept(
    regels: tuple[IngredientPayload, ...],
    koppels: tuple[ComponentPayload, ...] = (),
    *,
    rekenwijze: str,
    doel: str = "1000",
) -> RecipePayload:
    return RecipePayload(
        recipe_id=1,
        recipe_name="Proef",
        tenant_slug="t",
        quantity=1,
        piece_weight=D(doel),
        production_loss=D(0),
        bake_loss=D(0),
        ingredients=regels,
        components=koppels,
        doel_deeg=D(doel),
        rekenwijze=rekenwijze,
    )


def grammen(payload: RecipePayload) -> dict[str, Decimal]:
    return {
        i.ingredient_name: i.grams for c in calculate_components(payload) for i in c.ingredients
    }


BLOEM_WATER = (ing("Bloem", "100", "500", True), ing("Water", "60", "500"))
BESLAG = (ing("Ei", None, "400"), ing("Suiker", None, "300"), ing("Amandelmeel", None, "300"))


class DeegRekenwijzeTests(SimpleTestCase):
    def test_pct_rekent_op_de_percentages_ook_met_grammen_ernaast(self) -> None:
        self.assertEqual(
            grammen(recept(BLOEM_WATER, rekenwijze="pct")),
            {"Bloem": D("625.00"), "Water": D("375.00")},
        )

    def test_gram_rekent_naar_rato_ook_met_percentages_ernaast(self) -> None:
        self.assertEqual(
            grammen(recept(BLOEM_WATER, rekenwijze="gram")),
            {"Bloem": D("500.00"), "Water": D("500.00")},
        )

    def test_pct_zonder_percentages_is_een_fout(self) -> None:
        with self.assertRaises(CalculationError):
            calculate_components(recept((ing("Suiker", None, "100"),), rekenwijze="pct"))

    def test_onbekende_rekenwijze_is_een_fout(self) -> None:
        with self.assertRaises(CalculationError):
            calculate_components(recept(BLOEM_WATER, rekenwijze="kilo"))

    def test_onbekende_koppelrekenwijze_is_een_fout(self) -> None:
        soaker = kind("Soaker", (ing("Zaden", None, "100"),), koppel="vast", gram="100")
        with self.assertRaises(CalculationError):
            calculate_components(recept(BLOEM_WATER, (soaker,), rekenwijze="pct"))

    def test_kring_is_een_fout(self) -> None:
        zelf = ComponentPayload(
            recipe_id=1,
            recipe_name="Proef",
            role="voorbereiding",
            percentage=D("10"),
            amount_grams=None,
            prep_time_hours=None,
            ingredients=BLOEM_WATER,
            children=(),
            rekenwijze="pct",
            koppel_rekenwijze="pct",
        )
        with self.assertRaises(CalculationError):
            calculate_components(recept(BLOEM_WATER, (zelf,), rekenwijze="pct"))


class KoppelRekenwijzeTests(SimpleTestCase):
    def _brood(self, soaker: ComponentPayload) -> dict[str, Decimal]:
        regels = (ing("Bloem", "100", None, True), ing("Water", "60", None))
        return grammen(recept(regels, (soaker,), rekenwijze="pct", doel="1800"))

    def test_koppel_pct_is_procent_van_het_meel(self) -> None:
        soaker = kind("Soaker", (ing("Zaden", None, "100"),), koppel="pct", pct="20", gram="999")
        self.assertEqual(self._brood(soaker)["Zaden"], D("200.00"))

    def test_koppel_gram_in_een_procentdeeg_is_het_gewicht(self) -> None:
        soaker = kind("Soaker", (ing("Zaden", None, "100"),), koppel="gram", pct="20", gram="150")
        self.assertEqual(self._brood(soaker)["Zaden"], D("150.00"))

    def test_koppel_gram_in_een_gramdeeg_schaalt_mee(self) -> None:
        soaker = kind("Soaker", (ing("Zaden", None, "100"),), koppel="gram", gram="500")
        uitkomst = grammen(recept((ing("Bloem", None, "500", True),), (soaker,), rekenwijze="gram"))
        self.assertEqual(uitkomst, {"Bloem": D("500.00"), "Zaden": D("500.00")})

    def test_koppel_pct_zonder_percentage_is_een_fout(self) -> None:
        soaker = kind("Soaker", (ing("Zaden", None, "100"),), koppel="pct", gram="100")
        with self.assertRaises(CalculationError):
            self._brood(soaker)

    def test_koppel_gram_zonder_gewicht_is_een_fout_geen_natuurlijk_gewicht(self) -> None:
        soaker = kind("Soaker", (ing("Zaden", None, "100"),), koppel="gram")
        with self.assertRaises(CalculationError):
            self._brood(soaker)

    def test_koppel_zonder_rekenwijze_en_getal_houdt_het_oude_vangnet(self) -> None:
        # Tot de omzetting per vorm (R7c): het natuurlijke gewicht van het kind.
        soaker = kind("Soaker", (ing("Zaden", None, "100"),), koppel="")
        self.assertEqual(self._brood(soaker)["Zaden"], D("100.00"))

    def test_koppel_rest_neemt_de_rest(self) -> None:
        basis = kind(
            "Basis",
            (ing("Bloem", "100", None, True), ing("Water", "60", None)),
            koppel="rest",
            rekenwijze="pct",
            rol=ComponentRole.BASISDEEG,
        )
        uitkomst = grammen(recept((ing("Rozijnen", "20", None),), (basis,), rekenwijze="pct"))
        # Basisdeeg 160 g per 100 g meel; rozijnen 20 % van dat meel: 1000 / 1,8.
        self.assertEqual(uitkomst["Rozijnen"], D("111.11"))
        self.assertEqual(sum(uitkomst.values()), D("1000.00"))


class BasisdeegZonderMeelTests(SimpleTestCase):
    """V-variant-zm: het % van de extra's geldt tegen het hele basisdeeg."""

    def test_k2_procent_en_gram_geen_0_g_basisdeeg(self) -> None:
        basis = kind("Beslag", BESLAG, koppel="rest", rol=ComponentRole.BASISDEEG)
        variant = recept(
            (ing("Rozijnen", "10", None), ing("Noten", None, "50")),
            (basis,),
            rekenwijze="pct",
            doel="1150",
        )
        uitkomst = grammen(variant)
        # Het basisdeeg leent zijn hele gewicht (1 g per g); rozijnen 10 % van 1150 / 1,10, de
        # noten vast 50 g (zoals elke gramregel in een procentdeeg), het basisdeeg de rest.
        self.assertEqual(uitkomst["Rozijnen"], D("104.55"))
        self.assertEqual(uitkomst["Noten"], D("50.00"))
        basisdeeg = uitkomst["Ei"] + uitkomst["Suiker"] + uitkomst["Amandelmeel"]
        # Het basisdeeg krijgt de rest (995,45 g) en verdeelt die over drie gramregels (afronding).
        self.assertAlmostEqual(basisdeeg, D("995.45"), delta=D("0.02"))

    def test_k11_variantregel_geldt(self) -> None:
        basis = kind("Beslag", BESLAG, koppel="rest", rol=ComponentRole.BASISDEEG)
        uitkomst = grammen(recept((ing("Chocolade", "20", None),), (basis,), rekenwijze="pct"))
        self.assertEqual(uitkomst["Chocolade"], D("166.67"))
        self.assertGreater(uitkomst["Ei"], D(0))


class AfleidingOpEenPlekTests(SimpleTestCase):
    def test_vastgelegd_en_passend_blijft(self) -> None:
        self.assertEqual(rekenwijze_tot_omzetting(1, "gram", BESLAG, ()), ("gram", ()))

    def test_leeg_wordt_afgeleid_met_de_koppels(self) -> None:
        soaker = kind("Soaker", (ing("Zaden", None, "100"),), koppel="", pct="20")
        wijze, koppels = rekenwijze_tot_omzetting(1, "", BLOEM_WATER, (soaker,))
        self.assertEqual(wijze, "pct")
        self.assertEqual(koppels[0].koppel_rekenwijze, "pct")

    def test_niet_eenduidig_blijft_leeg(self) -> None:
        soaker = kind("Soaker", (ing("Zaden", None, "100"),), koppel="")
        wijze, koppels = rekenwijze_tot_omzetting(1, "", BLOEM_WATER, (soaker,))
        self.assertEqual((wijze, koppels[0].koppel_rekenwijze), ("", ""))

    def test_gram_met_een_regel_zonder_gewicht_past_niet(self) -> None:
        regels = (ing("Bloem", "100", "500", True), ing("Water", "60", None))
        self.assertFalse(rijen_passen("gram", regels, ()))
        self.assertEqual(rekenwijze_tot_omzetting(1, "gram", regels, ())[0], "pct")
        payload = recept(regels, rekenwijze=rekenwijze_tot_omzetting(1, "gram", regels, ())[0])
        # Zoals vóór R7a (engine._vast_op_gram viel terug op de percentages).
        self.assertEqual(grammen(payload), {"Bloem": D("625.00"), "Water": D("375.00")})

    def test_pct_zonder_percentages_past_niet(self) -> None:
        self.assertFalse(rijen_passen("pct", BESLAG, ()))
        self.assertEqual(rekenwijze_tot_omzetting(1, "pct", BESLAG, ())[0], "gram")


class MotorStriktDatabaseTests(WerkvelHulp):
    def test_recept_zonder_rekenwijze_rekent_zoals_altijd(self) -> None:
        # Een oud recept of een snapshot zonder rekenwijze: afgeleid in payload_io.
        r = _recept(
            self.tenant,
            "Oud brood",
            [("Tarwebloem", "100", "600"), ("Water", "65", None)],
            rekenwijze="",
            batch_g=D("1650"),
        )
        payload = build_payload_from_recipe(r, 1, D("1650"), doel_deeg=D("1650"))
        self.assertEqual(payload.rekenwijze, "pct")
        uitkomst = bereken(r, Batch(D("1650")))
        self.assertEqual(uitkomst.total_flour_weight, D("1000.00"))

    def test_k11_door_het_werkvel(self) -> None:
        k11 = bouw_k_vormen(self.tenant)["K11"]
        product = self._product(k11, 80)
        self.assertTrue(self._werkvel_klopt(k11, product, 40))
        uitkomst = bereken(k11, Batch(D("1200")))
        per_naam = {i.ingredient_name: i.grams for c in uitkomst.components for i in c.ingredients}
        self.assertEqual(per_naam["Chocolade"], D("200.00"))
        self.assertEqual(per_naam["Ei"] + per_naam["Suiker"], D("1000.00"))

    def test_k2_vastgelegd_door_het_werkvel(self) -> None:
        beslag = _recept(
            self.tenant,
            "Beslag",
            [("Ei", None, "500", False), ("Suiker", None, "500", False)],
            final_weight=None,
            default_quantity=1,
            rekenwijze="gram",
        )
        variant = _recept(
            self.tenant,
            "Variant op beslag",
            [("Rozijnen", "10", None, False), ("Noten", "5", None, False)],
            final_weight=D("115"),
        )
        _koppel(variant, beslag, "rest", rol=ComponentRole.BASISDEEG)
        product = self._product(variant, 115)
        self.assertTrue(self._werkvel_klopt(variant, product, 40))
        uitkomst = bereken(variant, Batch(D("1150")))
        per_naam = {i.ingredient_name: i.grams for c in uitkomst.components for i in c.ingredients}
        self.assertEqual(per_naam["Rozijnen"], D("100.00"))
        self.assertEqual(per_naam["Ei"], D("500.00"))
