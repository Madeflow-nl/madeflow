"""Getypte wijzigingen naar de server (COMMIT_R9b1): de service ``recept_getypt``; de serializer
staat in ``test_serializer_wijziging.py``, de endpoints in ``test_recept_getypt_endpoints.py``.

De pariteit met de oude invoer per vorm staat in ``harnas/test_proefset_getypt.py``.
"""

from __future__ import annotations

import importlib
from decimal import Decimal
from typing import Any

from django.apps import apps
from django.core.exceptions import ValidationError

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient, Recipe, RecipeIngredient
from recipes.models_versie import RecipeVersion
from recipes.services.recept_getypt import sla_getypt_op, voorbeeld_getypt, vorm_na_getypt
from recipes.services.rekenblad import rekenblad
from recipes.tests.harnas.hulp import staat
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.typen import eigen_regels

D = Decimal


def _w(
    veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any
) -> dict[str, Any]:
    return {"veld": veld, "sleutel": sleutel, "waarde": waarde, "eenheid": eenheid, **extra}


class _Basis(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_k_vormen(self.tenant)
        importlib.import_module("recipes.migrations.0051_batch_g_vullen").vul(apps, None)
        self.recept = Recipe.objects.get(pk=self.vormen["K18"].pk)
        self.regels = eigen_regels(rekenblad(self.recept), self.recept)
        self.water = [r["regel_id"] for r in self.regels if r["naam"] == "Water"]


class ReceptGetyptServiceTests(_Basis):
    def test_regel_van_een_ander_recept_weigert_en_bewaart_niets(self) -> None:
        vreemd = RecipeIngredient.objects.exclude(recipe=self.recept).first()
        assert vreemd is not None
        voor = staat(self.recept)
        for getypt in (
            [_w("regel", str(vreemd.pk), D(10), "g")],
            [_w("regel", "nieuw-1", D(10), "g")],  # tijdelijke sleutel die niet bestaat
            [_w("koppel", "999999", D(10), "g")],
        ):
            with self.subTest(getypt=getypt):
                with self.assertRaises(ValidationError):
                    voorbeeld_getypt(self.recept, self.tenant, getypt)
                with self.assertRaises(ValidationError):
                    sla_getypt_op(
                        self.recept, self.tenant, getypt, loaded_updated_at=self.recept.updated_at
                    )
        self.assertEqual(staat(self.recept), voor)

    def test_ingredient_van_een_andere_bakkerij_weigert(self) -> None:
        vreemd = Ingredient.objects.create(tenant=self.other_tenant, name="Vreemd zout")
        with self.assertRaises(ValidationError):
            voorbeeld_getypt(
                self.recept,
                self.tenant,
                [_w("nieuwe_regel", "nieuw-1", D(5), "g", ingredient=vreemd.pk)],
            )

    def test_vorm_na_getypt_in_volgorde_productie_raakt_geen_regel(self) -> None:
        uit = vorm_na_getypt(self.recept, [_w("aantal", "", D(3)), _w("aantal", "", D(5))])
        self.assertEqual(uit.vorm.aantal, 5)
        self.assertTrue(uit.productie)
        self.assertTrue(uit.alleen_recept)
        self.assertEqual(uit.vorm.regels, uit.begin.regels)
        regel = vorm_na_getypt(self.recept, [_w("regel", str(self.water[0]), D(150), "g")])
        self.assertFalse(regel.alleen_recept)
        self.assertFalse(regel.productie)

    def test_kg_is_duizend_gram(self) -> None:
        blad = voorbeeld_getypt(
            self.recept, self.tenant, [_w("regel", str(self.water[1]), D("0.2"), "kg")]
        )
        regel = next(r for r in eigen_regels(blad, self.recept) if r["regel_id"] == self.water[1])
        self.assertAlmostEqual(regel["gram"], 200, delta=0.01)

    def test_g8_lege_lijst_schrijft_niets_geen_versie_geen_log(self) -> None:
        voor, versies = staat(self.recept), RecipeVersion.objects.count()
        logs = ActivityLog.objects.count()
        sla_getypt_op(self.recept, self.tenant, [], loaded_updated_at=self.recept.updated_at)
        self.assertEqual(staat(self.recept), voor)
        self.assertEqual(RecipeVersion.objects.count(), versies)
        self.assertEqual(ActivityLog.objects.count(), logs)
        self.assertEqual(voorbeeld_getypt(self.recept, self.tenant, []), rekenblad(self.recept))

    def test_stale_write_en_andere_bakkerij(self) -> None:
        from recipes.services.recept_opslaan import Verouderd

        with self.assertRaises(ValidationError):
            sla_getypt_op(self.recept, self.tenant, [], loaded_updated_at=None)
        with self.assertRaises(ValidationError):
            sla_getypt_op(
                self.recept, self.other_tenant, [], loaded_updated_at=self.recept.updated_at
            )
        oud = self.recept.updated_at.replace(year=2000)
        with self.assertRaises(Verouderd):
            sla_getypt_op(self.recept, self.tenant, [_w("aantal", "", D(3))], loaded_updated_at=oud)

    def test_geweigerd_wordt_de_melding_van_de_tak(self) -> None:
        with self.assertRaises(ValidationError):
            sla_getypt_op(
                self.recept,
                self.tenant,
                [_w("batch", "", D(0), "g")],
                loaded_updated_at=self.recept.updated_at,
            )

    def test_niet_eenduidig_weigert_g1(self) -> None:
        Recipe.objects.filter(pk=self.recept.pk).update(rekenwijze="")
        from recipes.services.calc.pas_toe import productie

        with self.assertRaises(ValidationError), self._niet_eenduidig(productie):
            voorbeeld_getypt(self.recept, self.tenant, [_w("aantal", "", D(3))])

    def _niet_eenduidig(self, module: Any) -> Any:
        from unittest import mock

        from recipes.services.calc.pas_toe.opslag import NietEenduidig

        return mock.patch.object(module, "lees_vorm", side_effect=NietEenduidig)

    def test_hele_batches_droog_schrijft_niets(self) -> None:
        from types import SimpleNamespace

        from recipes.services.voorbeeld_geheugen import hele_batches_droog

        kopie = SimpleNamespace(hele_batches=None, weight_grams=None, stuks_per_batch=None)
        hele_batches_droog(self.recept, [])
        self.assertIsNone(kopie.hele_batches)
