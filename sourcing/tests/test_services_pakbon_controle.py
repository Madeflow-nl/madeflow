"""Tests voor de rekencontrole van een pakbon: per regel en per bon.

De testnamen spreken de regel uit: dit is de lat waaraan "nooit meer stil een verschoven
prijs" gemeten wordt. Pure functies, geen database nodig.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from core.test_base import MadeFlowTestCase
from sourcing.services.pakbon_controle import (
    BonStatus,
    RegelInvoer,
    RegelStatus,
    bedrag_volgens_soort,
    controleer_bon,
    controleer_regel,
    passende_soorten,
    telt_mee_in_de_som,
    totaal_gewicht_kg,
)


def _regel(**velden: Any) -> RegelInvoer:
    """Een bonregel; getallen mogen als string mee (Decimal, geen float-ruis)."""
    getallen = ("hoeveelheid", "stuks_per_colli", "inhoud_per_stuk", "prijs", "bedrag")
    waarden: dict[str, Any] = dict(velden)
    for naam in getallen:
        if naam in waarden and waarden[naam] is not None:
            waarden[naam] = Decimal(str(waarden[naam]))
    return RegelInvoer(**waarden)


class ControleerRegelTests(MadeFlowTestCase):
    def test_een_doos_negentig_eieren_van_58_cent_is_5220(self) -> None:
        # 1 x 90 x 0,58 = 52,20: dat kan alleen een prijs per binnenste stuk zijn.
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Eieren bruin 90 stuk",
                hoeveelheid=1,
                eenheid="doos",
                stuks_per_colli=1,
                inhoud_per_stuk=90,
                inhoud_eenheid="st",
                prijs="0.58",
                prijs_soort="per_stuk",
                bedrag="52.20",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)
        self.assertEqual(uitslag.prijs_soort, "per_stuk")
        self.assertEqual(uitslag.toelichting, "klopt")

    def test_twee_dozen_roomboter_van_8288_is_16576_per_colli(self) -> None:
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Roomboter 10 kg",
                hoeveelheid=2,
                eenheid="doos",
                stuks_per_colli=1,
                inhoud_per_stuk=10,
                inhoud_eenheid="kg",
                prijs="82.88",
                prijs_soort="per_colli",
                bedrag="165.76",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)
        self.assertEqual(uitslag.prijs_soort, "per_colli")

    def test_tien_dozen_van_zes_liter_pakken_kloppen_per_stuk(self) -> None:
        # 10 x 6 x 2,03 = 121,80: het middelste niveau is wat de oude lezing miste.
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Haverdrank Barista",
                hoeveelheid=10,
                eenheid="doos",
                stuks_per_colli=6,
                inhoud_per_stuk=1,
                inhoud_eenheid="l",
                prijs="2.03",
                prijs_soort="per_stuk",
                bedrag="121.80",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)
        self.assertEqual(uitslag.prijs_soort, "per_stuk")

    def test_penne_met_de_prijs_van_de_regel_erboven_is_rood(self) -> None:
        # 1 zak van 6 kg, prijs 0,58 (van de eieren), bedrag 20,40: niets past.
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Penne volkoren",
                hoeveelheid=1,
                eenheid="zak",
                stuks_per_colli=1,
                inhoud_per_stuk=6,
                inhoud_eenheid="kg",
                prijs="0.58",
                prijs_soort="per_stuk",
                bedrag="20.40",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.ROOD)
        self.assertEqual(uitslag.toelichting, "klopt_niet")

    def test_gewogen_citroenen_zijn_groen_met_het_gewogen_gewicht(self) -> None:
        # 2 kratten van 6 kg nominaal, 11 kg gewogen x 1,66 = 18,26.
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Citroenen 3-4",
                hoeveelheid=2,
                eenheid="zak",
                stuks_per_colli=1,
                inhoud_per_stuk=6,
                inhoud_eenheid="kg",
                prijs="1.66",
                prijs_soort="per_kg",
                bedrag="18.26",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)
        self.assertEqual(uitslag.prijs_soort, "per_kg")
        self.assertEqual(uitslag.toelichting, "gewogen")
        self.assertEqual(uitslag.netto_suggestie_g, Decimal("11000.000"))

    def test_gewogen_hint_geldt_niet_als_het_gewicht_niet_in_de_buurt_komt(self) -> None:
        # Dezelfde citroenen, maar het aantal is verkeerd gelezen (1 krat = 6 kg nominaal):
        # 11 kg past dan niet en de regel is rood, niet stil "gewogen".
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Citroenen 3-4",
                hoeveelheid=1,
                eenheid="zak",
                stuks_per_colli=1,
                inhoud_per_stuk=6,
                inhoud_eenheid="kg",
                prijs="1.66",
                prijs_soort="per_kg",
                bedrag="18.26",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.ROOD)

    def test_regeltotaal_is_groen_als_de_prijs_het_bedrag_is(self) -> None:
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Bezorgbijdrage",
                hoeveelheid=1,
                prijs="14.95",
                prijs_soort="regel_totaal",
                bedrag="14.95",
                regel_soort="kosten",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)

    def test_soort_wordt_gecorrigeerd_als_precies_een_andere_lezing_klopt(self) -> None:
        # Het model las per_colli (1 x 0,58 = 0,58), maar alleen per binnenste stuk komt op
        # 52,20 uit: 1 doos x 90 eieren x 0,58. De rekensom corrigeert de lezing.
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Eieren bruin 90 stuk",
                hoeveelheid=1,
                stuks_per_colli=1,
                inhoud_per_stuk=90,
                inhoud_eenheid="st",
                prijs="0.58",
                prijs_soort="per_colli",
                bedrag="52.20",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)
        self.assertEqual(uitslag.prijs_soort, "per_stuk")
        self.assertEqual(uitslag.toelichting, "soort_gecorrigeerd")

    def test_bij_twee_passende_lezingen_blijft_de_gelezen_soort_staan(self) -> None:
        # 1 x 1 x 1 kg: per stuk, per colli en per kg geven alle drie hetzelfde bedrag.
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Zout",
                hoeveelheid=1,
                stuks_per_colli=1,
                inhoud_per_stuk=1,
                inhoud_eenheid="kg",
                prijs="4.00",
                prijs_soort="per_colli",
                bedrag="4.00",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)
        self.assertEqual(uitslag.prijs_soort, "per_colli")

    def test_een_aantoonbaar_fout_label_wordt_gewist_niet_bevestigd(self) -> None:
        """Gevonden door de koude blik (18 sep): dit stond groen met "klopt".

        1 doos van 10 kg voor 82,88, bedrag 82,88. Per kg gelezen zou 828,80 geven, dus die
        lezing klopt aantoonbaar niet, terwijl per colli, per stuk en regeltotaal alle drie
        wel op 82,88 uitkomen. Het bedrag klopt dus (groen), maar het label niet: dan zegt de
        controle niets in plaats van de foute soort te bevestigen. Anders belandt die soort
        als ijkpunt in het prijsgeheugen en gaat de afwijkingswaarschuwing voor dat product
        nooit meer af.
        """
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Roomboter 10 kg",
                hoeveelheid=1,
                stuks_per_colli=1,
                inhoud_per_stuk=10,
                inhoud_eenheid="kg",
                prijs="82.88",
                prijs_soort="per_kg",
                bedrag="82.88",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)
        self.assertEqual(uitslag.prijs_soort, "")
        self.assertEqual(uitslag.toelichting, "soort_onzeker")

    def test_prijs_nul_is_groen_zonder_waarschuwing(self) -> None:
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Verwerkingsappel",
                hoeveelheid=1,
                stuks_per_colli=1,
                inhoud_per_stuk=11,
                inhoud_eenheid="kg",
                prijs="0.00",
                prijs_soort="per_colli",
                bedrag="0.00",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)

    def test_een_cent_verschil_is_groen_en_twee_cent_is_rood(self) -> None:
        # ADR-0006: een cent is uitlegbaar, meer niet.
        basis = {
            "hoeveelheid": 2,
            "stuks_per_colli": 1,
            "inhoud_per_stuk": 10,
            "inhoud_eenheid": "kg",
            "prijs": "82.88",
            "prijs_soort": "per_colli",
        }

        een_cent = controleer_regel(_regel(bedrag="165.77", **basis))
        twee_cent = controleer_regel(_regel(bedrag="165.78", **basis))

        self.assertEqual(een_cent.status, RegelStatus.GROEN)
        self.assertEqual(twee_cent.status, RegelStatus.ROOD)

    def test_zonder_prijs_valt_er_niets_te_controleren(self) -> None:
        uitslag = controleer_regel(_regel(hoeveelheid=2, bedrag="300.00"))

        self.assertEqual(uitslag.status, RegelStatus.ONBEKEND)
        self.assertEqual(uitslag.toelichting, "geen_prijs")

    def test_zonder_bedrag_valt_er_niets_te_controleren(self) -> None:
        uitslag = controleer_regel(_regel(hoeveelheid=2, prijs="82.88", prijs_soort="per_colli"))

        self.assertEqual(uitslag.status, RegelStatus.ONBEKEND)
        self.assertEqual(uitslag.toelichting, "geen_bedrag")

    def test_gewogen_hint_alleen_bij_een_massa_eenheid(self) -> None:
        # Stuks laten zich niet wegen: geen kilo-interpretatie, dus rood.
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Eieren",
                hoeveelheid=1,
                eenheid="doos",
                inhoud_per_stuk=90,
                inhoud_eenheid="st",
                prijs="1.66",
                prijs_soort="per_kg",
                bedrag="18.26",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.ROOD)

    def test_bij_een_stuk_per_colli_en_massa_vallen_per_stuk_en_per_colli_samen(self) -> None:
        # Roomboter 2 x 1x10 kg: "per doos" en "per binnenste stuk" zijn hier hetzelfde
        # getal, dus er valt niets te corrigeren en de gelezen soort blijft staan.
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Roomboter 10 kg",
                hoeveelheid=2,
                stuks_per_colli=1,
                inhoud_per_stuk=10,
                inhoud_eenheid="kg",
                prijs="82.88",
                prijs_soort="per_stuk",
                bedrag="165.76",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)
        self.assertEqual(uitslag.prijs_soort, "per_stuk")

    def test_negatieve_prijs_of_bedrag_wordt_nooit_groen(self) -> None:
        negatieve_prijs = controleer_regel(
            _regel(hoeveelheid=1, prijs="-5.00", prijs_soort="per_colli", bedrag="-5.00")
        )
        negatief_bedrag = controleer_regel(
            _regel(hoeveelheid=1, prijs="5.00", prijs_soort="per_colli", bedrag="-5.00")
        )

        self.assertEqual(negatieve_prijs.status, RegelStatus.ONBEKEND)
        self.assertEqual(negatieve_prijs.toelichting, "negatief")
        self.assertEqual(negatief_bedrag.status, RegelStatus.ONBEKEND)

    def test_absurde_hoeveelheid_rekent_gewoon_door(self) -> None:
        uitslag = controleer_regel(
            _regel(
                hoeveelheid=100000,
                prijs="0.58",
                prijs_soort="per_colli",
                bedrag="58000.00",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)


class TotaalGewichtTests(MadeFlowTestCase):
    """De gewichtsbasis onder de kilo-interpretatie en de gewogen-hint."""

    def test_colli_maal_stuks_maal_inhoud_in_kilos(self) -> None:
        # 10 dozen x 6 pakken x 1 liter = 60 kg-equivalent (l-naar-g-conventie).
        gewicht = totaal_gewicht_kg(
            _regel(hoeveelheid=10, stuks_per_colli=6, inhoud_per_stuk=1, inhoud_eenheid="l")
        )

        self.assertEqual(gewicht, Decimal("60"))

    def test_zonder_stuks_per_colli_rekent_het_als_een(self) -> None:
        gewicht = totaal_gewicht_kg(_regel(hoeveelheid=4, inhoud_per_stuk=25, inhoud_eenheid="kg"))

        self.assertEqual(gewicht, Decimal("100"))

    def test_stuks_laten_zich_niet_wegen(self) -> None:
        self.assertIsNone(
            totaal_gewicht_kg(_regel(hoeveelheid=1, inhoud_per_stuk=90, inhoud_eenheid="st"))
        )

    def test_een_lege_eenheid_wordt_nooit_stil_grammen(self) -> None:
        # to_grams("") valt terug op grammen; dat mag hier nooit een gewicht opleveren.
        self.assertIsNone(totaal_gewicht_kg(_regel(hoeveelheid=90, eenheid="")))

    def test_zonder_inhoud_en_zonder_massa_eenheid_valt_er_niets_te_wegen(self) -> None:
        self.assertIsNone(
            totaal_gewicht_kg(_regel(hoeveelheid=1, eenheid="zak", inhoud_eenheid="kg"))
        )

    def test_een_aantal_in_kilos_is_zelf_het_gewicht(self) -> None:
        # Landgoud factureert zo: "400 kg | Lennox bloem in 16 x 25 kg zak | 1,45 | 580,00".
        gewicht = totaal_gewicht_kg(_regel(hoeveelheid=400, eenheid="kg"))

        self.assertEqual(gewicht, Decimal("400"))

    def test_de_inhoud_gaat_voor_op_de_aantal_kolom(self) -> None:
        # Nooit beide vermenigvuldigen: 2 zak van 25 kg is 50 kg, niet 2 x 25 x iets.
        gewicht = totaal_gewicht_kg(
            _regel(hoeveelheid=2, eenheid="zak", inhoud_per_stuk=25, inhoud_eenheid="kg")
        )

        self.assertEqual(gewicht, Decimal("50"))

    def test_een_kiloprijs_op_een_aantal_in_kilos_rekent_rond(self) -> None:
        uitslag = controleer_regel(
            _regel(
                ruwe_naam="Bio consumptie Lennox bloem",
                hoeveelheid=400,
                eenheid="kg",
                prijs="1.45",
                prijs_soort="per_kg",
                bedrag="580.00",
            )
        )

        self.assertEqual(uitslag.status, RegelStatus.GROEN)
        self.assertEqual(uitslag.prijs_soort, "per_kg")


class ControleerBonTests(MadeFlowTestCase):
    def _bon(self) -> list[RegelInvoer]:
        return [
            _regel(hoeveelheid=2, prijs="82.88", prijs_soort="per_colli", bedrag="165.76"),
            _regel(hoeveelheid=1, prijs="14.95", prijs_soort="regel_totaal", bedrag="14.95"),
        ]

    def test_som_gelijk_aan_het_totaal_is_een_bon_die_rondrekent(self) -> None:
        uitslag = controleer_bon(self._bon(), Decimal("180.71"))

        self.assertEqual(uitslag.status, BonStatus.ROND)
        self.assertTrue(uitslag.rond)
        self.assertEqual(uitslag.som, Decimal("180.71"))
        self.assertEqual(uitslag.verschil, Decimal("0"))

    def test_emballage_telt_niet_mee_in_de_som(self) -> None:
        # BD-Totaal drukt het totaal "ex btw en emballage".
        regels = [
            *self._bon(),
            _regel(
                hoeveelheid=7,
                prijs="3.86",
                prijs_soort="per_colli",
                bedrag="27.02",
                regel_soort="emballage",
            ),
        ]

        uitslag = controleer_bon(regels, Decimal("180.71"))

        self.assertEqual(uitslag.status, BonStatus.ROND)
        self.assertEqual(uitslag.som, Decimal("180.71"))

    def test_bon_zonder_totaal_is_nooit_groen(self) -> None:
        uitslag = controleer_bon(self._bon(), None)

        self.assertEqual(uitslag.status, BonStatus.GEEN_TOTAAL)
        self.assertIsNone(uitslag.verschil)
        self.assertFalse(uitslag.rond)

    def test_bon_zonder_enkele_prijs_zegt_dat_en_rekent_niet_rond(self) -> None:
        regels = [_regel(hoeveelheid=2, eenheid="zak"), _regel(hoeveelheid=1, eenheid="doos")]

        uitslag = controleer_bon(regels, None)

        self.assertEqual(uitslag.status, BonStatus.GEEN_PRIJZEN)
        self.assertFalse(uitslag.rond)

    def test_rode_regels_wegen_zwaarder_dan_het_totaal(self) -> None:
        regels = [
            *self._bon(),
            _regel(
                hoeveelheid=1,
                stuks_per_colli=1,
                inhoud_per_stuk=6,
                inhoud_eenheid="kg",
                prijs="0.58",
                prijs_soort="per_stuk",
                bedrag="20.40",
            ),
        ]

        uitslag = controleer_bon(regels, Decimal("201.11"))

        self.assertEqual(uitslag.status, BonStatus.ROOD)
        self.assertEqual(uitslag.aantal_rood, 1)

    def test_kloppende_regels_met_een_afwijkende_som_zijn_niet_rond(self) -> None:
        # Elke regel klopt, maar de bon telt niet op: dan mist er iets (een regel niet
        # gelezen, of het totaal verkeerd). Nooit stil groen.
        uitslag = controleer_bon(self._bon(), Decimal("200.00"))

        self.assertEqual(uitslag.status, BonStatus.SOM_WIJKT_AF)
        self.assertEqual(uitslag.verschil, Decimal("-19.29"))

    def test_regel_zonder_bedrag_telt_niet_mee_in_de_som_maar_wel_als_onbekend(self) -> None:
        regels = [*self._bon(), _regel(hoeveelheid=2, prijs="10.00", prijs_soort="per_colli")]

        uitslag = controleer_bon(regels, Decimal("180.71"))

        self.assertEqual(uitslag.som, Decimal("180.71"))
        self.assertEqual(uitslag.aantal_onbekend, 1)


class TeltMeeInDeSomTests(MadeFlowTestCase):
    """Wat hoort in de som die tegen het bontotaal gelegd wordt?"""

    def test_product_en_kosten_tellen_mee(self) -> None:
        self.assertTrue(telt_mee_in_de_som(_regel(regel_soort="product")))
        self.assertTrue(telt_mee_in_de_som(_regel(regel_soort="kosten")))

    def test_emballage_telt_niet_mee(self) -> None:
        # BD-Totaal drukt het bontotaal "ex btw en emballage".
        self.assertFalse(telt_mee_in_de_som(_regel(regel_soort="emballage")))


class BonTienGoldenTests(MadeFlowTestCase):
    """De bon van 9 september, met wat de app toen echt opsloeg.

    Twee bronnen, beide nagetrokken:
    - de gelezen waarden komen uit `sourcing_leveringsregel` op prod (read-only opgehaald op
      18 sep): dat is wat de lezing van 9 september in de administratie zette;
    - de bedragen komen van de foto zelf (`sourcing/eval/waarheid.json`, bon 10), waar elke
      regel exact rondrekent en de som gelijk is aan het gedrukte "Totaalbedrag ex. BTW en
      Emballage: EUR 1.235,68".

    De valkuil van deze bon: de kolommen Prijs en Bedrag staan een halve regel LAGER gedrukt
    dan de artikelregel waar ze bij horen. Wie visueel uitlijnt pakt het getal van de regel
    erboven, en dat is precies wat er gebeurde. Deze test houdt vast dat de rekencontrole dat
    ziet: had de lezing de bedrag-kolom meegenomen, dan was geen enkele verschuiving stil
    doorgekomen.
    """

    def _bon_tien(self) -> list[RegelInvoer]:
        # naam, aantal, inhoud, inhoud-eenheid, GELEZEN prijs, prijs-soort, WAAR bedrag, soort
        rijen: list[tuple[str, Any, Any, str, Any, str, str, str]] = [
            ("Rolcontainer BD-Totaal", 2, None, "", None, "", "0.00", "emballage"),
            ("Veilingkrat groot", 7, None, "", "3.86", "per_stuk", "0.00", "emballage"),
            ("Verwerkingsappel", 1, 11, "kg", "0.00", "regel_totaal", "18.26", "product"),
            ("Citroenen 3-4 groot", 1, 6, "kg", "1.66", "per_stuk", "35.52", "product"),
            ("Sinaasappel schilsch", 1, 15, "kg", "2.96", "per_stuk", "27.45", "product"),
            ("Roomboter", 2, 10, "kg", "82.88", "per_stuk", "165.76", "product"),
            ("Eieren bruin 90 stuk", 1, 90, "st", "82.88", "per_stuk", "52.20", "product"),
            ("Penne volkoren", 1, 6, "kg", "0.58", "per_stuk", "20.40", "product"),
            ("Rode nierbonen", 1, 25, "kg", "20.40", "per_stuk", "74.27", "product"),
            ("Pintobonen", 1, 25, "kg", "74.27", "per_stuk", "59.29", "product"),
            ("Amandelmeel wit", 2, 10, "kg", "59.29", "per_stuk", "297.02", "product"),
            ("Kokos gemalen medium", 6, 3, "kg", "24.66", "per_stuk", "147.96", "product"),
            ("Rietsuiker Light", 1, 25, "kg", "24.66", "per_stuk", "44.00", "product"),
            ("Poedersuiker Riet", 4, 10, "kg", "36.47", "per_stuk", "145.88", "product"),
            ("Maiswafels", 1, None, "", "36.47", "per_stuk", "10.92", "product"),
            ("Haverdrank Barista B", 10, 1, "ltr", "0.91", "per_stuk", "121.80", "product"),
        ]
        return [
            _regel(
                ruwe_naam=naam,
                hoeveelheid=aantal,
                inhoud_per_stuk=inhoud,
                inhoud_eenheid=eenheid,
                prijs=prijs,
                prijs_soort=soort,
                bedrag=bedrag,
                regel_soort=regel_soort,
            )
            for naam, aantal, inhoud, eenheid, prijs, soort, bedrag, regel_soort in rijen
        ]

    def test_twaalf_van_de_zestien_regels_worden_rood(self) -> None:
        uitslag = controleer_bon(self._bon_tien(), Decimal("1235.68"))

        self.assertEqual(uitslag.aantal_rood, 12)
        self.assertEqual(uitslag.status, BonStatus.ROOD)

    def test_alleen_de_drie_regels_met_de_juiste_prijs_zijn_groen(self) -> None:
        uitslag = controleer_bon(self._bon_tien(), Decimal("1235.68"))

        groen = {
            regel.ruwe_naam
            for regel, controle in zip(self._bon_tien(), uitslag.regels, strict=True)
            if controle.status == RegelStatus.GROEN
        }
        # Deze drie hadden hun eigen prijs; de rest kreeg die van de regel erboven.
        self.assertEqual(groen, {"Roomboter", "Kokos gemalen medium", "Poedersuiker Riet"})

    def test_de_rolcontainer_zonder_prijs_blijft_onbekend(self) -> None:
        uitslag = controleer_bon(self._bon_tien(), Decimal("1235.68"))

        self.assertEqual(uitslag.regels[0].status, RegelStatus.ONBEKEND)
        self.assertEqual(uitslag.aantal_onbekend, 1)

    def test_de_vergeten_bezorgbijdrage_valt_op_in_de_som(self) -> None:
        # De lezing miste vier regels (bezorgbijdrage + drie niet-geleverde). De som van de
        # gelezen bedragen komt daardoor 14,95 onder het gedrukte totaal uit.
        uitslag = controleer_bon(self._bon_tien(), Decimal("1235.68"))

        self.assertEqual(uitslag.som, Decimal("1220.73"))
        self.assertEqual(uitslag.verschil, Decimal("-14.95"))

    def test_de_geverifieerde_waarheid_rekent_wel_rond(self) -> None:
        """Tegenproef: met de waarden van het papier is de bon groen en klopt de som."""
        rijen: list[tuple[str, Any, Any, Any, str, str, str, str, str]] = [
            ("Verwerkingsappel", 1, 1, 11, "kg", "1.66", "per_kg", "18.26", "product"),
            ("Citroenen 3-4", 2, 1, 6, "kg", "2.96", "per_kg", "35.52", "product"),
            ("Sinaasappel schilsch", 1, 1, 15, "kg", "1.83", "per_kg", "27.45", "product"),
            ("Roomboter", 2, 1, 10, "kg", "82.88", "per_colli", "165.76", "product"),
            ("Eieren bruin 90 stuk", 1, 1, 90, "stuks", "0.58", "per_stuk", "52.20", "product"),
            ("Penne volkoren", 1, 1, 6, "kg", "20.40", "per_colli", "20.40", "product"),
            ("Rode nierbonen", 1, 1, 25, "kg", "74.27", "per_colli", "74.27", "product"),
            ("Pintobonen", 1, 1, 25, "kg", "59.29", "per_colli", "59.29", "product"),
            ("Amandelmeel wit", 2, 1, 10, "kg", "148.51", "per_colli", "297.02", "product"),
            ("Kokos gemalen medium", 6, 1, 3, "kg", "24.66", "per_colli", "147.96", "product"),
            ("Rietsuiker Light", 1, 1, 25, "kg", "44.00", "per_colli", "44.00", "product"),
            ("Poedersuiker Riet", 4, 1, 10, "kg", "36.47", "per_colli", "145.88", "product"),
            ("Maiswafels", 1, 12, 120, "g", "0.91", "per_stuk", "10.92", "product"),
            ("Haverdrank Barista B", 10, 6, 1, "l", "2.03", "per_stuk", "121.80", "product"),
            ("Bezorgbijdrage", 1, None, None, "", "14.95", "regel_totaal", "14.95", "kosten"),
        ]
        regels = [
            _regel(
                ruwe_naam=naam,
                hoeveelheid=aantal,
                stuks_per_colli=spc,
                inhoud_per_stuk=inhoud,
                inhoud_eenheid=eenheid,
                prijs=prijs,
                prijs_soort=soort,
                bedrag=bedrag,
                regel_soort=regel_soort,
            )
            for naam, aantal, spc, inhoud, eenheid, prijs, soort, bedrag, regel_soort in rijen
        ]

        uitslag = controleer_bon(regels, Decimal("1235.68"))

        self.assertEqual(uitslag.aantal_rood, 0)
        self.assertEqual(uitslag.som, Decimal("1235.68"))
        self.assertEqual(uitslag.verschil, Decimal("0"))
        self.assertEqual(uitslag.status, BonStatus.ROND)


class PassendeSoortenTests(MadeFlowTestCase):
    """Welke prijs-lezingen komen op het bedrag van deze regel uit? De eval leunt hierop."""

    def test_eieren_kunnen_alleen_per_binnenste_stuk(self) -> None:
        soorten = passende_soorten(
            _regel(
                hoeveelheid=1,
                stuks_per_colli=1,
                inhoud_per_stuk=90,
                inhoud_eenheid="stuks",
                prijs="0.58",
                bedrag="52.20",
            )
        )

        self.assertEqual(soorten, {"per_stuk"})

    def test_bij_een_colli_van_een_stuk_vallen_drie_lezingen_samen(self) -> None:
        # 1 zak van 1x6 kg voor 20,40: per stuk, per colli en regeltotaal geven alle drie
        # hetzelfde getal. Dan valt er niets te kiezen en dus niets te corrigeren.
        soorten = passende_soorten(
            _regel(
                hoeveelheid=1,
                stuks_per_colli=1,
                inhoud_per_stuk=6,
                inhoud_eenheid="kg",
                prijs="20.40",
                bedrag="20.40",
            )
        )

        self.assertEqual(soorten, {"per_stuk", "per_colli", "regel_totaal"})

    def test_zonder_prijs_of_bedrag_past_er_niets(self) -> None:
        self.assertEqual(passende_soorten(_regel(hoeveelheid=1, bedrag="10.00")), set())
        self.assertEqual(passende_soorten(_regel(hoeveelheid=1, prijs="10.00")), set())

    def test_een_negatief_bedrag_levert_niets(self) -> None:
        self.assertEqual(
            passende_soorten(_regel(hoeveelheid=1, prijs="10.00", bedrag="-10.00")), set()
        )


class BedragVolgensSoortTests(MadeFlowTestCase):
    def test_bedrag_volgt_de_soort_en_is_none_als_het_niet_vaststaat(self) -> None:
        for soort, verwacht in [
            ("per_stuk", Decimal("36")),
            ("per_colli", Decimal("6")),
            ("regel_totaal", Decimal("3")),
            ("per_kg", None),
            ("", None),
        ]:
            with self.subTest(soort=soort):
                regel = RegelInvoer(
                    hoeveelheid=Decimal("2"),
                    stuks_per_colli=Decimal("6"),
                    prijs=Decimal("3"),
                    prijs_soort=soort,
                )
                self.assertEqual(bedrag_volgens_soort(regel), verwacht)
        self.assertIsNone(bedrag_volgens_soort(RegelInvoer(prijs_soort="per_stuk")))
