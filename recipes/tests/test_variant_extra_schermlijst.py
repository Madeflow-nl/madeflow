"""Een losse extra in een variant: de echte lijst van het scherm, afgespeeld op de server.

Open receptpunten 11 dec 2026, punt 1 (BV Rozijnendesem 1608 op test): Rozijnen 250 g in een
variant bleef leeg. Besluit productowner "1 ok" = a: de extra staat in het blok "Extra voor dit brood"
naast het deeg en telt echt mee; hij hoeft geen subrecept te zijn. Het basisdeeg blijft, de
rozijnenweek blijft, de batch groeit met 250 g (calc/pas_toe/variant.py, ``nieuwe_regel``).

De lijst is opgenomen uit het scherm (``tests-browser/unit/recipe-variant-extra-schermlijst.spec.js``,
fixture ``tests-browser/fixtures/schermlijst-variant-basisdeeg.json``, ``met_week_rozijnen_250``).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from recipes.models import Ingredient, Recipe
from recipes.services.recept_getypt import voorbeeld_getypt
from recipes.services.rekenblad import rekenblad
from recipes.tests.test_variant_basisdeeg_schermlijst import VariantBasisdeegBasis

D = Decimal
LIJST = "met_week_rozijnen_250"
# Het id van Rozijnen in het detail waaruit de lijst is opgenomen (de fixture).
ROZIJNEN_OPGENOMEN = 22


class VariantLosseExtraTests(VariantBasisdeegBasis):
    def _lijst(self, naam: str) -> list[dict[str, Any]]:
        """De opgenomen lijst, met het ingrediënt van deze testbakkerij.

        Het scherm stuurt het id van Rozijnen uit het opgenomen detail (22). In Postgres lopen de
        reeksen door over tests heen, dus in de volle run heeft Rozijnen een ander id en weigerde
        de server de regel ("Ongeldige invoer", volle run 455f6fdae, 11 dec 2026).
        """
        rozijnen = Ingredient.objects.get(tenant=self.tenant, name="Rozijnen").pk
        lijst = super()._lijst(naam)
        for w in lijst:
            if w.get("veld") == "nieuwe_regel":
                self.assertEqual(w["ingredient"], ROZIJNEN_OPGENOMEN, "opnieuw opgenomen?")
                w["ingredient"] = rozijnen
        return lijst

    def _rozijnen(self, blad: dict[str, Any], recept: Recipe) -> D:
        eigen = blad["regels"][f"0/{recept.pk}"]
        gram = [D(str(r["gram"])) for r in eigen if r.get("naam") == "Rozijnen"]
        self.assertEqual(len(gram), 1, eigen)
        return gram[0].quantize(D("0.01"))

    def _klopt(self, blad: dict[str, Any], recept: Recipe) -> None:
        stand = self._stand(blad, recept)
        self.assertEqual(self._rozijnen(blad, recept), D("250.00"))
        self.assertEqual(stand["week"], D("360.00"))
        self.assertLessEqual(abs(stand["basis"] - D("1670")), D("0.01"), stand)
        self.assertLessEqual(abs(stand["batch"] - D("2280")), D("0.01"), stand)

    def test_live_bewaard_basisdeeg_blijft_batch_groeit(self) -> None:
        recept = self._bewaar("met_week", self._lijst(LIJST))
        self._klopt(rekenblad(recept), recept)

    def test_proef_bewaard(self) -> None:
        recept = self._bewaar("met_week", self._lijst(LIJST), in_proef=True)
        self._klopt(rekenblad(recept), recept)

    def test_voorbeeld_is_wat_bewaard_wordt(self) -> None:
        recept = self._vers("met_week")
        blad = voorbeeld_getypt(recept, self.tenant, self._lijst(LIJST))
        self._klopt(blad, recept)


class BasisdeegMetLosseExtraTests(VariantLosseExtraTests):
    """Koude blik recepten 11 dec 2026, H1: het basisdeegveld toont het basisdeeg zonder de losse
    extra (die staat in "Extra voor dit brood"). 2000 typen moet basisdeeg 2000 geven en de
    rozijnen 250 g laten; tot de fix werd het basisdeeg ca. 1740 g en de rozijnen ca. 260 g."""

    TWEE = "met_week_rozijnen_250_basisdeeg_2000"

    def _klopt_2000(self, blad: dict[str, Any], recept: Recipe) -> None:
        stand = self._stand(blad, recept)
        self.assertEqual(self._rozijnen(blad, recept), D("250.00"))
        self.assertEqual(stand["week"], D("360.00"))
        self.assertLessEqual(abs(stand["basis"] - D("2000")), D("0.01"), stand)
        self.assertLessEqual(abs(stand["batch"] - D("2610")), D("0.01"), stand)

    def test_een_lijst_bewaard_en_gelezen(self) -> None:
        recept = self._bewaar("met_week", self._lijst(self.TWEE))
        self._klopt_2000(rekenblad(recept), recept)

    def test_proef_bewaard_en_gelezen(self) -> None:
        recept = self._bewaar("met_week", self._lijst(self.TWEE), in_proef=True)
        self._klopt_2000(rekenblad(recept), recept)

    def test_eerst_rozijnen_bewaard_dan_basisdeeg_typen(self) -> None:
        """Twee keer opslaan, zoals de bakker het ook doet: eerst de rozijnen, later 2000."""
        self._bewaar("met_week", self._lijst(LIJST))
        basisdeeg = [w for w in self._lijst(self.TWEE) if w["veld"] == "basisdeeg"]
        recept = self._bewaar("met_week", basisdeeg)
        self._klopt_2000(rekenblad(recept), recept)

    def test_voorbeeld_is_wat_bewaard_wordt(self) -> None:
        recept = self._vers("met_week")
        self._klopt_2000(voorbeeld_getypt(recept, self.tenant, self._lijst(self.TWEE)), recept)


class ZonderWeekTweeOpslagenTests(VariantLosseExtraTests):
    """Hertest H1 (11 dec 2026), hoog: variant zonder week of subrecept, alleen een losse extra.
    Opslag 1: Rozijnen 250 g. Opslag 2: alleen het basisdeegveld op 2200. Op test werd dat na
    herladen basisdeeg 2,178 kg en rozijnen 272 g: de tweede opslag schreef geen regels
    (``_raakt_structuur`` keek alleen naar koppels). Goed: basisdeeg 2200, rozijnen 250, batch 2450.
    """

    def _basis(self, blad: dict[str, Any], recept: Recipe) -> D:
        return self._stand(blad, recept)["basis"]

    def _klopt_2200(self, blad: dict[str, Any], recept: Recipe) -> None:
        self.assertEqual(self._rozijnen(blad, recept), D("250.00"))
        self.assertLessEqual(abs(self._basis(blad, recept) - D("2200")), D("0.01"), blad["batch"])
        self.assertLessEqual(abs(D(str(blad["batch"])) - D("2450")), D("0.01"), blad["batch"])

    def _twee_opslagen(self, *, in_proef: bool) -> Recipe:
        recept = self._bewaar(
            "zonder_week", self._lijst("zonder_week_rozijnen_250"), in_proef=in_proef
        )
        blad = rekenblad(recept)
        self.assertEqual(self._rozijnen(blad, recept), D("250.00"))
        self.assertLessEqual(abs(D(str(blad["batch"])) - D("1920")), D("0.01"), blad["batch"])
        return self._bewaar(
            "zonder_week", self._lijst("zonder_week_basisdeeg_2200"), in_proef=in_proef
        )

    def test_tweede_opslag_alleen_basisdeeg(self) -> None:
        recept = self._twee_opslagen(in_proef=False)
        self._klopt_2200(rekenblad(recept), recept)

    def test_tweede_opslag_in_een_proef(self) -> None:
        recept = self._twee_opslagen(in_proef=True)
        self._klopt_2200(rekenblad(recept), recept)

    def test_voorbeeld_voor_de_tweede_opslag(self) -> None:
        """Al vóór opslaan sprong het veld naar 2,178 kg: het voorbeeld moet 2200 tonen."""
        self._bewaar("zonder_week", self._lijst("zonder_week_rozijnen_250"))
        recept = self._vers("zonder_week")
        lijst = self._lijst("zonder_week_basisdeeg_2200")
        self._klopt_2200(voorbeeld_getypt(recept, self.tenant, lijst), recept)


class ProefchipNaBasisdeegTests(VariantLosseExtraTests):
    """Klikproef recepten 2 (11 dec 2026), oranje 7: na basisdeeg 2,2 kg toonde de chip in de
    versielijst nog "+ Rozijnen 23,13 %" terwijl het scherm 21 % zei (250 g op het nieuwe meel)."""

    def test_chip_volgt_het_nieuwe_percentage(self) -> None:
        from recipes.services.recept_proef import bewaar_proef, maak_proef

        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        proef = maak_proef(self._vers("met_week"), "KP chip")
        proef = bewaar_proef(proef, {}, getypt=self._lijst(LIJST))
        eerst = [w for w in proef.wijzigingen if w["naam"] == "Rozijnen"]
        twee = self._lijst(BasisdeegMetLosseExtraTests.TWEE)
        basisdeeg = [w for w in twee if w["veld"] == "basisdeeg"]
        proef.refresh_from_db()
        proef = bewaar_proef(proef, {}, getypt=basisdeeg)
        daarna = [w for w in proef.wijzigingen if w["naam"] == "Rozijnen"]
        # In een proef volgt de chip het nieuwe percentage; de 23,13 % op test zat dus niet in deze
        # weg (live opslag, L1-hoek, volgende trein).
        self.assertEqual([w["gram_nieuw"] for w in eerst + daarna], ["250.00", "250.00"])
        self.assertLess(D(daarna[0]["nieuw"]), D(eerst[0]["nieuw"]))
