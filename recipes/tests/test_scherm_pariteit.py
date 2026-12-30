"""Vastgelegde receptvormen voor de schermtests: detail-antwoord en grammen van de motor.

``tests-browser/fixtures/recept-pariteit.json`` draagt per receptvorm het detail-antwoord
(``detail``, dat browser-specs als ``recipe-batchregel-scherm`` en ``recipe-getypt`` laden) en de grammen die de motor uit de database maakt
(``grammen``). Deze test houdt die fixture gelijk aan de server. De rekenpayload van het
scherm zelf is weg (COMMIT_15, PLAN_RECEPT_EEN_REKENBRON): het scherm toont het rekenblad.

Bijwerken na een bewuste wijziging:
``UPDATE_PARITEIT=1 python manage.py test recipes.tests.test_scherm_pariteit``.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from django.conf import settings

from core.test_base import MadeFlowTestCase
from recipes.services.rekenblad import rekenblad
from recipes.tests.pariteit_recepten import bouw_pariteitsrecepten
from recipes.tests.stuk_van_het_recept import per_stuk
from recipes.views.recipe_calculate import _serialize_calculation_result
from recipes.views.recipe_read import build_recipe_detail_payload

FIXTURE = Path(settings.BASE_DIR) / "tests-browser" / "fixtures" / "recept-pariteit.json"
BIJWERKEN = os.environ.get("UPDATE_PARITEIT") == "1"


def _grammen(resultaat: Any) -> dict[str, dict[str, float]]:
    """Per onderdeel de grammen per ingrediënt, in de vorm die het scherm ook krijgt."""
    return {
        str(onderdeel["recipe_name"]): {
            str(regel["ingredient_name"]): float(regel["grams"])
            for regel in onderdeel["ingredients"]
        }
        for onderdeel in _serialize_calculation_result(resultaat)["components"]
    }


def _sleutels(waarde: Any) -> Any:
    """De vorm van een antwoord zonder de waarden: sleutels, genest."""
    if isinstance(waarde, dict):
        return {sleutel: _sleutels(inhoud) for sleutel, inhoud in sorted(waarde.items())}
    if isinstance(waarde, list):
        return [_sleutels(waarde[0])] if waarde else []
    return None


def _zonder_ids(blad: dict[str, Any]) -> list[list[tuple[Any, ...]]]:
    """De regels van een rekenblad per deeg (in volgorde), zonder recept-, regel- en ingrediënt-id."""
    return sorted(
        [(r["naam"], r["gram"], r["percentage"], r["is_flour"]) for r in regels]
        for regels in blad["regels"].values()
    )


class SchermPariteitTests(MadeFlowTestCase):
    maxDiff = None

    def setUp(self) -> None:
        super().setUp()
        self.recepten = bouw_pariteitsrecepten(self.tenant)
        self.fixture: dict[str, Any] = (
            json.loads(FIXTURE.read_text(encoding="utf-8")) if FIXTURE.exists() else {}
        )

    def _motor(self, naam: str) -> dict[str, dict[str, float]]:
        recept = self.recepten[naam]
        return _grammen(per_stuk(recept, recept.default_quantity))

    def test_bijwerken_of_overslaan(self) -> None:
        """Schrijft detail en grammen naar de fixture als UPDATE_PARITEIT=1 staat."""
        if not BIJWERKEN:
            self.skipTest("alleen met UPDATE_PARITEIT=1")
        for naam, recept in self.recepten.items():
            geval = self.fixture.setdefault(naam, {})
            geval["detail"] = build_recipe_detail_payload(recept, self.tenant)
            geval["grammen"] = self._motor(naam)
            # Wat het scherm bij openen van de server krijgt (getoond = opgeslagen, 6 dec 2026).
            geval["rekenblad"] = json.loads(json.dumps(rekenblad(recept), default=str))
        # Eén regel per geval: compact (commitgrens) en toch per geval te vergelijken in een diff.
        regels = [
            f" {json.dumps(naam)}: {json.dumps(geval, ensure_ascii=False, sort_keys=True, default=str)}"
            for naam, geval in sorted(self.fixture.items())
        ]
        FIXTURE.write_text("{\n" + ",\n".join(regels) + "\n}\n", encoding="utf-8")

    def test_motor_geeft_de_vastgelegde_grammen(self) -> None:
        for naam in self.recepten:
            with self.subTest(naam):
                self.assertEqual(self._motor(naam), self.fixture[naam]["grammen"])

    def test_rekenblad_is_het_vastgelegde(self) -> None:
        """De browser-specs serveren dit rekenblad; het moet gelijk zijn aan wat de server nu geeft."""
        for naam, recept in self.recepten.items():
            with self.subTest(naam):
                nu = json.loads(json.dumps(rekenblad(recept), default=str))
                vast = self.fixture[naam]["rekenblad"]
                # Zonder database-ids: die hangen af van de reeksen van de testdatabase (in de volle
                # run op Postgres lopen ze door); de getallen moeten gelijk zijn.
                self.assertEqual(_zonder_ids(nu), _zonder_ids(vast))
                self.assertEqual(nu["batch"], vast["batch"])

    def test_detail_antwoord_heeft_nog_de_vastgelegde_vorm(self) -> None:
        """Verandert het detail-antwoord van vorm, dan moet de fixture opnieuw (zie de kop)."""
        for naam, recept in self.recepten.items():
            with self.subTest(naam):
                nu = json.loads(
                    json.dumps(build_recipe_detail_payload(recept, self.tenant), default=str)
                )
                self.assertEqual(_sleutels(nu), _sleutels(self.fixture[naam]["detail"]))
