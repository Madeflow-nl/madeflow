"""L1: de proefchip ververst ook als live op een andere manier een nieuwe versie in gebruik krijgt.

Klikproef recepten 2 (11 dec 2026), punt 7: na een live opslag van het basisdeeg op 2,2 kg toonde
de chip van een open proef nog "+ Rozijnen", terwijl live de rozijnen al had. ``leg_live_vast``
legde de live stand vast als versie "buiten het scherm om", maar de open proeven bleven tegen de
vorige versie staan. Hetzelfde gold voor een gedeeld subrecept dat met een hoofdrecept mee live
ging (keuze "alle"): zijn eigen open proeven vergeleken nog met de oude stand. De productowner "3a": de chip
staat altijd tegenover de versie in gebruik.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from recipes.models_versie import RecipeVersion
from recipes.services.recept_in_gebruik import neem_in_gebruik
from recipes.services.recept_proef import (
    bewaar_proef,
    maak_proef,
    versies_overzicht,
    ververs_open_proeven,
)
from recipes.services.recept_versie import leg_live_vast
from recipes.tests.test_services_recept_subrecept import SubreceptBasis
from recipes.tests.test_variant_extra_schermlijst import LIJST, VariantLosseExtraTests


def _chips(versie: RecipeVersion) -> dict[str, dict[str, Any]]:
    """De chips zoals het versiepaneel ze leest (``versies_overzicht``)."""
    rij = next(v for v in versies_overzicht(versie.recipe) if v["id"] == versie.pk)
    return {w["naam"] or w["veld"]: w for w in rij["wijzigingen"]}


class ProefchipNaLiveOpslagTests(VariantLosseExtraTests):
    TWEE = "met_week_rozijnen_250_basisdeeg_2000"

    def test_live_opslag_dan_vastleggen_ververst_de_open_proef(self) -> None:
        """De schermvolgorde: proef met rozijnen, dan live rozijnen en basisdeeg 2000 opslaan,
        dan een nieuwe proef (die legt live vast), dan de versielijst lezen."""
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        recept = self._vers("met_week")
        leg_live_vast(recept)
        proef = maak_proef(recept, "KP chip")
        bewaar_proef(proef, {}, getypt=self._lijst(LIJST))
        self.assertIn("Rozijnen", _chips(proef))

        self._bewaar("met_week", self._lijst(self.TWEE))
        maak_proef(self._vers("met_week"), "KP twee")

        chips = _chips(proef)
        # Live heeft de rozijnen al: de proef voegt ze niet meer toe, alleen het basisdeeg verschilt.
        self.assertNotIn("Rozijnen", chips)
        self.assertEqual(Decimal(chips["batch_g"]["oud"]), Decimal("2610"))
        self.assertEqual(Decimal(chips["batch_g"]["nieuw"]), Decimal("2280"))


class ProefchipGedeeldSubreceptTests(SubreceptBasis):
    def _desem_proef(self) -> RecipeVersion:
        proef = maak_proef(self.desem, "KP desem 600")
        # Zoals test_services_recept_review: de stand van de proef direct in de snapshot.
        for regel in proef.snapshot["regels"]:
            if regel["ingredient_id"] == self.water.pk:
                regel.update(percentage="120", amount_grams="600")
        proef.save(update_fields=["snapshot"])
        ververs_open_proeven(self.desem)
        proef.refresh_from_db()
        return proef

    def test_subrecept_mee_live_ververst_zijn_eigen_proef(self) -> None:
        desem_proef = self._desem_proef()
        self.assertEqual(Decimal(_chips(desem_proef)["V-water"]["gram_oud"]), Decimal("500"))

        proef = maak_proef(self.brood, "KP nattere desem")
        bewaar_proef(proef, self._structuur("550"), subrecept_keuzes={self.desem.pk: "alle"})
        neem_in_gebruik(proef)

        desem_proef.refresh_from_db()
        water = _chips(desem_proef)["V-water"]
        # Tegenover de desem die nu in gebruik is (550 g), niet meer de oude 500 g.
        self.assertEqual(Decimal(water["gram_oud"]), Decimal("550"))
