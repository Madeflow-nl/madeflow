"""Stuks per batch en gewicht per stuk gaan mee met de receptversie (PLAN_RECEPT_STUK_OF_BATCH, B+C).

Besluit productowner 6 dec 2026: "dit hoort bij de logica van het versiebeheer, en instellen wanneer
het ingaat". De snapshot draagt per gekoppeld product de twee getallen; herstellen (in gebruik
nemen) zet ze terug, een oude snapshot zonder de sleutel laat de producten staan.
"""

from __future__ import annotations

import copy
from datetime import timedelta
from decimal import Decimal
from typing import Any, cast

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import FrozenTimeMixin
from products.models import Product
from recipes.models import Recipe, RecipeIngredient
from recipes.models_versie import RecipeVersionStatus
from recipes.services.productgewicht import kies_bij_per_batch, kies_hele_batches
from recipes.services.recept_versie import (
    bouw_snapshot,
    controleer_rondgang,
    gepland_botst_met_live,
    herstel_snapshot,
    huidige_versie,
    leg_live_vast,
    vergelijk_snapshots,
    zelfde_stand,
)
from recipes.services.recipe_create import IngredientInput
from recipes.tests.test_services_recept_versie import VersieBasis


class VersieProductenBasis(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.koek = self._product("V-koek", stuks=42, gewicht=143)
        self.half = Product.objects.create(
            tenant=self.tenant,
            name="V-koek half",
            sku="VP-half",
            vat_category=self.vat_laag,
            parent=self.koek,
            weight_grams=70,
        )

    def _product(
        self, naam: str, *, stuks: int | None = None, gewicht: int | None = None
    ) -> Product:
        product = Product.objects.create(
            tenant=self.tenant,
            name=naam,
            sku=f"VP-{naam}",
            vat_category=self.vat_laag,
            recipe=self.brood,
            stuks_per_batch=stuks,
            weight_grams=gewicht,
        )
        kies_hele_batches(product)  # zoals koppelen (R14a)
        return product

    def _zonder_producten(self, snapshot: dict[str, Any]) -> dict[str, Any]:
        oud = copy.deepcopy(snapshot)
        oud.pop("producten")
        return oud


class SnapshotProductenTests(VersieProductenBasis):
    def test_snapshot_bevat_producten_en_varianten(self) -> None:
        rijen = bouw_snapshot(self.brood)["producten"]
        self.assertEqual(
            rijen,
            [
                {
                    "product_id": self.koek.pk,
                    "naam": "V-koek",
                    "stuks_per_batch": 42,
                    "weight_grams": 143,
                    "hele_batches": False,  # recept per stuk
                },
                {
                    "product_id": self.half.pk,
                    "naam": "V-koek half",
                    "stuks_per_batch": None,
                    "weight_grams": 70,
                    "hele_batches": False,
                },
            ],
        )

    def test_producten_snapshot_is_de_live_stand_van_de_gekoppelde_producten(self) -> None:
        from recipes.services.recept_versie import producten_snapshot

        self.assertEqual(
            [
                (p["product_id"], p["stuks_per_batch"], p["weight_grams"])
                for p in producten_snapshot(self.brood)
            ],
            [(self.koek.pk, 42, 143), (self.half.pk, None, 70)],
        )

    def test_vergelijk_noemt_de_productwijziging(self) -> None:
        oud = bouw_snapshot(self.brood)
        nieuw = copy.deepcopy(oud)
        nieuw["producten"][0]["stuks_per_batch"] = 40
        nieuw["producten"][1]["weight_grams"] = 75
        verschillen = [v for v in vergelijk_snapshots(oud, nieuw) if v["soort"] == "product"]
        self.assertEqual(
            [(v["naam"], v["veld"], v["oud"], v["nieuw"], v["eenheid"]) for v in verschillen],
            [
                ("V-koek", "stuks_per_batch", 42, 40, ""),
                ("V-koek half", "weight_grams", 70, 75, "g"),
            ],
        )
        self.assertFalse(zelfde_stand(oud, nieuw))

    def test_oude_snapshot_of_nieuw_gekoppeld_product_is_geen_wijziging(self) -> None:
        live = bouw_snapshot(self.brood)
        self.assertEqual(vergelijk_snapshots(self._zonder_producten(live), live), [])
        self.assertTrue(zelfde_stand(self._zonder_producten(live), live))
        extra = self._product("V-koek groot", stuks=10, gewicht=600)
        self.assertTrue(zelfde_stand(live, bouw_snapshot(self.brood)))
        self.assertEqual(extra.stuks_per_batch, 10)


class HerstelProductenTests(VersieProductenBasis):
    def test_herstel_zet_de_productgetallen_terug(self) -> None:
        snapshot = bouw_snapshot(self.brood)
        Product.objects.filter(pk=self.koek.pk).update(stuks_per_batch=40, weight_grams=150)
        Product.objects.filter(pk=self.half.pk).update(weight_grams=80)
        herstel_snapshot(self.brood, snapshot, actor=self.user)
        self.koek.refresh_from_db()
        self.half.refresh_from_db()
        self.assertEqual((self.koek.stuks_per_batch, self.koek.weight_grams), (42, 143))
        self.assertEqual(self.half.weight_grams, 70)
        log = ActivityLog.objects.filter(
            action="product_uit_receptversie", target_id=self.koek.pk
        ).get()
        self.assertEqual(log.changes["stuks_per_batch"], [40, 42])

    def test_oude_snapshot_laat_de_producten_staan(self) -> None:
        snapshot = self._zonder_producten(bouw_snapshot(self.brood))
        Product.objects.filter(pk=self.koek.pk).update(stuks_per_batch=40, weight_grams=150)
        herstel_snapshot(self.brood, snapshot)
        self.koek.refresh_from_db()
        self.assertEqual((self.koek.stuks_per_batch, self.koek.weight_grams), (40, 150))

    def test_losgekoppeld_product_blijft_onaangeroerd(self) -> None:
        snapshot = bouw_snapshot(self.brood)
        ander = Recipe.objects.create(tenant=self.tenant, name="V-ander")
        Product.objects.filter(pk=self.koek.pk).update(recipe=ander, weight_grams=500)
        herstel_snapshot(self.brood, snapshot)
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.weight_grams, 500)

    def test_rondgang_blijft_schoon_met_producten(self) -> None:
        self.assertEqual(controleer_rondgang(self.tenant, [self.brood.pk]), {})
        self.koek.refresh_from_db()
        self.assertEqual((self.koek.stuks_per_batch, self.koek.weight_grams), (42, 143))


class LiveEnGeplandProductenTests(FrozenTimeMixin, VersieProductenBasis):
    def test_oude_versie_in_gebruik_krijgt_de_productgetallen_zonder_nieuwe_versie(self) -> None:
        v1 = leg_live_vast(self.brood)
        v1.snapshot = self._zonder_producten(v1.snapshot)
        v1.save(update_fields=["snapshot"])
        self.assertEqual(leg_live_vast(self.brood).pk, v1.pk)
        v1.refresh_from_db()
        self.assertEqual(v1.snapshot["producten"][0]["stuks_per_batch"], 42)
        self.assertEqual(self.brood.versions.count(), 1)

    def test_productwijziging_buiten_de_versie_is_een_nieuwe_stand(self) -> None:
        v1 = leg_live_vast(self.brood)
        Product.objects.filter(pk=self.koek.pk).update(stuks_per_batch=40)
        v2 = leg_live_vast(self.brood)
        self.assertNotEqual(v1.pk, v2.pk)
        self.assertEqual(
            [(w["veld"], w["oud"], w["nieuw"]) for w in v2.wijzigingen],
            [("stuks_per_batch", 42, 40)],
        )

    def test_productwijziging_na_het_plannen_is_een_botsing(self) -> None:
        from recipes.services.recept_in_gebruik import neem_in_gebruik
        from recipes.services.recept_proef import maak_proef

        proef = maak_proef(self.brood, "minder stuks")
        snapshot = copy.deepcopy(proef.snapshot)
        snapshot["producten"][0]["stuks_per_batch"] = 40
        proef.snapshot = snapshot
        proef.save(update_fields=["snapshot"])
        neem_in_gebruik(proef, timezone.localdate() + timedelta(days=2))
        proef.refresh_from_db()
        self.assertEqual(proef.status, RecipeVersionStatus.GEPLAND)
        self.assertFalse(gepland_botst_met_live(proef))
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.stuks_per_batch, 42)  # gepland raakt live nog niet
        Product.objects.filter(pk=self.koek.pk).update(weight_grams=150)
        self.assertTrue(gepland_botst_met_live(proef))

    def test_in_gebruik_nemen_zet_de_productgetallen_live(self) -> None:
        from recipes.services.recept_in_gebruik import neem_in_gebruik
        from recipes.services.recept_proef import maak_proef

        proef = maak_proef(self.brood, "minder stuks")
        snapshot = copy.deepcopy(proef.snapshot)
        snapshot["producten"][0]["stuks_per_batch"] = 40
        proef.snapshot = snapshot
        proef.save(update_fields=["snapshot"])
        neem_in_gebruik(proef)
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.stuks_per_batch, 40)
        self.assertEqual(huidige_versie(self.brood).pk, proef.pk)


class ProefProductenTests(FrozenTimeMixin, VersieProductenBasis):
    """Stap 2: de proef neemt de getypte getallen mee; live pas bij in gebruik nemen."""

    def _structuur(self) -> dict[str, Any]:
        from recipes.tests.test_services_rekenblad_proef import ProefBasis

        return dict(ProefBasis._structuur(cast(Any, self), "70"))

    def _rij(self, blad: dict[str, Any], product: Product) -> dict[str, Any]:
        return next(r for r in blad["producten"] if r["id"] == product.pk)

    def test_gewicht_per_stuk_in_proef_en_pas_live_bij_in_gebruik_nemen(self) -> None:
        from recipes.services.recept_in_gebruik import neem_in_gebruik
        from recipes.services.recept_proef import bewaar_proef, maak_proef
        from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie, voorbeeld_proef

        proef = maak_proef(self.brood, "zwaardere helft")
        producten = [{"product_id": self.half.pk, "weight_grams": 75}]
        blad = voorbeeld_proef(proef, self._structuur(), {}, producten)
        self.assertEqual(self._rij(blad, self.half)["gewicht"], 75.0)
        bewaar_proef(proef, self._structuur(), {}, producten=producten)
        proef.refresh_from_db()
        self.half.refresh_from_db()
        self.assertEqual(self.half.weight_grams, 70)  # live onaangeroerd
        self.assertEqual(self._rij(rekenblad_van_versie(proef), self.half)["gewicht"], 75.0)
        self.assertIn(
            ("V-koek half", "weight_grams", 70, 75),
            [(w["naam"], w["veld"], w["oud"], w["nieuw"]) for w in proef.wijzigingen],
        )
        neem_in_gebruik(proef)
        self.half.refresh_from_db()
        self.assertEqual(self.half.weight_grams, 75)

    def test_stuks_per_batch_in_proef_met_ingangsdatum(self) -> None:
        from recipes.services.recept_in_gebruik import activeer_geplande, neem_in_gebruik
        from recipes.services.recept_proef import bewaar_proef, maak_proef

        Recipe.objects.filter(pk=self.brood.pk).update(batch_invoer=True)
        proef = maak_proef(self.brood, "minder stuks")
        bewaar_proef(
            proef,
            self._structuur(),
            {},
            producten=[{"product_id": self.koek.pk, "stuks_per_batch": 40}],
        )
        proef.refresh_from_db()
        rij = next(p for p in proef.snapshot["producten"] if p["product_id"] == self.koek.pk)
        self.assertEqual(rij["stuks_per_batch"], 40)
        morgen = timezone.localdate() + timedelta(days=1)
        neem_in_gebruik(proef, morgen)
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.stuks_per_batch, 42)
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        uitkomst = activeer_geplande(vandaag=morgen)
        self.assertEqual(
            (uitkomst["in_gebruik"], uitkomst["botsing"], uitkomst["mislukt"]), (1, [], [])
        )
        self.koek.refresh_from_db()
        self.assertEqual(self.koek.stuks_per_batch, 40)

    def test_vreemd_product_of_stuks_bij_per_stuk_weigert(self) -> None:
        from django.core.exceptions import ValidationError

        from recipes.services.recept_proef import bewaar_proef, maak_proef

        proef = maak_proef(self.brood, "fout")
        ander = Product.objects.create(
            tenant=self.tenant, name="V-los", sku="VP-los", vat_category=self.vat_laag
        )
        with self.assertRaises(ValidationError):
            bewaar_proef(
                proef,
                self._structuur(),
                {},
                producten=[{"product_id": ander.pk, "weight_grams": 5}],
            )
        with self.assertRaises(ValidationError):
            bewaar_proef(
                proef,
                self._structuur(),
                {},
                producten=[{"product_id": self.koek.pk, "stuks_per_batch": 40}],
            )
        # Een vak van de andere stand met het getal dat er al staat, is geen wijziging.
        bewaar_proef(
            proef,
            self._structuur(),
            {},
            producten=[{"product_id": self.koek.pk, "stuks_per_batch": 42}],
        )


class ZetProductenInProefTests(VersieProductenBasis):
    """``zet_producten_in_proef``: alleen een gewijzigd getal, fout als ValidationError."""

    def test_zet_alleen_wat_anders_is(self) -> None:
        from recipes.services.productgewicht import zet_producten_in_proef

        zet_producten_in_proef(
            self.brood,
            [
                {"product_id": self.koek.pk, "stuks_per_batch": 42, "weight_grams": 150},
                {"product_id": self.half.pk, "weight_grams": 70},
            ],
        )
        self.koek.refresh_from_db()
        self.half.refresh_from_db()
        self.assertEqual((self.koek.stuks_per_batch, self.koek.weight_grams), (42, 150))
        self.assertEqual(self.half.weight_grams, 70)

    def test_fout_wordt_validationerror(self) -> None:
        from django.core.exceptions import ValidationError

        from recipes.services.productgewicht import zet_producten_in_proef

        with self.assertRaises(ValidationError):
            zet_producten_in_proef(self.brood, [{"product_id": self.koek.pk, "weight_grams": 0}])


class SchermProductenTests(VersieProductenBasis):
    """Stap 3: wat het scherm nodig heeft (was-tekst en het venster In gebruik nemen)."""

    def _proef_met_stuks(self, stuks: int) -> Any:
        from recipes.services.recept_proef import maak_proef

        proef = maak_proef(self.brood, "minder stuks")
        snapshot = copy.deepcopy(proef.snapshot)
        snapshot["producten"][0]["stuks_per_batch"] = stuks
        proef.snapshot = snapshot
        proef.save(update_fields=["snapshot"])
        return proef

    def test_gevolgen_noemen_de_productwijziging(self) -> None:
        from recipes.services.recept_in_gebruik import gevolgen_van

        g = gevolgen_van(self._proef_met_stuks(40))
        self.assertEqual(
            [(w["product_id"], w["veld"], w["oud"], w["nieuw"]) for w in g["producten"]],
            [(self.koek.pk, "stuks_per_batch", 42, 40)],
        )

    def test_rekenblad_van_proef_kent_de_versie_in_gebruik(self) -> None:
        from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie

        proef = self._proef_met_stuks(40)
        rij = next(r for r in rekenblad_van_versie(proef)["producten"] if r["id"] == self.koek.pk)
        self.assertEqual(
            rij["in_gebruik"], {"nummer": 1, "stuks_per_batch": 42, "weight_grams": 143}
        )

    def test_versie_in_gebruik_zelf_krijgt_geen_was(self) -> None:
        from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie

        v1 = leg_live_vast(self.brood)
        rijen = rekenblad_van_versie(v1)["producten"]
        self.assertFalse(any("in_gebruik" in r for r in rijen))

    def test_productverschillen_en_met_in_gebruik_los(self) -> None:
        from recipes.services.recept_versie import productverschillen
        from recipes.services.rekenblad_voorbeeld import met_in_gebruik

        proef = self._proef_met_stuks(40)
        v1 = huidige_versie(self.brood)
        verschillen = productverschillen(v1.snapshot, proef.snapshot)
        self.assertEqual([(w["product_id"], w["nieuw"]) for w in verschillen], [(self.koek.pk, 40)])
        blad = met_in_gebruik({"producten": [{"id": self.koek.pk}, {"id": 0}]}, proef)
        self.assertEqual(blad["producten"][0]["in_gebruik"]["stuks_per_batch"], 42)
        self.assertNotIn("in_gebruik", blad["producten"][1])


class NieuwGekoppeldProductTests(VersieProductenBasis):
    def test_nieuw_gekoppeld_product_komt_in_de_versie_in_gebruik(self) -> None:
        v1 = leg_live_vast(self.brood)
        extra = self._product("V-koek groot", stuks=10, gewicht=600)
        self.assertEqual(leg_live_vast(self.brood).pk, v1.pk)
        v1.refresh_from_db()
        self.assertIn(extra.pk, [p["product_id"] for p in v1.snapshot["producten"]])


class GewichtBlijftBijActiverenTests(FrozenTimeMixin, VersieBasis):
    """Koude blik 6 dec 2026, middel 3: activeren verandert geen productgewicht ongezien.

    Eén product zonder eigen aantal onder een recept per batch: 800 g op het product, 412,09 g
    afgeleid op het recept. Dat verschil bestond al; activeren, Zet terug en de nachtrun
    trekken het niet gelijk.
    """

    def setUp(self) -> None:
        super().setUp()
        # Zoals de proefstructuur hem opslaat: water in procenten, zonder gram. Dan is het deeg
        # 3800 g bloem + 939 g desem = 4739 g; / 1,15 verlies / 10 stuks = 412,09 g.
        RecipeIngredient.objects.filter(pk=self.waterregel.pk).update(amount_grams=None)
        Recipe.objects.filter(pk=self.brood.pk).update(
            batch_invoer=True, final_weight="412.09", bake_loss=0
        )
        self.brood.refresh_from_db()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="V-brood heel",
            sku="VP-heel",
            vat_category=self.vat_laag,
            recipe=self.brood,
            weight_grams=800,
        )
        kies_hele_batches(self.product)  # zoals koppelen (R14a): het enige product

    def _structuur(self, bloem: str = "3800", stand: str = "pct") -> dict[str, Any]:
        from recipes.tests.test_services_rekenblad_proef import ProefBasis

        structuur = dict(ProefBasis._structuur(cast(Any, self), "70"))
        regels = list(structuur["ingredient_inputs"])
        regels[0] = IngredientInput("V-bloem", Decimal("100"), Decimal(bloem), stand, True)
        structuur["ingredient_inputs"] = regels
        return structuur

    def _gewicht(self) -> int | None:
        self.product.refresh_from_db()
        return self.product.weight_grams

    def test_herstel_van_een_oude_snapshot_laat_het_gewicht_staan(self) -> None:
        oud = bouw_snapshot(self.brood)
        oud.pop("producten")
        herstel_snapshot(self.brood, oud)
        self.assertEqual(self._gewicht(), 800)
        # Ook als de oude snapshot een ander deeg heeft: het product is klantdata. Sinds R6g
        # telt in een procentdeeg het percentage (P1), dus het andere deeg is een ander %.
        oud["regels"][1]["percentage"] = "80.00"
        herstel_snapshot(self.brood, oud)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.recipe_ingredients.get(ingredient=self.water).percentage, 80)
        self.assertEqual(self._gewicht(), 800)
        self.assertFalse(ActivityLog.objects.filter(action="product_gewicht_uit_recept").exists())

    def test_proef_zonder_receptwijziging_in_gebruik_nemen_laat_het_gewicht_staan(self) -> None:
        from recipes.services.recept_in_gebruik import gevolgen_van, neem_in_gebruik
        from recipes.services.recept_proef import bewaar_proef, maak_proef

        proef = maak_proef(self.brood, "zelfde deeg")
        bewaar_proef(proef, self._structuur(), {})
        proef.refresh_from_db()
        rij = next(p for p in proef.snapshot["producten"] if p["product_id"] == self.product.pk)
        self.assertEqual(rij["weight_grams"], 800)
        self.assertEqual(gevolgen_van(proef)["producten"], [])
        neem_in_gebruik(proef)
        self.assertEqual(self._gewicht(), 800)

    def test_oude_versies_zonder_producten_in_gebruik_nemen_laat_het_gewicht_staan(self) -> None:
        from recipes.services.recept_in_gebruik import neem_in_gebruik
        from recipes.services.recept_proef import maak_proef

        proef = maak_proef(self.brood, "van voor 6 dec")
        for versie in (huidige_versie(self.brood), proef):
            snapshot = copy.deepcopy(versie.snapshot)
            snapshot.pop("producten")
            versie.snapshot = snapshot
            versie.save(update_fields=["snapshot"])
        neem_in_gebruik(proef)
        self.assertEqual(self._gewicht(), 800)

    def test_ander_deeg_in_de_proef_laat_het_ingevulde_gewicht_staan_ook_bij_een_oude_versie(
        self,
    ) -> None:
        from recipes.services.recept_in_gebruik import gevolgen_van, neem_in_gebruik
        from recipes.services.recept_proef import bewaar_proef, maak_proef

        proef = maak_proef(self.brood, "natter")
        huidig = huidige_versie(self.brood)
        snapshot = copy.deepcopy(huidig.snapshot)
        snapshot.pop("producten")
        huidig.snapshot = snapshot
        huidig.save(update_fields=["snapshot"])
        bewaar_proef(proef, self._structuur("4000", "gram"), {})
        proef.refresh_from_db()
        self.assertEqual(self._gewicht(), 800)  # live onaangeroerd
        # De bakker typte 4000 g bloem (G1/G3: de batch groeit, R6g). De batch geeft nu 651 g per
        # stuk (7655,40 g x 0,85 / 10), het product heeft 800 g. Besluit productowner 10 dec 2026: niets
        # stil; het venster In gebruik nemen noemt geen gewichtswijziging en het gewicht blijft.
        self.assertEqual(gevolgen_van(proef)["producten"], [])
        neem_in_gebruik(proef)
        self.assertEqual(self._gewicht(), 800)


class GewichtPerStukOnderBatchInProefTests(FrozenTimeMixin, VersieProductenBasis):
    """Koude blik 6 dec 2026, middel 1: het gewicht van een product dat per stuk rekent onder een
    recept per batch wijzig je in de proef; het gaat in met de versie."""

    def setUp(self) -> None:
        super().setUp()
        # Zelfde deeg als de proefstructuur (water in procenten): 4739 g / 1,15 / 10 = 412,09 g.
        RecipeIngredient.objects.filter(pk=self.waterregel.pk).update(amount_grams=None)
        Recipe.objects.filter(pk=self.brood.pk).update(
            batch_invoer=True, final_weight="412.09", bake_loss=0
        )
        self.brood.refresh_from_db()
        kies_bij_per_batch(self.brood)  # per batch gezet (R14a)
        # Kokosmakroon: twee producten zonder eigen aantal naast de koek (42 per batch).
        self.klein = self._product("V-makroon klein", gewicht=20)
        self.groot = self._product("V-makroon groot", gewicht=102)

    def _structuur(self) -> dict[str, Any]:
        from recipes.tests.test_services_rekenblad_proef import ProefBasis

        return dict(ProefBasis._structuur(cast(Any, self), "70"))

    def test_gewicht_van_makroon_en_variant_in_proef_en_live_bij_in_gebruik_nemen(self) -> None:
        from recipes.services.recept_in_gebruik import gevolgen_van, neem_in_gebruik
        from recipes.services.recept_proef import bewaar_proef, maak_proef
        from recipes.services.rekenblad_voorbeeld import voorbeeld_proef

        proef = maak_proef(self.brood, "makroon 22 g")
        producten = [
            {"product_id": self.klein.pk, "weight_grams": 22},
            {"product_id": self.half.pk, "weight_grams": 75},
        ]
        blad = voorbeeld_proef(proef, self._structuur(), {}, producten)
        rij = next(r for r in blad["producten"] if r["id"] == self.klein.pk)
        self.assertEqual((rij["per_stuk"], rij["gewicht"], rij["gebakken"]), (True, 22.0, 22.0))
        bewaar_proef(proef, self._structuur(), {}, producten=producten)
        proef.refresh_from_db()
        for product in (self.klein, self.half, self.groot):
            product.refresh_from_db()
        self.assertEqual((self.klein.weight_grams, self.half.weight_grams), (20, 70))  # live
        self.assertEqual(
            sorted(
                (w["product_id"], w["oud"], w["nieuw"]) for w in gevolgen_van(proef)["producten"]
            ),
            sorted([(self.klein.pk, 20, 22), (self.half.pk, 70, 75)]),
        )
        neem_in_gebruik(proef)
        for product in (self.klein, self.half, self.groot):
            product.refresh_from_db()
        self.assertEqual(
            (self.klein.weight_grams, self.half.weight_grams, self.groot.weight_grams),
            (22, 75, 102),
        )

    def test_product_met_eigen_aantal_weigert_een_getypt_gewicht(self) -> None:
        from django.core.exceptions import ValidationError

        from recipes.services.recept_proef import bewaar_proef, maak_proef

        proef = maak_proef(self.brood, "fout")
        with self.assertRaises(ValidationError):
            bewaar_proef(
                proef,
                self._structuur(),
                {},
                producten=[{"product_id": self.koek.pk, "weight_grams": 150}],
            )
