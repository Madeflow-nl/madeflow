"""Teksten van het welkomstscherm per bakkerij (docs/features/account-aanmaken.md)."""

from __future__ import annotations

from accounts.services.welkom_teksten import (
    STANDAARD_INTRO,
    STANDAARD_MAANDBERICHT,
    dagen_in_woorden,
    maandbericht_tekst,
    standaard_teksten,
    welkom_teksten,
)
from branding.models import BrandKit
from core.test_base import MadeFlowTestCase


class WelkomTekstenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.brandkit = BrandKit.load(self.tenant)

    def test_leeg_geeft_neutrale_standaard_zonder_naam(self) -> None:
        self.tenant.order_cutoff_days = 2
        teksten = welkom_teksten(self.tenant, self.brandkit)

        self.assertEqual(teksten["groet"], STANDAARD_INTRO)
        self.assertEqual(teksten["bestel_kop"], "Bestel twee dagen van tevoren")
        self.assertIn("twee dagen van tevoren", teksten["bestel_uitleg"])

    def test_naam_en_eigen_zinnen(self) -> None:
        self.tenant.order_cutoff_days = 1
        self.brandkit.bakker_naam = " Sanne "
        self.brandkit.welkom_intro = "Ik bak elke ochtend je brood."
        self.brandkit.welkom_bestel_uitleg = "Ons deeg rust een nacht."

        teksten = welkom_teksten(self.tenant, self.brandkit)

        self.assertEqual(teksten["groet"], "Mijn naam is Sanne. Ik bak elke ochtend je brood.")
        self.assertEqual(teksten["bestel_kop"], "Bestel een dag van tevoren")
        self.assertEqual(teksten["bestel_uitleg"], "Ons deeg rust een nacht.")

    def test_naam_zonder_intro_krijgt_standaardzin(self) -> None:
        self.brandkit.bakker_naam = "Sanne"
        groet = welkom_teksten(self.tenant, self.brandkit)["groet"]
        self.assertEqual(groet, f"Mijn naam is Sanne. {STANDAARD_INTRO}")

    def test_bestellen_op_de_dag_zelf_noemt_geen_termijn(self) -> None:
        self.tenant.order_cutoff_days = 0
        teksten = welkom_teksten(self.tenant, self.brandkit)
        self.assertEqual(teksten["bestel_kop"], "Bestel op tijd")
        self.assertNotIn("0", teksten["bestel_uitleg"])

    def test_dagen_in_woorden(self) -> None:
        self.assertEqual(dagen_in_woorden(1), "een dag")
        self.assertEqual(dagen_in_woorden(7), "zeven dagen")
        self.assertEqual(dagen_in_woorden(9), "9 dagen")

    def test_maandbericht_leeg_en_ingevuld(self) -> None:
        self.assertEqual(maandbericht_tekst(self.brandkit), STANDAARD_MAANDBERICHT)
        self.brandkit.maandbericht_tekst = " Stuur me nieuws over de bakkerij. "
        self.assertEqual(maandbericht_tekst(self.brandkit), "Stuur me nieuws over de bakkerij.")

    def test_standaarden_volgen_de_bestelgrens(self) -> None:
        self.tenant.order_cutoff_days = 3
        standaard = standaard_teksten(self.tenant)
        self.assertEqual(standaard["intro"], STANDAARD_INTRO)
        self.assertIn("drie dagen", standaard["bestel_uitleg"])
        self.assertEqual(standaard["maandbericht"], STANDAARD_MAANDBERICHT)
