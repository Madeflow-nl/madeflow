"""In gebruik nemen en de nachttaak zetten een versie als vorm, ook een versie van vóór de ombouw
(COMMIT_R13d, K21 deel 2). Verzonnen recepten en snapshots."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from django.core.management import call_command
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from recipes.models_versie import RecipeVersion, RecipeVersionStatus
from recipes.services.recept_in_gebruik import activeer_geplande, neem_in_gebruik
from recipes.services.recept_proef import maak_proef, versie_in_gebruik
from recipes.services.recept_versie import bouw_snapshot, zelfde_stand
from recipes.services.rekenblad import rekenblad
from recipes.tests.test_services_recept_versie import VersieBasis


def _van_voor_de_ombouw(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Zoals een snapshot van vóór R3/R6g: geen batch en rekenwijze, regels met gram én %."""
    recept = {k: v for k, v in snapshot["recept"].items() if k not in ("batch_g", "rekenwijze")}
    regels = [
        {**r, "amount_grams": r.get("amount_grams") or "123.45"} if r.get("percentage") else r
        for r in snapshot["regels"]
    ]
    koppels = [{k: v for k, v in c.items() if k != "rekenwijze"} for c in snapshot["koppelingen"]]
    return {**snapshot, "recept": recept, "regels": regels, "koppelingen": koppels}


class NachttaakTests(FrozenTimeMixin, VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        self.morgen = timezone.localdate() + timedelta(days=1)

    def _gepland_van_voor_de_ombouw(self) -> RecipeVersion:
        proef = maak_proef(self.brood, "morgen")
        snapshot = proef.snapshot
        for regel in snapshot["regels"]:
            if regel["naam"] == "V-water":
                regel["percentage"] = "72"
        proef.snapshot = snapshot
        proef.save()
        neem_in_gebruik(proef, self.morgen)
        huidig = versie_in_gebruik(self.brood)
        for versie in (proef, huidig):
            versie.refresh_from_db()
            versie.snapshot = _van_voor_de_ombouw(versie.snapshot)
            versie.save(update_fields=["snapshot"])
        proef.refresh_from_db()
        return proef

    def test_K21_versie_van_voor_de_ombouw_gaat_s_nachts_in(self) -> None:
        proef = self._gepland_van_voor_de_ombouw()
        uitkomst = activeer_geplande(vandaag=self.morgen)
        self.assertEqual(uitkomst, {"in_gebruik": 1, "botsing": [], "mislukt": []})
        proef.refresh_from_db()
        self.brood.refresh_from_db()
        self.assertEqual(proef.status, RecipeVersionStatus.IN_GEBRUIK)
        self.assertTrue(zelfde_stand(bouw_snapshot(self.brood), proef.snapshot))
        # Scherm = opgeslagen: het rekenblad rekent de nieuwe stand (water 72 %).
        self.assertTrue(rekenblad(self.brood)["regels"])

    def test_K21_nachttaak_als_commando(self) -> None:
        from unittest import mock

        proef = self._gepland_van_voor_de_ombouw()
        with mock.patch("django.utils.timezone.localdate", return_value=self.morgen):
            call_command("recept_versies_activeren")
        proef.refresh_from_db()
        self.assertEqual(proef.status, RecipeVersionStatus.IN_GEBRUIK)

    def test_echte_botsing_blijft_een_botsing(self) -> None:
        proef = self._gepland_van_voor_de_ombouw()
        tussendoor = maak_proef(self.brood, "tussendoor")
        neem_in_gebruik(tussendoor)
        uitkomst = activeer_geplande(vandaag=self.morgen)
        self.assertEqual(uitkomst["in_gebruik"], 0)
        proef.refresh_from_db()
        self.assertEqual(proef.status, RecipeVersionStatus.PROEF)  # vorige planning terug op proef

    def test_P1_na_in_gebruik_nemen_is_live_de_versie(self) -> None:
        for recept in (self.brood, self.desem):
            proef = maak_proef(recept, "direct")
            neem_in_gebruik(proef)
            recept.refresh_from_db()
            huidig = versie_in_gebruik(recept)
            self.assertTrue(zelfde_stand(bouw_snapshot(recept), huidig.snapshot), recept.name)
