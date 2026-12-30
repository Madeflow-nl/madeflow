"""Een nieuw, leeg subrecept via de API (bakkersproef hertest 10 dec 2026, rood 1-3).

Een gewicht op het koppel van een leeg subrecept landde in de rest: in een variant werd het
basisdeeg 2374 -> 2734 g, in een nieuw recept schaalden de getypte grammen op (bloem 1000 -> 1072).
Een leeg subrecept weegt 0 g; zijn koppel volgt de regels die erin komen (besluit 2a, 10 dec).
Weekwater op een nieuwe regel in zo'n subrecept gaf 400 en Opslaan werd grijs.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.tests.test_services_pas_toe_koppelen import _Deeg

D = Decimal
_Body = dict[str, Any]


def _w(veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any) -> _Body:
    return {"veld": veld, "sleutel": str(sleutel), "waarde": waarde, "eenheid": eenheid, **extra}


def _grammen(blad: _Body) -> dict[str, list[tuple[str, float]]]:
    return {k: [(r["naam"], r["gram"]) for r in v] for k, v in blad["regels"].items()}


class _LeegBasis(_Deeg):
    def _leeg(self, naam: str) -> Recipe:
        from recipes.services.recipe_create import create_recipe

        return create_recipe(tenant=self.tenant, name=naam, ingredients=[])

    def _post(self, pad: str, body: _Body) -> Any:
        return self.client.post(pad, json.dumps(body, default=str), content_type="application/json")

    def _voorbeeld(self, recept: Recipe, getypt: list[_Body]) -> Any:
        r = self._post(
            f"/recipes/api/recipes/{recept.pk}/rekenblad/voorbeeld/", {"wijzigingen": getypt}
        )
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    def _opslaan(self, recept: Recipe, getypt: list[_Body]) -> Any:
        recept.refresh_from_db()
        body = {"wijzigingen": getypt, "loaded_updated_at": recept.updated_at.isoformat()}
        return self._post(f"/recipes/api/recipes/{recept.pk}/opslaan/", body)

    def _blad(self, recept: Recipe) -> Any:
        return self.client.get(f"/recipes/api/recipes/{recept.pk}/rekenblad/").json()


class LeegSubreceptApiTests(_LeegBasis):
    def test_gewicht_op_een_leeg_subrecept_laat_de_rest_staan(self) -> None:
        """Rood 2 (variant) en hetzelfde in een gewoon recept."""
        from recipes.services.variant_maken import maak_variant

        variant = maak_variant(self.wit, self.tenant)
        for recept in (variant, self.krent):
            with self.subTest(recept=recept.name):
                kind = self._leeg(f"Week {recept.pk}")
                voor = self._blad(recept)
                getypt = [_w("nieuw_koppel", "nieuw-1", "360", "g", kind=kind.pk)]
                na = self._voorbeeld(recept, getypt)
                self.assertEqual(_grammen(na)[f"0/{recept.pk}"], _grammen(voor)[f"0/{recept.pk}"])
                self.assertEqual(
                    {k: v for k, v in na["koppels"].items() if k != str(kind.pk)},
                    voor["koppels"],
                )
                self.assertFalse(na["koppels"].get(str(kind.pk)))
                # Opnieuw typen op hetzelfde (nog lege) koppel: ook niets.
                getypt.append(_w("nieuw_koppel", "nieuw-1", "400", "g", kind=kind.pk))
                self.assertEqual(self._voorbeeld(recept, getypt)["koppels"], na["koppels"])

    def test_daarna_regels_typen_het_koppel_volgt_de_regels(self) -> None:
        from recipes.services.variant_maken import maak_variant

        variant = maak_variant(self.wit, self.tenant)
        kind = self._leeg("Rozijnenweek")
        getypt = [
            _w("nieuw_koppel", "nieuw-1", "360", "g", kind=kind.pk),
            _w("nieuwe_kindregel", "nieuw-2", "300", "g", kind=kind.pk, ingredient=self.rozijn.pk),
        ]
        na = self._voorbeeld(variant, getypt)
        self.assertAlmostEqual(na["koppels"][str(kind.pk)], 300.0, places=1)
        basis = str(self.wit.pk)
        self.assertEqual(na["koppels"][basis], self._blad(variant)["koppels"][basis])

    def test_weekwater_op_een_nieuwe_regel_in_een_nieuw_subrecept(self) -> None:
        """Rood 3: ``weekwater`` op ``nieuw-3`` met ``kind`` gaf 400 en Opslaan werd grijs."""
        from recipes.services.variant_maken import maak_variant

        variant = maak_variant(self.wit, self.tenant)
        kind = self._leeg("Rozijnenweek")
        getypt = [
            _w("nieuw_koppel", "nieuw-1", "360", "g", kind=kind.pk),
            _w("nieuwe_kindregel", "nieuw-2", "300", "g", kind=kind.pk, ingredient=self.rozijn.pk),
            _w("nieuwe_kindregel", "nieuw-3", "60", "g", kind=kind.pk, ingredient=self.water.pk),
            _w("weekwater", "nieuw-3", 1, kind=kind.pk),
        ]
        self._voorbeeld(variant, getypt)
        r = self._opslaan(variant, getypt)
        self.assertEqual(r.status_code, 200, r.content)
        water = RecipeIngredient.objects.get(recipe=kind, ingredient=self.water)
        self.assertTrue(water.is_weekwater)
        koppel = RecipeComposition.objects.get(parent_recipe=variant, child_recipe=kind)
        self.assertIsNotNone(koppel.percentage or koppel.amount_grams)


class NieuwReceptLeegSubreceptApiTests(_LeegBasis):
    """Rood 1: in een nieuw recept (vóór de eerste opslag) gaf een regel in een nieuw subrecept
    400, en zolang dat subrecept 0 g woog schaalden de getypte grammen op (bloem 1000 -> 1072)."""

    def setUp(self) -> None:
        super().setUp()
        from recipes.models import Ingredient

        self.zout = Ingredient.objects.create(tenant=self.tenant, name="V-zout")
        self.desem = self._leeg("Speltdesem")

    def _lijst(self, *extra: _Body) -> list[_Body]:
        return [
            _w("nieuwe_regel", "nieuw-1", "1000", "g", ingredient=self.bloem.pk),
            _w("nieuwe_regel", "nieuw-2", "650", "g", ingredient=self.water.pk),
            _w("nieuwe_regel", "nieuw-3", "20", "g", ingredient=self.zout.pk),
            _w("nieuw_koppel", "nieuw-4", "120", "g", kind=self.desem.pk),
            *extra,
        ]

    def _nieuw_voorbeeld(self, getypt: list[_Body]) -> Any:
        r = self._post("/recipes/api/recipes/rekenblad/voorbeeld/", {"wijzigingen": getypt})
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()

    @staticmethod
    def _eigen(blad: _Body) -> list[tuple[str, float]]:
        ouder = next(k for k in blad["regels"] if k.startswith("0/"))
        return [(r["naam"], r["gram"]) for r in blad["regels"][ouder]]

    def test_leeg_subrecept_schaalt_de_getypte_grammen_niet_op(self) -> None:
        blad = self._nieuw_voorbeeld(self._lijst())
        self.assertEqual(
            self._eigen(blad), [("V-bloem", 1000.0), ("V-water", 650.0), ("V-zout", 20.0)]
        )

    def test_regel_in_een_nieuw_subrecept_voorbeeld_en_aanmaken(self) -> None:
        getypt = self._lijst(
            _w(
                "nieuwe_kindregel",
                "nieuw-5",
                "200",
                "g",
                kind=self.desem.pk,
                ingredient=self.bloem.pk,
            ),
            _w(
                "nieuwe_kindregel",
                "nieuw-6",
                "60",
                "g",
                kind=self.desem.pk,
                ingredient=self.water.pk,
            ),
            _w("weekwater", "nieuw-6", 1, kind=self.desem.pk),
        )
        blad = self._nieuw_voorbeeld(getypt)
        self.assertEqual(
            self._eigen(blad), [("V-bloem", 1000.0), ("V-water", 650.0), ("V-zout", 20.0)]
        )
        kind = next(v for k, v in blad["regels"].items() if k.endswith(f"/{self.desem.pk}"))
        self.assertEqual(
            [(r["naam"], r["gram"]) for r in kind], [("V-bloem", 200.0), ("V-water", 60.0)]
        )
        # Het voorbeeld schreef niets.
        self.assertFalse(RecipeIngredient.objects.filter(recipe=self.desem).exists())

        r = self._post(
            "/recipes/api/recipes/create/", {"wijzigingen": getypt, "kop": {"naam": "Speltbrood"}}
        )
        self.assertEqual(r.status_code, 201, r.content)
        recept = Recipe.objects.get(pk=r.json()["id"])
        self.assertEqual(self._eigen(self._blad(recept)), self._eigen(blad))
        regels = RecipeIngredient.objects.filter(recipe=self.desem).order_by("display_order")
        self.assertEqual(
            [(x.ingredient_id, x.amount_grams, x.is_weekwater) for x in regels],
            [(self.bloem.pk, D("200"), False), (self.water.pk, D("60"), True)],
        )
        koppel = RecipeComposition.objects.get(parent_recipe=recept, child_recipe=self.desem)
        self.assertAlmostEqual(self._blad(recept)["koppels"][str(self.desem.pk)], 260.0, places=1)
        self.assertIsNotNone(koppel.percentage or koppel.amount_grams)

    def test_kindregel_op_een_subrecept_dat_niet_in_de_lijst_hangt_weigert(self) -> None:
        ander = self._leeg("Ander")
        getypt = self._lijst(
            _w("nieuwe_kindregel", "nieuw-5", "200", "g", kind=ander.pk, ingredient=self.bloem.pk)
        )
        r = self._post("/recipes/api/recipes/rekenblad/voorbeeld/", {"wijzigingen": getypt})
        self.assertEqual(r.status_code, 400, r.content)


class ProefOpLeegReceptPerBatchTests(_LeegBasis):
    """Rood 4: in een proef op een leeg recept eerst "per batch" kiezen blokkeerde elke volgende
    berekening, ook na de batch invullen (``per_batch`` stond vóór ``batch`` in de lijst)."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.recept = self._leeg("Speltdesem")

    def _proef(self) -> int:
        from django.urls import reverse

        r = self._post(reverse("recipes:api_proef_maken", args=[self.recept.pk]), {"naam": "x"})
        self.assertEqual(r.status_code, 200, r.content)
        return int(r.json()["id"])

    def test_per_batch_voor_de_batch_en_de_regels(self) -> None:
        versie = self._proef()
        getypt = [
            _w("per_batch", "", 1),
            _w("nieuwe_regel", "nieuw-1", "1000", "g", ingredient=self.bloem.pk),
            _w("nieuwe_regel", "nieuw-2", "1000", "g", ingredient=self.water.pk),
            _w("batch", "", "2.2", "kg"),
        ]
        for lijst in (getypt, getypt[:3]):
            with self.subTest(n=len(lijst)):
                r = self._post(
                    f"/recipes/api/recipes/{self.recept.pk}/rekenblad/voorbeeld/",
                    {"versie": versie, "wijzigingen": lijst},
                )
                self.assertEqual(r.status_code, 200, r.content)
        # Alleen per batch, zonder regels of batch: nog steeds de melding.
        r = self._post(
            f"/recipes/api/recipes/{self.recept.pk}/rekenblad/voorbeeld/",
            {"versie": versie, "wijzigingen": getypt[:1]},
        )
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("batch", r.json()["error"])


class VerseVariantBatchTests(_LeegBasis):
    """Rood 5 (server): het scherm stuurt het getypte totaal van het hoofddeeg van een verse
    variant (alleen het basisdeeg) als ``batch``; het basisdeeg wordt dat gewicht."""

    def test_batch_op_een_verse_variant(self) -> None:
        from recipes.services.variant_maken import maak_variant

        variant = maak_variant(self.wit, self.tenant)
        na = self._voorbeeld(variant, [_w("batch", "", "2", "kg")])
        self.assertAlmostEqual(na["koppels"][str(self.wit.pk)], 2000.0, places=1)
        r = self._opslaan(variant, [_w("batch", "", "2", "kg")])
        self.assertEqual(r.status_code, 200, r.content)
        self.assertAlmostEqual(self._blad(variant)["koppels"][str(self.wit.pk)], 2000.0, places=1)
