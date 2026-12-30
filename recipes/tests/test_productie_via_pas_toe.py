"""Productievelden en kindregels via pas_toe door de opslagservices (COMMIT_R6f).

``update_recipe_production`` zet aantal, verlies, batch en per batch via ``ZetAantal``/
``ZetVerlies``/``ZetBatch``/``ZetPerBatch`` (R16e: het stuksgewicht is geen invoer meer); ``update_recipe_structure`` zet een regel van een subrecept via
``productie.sla_kindregel_op``. Scherm (rekenblad) = opgeslagen. Verzonnen recepten.
"""

from __future__ import annotations

from decimal import Decimal

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from products.models import Product
from recipes.constants import ComponentRole, Rekenwijze, Uitgang, VoorraadEenheid
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe.productie import lees_vorm
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.services.recipe_structure_update import update_recipe_structure
from recipes.services.recipe_update import update_recipe_production
from recipes.services.rekenblad import rekenblad
from recipes.tests.test_services_pas_toe_productie import ProductieModuleTests

D = Decimal


class ProductieViaPasToeTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.meel = Ingredient.objects.create(tenant=self.tenant, name="PP-meel", category="meel")
        self.water = Ingredient.objects.create(tenant=self.tenant, name="PP-water")
        self.zout = Ingredient.objects.create(tenant=self.tenant, name="PP-zout")
        # 10 stuks van 500 g, 0 % + 10 % verlies: batch 5500 g = 3395,06 g meel.
        self.brood = self._procentdeeg("PP-brood", stuk="500", batch="5500")

    def _procentdeeg(self, naam: str, *, stuk: str | None, batch: str, **velden: object) -> Recipe:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name=naam,
            final_weight=D(stuk) if stuk else None,
            default_quantity=10,
            production_loss=D("0"),
            bake_loss=D("10"),
            rekenwijze=Rekenwijze.PCT,
            batch_g=D(batch),
            **velden,
        )
        for volgorde, (ing, pct, meel) in enumerate(
            ((self.meel, "100", True), (self.water, "60", False), (self.zout, "2", False))
        ):
            RecipeIngredient.objects.create(
                recipe=recept,
                ingredient=ing,
                percentage=D(pct),
                is_flour=meel,
                display_order=volgorde,
            )
        return recept

    def _vers(self, recept: Recipe) -> Recipe:
        return Recipe.objects.get(pk=recept.pk)

    # --- per stuk ---

    def test_batch_typen_het_stuk_volgt_en_raakt_geen_regel(self) -> None:
        regels_voor = list(
            self.brood.recipe_ingredients.values_list("pk", "percentage", "amount_grams")
        )
        # R16e: de bakker typt de batch (G5); 6600 g x 0,90 / 10 = 594 g per stuk.
        update_recipe_production(self.brood, batch_g=D("6600"))
        vers = self._vers(self.brood)
        self.assertEqual((vers.final_weight, vers.batch_g), (D("594.00"), D("6600.00")))
        self.assertEqual(
            list(vers.recipe_ingredients.values_list("pk", "percentage", "amount_grams")),
            regels_voor,
        )

    def test_k14_batch_heen_en_terug_geeft_dezelfde_batch_en_stuk(self) -> None:
        """K14 op de servicelaag in het batchmodel (R16e): de batch voor 140 g en terug naar de
        batch van 125 g; het opgeslagen = wat het scherm toont, dezelfde grammen als met het
        stuk. (Het werkvel van een variant met vaste vulling blijft op verwacht_rood.txt.)"""
        from recipes.tests.harnas.k_vormen import bouw_k_vormen

        k14 = bouw_k_vormen(self.tenant)["K14"]
        voor = lees_vorm(k14).batch_g
        assert voor is not None
        update_recipe_production(self._vers(k14), batch_g=(voor * 140 / 125).quantize(D("0.01")))
        update_recipe_production(self._vers(k14), batch_g=voor)
        vers = self._vers(k14)
        assert vers.batch_g is not None
        self.assertEqual(vers.final_weight, D("125.00"))
        self.assertAlmostEqual(vers.batch_g, voor, delta=D("0.02"))
        self.assertAlmostEqual(D(str(rekenblad(vers)["batch"])), vers.batch_g, delta=D("0.02"))

    def test_aantal_per_stuk_schaalt_mee(self) -> None:
        update_recipe_production(self.brood, default_quantity=20)
        vers = self._vers(self.brood)
        self.assertEqual((vers.final_weight, vers.batch_g), (D("500.00"), D("11000.00")))

    def test_k12_g6_alleen_bakverlies_batch_blijft_getoond_is_opgeslagen(self) -> None:
        update_recipe_production(self.brood, bake_loss=D("20"))
        vers = self._vers(self.brood)
        self.assertEqual(vers.batch_g, D("5500"))
        # G6: het stuk naar rato van de verliesfactor: 500 / 0,90 x 0,80 = 444,44.
        self.assertEqual(vers.final_weight, D("444.44"))
        self.assertEqual(D(str(rekenblad(vers)["batch"])), D("5500"))

    # --- per batch (V-batch) ---

    def test_per_batch_aan_en_aantal_stuk_en_product_volgen(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant,
            name="PP-brood",
            sku="PP-1",
            vat_category=self.vat_laag,
            recipe=self.brood,
            weight_grams=500,
        )
        update_recipe_production(self.brood, batch_invoer=True)
        vers = self._vers(self.brood)
        # Per batch volgt het stuk uit de batch: 5500 x 0,90 / 10 = 495.
        self.assertEqual(
            (vers.batch_invoer, vers.batch_g, vers.final_weight), (True, D("5500"), D("495.00"))
        )
        update_recipe_production(vers, default_quantity=20)
        vers = self._vers(self.brood)
        self.assertEqual((vers.batch_g, vers.final_weight), (D("5500"), D("247.50")))
        product.refresh_from_db()
        # Een ingevuld gewicht verandert nooit stil (productowner 10 dec 2026): de bakker kiest.
        self.assertEqual(product.weight_grams, 500)

    def test_per_batch_uit_laat_batch_en_stuk_staan(self) -> None:
        update_recipe_production(self.brood, batch_invoer=True, default_quantity=11)
        stuk = self._vers(self.brood).final_weight
        update_recipe_production(self._vers(self.brood), batch_invoer=False)
        vers = self._vers(self.brood)
        self.assertEqual(
            (vers.batch_invoer, vers.batch_g, vers.final_weight), (False, D("5500"), stuk)
        )

    # --- K10: een weigering bewaart niets ---

    def _niets_bewaard(self, recept: Recipe, **invoer: object) -> None:
        voor = self._vers(recept)
        with self.assertRaises(ValidationError):
            update_recipe_production(self._vers(recept), **invoer)  # type: ignore[arg-type]
        na = self._vers(recept)
        velden = (
            "final_weight",
            "batch_g",
            "default_quantity",
            "batch_invoer",
            "uitgang",
            "updated_at",
        )
        self.assertEqual([getattr(na, v) for v in velden], [getattr(voor, v) for v in velden])

    def test_k10_geweigerde_productie_bewaart_niets(self) -> None:
        self._niets_bewaard(self.brood, batch_g=D("0"))
        self._niets_bewaard(
            self.brood, uitgang=Uitgang.VERBRUIK, voorraad_eenheid=VoorraadEenheid.STUKS
        )
        variant = Recipe.objects.create(
            tenant=self.tenant, name="PP-variant", final_weight=D("100"), batch_g=D("1100")
        )
        RecipeComposition.objects.create(
            parent_recipe=variant,
            child_recipe=self.brood,
            role=ComponentRole.BASISDEEG,
            rekenwijze=Rekenwijze.REST,
        )
        self._niets_bewaard(variant, batch_invoer=True)

    # --- R16e: het stuksgewicht is afgeleid, geen invoer ---

    def test_stuksgewicht_meesturen_wordt_fail_closed_geweigerd(self) -> None:
        """Ook voorbij de serializer (``sla_recept_op``): niets bewaard, de melding "herlaad"."""
        from recipes.services.recept_opslaan import sla_recept_op

        for per_batch in (False, True):
            recept = self._vers(self.brood)
            voor = (recept.final_weight, recept.batch_g, recept.updated_at)
            with self.assertRaisesMessage(ValidationError, "herlaad"):
                sla_recept_op(
                    recept,
                    self.tenant,
                    None,
                    {"final_weight": D("600"), "batch_invoer": per_batch},
                    loaded_updated_at=recept.updated_at,
                )
            na = self._vers(self.brood)
            self.assertEqual((na.final_weight, na.batch_g, na.updated_at), voor)

    def test_schrijver_houdt_het_stuk_gelijk_aan_de_afleiding(self) -> None:
        """Terugdraaibaarheid (R10): na elke opslag is ``final_weight`` batch / aantal / verlies
        op 0,01 g, per stuk en per batch."""
        from recipes.services.batch_yield import stuksgewicht_uit
        from recipes.services.calc.pas_toe.lezen import vorm_van

        stappen: tuple[dict[str, object], ...] = (
            {"batch_g": D("6123.45")},
            {"default_quantity": 13},
            {"production_loss": D("3")},
            {"batch_invoer": True},
            {"default_quantity": 7},
            {"batch_g": D("4000")},
        )
        for stap in stappen:
            update_recipe_production(self._vers(self.brood), **stap)  # type: ignore[arg-type]
            vers = self._vers(self.brood)
            assert vers.batch_g is not None
            verwacht = stuksgewicht_uit(
                vers.batch_g, vorm_van(vers).verliesfactor(), vers.default_quantity
            )
            with self.subTest(stap=stap):
                assert vers.final_weight is not None and verwacht is not None
                self.assertAlmostEqual(vers.final_weight, verwacht, delta=D("0.01"))


class KindregelsViaOpslagTests(ProductieModuleTests):
    """V-kindregel door ``update_recipe_structure``, zoals het scherm opslaat."""

    test_v_kindregel_gram_komt_terug_en_het_koppel_groeit_mee = None  # type: ignore[assignment]
    test_g8_ongewijzigd_kind_schrijft_niets = None  # type: ignore[assignment]
    test_gedeeld_alleen_in_een_proef = None  # type: ignore[assignment]
    test_lees_vorm_en_productie_vorm = None  # type: ignore[assignment]
    test_kindregels_in_en_wijzigingen = None  # type: ignore[assignment]

    def _opslaan(self, koppel_pct: str, kind: list[dict[str, object]], **extra: object) -> None:
        """Zoals het scherm: het koppel is meegegroeid (``syncCompositionFromChild``), plus de
        regels van het subrecept."""
        brood = Recipe.objects.get(pk=self.brood.pk)
        update_recipe_structure(
            recipe=brood,
            tenant=self.tenant,
            name=brood.name,
            input_mode="pct",
            ingredient_inputs=[
                IngredientInput("KR-meel", D("100"), None, "pct", True),
                IngredientInput("KR-water", D("60"), None, "pct", display_order=1),
            ],
            component_inputs=[
                ComponentInput(
                    child_recipe_id=self.vulling.pk,
                    role=ComponentRole.VOORBEREIDING,
                    percentage=D(koppel_pct),
                    display_order=2,
                )
            ],
            modified_child_recipes=[{"recipe_id": self.vulling.pk, "ingredients": kind}],
            loaded_updated_at=brood.updated_at,
            **extra,  # type: ignore[arg-type]
        )

    def test_kindregel_gram_komt_terug_koppel_en_batch_volgen(self) -> None:
        self._opslaan("25", self._kind("150"))
        vulling = Recipe.objects.get(pk=self.vulling.pk)
        self.assertEqual(
            list(
                vulling.recipe_ingredients.order_by("display_order").values_list(
                    "amount_grams", flat=True
                )
            ),
            [D("150.00"), D("100.00")],
        )
        self.assertEqual(vulling.batch_g, D("250.00"))
        brood = Recipe.objects.get(pk=self.brood.pk)
        self.assertEqual(brood.components.get().percentage, D("25"))
        self.assertEqual(brood.batch_g, D("1850.00"))
        blad = rekenblad(brood)
        water = next(
            r
            for r in blad["regels"][f"{self.brood.pk}/{self.vulling.pk}"]
            if r["naam"] == "KR-water"
        )
        self.assertAlmostEqual(D(str(water["gram"])), D("150"), delta=D("0.01"))

    def test_gedeeld_subrecept_400_en_niets_bewaard(self) -> None:
        ander = Recipe.objects.create(tenant=self.tenant, name="KR-ander", rekenwijze="gram")
        RecipeComposition.objects.create(
            parent_recipe=ander,
            child_recipe=self.vulling,
            role=ComponentRole.VOORBEREIDING,
            amount_grams=D("200"),
            rekenwijze=Rekenwijze.GRAM,
        )
        with self.assertRaisesMessage(ValidationError, "ook in een ander recept"):
            self._opslaan("25", self._kind("150"))
        self.assertEqual(Recipe.objects.get(pk=self.vulling.pk).batch_g, D("200"))
        self.assertEqual(Recipe.objects.get(pk=self.brood.pk).components.get().percentage, D("20"))

    def test_geen_kind_of_andere_bakkerij_wordt_geweigerd(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="KR-vreemd")
        los = Recipe.objects.create(tenant=self.tenant, name="KR-los")
        for kind in (vreemd, los):
            with self.assertRaises(ValidationError):
                brood = Recipe.objects.get(pk=self.brood.pk)
                update_recipe_structure(
                    recipe=brood,
                    tenant=self.tenant,
                    name=brood.name,
                    modified_child_recipes=[{"recipe_id": kind.pk, "ingredients": []}],
                    loaded_updated_at=brood.updated_at,
                )
        self.assertEqual(Recipe.objects.get(pk=self.vulling.pk).batch_g, D("200"))
