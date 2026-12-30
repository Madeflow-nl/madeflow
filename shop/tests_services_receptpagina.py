"""Service-tests voor de receptweergave (docs/features/winkelpaginas.md, "Recepten")."""

from __future__ import annotations

from typing import Any

from django.core.files.base import ContentFile

from api.tests.test_webshop_order_digitaal import PDF
from products.models import Product
from products.services.kennis import zet_kenmerken
from products.services.receptinhoud import zet_receptinhoud
from products.services.receptkoppeling import zet_receptproducten
from shop.services.receptpagina import (
    bouw_receptweergave,
    duur_tekst,
    koppel_ingredient,
    recept_producten,
)
from shop.tests_winkelpagina import WinkelpaginaBasis

INHOUD: dict[str, Any] = {
    "versie": 1,
    "ondertitel": "Drie grote broden van tarwe met een vleugje rogge.",
    "duur": "in twee dagen",
    "categorie": "Brood",
    "tijden": {"bakken": "PT40M", "totaal": "PT32H"},
    "gereedschap": ["rijsmandje van 24 cm", "thermometer"],
    "trefwoorden": ["masteluin", "desembrood"],
    "kenmerken": [
        {"waarde": "3", "eenheid": "", "label": "broden", "toelichting": "porties van ±1.040 g"},
        {"waarde": "66", "eenheid": "%", "label": "hydratatie", "toelichting": "water op meel"},
    ],
    "secties": [
        {
            "kop": "Dag 2 · van deeg tot brood",
            "titel": "Het hoofddeeg",
            "intro": "Een soepel deeg.",
            "stappen": [
                {
                    "tijd": "07:00",
                    "titel": "Hoofddeeg",
                    "ingredienten": [
                        {"hoeveelheid": "1.560 g", "naam": "tarwebloem"},
                        {"hoeveelheid": "1.030 g", "naam": "water van 24 °C"},
                    ],
                    "tekst": "Meng alles.",
                    "tips": [{"kop": "Koude bloem?", "tekst": "Neem warmer water."}],
                },
                {"tijd": "", "titel": "Kneden", "ingredienten": [], "tekst": "tot soepel"},
                {"tijd": "", "titel": "30 min", "ingredienten": [], "tekst": "rust", "rust": True},
                {
                    "tijd": "",
                    "titel": "In de koelkast",
                    "ingredienten": [],
                    "tekst": "Langzaam rijzen.",
                    "keuze": "binnen 2 dagen",
                },
            ],
        },
        {
            "kop": "Bakken · het grote moment",
            "titel": "De oven",
            "intro": "",
            "stappen": [
                {"tijd": "", "titel": "", "ingredienten": [], "tekst": "Verwarm voor op 250 °C."},
                {"tijd": "", "titel": "", "ingredienten": [], "tekst": "Bak 40 minuten."},
            ],
        },
    ],
}


class KoppelIngredientTests(WinkelpaginaBasis):
    def test_kernwoord_is_het_laatste_woord_niet_het_bijvoeglijk_naamwoord(self) -> None:
        cranberry = Product(name="Gedroogde cranberry's", slug="cranberry")
        vijgen = Product(name="Vijgenstukjes", slug="vijgen")
        self.assertEqual(
            koppel_ingredient("gedroogde vijgen", [cranberry, vijgen]),
            ("gedroogde ", "vijgen", "", vijgen),
        )
        self.assertEqual(
            koppel_ingredient("gedroogde vijgen", [cranberry]),
            ("gedroogde vijgen", "", "", None),
        )

    def test_kort_kernwoord_past_niet_op_het_begin_van_een_samenstelling(self) -> None:
        bloem = Product(name="Speltbloem Graanbroeders", slug="speltbloem")
        abrikoos = Product(name="Abrikozenstukjes, ongezwaveld", slug="abrikoos")
        self.assertEqual(
            koppel_ingredient("gekiemde spelt", [bloem]), ("gekiemde spelt", "", "", None)
        )
        self.assertEqual(
            koppel_ingredient("abrikozen", [abrikoos]), ("", "abrikozen", "", abrikoos)
        )

    def test_toelichting_telt_niet_mee_en_meeste_woorden_wint(self) -> None:
        rozijn = Product(name="Sultana rozijnen", slug="rozijnen")
        geroosterd = Product(name="Geroosterd sesamzaad", slug="sesam")
        zwart = Product(name="Zwart sesamzaad", slug="zwart")
        self.assertEqual(
            koppel_ingredient("gewelde rozijnen aan het eind", [rozijn]),
            ("gewelde ", "rozijnen", " aan het eind", rozijn),
        )
        self.assertEqual(
            koppel_ingredient("rozijnen, na het wellen", [rozijn]),
            ("", "rozijnen", ", na het wellen", rozijn),
        )
        self.assertEqual(
            koppel_ingredient("zwart sesamzaad", [geroosterd, zwart]),
            ("zwart ", "sesamzaad", "", zwart),
        )

    def test_begint_met_gaat_voor_bevat(self) -> None:
        rogge = Product(name="Roggemeel", slug="roggemeel")
        desem = Product(name="Roggedesem met roggemeel", slug="roggedesem")
        zout = Product(name="Frans zeezout, Guérande", slug="zout")
        alle = [desem, rogge, zout]
        self.assertEqual(koppel_ingredient("roggemeel", alle), ("", "roggemeel", "", rogge))
        self.assertEqual(
            koppel_ingredient("actieve roggedesem", alle), ("actieve ", "roggedesem", "", desem)
        )
        self.assertEqual(koppel_ingredient("zout", alle), ("", "zout", "", zout))
        self.assertEqual(
            koppel_ingredient("water van 24 °C", alle), ("water van 24 °C", "", "", None)
        )


class ReceptweergaveTests(WinkelpaginaBasis):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Product.objects.create(
            tenant=self.tenant, name="Masteluin, recept", is_digitaal=True, is_active=True
        )
        self.recept.download_bestand.save("m.pdf", ContentFile(PDF))
        zet_receptproducten(self.recept, [self.lennox.pk])

    def test_recept_producten_met_laagste_prijs(self) -> None:
        producten = recept_producten(self.tenant, self.recept)
        self.assertEqual([p.product for p in producten], [self.lennox])
        self.assertEqual(str(producten[0].vanaf), "3.75")
        self.assertTrue(producten[0].meerdere)

    def test_bio_en_meel_alleen_met_certificaat_en_kenmerk_type(self) -> None:
        eerst = recept_producten(self.tenant, self.recept)[0]
        self.assertFalse(eerst.bio)  # fail-closed: geen certificaten
        self.assertFalse(eerst.meel)
        self._certificaten()
        zet_kenmerken(self.lennox, [{"sleutel": "Type", "waarde": "T55"}])
        daarna = recept_producten(self.tenant, self.recept)[0]
        self.assertTrue(daarna.bio)
        self.assertTrue(daarna.meel)
        self.lennox.biologisch = False
        self.lennox.save()
        self.assertFalse(recept_producten(self.tenant, self.recept)[0].bio)

    def test_weergave_alleen_met_inhoud(self) -> None:
        self.assertIsNone(bouw_receptweergave(self.recept, []))
        zet_receptinhoud(self.recept, INHOUD)
        weergave = bouw_receptweergave(self.recept, recept_producten(self.tenant, self.recept))
        assert weergave is not None
        self.assertEqual(weergave.titel, "Masteluin")
        self.assertEqual(weergave.opbrengst, "3 broden")
        hoofddeeg, oven = weergave.delen
        self.assertEqual(hoofddeeg.tijdlijn[0]["ingredienten"][0].product, self.lennox)
        self.assertEqual([s["titel"] for s in hoofddeeg.verloop], ["Kneden", "30 min"])
        self.assertEqual(len(hoofddeeg.keuzes), 1)
        self.assertEqual(
            [(s["tekst"], s["naam"], s["anker"]) for s in oven.genummerd],
            [
                ("Verwarm voor op 250 °C.", "De oven, stap 1", "de-oven-1"),
                ("Bak 40 minuten.", "De oven, stap 2", "de-oven-2"),
            ],
        )
        self.assertEqual(
            [s["anker"] for s in hoofddeeg.stappen],
            ["het-hoofddeeg-1", "het-hoofddeeg-2", "het-hoofddeeg-3", "het-hoofddeeg-4"],
        )
        self.assertEqual(weergave.tijden_tekst, ["Bakken 40 minuten", "Totaal ongeveer 32 uur"])
        self.assertEqual(weergave.gereedschap, ["rijsmandje van 24 cm", "thermometer"])

    def test_dubbele_sectietitels_krijgen_eigen_anker(self) -> None:
        inhoud = {**INHOUD, "secties": [INHOUD["secties"][1], INHOUD["secties"][1]]}
        zet_receptinhoud(self.recept, inhoud)
        weergave = bouw_receptweergave(self.recept, [])
        assert weergave is not None
        self.assertEqual([d.anker for d in weergave.delen], ["de-oven", "de-oven-2"])


class DuurTekstTests(WinkelpaginaBasis):
    def test_iso_duur_leesbaar(self) -> None:
        for duur, tekst in (
            ("PT40M", "40 minuten"),
            ("PT1H", "1 uur"),
            ("PT1H30M", "1 uur en 30 minuten"),
            ("P7D", "7 dagen"),
            ("P1D", "1 dag"),
        ):
            self.assertEqual(duur_tekst(duur), tekst)
