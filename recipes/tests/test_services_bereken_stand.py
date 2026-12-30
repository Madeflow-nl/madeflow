"""``bereken`` op een stand in het geheugen, zonder te schrijven (COMMIT_R14b, ADR-0028).

Een stand uit een snapshot rekent zoals herstellen-en-rekenen, voor elke vorm van de proefset, en
schrijft niets. Alleen verzonnen recepten en snapshots.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from functools import partial
from typing import Any

from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from recipes.constants import ComponentRole, Rekenwijze
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.services.calc.batch_vullen import vul_batch_g
from recipes.services.calc.bereken import (
    Batch,
    Bestelling,
    GeenBatch,
    Standaardbatch,
    bereken,
    bereken_product,
    stuks_van_de_batch,
)
from recipes.services.calc.errors import CalculationError
from recipes.services.calc.pas_toe.lezen import (
    rest_koppel,
    vorm_na_herstel,
    vorm_uit,
    vorm_van,
)
from recipes.services.calc.pas_toe.vorm import KoppelVorm, RegelVorm
from recipes.services.calc.payload_io import ingredient_payload, koppelingen_van
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.calc.stand import (
    Bron,
    NietEenduidig,
    Stand,
    stand_uit_snapshot,
)
from recipes.services.recept_versie import bouw_snapshot, herstel_snapshot
from recipes.services.recipe_calc import CalculationResult
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.test_proefset_werkvel import WerkvelHulp
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen, koppel, regels
from recipes.tests.test_services_recept_versie import VersieBasis

D = Decimal
Q = D("0.01")
SCHRIJVEN = ("INSERT", "UPDATE", "DELETE")


def grammen(uitkomst: CalculationResult) -> list[tuple[int, int | None, int, Decimal]]:
    """Per regel (onderdeel, ouder, ingrediënt) de gram op 0,01 g; het regel-id niet (een regel
    uit een snapshot heeft geen rij)."""
    return [
        (c.recipe_id, c.parent_recipe_id, i.ingredient_id, i.grams.quantize(Q))
        for c in uitkomst.components
        for i in c.ingredients
    ]


def gelijk(a: CalculationResult, b: CalculationResult) -> bool:
    """Gelijk op 0,01 g per regel (de afronding per regel)."""
    ga, gb = grammen(a), grammen(b)
    return [x[:3] for x in ga] == [x[:3] for x in gb] and all(
        abs(x[3] - y[3]) <= Q for x, y in zip(ga, gb, strict=True)
    )


def schrijft(queries: CaptureQueriesContext) -> list[str]:
    return [q["sql"] for q in queries.captured_queries if q["sql"].lstrip().startswith(SCHRIJVEN)]


def hersteld(herstel: Callable[[], Any], reken: Callable[[], Any]) -> Any:
    """De oude weg: herstellen, rekenen en terugdraaien."""
    with transaction.atomic():
        herstel()
        uit = reken()
        transaction.set_rollback(True)
    return uit


def stand(recept: Recipe, snap: dict[str, Any], **opties: Any) -> Stand:
    """De stand van een snapshot die afwijkt van live (anders ``None``)."""
    uit = stand_uit_snapshot(recept, snap, **opties)
    assert uit is not None
    return uit


def _of_fout(reken: Callable[[], CalculationResult]) -> CalculationResult | str:
    try:
        return reken()
    except (GeenBatch, ValueError) as exc:
        return type(exc).__name__


class StandProefsetTests(WerkvelHulp):
    """Elke vorm van de proefset: een stand rekent als herstellen-en-rekenen, op het receptscherm
    en op het werkvel, zonder één schrijfquery."""

    def _vormen(self) -> dict[str, Recipe]:
        vormen = {**bouw_vormen(self.tenant), **bouw_internet(self.tenant)}
        for recept in vormen.values():
            leg_rekenwijze_vast(recept)
        vormen |= bouw_k_vormen(self.tenant)
        for recept in vormen.values():
            vul_batch_g(recept)
            recept.refresh_from_db()
        return vormen

    def _zoals_herstellen(
        self, recept: Recipe, snap: dict[str, Any], op: Stand, vraag: Any
    ) -> None:
        with CaptureQueriesContext(connection) as q:
            op_stand = _of_fout(partial(bereken, recept, vraag, {recept.pk: op}))
        self.assertEqual(schrijft(q), [])
        oud = hersteld(
            partial(herstel_snapshot, recept, snap),
            partial(_of_fout, partial(bereken, recept, vraag)),
        )
        if isinstance(oud, str) or isinstance(op_stand, str):
            self.assertEqual(oud, op_stand, vraag)
        else:
            self.assertTrue(gelijk(oud, op_stand), vraag)

    def test_stand_rekent_als_herstellen_voor_elke_vorm(self) -> None:
        """Een snapshot die afwijkt (herstel zet de vorm): receptscherm en werkvel zoals
        herstellen-en-rekenen, zonder te schrijven. De live snapshot geeft geen stand: herstel
        schrijft dan niets (G8) en er wordt op de tabellen gerekend."""
        niet_eenduidig = []
        for naam, recept in self._vormen().items():
            with self.subTest(vorm=naam):
                snap = bouw_snapshot(recept)
                self.assertIsNone(stand_uit_snapshot(recept, snap))
                snap["recept"]["notes"] = "Proef R14b"
                try:
                    op = stand(recept, snap)
                except NietEenduidig:
                    niet_eenduidig.append(naam)
                    self.assertEqual(recept.rekenwijze, Rekenwijze.ONBEPAALD)
                    continue
                product = self._product(recept, self._gewicht(recept))
                for vraag in (Standaardbatch(), Bestelling(product, 37, hele_batches=True)):
                    self._zoals_herstellen(recept, snap, op, vraag)
        # Alleen degen die vóór R7c niet eenduidig zijn (de oude weg) hebben geen stand.
        self.assertLessEqual(len(niet_eenduidig), 9, niet_eenduidig)

    def test_K9_afwijkende_snapshot_rekent_als_herstellen_zonder_te_schrijven(self) -> None:
        """Water 56 -> 46 % in het basisdeeg en een extra in de variant: zoals herstellen."""
        vormen = bouw_k_vormen(self.tenant)
        variant = vormen["K9"]
        vul_batch_g(variant)
        variant.refresh_from_db()
        basis = koppelingen_van(variant)[0][1]
        snap_basis = bouw_snapshot(basis)
        for regel in snap_basis["regels"]:
            if regel["naam"] == "Water":
                regel["percentage"] = "46.00"
        snap_variant = bouw_snapshot(variant)
        snap_variant["regels"][0]["percentage"] = "20.00"

        with CaptureQueriesContext(connection) as q:
            standen = {basis.pk: stand(basis, snap_basis)}
            standen[variant.pk] = stand(variant, snap_variant, standen=standen)
            op_stand = bereken(variant, Standaardbatch(), standen)
            bestelling = stuks_van_de_batch(variant, 12, standen)
        self.assertEqual(schrijft(q), [])

        def herstel() -> None:
            herstel_snapshot(basis, snap_basis)
            herstel_snapshot(variant, snap_variant)

        oud = hersteld(herstel, lambda: bereken(variant, Standaardbatch()))
        oud_bestelling = hersteld(herstel, lambda: stuks_van_de_batch(variant, 12))
        self.assertTrue(gelijk(oud, op_stand))
        self.assertTrue(gelijk(oud_bestelling, bestelling))
        self.assertFalse(gelijk(bereken(variant, Standaardbatch()), op_stand))

    def test_query_telling_met_standen_hooguit_een_meer(self) -> None:
        recept = self._vormen()["01_pct"]
        snap = bouw_snapshot(recept)
        snap["recept"]["notes"] = "Proef R14b"
        standen = {recept.pk: stand(recept, snap)}
        with CaptureQueriesContext(connection) as zonder:
            bereken(recept, Standaardbatch())
        with CaptureQueriesContext(connection) as met:
            bereken(recept, Standaardbatch(), standen)
        self.assertLessEqual(len(met.captured_queries), len(zonder.captured_queries) + 1)


class StandSubreceptTests(VersieBasis):
    """Bereik van een stand voor een subrecept, oude snapshots (K21) en misbruik."""

    def _gedeeld(self) -> tuple[Recipe, Recipe, Recipe]:
        """Een voordeeg (bloem en water) in twee broden."""
        voordeeg = Recipe.objects.create(tenant=self.tenant, name="S-voordeeg", rekenwijze="pct")
        regels(voordeeg, self.tenant, [("S-bloem", "100", None, True), ("S-water", "100", None)])
        broden = []
        for naam, pct in (("S-brood A", "20"), ("S-brood B", "30")):
            brood = Recipe.objects.create(
                tenant=self.tenant,
                name=naam,
                final_weight=D("500"),
                default_quantity=10,
                rekenwijze="pct",
            )
            regels(brood, self.tenant, [("S-bloem", "100", None, True), ("S-water", "65", None)])
            koppel(brood, voordeeg, pct=pct)
            leg_rekenwijze_vast(brood)
            vul_batch_g(brood)
            brood.refresh_from_db()
            broden.append(brood)
        return voordeeg, broden[0], broden[1]

    def _stand(self, voordeeg: Recipe, alleen_onder: int | None = None) -> Stand:
        snap = bouw_snapshot(voordeeg)
        snap["regels"][1]["percentage"] = "80.00"
        return stand(voordeeg, snap, alleen_onder=alleen_onder)

    def test_bereik_alle_geldt_in_elk_recept(self) -> None:
        voordeeg, a, b = self._gedeeld()
        standen = {voordeeg.pk: self._stand(voordeeg)}
        snap = copy.deepcopy(bouw_snapshot(voordeeg))
        snap["regels"][1]["percentage"] = "80.00"
        for brood in (a, b):
            with self.subTest(brood=brood.name):
                oud = hersteld(
                    partial(herstel_snapshot, voordeeg, snap),
                    partial(bereken, brood, Standaardbatch()),
                )
                self.assertTrue(gelijk(oud, bereken(brood, Standaardbatch(), standen)))
                self.assertFalse(gelijk(bereken(brood, Standaardbatch()), oud))

    def test_bereik_eigen_alleen_onder_het_hoofdrecept(self) -> None:
        voordeeg, a, b = self._gedeeld()
        eigen = {voordeeg.pk: self._stand(voordeeg, alleen_onder=a.pk)}
        alle = {voordeeg.pk: self._stand(voordeeg)}
        self.assertTrue(
            gelijk(bereken(a, Standaardbatch(), eigen), bereken(a, Standaardbatch(), alle))
        )
        self.assertTrue(gelijk(bereken(b, Standaardbatch(), eigen), bereken(b, Standaardbatch())))
        self.assertFalse(gelijk(bereken(a, Standaardbatch(), eigen), bereken(a, Standaardbatch())))
        # Het subrecept zelf als wortel: een stand "alleen onder A" geldt daar niet.
        self.assertTrue(
            gelijk(bereken(voordeeg, Batch(D("1000")), eigen), bereken(voordeeg, Batch(D("1000"))))
        )

    def test_K21_oude_snapshot_rekent_zoals_zet_deze_vorm(self) -> None:
        """Gram én %, geen rekenwijze en geen batch: dezelfde vorm als herstel wegzet."""
        oud = copy.deepcopy(bouw_snapshot(self.brood))
        oud["recept"].pop("batch_g")
        oud["recept"].pop("rekenwijze")
        for k in oud["koppelingen"]:
            k.pop("rekenwijze")
        self.waterregel.percentage = D("80")
        self.waterregel.save()
        Recipe.objects.filter(pk=self.brood.pk).update(rekenwijze="", batch_g=D("1"))
        self.brood.refresh_from_db()

        with CaptureQueriesContext(connection) as q:
            nieuw = stand(self.brood, oud)
            op_stand = bereken(self.brood, Standaardbatch(), {self.brood.pk: nieuw})
        self.assertEqual(schrijft(q), [])

        def herstel_en_lees() -> tuple[Any, CalculationResult]:
            herstel_snapshot(self.brood, oud)
            self.brood.refresh_from_db()
            return vorm_van(self.brood), bereken(self.brood, Standaardbatch())

        vorm, uitkomst = hersteld(lambda: None, herstel_en_lees)
        self.assertEqual(nieuw.vorm.rekenwijze, Rekenwijze.PCT)
        self.assertEqual(nieuw.vorm.batch_g, vorm.batch_g)
        self.assertEqual([r.getal for r in nieuw.vorm.regels], [r.getal for r in vorm.regels])
        self.assertEqual([k.getal for k in nieuw.vorm.koppels], [k.getal for k in vorm.koppels])
        self.assertTrue(gelijk(uitkomst, op_stand))

    def test_product_op_een_stand_houdt_de_getallen_van_het_product(self) -> None:
        from products.models import Product

        product = Product.objects.create(
            tenant=self.tenant,
            name="S-product",
            sku="S-1",
            vat_category=self.vat_laag,
            recipe=self.brood,
            weight_grams=650,
            is_active=True,
        )
        snap = bouw_snapshot(self.brood)
        snap["regels"][1]["percentage"] = "75.00"
        standen = {self.brood.pk: stand(self.brood, snap)}
        uit = bereken_product(product, 5, hele_batches=False, standen=standen)
        oud = hersteld(
            lambda: herstel_snapshot(self.brood, snap),
            lambda: bereken_product(product, 5, hele_batches=False),
        )
        assert isinstance(uit, tuple) and isinstance(oud, tuple)
        self.assertTrue(gelijk(uit[0], oud[0]))
        self.assertEqual(uit[0].piece_weight, D("650.00"))  # het gewicht van het product

    # --- misbruik ---

    def test_ingredient_van_een_andere_bakkerij_weigert(self) -> None:
        vreemd = Ingredient.objects.create(tenant=self.other_tenant, name="Vreemd")
        snap = bouw_snapshot(self.brood)
        snap["regels"][1]["ingredient_id"] = vreemd.pk
        with self.assertRaises(ValidationError):
            stand_uit_snapshot(self.brood, snap)
        vorm = vorm_van(self.brood)
        regel = replace(vorm.regels[1], ingredient_id=vreemd.pk)
        vreemde = Stand(replace(vorm, regels=(vorm.regels[0], regel)))
        with self.assertRaises(ValidationError):
            bereken(self.brood, Standaardbatch(), {self.brood.pk: vreemde})

    def test_subrecept_of_stand_van_een_andere_bakkerij_weigert(self) -> None:
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd deeg")
        vorm = vorm_van(self.brood)
        koppel_ = replace(vorm.koppels[0], kind_id=vreemd.pk)
        with self.assertRaises(ValidationError):
            bereken(
                self.brood,
                Standaardbatch(),
                {self.brood.pk: Stand(replace(vorm, koppels=(koppel_,)))},
            )
        with self.assertRaises(ValidationError):
            bereken(
                self.brood,
                Standaardbatch(),
                {self.brood.pk: Stand(replace(vorm, tenant_id=self.other_tenant.pk))},
            )
        with self.assertRaises(ValidationError):
            Bron.uit(self.tenant.pk, {self.desem.pk: Stand(vorm)})  # vorm van een ander recept

    def test_kringverwijzing_in_een_stand_is_dezelfde_fout(self) -> None:
        desem = vorm_van(self.desem)
        kring = KoppelVorm(
            sleutel=("nieuw", 1),
            kind_id=self.brood.pk,
            rol=ComponentRole.VOORBEREIDING,
            rekenwijze=Rekenwijze.GRAM,
            getal=D("100"),
        )
        rond = Stand(replace(desem, rekenwijze=Rekenwijze.GRAM, koppels=(kring,)))
        with self.assertRaises(CalculationError):
            bereken(self.brood, Standaardbatch(), {self.desem.pk: rond})

    def test_recept_van_een_andere_bakkerij_wordt_niet_gelezen(self) -> None:
        """Het recept wordt vers gelezen binnen zijn eigen bakkerij: een id van een andere
        bakkerij met de tenant van deze levert niets op."""
        vreemd = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd brood")
        snap = bouw_snapshot(self.brood)
        with self.assertRaises(Recipe.DoesNotExist):
            stand_uit_snapshot(Recipe(pk=vreemd.pk, tenant_id=self.tenant.pk), snap)

    def test_onbekend_formaat_weigert(self) -> None:
        snap = bouw_snapshot(self.brood)
        snap["formaat"] = 99
        with self.assertRaises(ValueError):
            stand_uit_snapshot(self.brood, snap)

    def test_vorm_uit_rijen_is_dezelfde_lezer_als_vorm_van(self) -> None:
        """De pure lezer over rijen geeft op de tabelrijen precies ``vorm_van``."""
        rijen = list(self.brood.recipe_ingredients.order_by("display_order", "pk"))
        koppels = [k for k, _ in koppelingen_van(self.brood)]
        self.assertIsNone(rest_koppel(koppels))
        leg_rekenwijze_vast(self.brood)
        vorm = vorm_uit(self.brood, rijen, koppels, ouders={}, basisdeeg=None)
        self.assertEqual(vorm, vorm_van(self.brood))
        self.assertEqual(vorm.rekenwijze, Rekenwijze.PCT)
        self.assertIsNone(vorm_na_herstel(replace(vorm, rekenwijze=""), None))
        self.assertEqual(vorm_na_herstel(vorm, lambda: D("123")).batch_g, D("123"))  # type: ignore[union-attr]
        rij = RecipeIngredient.objects.select_related("ingredient").filter(recipe=self.brood)[0]
        self.assertEqual(ingredient_payload(rij, rij.ingredient, -1).regel_id, -1)
        self.assertIsInstance(vorm.regels[0], RegelVorm)
