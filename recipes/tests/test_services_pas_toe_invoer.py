"""Invoer van het scherm naar wijzigingen (``wijzigingen_uit_invoer``) en de ene schrijver van een
vorm (``schrijf_vorm``), COMMIT_R6d. Verzonnen vormen en recepten."""

from __future__ import annotations

from dataclasses import fields, replace
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.db import connection
from django.test import SimpleTestCase
from django.test.utils import CaptureQueriesContext

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.pas_toe import pas_toe
from recipes.services.calc.pas_toe.invoer import (
    KoppelIn,
    ProductieIn,
    RegelIn,
    wijzigingen_uit_invoer,
    wijzigingen_uit_kindregels,
    wijzigingen_uit_productie,
)
from recipes.services.calc.pas_toe.lezen import vorm_van
from recipes.services.calc.pas_toe.opslag import standaardbatch
from recipes.services.calc.pas_toe.vorm import (
    Geweigerd,
    KindInfo,
    NieuweRegel,
    NieuwKoppel,
    RegelVorm,
    VerwijderKoppel,
    VerwijderRegel,
    Vorm,
    ZetAantal,
    ZetBatch,
    ZetKindregel,
    ZetKoppel,
    ZetPerBatch,
    ZetRegel,
    ZetVerlies,
)
from recipes.services.calc.schrijf import schrijf_vorm
from recipes.tests.test_services_pas_toe_som import ROZIJN, variantvorm
from recipes.tests.test_services_pas_toe_stuk import WATER, ZOUT, gramdeeg, procentdeeg
from recipes.tests.test_services_pas_toe_subrecept import DESEM, met_desem

MEEL_IN = RegelIn(10, D("100"), None, is_flour=True)
ZOUT_IN = RegelIn(12, D("2"), None)


def invoer(water: RegelIn, *rest: RegelIn) -> list[RegelIn]:
    return [MEEL_IN, water, ZOUT_IN, *rest]


class InvoerTests(SimpleTestCase):
    def test_procentdeeg_pct_leidt(self) -> None:
        uit = wijzigingen_uit_invoer(procentdeeg(), invoer(RegelIn(11, D("85"), D("850"))), [])
        self.assertEqual(uit, [ZetRegel(WATER, "pct", D("85"))])

    def test_procentdeeg_gram_zonder_pct_is_gewicht_getypt(self) -> None:
        uit = wijzigingen_uit_invoer(procentdeeg(), invoer(RegelIn(11, None, D("900"))), [])
        self.assertEqual(uit, [ZetRegel(WATER, "gram", D("900"))])
        zelfde = wijzigingen_uit_invoer(procentdeeg(), invoer(RegelIn(11, None, D("800"))), [])
        self.assertEqual(zelfde, [])

    def test_G8_zelfde_invoer_geeft_niets_ook_na_afronding_van_de_kolom(self) -> None:
        self.assertEqual(
            wijzigingen_uit_invoer(procentdeeg(), invoer(RegelIn(11, D("80"), None)), []), []
        )
        bijna = invoer(RegelIn(11, D("80.00000001"), None))
        self.assertEqual(wijzigingen_uit_invoer(procentdeeg(), bijna, []), [])

    def test_G8_oude_invoer_met_afgeronde_gram_laat_de_fijne_staan(self) -> None:
        """VOOR_PO 15: het scherm stuurt een bij Nx getypte gram (0,2946) afgerond terug (0,29);
        dat is geen wijziging, dus de fijne waarde blijft."""
        fijn = replace(
            gramdeeg(),
            regels=(RegelVorm(WATER, 11, D("400"), False), RegelVorm(ZOUT, 12, D("0.2946"), False)),
        )
        terug = [RegelIn(11, None, D("400")), RegelIn(12, None, D("0.29"))]
        self.assertEqual(wijzigingen_uit_invoer(fijn, terug, []), [])

    def test_nieuwe_en_verwijderde_regel(self) -> None:
        uit = wijzigingen_uit_invoer(procentdeeg(), [MEEL_IN, RegelIn(13, D("5"), None)], [])
        self.assertEqual(
            uit,
            [VerwijderRegel(WATER), VerwijderRegel(ZOUT), NieuweRegel(13, "pct", D("5"))],
        )

    def test_gramdeeg_gewicht_leidt_en_pct_zonder_gewicht_weigert(self) -> None:
        uit = wijzigingen_uit_invoer(
            gramdeeg(), [RegelIn(11, None, D("450")), RegelIn(12, D("5"), D("200"))], []
        )
        self.assertEqual(uit, [ZetRegel(WATER, "gram", D("450"))])
        fout = wijzigingen_uit_invoer(gramdeeg(), [RegelIn(11, D("50"), None)], [])
        self.assertIsInstance(fout, Geweigerd)

    def test_variant_extra_in_gram(self) -> None:
        uit = wijzigingen_uit_invoer(
            variantvorm(),
            [RegelIn(20, None, D("300"))],
            [KoppelIn(70, "basisdeeg", None, None), KoppelIn(71, "afwerking", D("10"), None)],
        )
        self.assertEqual(uit, [ZetRegel(ROZIJN, "gram", D("300"))])

    def test_koppel_in_procentdeeg_met_gram_nieuw_en_weg(self) -> None:
        desem = KoppelIn(80, "voorbereiding", None, D("300"))
        regels = invoer(RegelIn(11, D("80"), None))
        uit = wijzigingen_uit_invoer(met_desem(), regels, [desem])
        self.assertEqual(uit, [ZetKoppel(DESEM, "gram", D("300"))])
        zelfde = KoppelIn(80, "voorbereiding", None, D("200"))
        self.assertEqual(wijzigingen_uit_invoer(met_desem(), regels, [zelfde]), [])
        self.assertEqual(wijzigingen_uit_invoer(met_desem(), regels, []), [VerwijderKoppel(DESEM)])
        poolish = KoppelIn(81, "voorbereiding", D("10"), None)
        geweigerd = wijzigingen_uit_invoer(met_desem(), regels, [zelfde, poolish])
        self.assertIsInstance(geweigerd, Geweigerd)
        info = KindInfo(81, 1, "Poolish", None, frozenset())
        uit = wijzigingen_uit_invoer(met_desem(), regels, [zelfde, poolish], {81: info})
        self.assertEqual(uit, [NieuwKoppel(81, "voorbereiding", "pct", D("10"), info)])

    def test_K18_dubbel_ingredient_twee_regels_twee_sleutels(self) -> None:
        tweede = RegelVorm(9, 11, D("10"), False, volgorde=3)
        vorm = replace(procentdeeg(batch="1920"), regels=(*procentdeeg().regels, tweede))
        water2 = RegelIn(11, D("10"), None)
        self.assertEqual(
            wijzigingen_uit_invoer(vorm, invoer(RegelIn(11, D("80"), None), water2), []), []
        )
        uit = wijzigingen_uit_invoer(
            vorm, invoer(RegelIn(11, D("80"), None), RegelIn(11, D("15"), None)), []
        )
        self.assertEqual(uit, [ZetRegel(9, "pct", D("15"))])


class ProductieInvoerTests(SimpleTestCase):
    """R6f: de productievelden en de regels van een subrecept naar wijzigingen."""

    def test_wijzigingen_uit_productie_volgorde_zonder_stuk(self) -> None:
        vorm = procentdeeg(stuk="150")  # 10 stuks, 0 % + 10 % verlies
        alles = ProductieIn(aantal=12, productieverlies=D("2"), batch=D("2000"))
        self.assertEqual(
            wijzigingen_uit_productie(vorm, alles),
            [ZetVerlies(D("2"), D("10")), ZetAantal(12), ZetBatch(D("2000"))],
        )
        # R16e: het stuksgewicht is geen invoer; ProductieIn kent het niet meer.
        self.assertNotIn("stuk", {f.name for f in fields(ProductieIn)})
        self.assertEqual(
            wijzigingen_uit_productie(vorm, ProductieIn(per_batch=True)), [ZetPerBatch(True)]
        )

    def test_batch_komt_na_het_aantal(self) -> None:
        """R16d: het batchgewicht wordt ``ZetBatch``, na een nieuw aantal (dat de batch per stuk
        meeschaalt), zodat de gevraagde batch blijft; gelijk aan de batch = geen wijziging."""
        vorm = procentdeeg(stuk="150")
        self.assertEqual(
            wijzigingen_uit_productie(vorm, ProductieIn(aantal=12, batch=D("2000"))),
            [ZetAantal(12), ZetBatch(D("2000"))],
        )
        self.assertEqual(
            wijzigingen_uit_productie(vorm, ProductieIn(batch=vorm.batch_g)),
            [],
        )
        self.assertEqual(
            wijzigingen_uit_productie(vorm, ProductieIn(per_batch=True, batch=D("900"))),
            [ZetPerBatch(True), ZetBatch(D("900"))],
        )

    def test_wijzigingen_uit_kindregels_laat_koppels_staan(self) -> None:
        vorm = met_desem()
        uit = wijzigingen_uit_kindregels(vorm, invoer(RegelIn(11, D("70"), None)))
        self.assertEqual(uit, [ZetRegel(WATER, "pct", D("70"))])

    def test_standaardbatch(self) -> None:
        # 10 x 150 / 0,90 = 1666,67.
        self.assertEqual(standaardbatch(procentdeeg(stuk="150")), D("1666.67"))
        self.assertIsNone(standaardbatch(procentdeeg()))


class SchrijfVormTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        maak = Ingredient.objects.create
        self.bloem = maak(tenant=self.tenant, name="Bloem")
        self.water = maak(tenant=self.tenant, name="Water")
        self.recept = Recipe.objects.create(
            tenant=self.tenant, name="Wit", rekenwijze="pct", batch_g=1600, default_quantity=1
        )
        RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=self.bloem, percentage=100, is_flour=True
        )
        self.water_rij = RecipeIngredient.objects.create(
            recipe=self.recept, ingredient=self.water, percentage=60, display_order=1
        )
        self.recept.refresh_from_db()

    def _schrijft(self) -> list[str]:
        return [
            q["sql"]
            for q in self.queries.captured_queries
            if q["sql"].split()[0] in ("UPDATE", "INSERT", "DELETE")
        ]

    def test_dezelfde_vorm_schrijft_niets(self) -> None:
        vorm = vorm_van(self.recept)
        voor = self.recept.updated_at
        with CaptureQueriesContext(connection) as self.queries:
            verschil = schrijf_vorm(self.recept, vorm)
        self.assertEqual(self._schrijft(), [])
        self.assertFalse(verschil.iets)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.updated_at, voor)

    def test_een_gewijzigd_getal_een_rij_en_procentregel_zonder_gram(self) -> None:
        uit = pas_toe(vorm_van(self.recept), ZetRegel(self.water_rij.pk, "gram", D("700")))
        assert isinstance(uit, Vorm)
        schrijf_vorm(self.recept, uit)
        self.water_rij.refresh_from_db()
        self.recept.refresh_from_db()
        self.assertEqual((self.water_rij.percentage, self.water_rij.amount_grams), (D("70"), None))
        self.assertEqual(self.recept.batch_g, D("1700"))

    def test_alleen_recept_raakt_geen_regel(self) -> None:
        uit = pas_toe(vorm_van(self.recept), ZetRegel(self.water_rij.pk, "gram", D("700")))
        assert isinstance(uit, Vorm)
        schrijf_vorm(self.recept, uit, alleen_recept=True)
        self.water_rij.refresh_from_db()
        self.recept.refresh_from_db()
        self.assertEqual(self.water_rij.percentage, D("60"))
        self.assertEqual(self.recept.batch_g, D("1700"))

    def test_ouder_en_kind_in_een_aanroep(self) -> None:
        kind = Recipe.objects.create(
            tenant=self.tenant, name="Vulling", rekenwijze="gram", batch_g=400
        )
        suiker = RecipeIngredient.objects.create(
            recipe=kind, ingredient=self.water, amount_grams=400
        )
        RecipeComposition.objects.create(
            parent_recipe=self.recept, child_recipe=kind, rekenwijze="pct", percentage=20
        )
        Recipe.objects.filter(pk=self.recept.pk).update(batch_g=1800)
        self.recept.refresh_from_db()
        vorm = vorm_van(self.recept, met_kinderen=True)
        uit = pas_toe(vorm, ZetKindregel(kind.pk, suiker.pk, "gram", D("300")))
        assert isinstance(uit, Vorm)
        schrijf_vorm(self.recept, uit)
        suiker.refresh_from_db()
        koppel = RecipeComposition.objects.get(parent_recipe=self.recept)
        self.assertEqual((suiker.amount_grams, koppel.percentage), (D("600"), D("30")))
        self.assertEqual(koppel.rekenwijze, "pct")

    def test_andere_bakkerij_weigert_en_schrijft_niets(self) -> None:
        vreemd = Ingredient.objects.create(tenant=self.other_tenant, name="Vreemd")
        vorm = vorm_van(self.recept)
        slecht = replace(
            vorm,
            batch_g=D("2000"),
            regels=(*vorm.regels, RegelVorm(("nieuw", 1), vreemd.pk, D("5"), False)),
        )
        with self.assertRaises(ValidationError):
            schrijf_vorm(self.recept, slecht)
        self.recept.refresh_from_db()
        self.assertEqual(self.recept.batch_g, D("1600"))
        ander = Recipe.objects.create(tenant=self.other_tenant, name="Ander")
        with self.assertRaises(ValidationError):
            schrijf_vorm(ander, vorm)
