"""De rekenbladservice: het recept doorgerekend zoals productie (ADR-0027), sinds R5 als
``bereken(recept, Standaardbatch())`` op ``batch_g``."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe
from recipes.services.calc.batch_vullen import vul_batch_g
from recipes.services.calc.bereken import GeenBatch, Standaardbatch, bereken
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.recept_versie_grammen import meet_recept_grammen
from recipes.services.rekenblad import boom_eenduidig, rekenblad
from recipes.tests.harnas.hulp import productie
from recipes.tests.harnas.vormen import bouw_vormen, regels


class RekenbladServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)

    def test_rekenblad_is_bereken_op_batch_g(self) -> None:
        """R5: per regel en per koppel op 0,01 g wat ``bereken(Standaardbatch)`` geeft; de batch
        van het rekenblad is ``batch_g``, ook als die afwijkt van aantal x stuk x verlies."""
        for naam in ("01_pct", "16_genest", "31_variant_pct", "11_voordeeg_gram_hoofd"):
            with self.subTest(vorm=naam):
                recept = self.vormen[naam]
                leg_rekenwijze_vast(recept)
                vul_batch_g(recept)
                Recipe.objects.filter(pk=recept.pk).update(batch_g=Decimal("2345.67"))
                recept.refresh_from_db()
                blad = rekenblad(recept)
                uitkomst = bereken(recept, Standaardbatch())
                for comp in uitkomst.components:
                    sleutel = f"{comp.parent_recipe_id or 0}/{comp.recipe_id}"
                    for regel, ing in zip(blad["regels"][sleutel], comp.ingredients, strict=True):
                        self.assertEqual(regel["regel_id"], ing.regel_id)
                        self.assertAlmostEqual(regel["gram"], float(ing.grams), delta=0.01)
                self.assertAlmostEqual(blad["batch"], 2345.67, delta=0.01)
                for kind, gram in blad["koppels"].items():
                    tak = [
                        i.grams
                        for c in uitkomst.components
                        if c.recipe_id == int(kind) or c.parent_recipe_id == int(kind)
                        for i in c.ingredients
                    ]
                    self.assertAlmostEqual(gram, float(sum(tak)), delta=0.01)
                self.assertTrue(blad["heeft_gewicht"])

    def test_zonder_batch_weigert_bereken_en_toont_het_scherm_geen_grammen(self) -> None:
        """Misbruik: geen ``batch_g`` en geen enkel gewicht: ``bereken`` weigert (nooit stil een
        anker van 1000 g); het rekenblad toont procenten zonder grammen."""
        zonder = self.vormen["55_zonder_stuksgewicht"]
        self.assertIsNone(zonder.batch_g)
        with self.assertRaises(GeenBatch):
            bereken(zonder, Standaardbatch())
        self.assertFalse(rekenblad(zonder)["heeft_gewicht"])

    def test_zonder_stuksgewicht_met_batch_toont_de_batch(self) -> None:
        """Een recept met alleen procenten en geen stuksgewicht, maar met een batch: het scherm
        toont die batch (vóór R5: "geen gewicht")."""
        zonder = self.vormen["55_zonder_stuksgewicht"]
        Recipe.objects.filter(pk=zonder.pk).update(batch_g=Decimal("1500"))
        zonder.refresh_from_db()
        blad = rekenblad(zonder)
        self.assertTrue(blad["heeft_gewicht"])
        self.assertEqual(blad["batch"], 1500.0)

    def test_rekenblad_geeft_per_deeg_de_regels_met_hun_sleutel(self) -> None:
        recept = self.vormen["16_genest"]
        blad = rekenblad(recept)
        self.assertIn(f"0/{recept.pk}", blad["regels"])
        self.assertEqual(len(blad["regels"]), 3)  # recept, voordeeg, desem in het voordeeg
        eigen_ids = set(recept.recipe_ingredients.values_list("pk", flat=True))
        self.assertEqual({r["regel_id"] for r in blad["regels"][f"0/{recept.pk}"]}, eigen_ids)
        self.assertAlmostEqual(blad["batch"], sum(productie(recept).values()), delta=0.05)
        self.assertEqual(blad["uitkomst"]["recipe_name"], recept.name)

    def test_niet_eenduidig_deeg_weegt_meer_af_dan_het_doel(self) -> None:
        blad = rekenblad(self.vormen["13_koppel_leeg_hoofd"])
        self.assertGreater(blad["batch"], blad["doel"] + 100)

    def test_koppelgewicht_is_het_getypte_gewicht(self) -> None:
        """Regel 5: de koppelregel toont het gewicht dat in het hoofdrecept staat (180 g)."""
        recept = self.vormen["11_voordeeg_gram_hoofd"]
        leg_rekenwijze_vast(recept)
        self.assertEqual(list(rekenblad(recept)["koppels"].values()), [180.0])

    def test_takgewicht_telt_elke_diepte(self) -> None:
        """Koude blik ecee1cee7 L2: een koppel weegt zijn hele tak, ook drie niveaus diep."""
        from recipes.services.rekenblad_weergave import takgewicht as _takgewicht

        regels = {
            "1/2": [{"gram": 10.0}],
            "2/3": [{"gram": 5.0}],
            "3/4": [{"gram": 2.5}],
            "1/9": [{"gram": 100.0}],
        }
        self.assertEqual(_takgewicht(regels, 1, 2), 17.5)
        self.assertEqual(_takgewicht(regels, 1, 9), 100.0)

    def test_zonder_enig_gewicht_geen_grammen(self) -> None:
        """Alleen procenten en geen stuksgewicht: geen batch, geen grammen, geen 750 g (regel 7)."""
        blad = rekenblad(self.vormen["55_zonder_stuksgewicht"])
        self.assertFalse(blad["heeft_gewicht"])
        self.assertIsNone(blad["batch"])
        self.assertIsNone(blad["doel"])
        regels = [r for rs in blad["regels"].values() for r in rs]
        self.assertTrue(regels)
        self.assertTrue(all(r["gram"] is None for r in regels))
        self.assertEqual({r["percentage"] for r in regels}, {100.0})

    def test_oude_schrijfweg_houdt_de_batch_bij(self) -> None:
        """Een deeg dat niet eenduidig is, slaat de oude weg op; die zet ``batch_g`` op de
        opgeslagen getallen, zodat het scherm (op ``batch_g``) de getypte gram terug toont. Daarna
        zet de omzetting per vorm het om (R7c, vorm 3: een gramdeeg)."""
        from recipes.tests.harnas.typen import eigen_regels, voorbeeld_en_opslaan, zet_regel

        recept = self.vormen["23_eigen_plus_pctkoppel"]
        leg_rekenwijze_vast(recept)
        self.assertTrue(vul_batch_g(recept))
        voor = recept.batch_g
        regels = eigen_regels(rekenblad(recept), recept)
        index = next(i for i, r in enumerate(regels) if not r["is_flour"] and r["gram"])
        doel = Decimal(str(round(regels[index]["gram"] * 1.1 + 7)))
        voorbeeld_en_opslaan(
            recept, self.tenant, structuur_invoer=zet_regel(recept, index, "gram", doel)
        )
        recept = Recipe.objects.get(pk=recept.pk)
        self.assertEqual(recept.rekenwijze, "gram")  # de oude weg, dan vorm 3
        self.assertNotEqual(recept.batch_g, voor)
        terug = eigen_regels(rekenblad(recept), recept)[index]["gram"]
        self.assertAlmostEqual(terug, float(doel), delta=0.01)

    def test_per_stuk_met_getypte_grammen_houdt_die_grammen(self) -> None:
        """Basque (test, 6 dec 2026): 5250 g getypt, 1 x 525 g. Het rekenblad toont 5250 g, niet
        het ene stuk (regel 1); de versiemeting rekent op dezelfde batch."""
        taart = Recipe.objects.create(
            tenant=self.tenant,
            name="Basque",
            input_mode="gram",
            final_weight=Decimal("525"),
            default_quantity=1,
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )
        regels(taart, self.tenant, [("Roomkaas", None, "4000"), ("Suiker", None, "1250")])
        leg_rekenwijze_vast(taart)
        Recipe.objects.filter(pk=taart.pk).update(batch_g=Decimal("5250"))
        taart.refresh_from_db()
        blad = rekenblad(taart)
        gram = {r["naam"]: r["gram"] for r in blad["regels"][f"0/{taart.pk}"]}
        self.assertEqual(gram, {"Roomkaas": 4000.0, "Suiker": 1250.0})
        self.assertEqual(blad["batch"], 5250.0)
        meting = {r["naam"]: float(r["gram"]) for r in meet_recept_grammen(taart)["regels"]}
        self.assertEqual(meting, {"Roomkaas": 4000.0, "Suiker": 1250.0})

    def test_gramrecept_zonder_stuksgewicht_rekent_op_zijn_getypte_grammen(self) -> None:
        """H1 (Proef als Ruben, 6 dec 2026): een vulling van 1619 + 270 g blijft 1889 g, niet 750 g
        maal verlies; scherm, rekenblad en versiemeting rekenen op dezelfde som."""
        vulling = Recipe.objects.create(
            tenant=self.tenant,
            name="Kaneelvulling",
            input_mode="gram",
            final_weight=None,
            default_quantity=1,
            production_loss=Decimal("10"),
            bake_loss=Decimal("5"),
        )
        regels(vulling, self.tenant, [("Rietsuiker", None, "1619"), ("Kardemom", None, "270")])
        Recipe.objects.filter(pk=vulling.pk).update(batch_g=Decimal("1889"))
        vulling.refresh_from_db()
        uitkomst = bereken(vulling, Standaardbatch())
        self.assertAlmostEqual(float(uitkomst.total_dough_weight), 1889, delta=0.05)
        gram = {r["naam"]: float(r["gram"]) for r in meet_recept_grammen(vulling)["regels"]}
        self.assertAlmostEqual(gram["Rietsuiker"], 1619, delta=0.05)
        self.assertAlmostEqual(gram["Kardemom"], 270, delta=0.05)

    def test_boom_eenduidig(self) -> None:
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)
        verwacht = {
            "01_pct": True,
            "16_genest": True,
            "36_variant_soaker_pct": True,
            "22_zakje": True,
            "11_voordeeg_gram_hoofd": False,  # vast koppel in een procentdeeg
            "13_koppel_leeg_los": False,
            "35_variant_soaker_gram": False,
        }
        for naam, eenduidig in verwacht.items():
            with self.subTest(vorm=naam):
                recept = Recipe.objects.get(pk=self.vormen[naam].pk)
                self.assertEqual(boom_eenduidig(recept), eenduidig)
                self.assertEqual(rekenblad(recept)["eenduidig"], eenduidig)

    def test_een_niet_eenduidig_subrecept_maakt_de_boom_niet_eenduidig(self) -> None:
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)
        genest = Recipe.objects.get(pk=self.vormen["16_genest"].pk)
        self.assertTrue(boom_eenduidig(genest))
        Recipe.objects.filter(tenant=self.tenant, name="K desem gram").update(rekenwijze="")
        self.assertFalse(boom_eenduidig(Recipe.objects.get(pk=genest.pk)))

    def test_rondgang_terugzetten_rekent_een_vast_koppel_niet_om(self) -> None:
        """R6g: herstel is "zet deze vorm" en past geen regels toe (P4); een vast koppel blijft
        vast, dus de rondgang vindt niets (koude blik 5 dec 2026 meldde nog de omrekening)."""
        from recipes.services.recept_versie import controleer_rondgang

        vast = self.vormen["11_voordeeg_gram_hoofd"]
        gewoon = self.vormen["10_voordeeg_pct_hoofd"]
        afwijkingen = controleer_rondgang(self.tenant, [vast.pk, gewoon.pk])
        self.assertEqual(afwijkingen, {})


class RekenbladProcentTests(MadeFlowTestCase):
    """R9a: het scherm neemt elk getal over; het rekenblad geeft per regel gram én procent en per
    koppel in de boom gewicht én procent, ook in een gramdeeg (uit ``bereken``)."""

    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)

    def _regels(self, blad: dict[str, Any], sleutel: str) -> list[dict[str, Any]]:
        regels: list[dict[str, Any]] = blad["regels"][sleutel]
        return regels

    def test_procentdeeg_toont_het_opgeslagen_percentage(self) -> None:
        recept = self.vormen["01_pct"]
        for r in self._regels(rekenblad(recept), f"0/{recept.pk}"):
            self.assertIsNotNone(r["gram"])
            self.assertEqual(r["procent"], r["percentage"])

    def test_gramdeeg_toont_het_deel_van_het_meel(self) -> None:
        recept = self.vormen["03_gram_zonder_pct"]
        regels = self._regels(rekenblad(recept), f"0/{recept.pk}")
        meel = sum(r["gram"] for r in regels if r["is_flour"])
        self.assertGreater(meel, 0)
        for r in regels:
            self.assertAlmostEqual(r["procent"], r["gram"] / meel * 100, places=3)
        self.assertEqual({r["procent"] for r in regels if r["is_flour"]}, {100.0})

    def test_dubbel_ingredient_elk_zijn_eigen_procent(self) -> None:
        """K18: twee regels met hetzelfde ingrediënt houden elk hun eigen gewicht en procent."""
        for naam in ("05_dubbel_pct", "06_dubbel_gram"):
            with self.subTest(naam):
                recept = self.vormen[naam]
                regels = self._regels(rekenblad(recept), f"0/{recept.pk}")
                ids = [r["ingredient_id"] for r in regels]
                dubbel = [r for r in regels if ids.count(r["ingredient_id"]) > 1]
                self.assertEqual(len(dubbel), 2)
                self.assertNotEqual(dubbel[0]["regel_id"], dubbel[1]["regel_id"])
                meel = sum(r["gram"] for r in regels if r["is_flour"])
                for r in dubbel:
                    self.assertAlmostEqual(r["procent"], r["gram"] / meel * 100, delta=0.01)

    def test_elk_koppel_in_de_boom_heeft_gewicht_en_procent(self) -> None:
        """Ook een koppel twee niveaus diep (desem in het voordeeg): het scherm telt niets op."""
        recept = self.vormen["16_genest"]
        blad = rekenblad(recept)
        self.assertEqual(len(blad["koppel_regels"]), 2)
        for sleutel, koppel in blad["koppel_regels"].items():
            ouder, kind = (int(d) for d in sleutel.split("/"))
            tak = sum(
                r["gram"]
                for s, rs in blad["regels"].items()
                if int(s.split("/")[1]) == kind or int(s.split("/")[0]) == kind
                for r in rs
            )
            self.assertAlmostEqual(koppel["gram"], tak, delta=0.02)
            meel = sum(
                r["gram"]
                for s, rs in blad["regels"].items()
                if int(s.split("/")[1]) == ouder
                for r in rs
                if r["is_flour"]
            )
            self.assertAlmostEqual(koppel["procent"], koppel["gram"] / meel * 100, places=3)
        # Het koppel direct onder het recept is hetzelfde getal als ``koppels``.
        for kind, gram in blad["koppels"].items():
            self.assertEqual(blad["koppel_regels"][f"{recept.pk}/{kind}"]["gram"], gram)

    def test_variant_zonder_eigen_meel_rekent_tegen_het_meel_van_het_basisdeeg(self) -> None:
        recept = self.vormen["31_variant_pct"]
        blad = rekenblad(recept)
        basis = [s for s in blad["regels"] if s.startswith(f"{recept.pk}/")]
        self.assertTrue(basis)
        meel = sum(r["gram"] for s in basis for r in blad["regels"][s] if r["is_flour"])
        for r in self._regels(blad, f"0/{recept.pk}"):
            if r["percentage"] is None:
                self.assertAlmostEqual(r["procent"], r["gram"] / meel * 100, places=3)
            else:
                self.assertAlmostEqual(r["procent"], r["percentage"], delta=0.01)

    def test_hydratatie_een_keer_uit_bereken(self) -> None:
        recept = self.vormen["16_genest"]
        uitkomst = bereken(recept, Standaardbatch())
        self.assertEqual(
            str(rekenblad(recept)["uitkomst"]["total_hydration"]), str(uitkomst.total_hydration)
        )

    def test_zonder_gewicht_alleen_het_opgeslagen_procent(self) -> None:
        blad = rekenblad(self.vormen["55_zonder_stuksgewicht"])
        regels = [r for rs in blad["regels"].values() for r in rs]
        self.assertTrue(all(r["procent"] == r["percentage"] for r in regels))

    def test_kop_komt_van_de_server(self) -> None:
        """De kop telt niets zelf: batch, aantal, stuk na bakken, afwegen per stuk en verlies."""
        from recipes.services.calc.verlies import verliesfactor
        from recipes.services.recipe_calc import resolve_recipe_loss

        for naam in ("01_pct", "53_batch_invoer", "16_genest"):
            with self.subTest(naam):
                recept = self.vormen[naam]
                blad = rekenblad(recept)
                kop = blad["kop"]
                factor = float(verliesfactor(*resolve_recipe_loss(recept)))
                self.assertEqual(kop["deeg"], blad["batch"])
                self.assertAlmostEqual(kop["factor"], factor, places=6)
                self.assertAlmostEqual(
                    kop["afwegen"] * kop["aantal"], blad["batch"], delta=0.01 * kop["aantal"]
                )
                self.assertAlmostEqual(
                    kop["stuk"] * factor * kop["aantal"],
                    blad["batch"],
                    delta=0.01 * factor * kop["aantal"],
                )

    def test_zonder_gewicht_geen_kop(self) -> None:
        self.assertIsNone(rekenblad(self.vormen["55_zonder_stuksgewicht"])["kop"])


class DeegAlsSubreceptProcentTests(MadeFlowTestCase):
    """Proef met Ruben's Excel (9 dec 2026, F3; de productowner "1a"): Olijfbrood = Blond + olijven. Het brood
    heeft zelf geen meel; Ruben leest "olijven 25 % van het meel". Het scherm toonde bij de olijven
    geen % en bij het deeg "172 %" (deeg gedeeld door zijn eigen meel). Alleen de weergave: de
    grammen blijven gelijk."""

    def setUp(self) -> None:
        super().setUp()
        from recipes.tests.harnas.vormen import koppel

        self.blond = Recipe.objects.create(tenant=self.tenant, name="Blond", input_mode="gram")
        regels(
            self.blond,
            self.tenant,
            [("Tarwebloem", None, "1000"), ("Water", None, "700"), ("Zout", None, "20")],
        )
        self.brood = Recipe.objects.create(
            tenant=self.tenant, name="Olijfbrood", input_mode="gram", default_quantity=1
        )
        regels(self.brood, self.tenant, [("Olijven", None, "250", False)])
        koppel(self.brood, self.blond, gram="1720", hoofd=True)
        for r in (self.blond, self.brood):
            leg_rekenwijze_vast(r)
            vul_batch_g(r)
            r.refresh_from_db()

    def test_olijven_als_deel_van_het_meel_in_het_deeg_en_geen_procent_bij_het_deeg(self) -> None:
        voor = productie(self.brood)
        blad = rekenblad(self.brood)
        olijven = blad["regels"][f"0/{self.brood.pk}"][0]
        self.assertEqual(olijven["gram"], 250.0)
        self.assertAlmostEqual(olijven["procent"], 25.0, places=3)
        koppel = blad["koppel_regels"][f"{self.brood.pk}/{self.blond.pk}"]
        self.assertAlmostEqual(koppel["gram"], 1720.0, delta=0.02)
        # Het deeg is het meel zelf: geen "% van het meel" (172 % las als een fout).
        self.assertIsNone(koppel["procent"])
        self.assertEqual(productie(self.brood), voor)

    def test_voordeeg_naast_hoofddeeg_houdt_zijn_procent(self) -> None:
        """Liberté-vorm: twee deeg-subrecepten met meel; geen van beide is al het meel."""
        from recipes.tests.harnas.vormen import koppel

        desem = Recipe.objects.create(tenant=self.tenant, name="Desem", input_mode="gram")
        regels(desem, self.tenant, [("Tarwebloem", None, "100"), ("Water", None, "100")])
        koppel(self.brood, desem, gram="200", volgorde=60)
        for r in (desem, self.brood):
            leg_rekenwijze_vast(r)
            vul_batch_g(r)
            r.refresh_from_db()
        blad = rekenblad(self.brood)
        meel = 1100.0
        procent = {k: v["procent"] for k, v in blad["koppel_regels"].items()}
        self.assertAlmostEqual(procent[f"{self.brood.pk}/{desem.pk}"], 200 / meel * 100, places=2)
        self.assertAlmostEqual(
            procent[f"{self.brood.pk}/{self.blond.pk}"], 1720 / meel * 100, places=2
        )
        olijven = blad["regels"][f"0/{self.brood.pk}"][0]
        self.assertAlmostEqual(olijven["procent"], 250 / meel * 100, places=3)
