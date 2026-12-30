"""Grammen per receptversie: vergelijkkolom en wijzigingen in grammen (ADR-0023, B8c)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse

from recipes.models import Recipe, RecipeIngredient
from recipes.services.recept_proef import bewaar_proef, maak_proef, versies_overzicht
from recipes.services.recept_versie import huidige_versie
from recipes.services.recept_versie_grammen import (
    _op_scherm,
    grammen_van_versie,
    meet_recept_grammen,
    met_grammen,
)
from recipes.services.recipe_create import ComponentInput, IngredientInput
from recipes.tests.test_services_recept_versie import VersieBasis


class VersieGrammenTests(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        # Een desem met inhoud: de motor rekent een leeg subrecept met zijn vangnet als 0 g, terwijl
        # pas_toe zijn percentage in de noemer telt (R7a: de motor rekent op de rekenwijze).
        from recipes.services.calc.batch_vullen import vul_batch_g

        for i, ing in enumerate((self.bloem, self.water)):
            RecipeIngredient.objects.create(
                recipe=self.desem,
                ingredient=ing,
                percentage=Decimal("100"),
                is_flour=i == 0,
                display_order=i,
            )
        Recipe.objects.filter(pk=self.brood.pk).update(batch_g=None)
        self.brood.refresh_from_db()
        vul_batch_g(self.brood)
        self.brood.refresh_from_db()

    def _structuur(self, water_pct: str) -> dict[str, object]:
        return {
            "name": "V-brood",
            "input_mode": "gram",
            "ingredient_inputs": [
                IngredientInput("V-bloem", Decimal("100"), Decimal("3800"), "gram", True),
                IngredientInput(
                    "V-water", Decimal(water_pct), Decimal("2660"), "gram", display_order=1
                ),
            ],
            "component_inputs": [
                ComponentInput(
                    child_recipe_id=self.desem.pk,
                    role="voorbereiding",
                    amount_grams=Decimal("939"),
                    percentage=Decimal("24.71"),
                )
            ],
            "preparation_steps": [{"instruction": "Kneden", "duration_minutes": 10}],
        }

    def _water(self, meting: dict[str, object]) -> Decimal:
        regels = meting["regels"]
        assert isinstance(regels, list)
        return Decimal(next(r["gram"] for r in regels if r["naam"] == "V-water"))

    def test_grammen_zonder_schrijven_en_zoals_de_oude_weg(self) -> None:
        """R14c: proef als stand in het geheugen; zelfde grammen als herstellen en terugdraaien
        (de terugval bij een deeg dat niet eenduidig is, tot R7c)."""
        from unittest import mock

        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        from recipes.services.calc.stand import NietEenduidig
        from recipes.tests.test_services_recept_versie_dag import _schrijvend

        proef = maak_proef(self.brood, "nat")
        bewaar_proef(proef, self._structuur("80"))
        with CaptureQueriesContext(connection) as queries:
            nieuw = grammen_van_versie(proef)
        self.assertEqual(_schrijvend(queries), [])
        with mock.patch(
            "recipes.services.recept_versie_dag.bekijk_standen",
            side_effect=NietEenduidig("niet eenduidig"),
        ):
            oud = grammen_van_versie(proef)
        self.assertEqual(nieuw, oud)
        self.assertNotIn("fout", nieuw)

    def test_query_telling_grammen_van_versie(self) -> None:
        """Baseline vóór R14c: 48 query's; nu 17 (``docs/reference/query-baselines.md``)."""
        proef = maak_proef(self.brood, "nat")
        bewaar_proef(proef, self._structuur("80"))
        with self.assertNumQueries(17):
            grammen_van_versie(proef)

    def test_proef_rekent_zijn_eigen_grammen_en_raakt_live_niet(self) -> None:
        proef = maak_proef(self.brood, "nat")
        bewaar_proef(proef, self._structuur("80"))
        live = huidige_versie(self.brood)

        nat, nu = grammen_van_versie(proef), grammen_van_versie(live)

        self.assertGreater(self._water(nat), self._water(nu))
        self.assertEqual(
            RecipeIngredient.objects.get(recipe=self.brood, ingredient=self.water).amount_grams,
            Decimal("2660"),
        )
        self.assertEqual(nat["aantal"], 10)

    def test_wijziging_krijgt_de_grammen_van_basis_en_proef(self) -> None:
        proef = maak_proef(self.brood, "nat")
        bewaar_proef(proef, self._structuur("80"))
        proef.refresh_from_db()

        water = next(w for w in proef.wijzigingen if w["naam"] == "V-water")
        self.assertEqual(water["veld"], "maat", proef.wijzigingen)
        self.assertIsNotNone(water["gram_oud"])
        self.assertGreater(Decimal(water["gram_nieuw"]), Decimal(water["gram_oud"]))

    def test_terug_naar_een_eerdere_versie_toont_meteen_wat_terugkomt(self) -> None:
        from recipes.services.recept_in_gebruik import neem_in_gebruik

        v1 = huidige_versie(self.brood) or maak_proef(self.brood, "x").basis
        proef = maak_proef(self.brood, "nat")
        bewaar_proef(proef, self._structuur("80"))
        proef.refresh_from_db()
        neem_in_gebruik(proef, geladen_bijgewerkt=proef.bijgewerkt)

        terug = maak_proef(self.brood, "terug naar v1", basis=v1)

        water = next(w for w in terug.wijzigingen if w["naam"] == "V-water")
        self.assertGreater(Decimal(water["gram_oud"]), Decimal(water["gram_nieuw"]))

    def test_onderdeel_totaal_telt_de_koppeling_mee(self) -> None:
        meting = meet_recept_grammen(self.brood)
        self.assertIn(str(self.brood.pk), meting["onderdelen"])

    def test_met_grammen_laat_andere_wijzigingen_ongemoeid(self) -> None:
        w = [
            {"soort": "regel", "naam": "Zout", "veld": "maat", "oud": "2.95", "nieuw": "3.44"},
            {"soort": "recept", "naam": "", "veld": "final_weight", "oud": "850", "nieuw": "851"},
        ]
        oud = {"regels": [{"recept_id": 1, "naam": "Zout", "gram": "6.84"}]}
        nieuw = {"regels": [{"recept_id": 1, "naam": "Zout", "gram": "8.00"}]}

        uit = met_grammen(w, 1, oud, nieuw)

        self.assertEqual((uit[0]["gram_oud"], uit[0]["gram_nieuw"]), ("6.84", "8.00"))
        self.assertNotIn("gram_oud", uit[1])

    def test_meer_bloem_toont_de_bloem_en_niet_wat_alleen_in_procent_verschoof(self) -> None:
        """Kopie 27 nov 2026: bloem 390 -> 500 g gaf "Water 53 -> 41 %", "Zout", "Tarwe voordeeg"
        en geen bloem. Water, zout en voordeeg bleven op het scherm gelijk in grammen."""
        w = [
            {"soort": "regel", "naam": "Water", "veld": "maat", "oud": "53.01", "nieuw": "41.40"},
            {"soort": "regel", "naam": "Zout", "veld": "maat", "oud": "2.95", "nieuw": "2.30"},
            {
                "soort": "koppeling",
                "naam": "Voordeeg",
                "veld": "maat",
                "oud": "84.78",
                "nieuw": "66.20",
            },
            {
                "soort": "recept",
                "naam": "",
                "veld": "final_weight",
                "oud": "817.39",
                "nieuw": "912.64",
            },
        ]
        oud = {
            "regels": [
                {"recept_id": 1, "naam": "Tarwebloem", "gram": "390.00"},
                {"recept_id": 1, "naam": "Water", "gram": "206.98"},
                {"recept_id": 1, "naam": "Zout", "gram": "11.52"},
            ],
            "onderdelen": {"7": "330.80"},
        }
        nieuw = {
            "regels": [
                {"recept_id": 1, "naam": "Tarwebloem", "gram": "500.00"},
                {"recept_id": 1, "naam": "Water", "gram": "207.01"},
                {"recept_id": 1, "naam": "Zout", "gram": "11.50"},
            ],
            "onderdelen": {"7": "331.10"},
        }

        uit = met_grammen(w, 1, oud, nieuw, {"Voordeeg": 7})

        self.assertEqual([x["naam"] or x["veld"] for x in uit], ["Tarwebloem", "final_weight"])
        bloem = uit[0]
        self.assertEqual((bloem["gram_oud"], bloem["gram_nieuw"]), ("390.00", "500.00"))

    def test_alleen_stuksgewicht_anders_toont_geen_meegeschaalde_regels(self) -> None:
        """Koude blik R3, besluit productowner 27 nov 2026 (2a): stuksgewicht 817 -> 750 g schaalt alle
        regels mee; de lijst noemt alleen het stuksgewicht, plus een regel waarvan het aandeel
        echt veranderde (zout)."""
        w = [{"soort": "recept", "naam": "", "veld": "final_weight", "oud": "817", "nieuw": "750"}]
        f = Decimal("750") / Decimal("817")
        oud = {
            "totaal_deeg": "940",
            "regels": [
                {"recept_id": 1, "naam": "Tarwebloem", "gram": "390"},
                {"recept_id": 1, "naam": "Water", "gram": "207"},
                {"recept_id": 1, "naam": "Zout", "gram": "12"},
            ],
        }
        nieuw = {
            "totaal_deeg": str(Decimal("940") * f),
            "regels": [
                {"recept_id": 1, "naam": "Tarwebloem", "gram": str(Decimal("390") * f)},
                {"recept_id": 1, "naam": "Water", "gram": str(Decimal("207") * f)},
                {"recept_id": 1, "naam": "Zout", "gram": "14"},
            ],
        }

        uit = met_grammen(w, 1, oud, nieuw)

        self.assertEqual([x["naam"] or x["veld"] for x in uit], ["Zout", "final_weight"])

    def test_batchgewicht_gezet_en_een_regel_gewijzigd_noemt_alleen_die_regel(self) -> None:
        """Nalooplijst 4 dec 2026: in één versie de batch op 50 kg gezet en 2 kg water erbij. Het
        hele recept staat dan op een andere schaal (156 g water werd 21288 g) en het totaal groeide
        ook nog; de lijst noemde elke regel. Nu: de regels die samen meeschaalden vallen weg, en
        de gewijzigde regel staat er met zijn gewicht in de versie in gebruik (productowner "3a", 10 dec
        2026: niet omgerekend naar de nieuwe schaal)."""
        water_w: dict[str, object] = {
            "soort": "regel",
            "naam": "Water",
            "veld": "maat",
            "oud": "65",
            "nieuw": "71.74",
        }
        kuip_w: dict[str, object] = {
            "soort": "recept",
            "naam": "",
            "veld": "batch_gewicht",
            "oud": None,
            "nieuw": "52000",
        }
        w = [water_w, kuip_w]
        oud = {
            "totaal_deeg": "404.25",
            "regels": [
                {"recept_id": 1, "naam": "Patentbloem", "gram": "239.91"},
                {"recept_id": 1, "naam": "Water", "gram": "155.94"},
                {"recept_id": 1, "naam": "Zout", "gram": "4.80"},
                {"recept_id": 1, "naam": "Gist", "gram": "3.60"},
            ],
        }
        nieuw = {
            "totaal_deeg": "52000.00",
            "regels": [
                {"recept_id": 1, "naam": "Patentbloem", "gram": "29673.59"},
                {"recept_id": 1, "naam": "Water", "gram": "21288.00"},
                {"recept_id": 1, "naam": "Zout", "gram": "593.47"},
                {"recept_id": 1, "naam": "Gist", "gram": "445.10"},
            ],
        }

        uit = met_grammen(w, 1, oud, nieuw)

        self.assertEqual([x["naam"] or x["veld"] for x in uit], ["Water", "batch_gewicht"])
        water = uit[0]
        self.assertEqual(water["gram_nieuw"], "21288.00")
        # Het water van de versie in gebruik zelf, niet 19,29 kg op de schaal van de nieuwe batch.
        self.assertEqual(water["gram_oud"], "155.94")

    def test_kuip_gezet_en_zout_gewijzigd_ook_als_een_kleine_regel_toevallig_past(self) -> None:
        """Koude blik 4 dec 2026: kuip 50 kg gezet en zout 2 -> 2,2 %. De gist rondde onder de
        verhouding van de totalen toevallig gelijk af; daardoor bleef elke grote regel op de oude
        schaal staan ("Bloem 215 g -> 26,567 kg")."""
        w: list[dict[str, Any]] = [
            {"soort": "regel", "naam": "Zout", "veld": "maat", "oud": "2", "nieuw": "2.2"}
        ]
        oud = {
            "totaal_deeg": "404.25",
            "regels": [
                {"recept_id": 1, "naam": "Bloem", "gram": "214.80"},
                {"recept_id": 1, "naam": "Water", "gram": "171.84"},
                {"recept_id": 1, "naam": "Olie", "gram": "10.74"},
                {"recept_id": 1, "naam": "Zout", "gram": "4.30"},
                {"recept_id": 1, "naam": "Gist", "gram": "2.58"},
            ],
        }
        f = Decimal("50000") / Decimal("404.25")
        cent = Decimal("0.01")
        bloem = Decimal("214.80") * f * Decimal("0.99893")
        nieuw = {
            "totaal_deeg": "50000.00",
            "regels": [
                {"recept_id": 1, "naam": "Bloem", "gram": str(bloem.quantize(cent))},
                {
                    "recept_id": 1,
                    "naam": "Water",
                    "gram": str((bloem * Decimal("0.8")).quantize(cent)),
                },
                {
                    "recept_id": 1,
                    "naam": "Olie",
                    "gram": str((bloem * Decimal("0.05")).quantize(cent)),
                },
                {
                    "recept_id": 1,
                    "naam": "Zout",
                    "gram": str((bloem * Decimal("0.022")).quantize(cent)),
                },
                # De gist op de verhouding van de totalen: toevallig gelijk na afronden.
                {"recept_id": 1, "naam": "Gist", "gram": str((Decimal("2.58") * f).quantize(cent))},
            ],
        }

        uit = met_grammen(w, 1, oud, nieuw)

        namen = [x["naam"] for x in uit]
        self.assertIn("Zout", namen)
        self.assertNotIn("Bloem", namen)
        self.assertNotIn("Water", namen)
        self.assertNotIn("Olie", namen)

    def test_percentage_getypt_bij_gelijke_batch_blijft_in_echte_grammen(self) -> None:
        """Zout 2 -> 2,5 % bij een vaste batch: het water bleef staan, bloem en gist vingen het op.
        Het water is dan het anker; de regels worden niet naar een andere schaal omgerekend."""
        w = [{"soort": "regel", "naam": "Zout", "veld": "maat", "oud": "2", "nieuw": "2.5"}]
        oud = {
            "totaal_deeg": "52000.00",
            "regels": [
                {"recept_id": 1, "naam": "Patentbloem", "gram": "29673.59"},
                {"recept_id": 1, "naam": "Water", "gram": "21288.00"},
                {"recept_id": 1, "naam": "Zout", "gram": "593.47"},
                {"recept_id": 1, "naam": "Gist", "gram": "445.10"},
            ],
        }
        nieuw = {
            "totaal_deeg": "52000.00",
            "regels": [
                {"recept_id": 1, "naam": "Patentbloem", "gram": "29530.94"},
                {"recept_id": 1, "naam": "Water", "gram": "21288.00"},
                {"recept_id": 1, "naam": "Zout", "gram": "738.27"},
                {"recept_id": 1, "naam": "Gist", "gram": "442.96"},
            ],
        }

        uit = met_grammen(w, 1, oud, nieuw)

        self.assertEqual(sorted(x["naam"] for x in uit), ["Gist", "Patentbloem", "Zout"])
        zout = next(x for x in uit if x["naam"] == "Zout")
        self.assertEqual((zout["gram_oud"], zout["gram_nieuw"]), ("593.47", "738.27"))

    def test_percentage_getypt_zonder_anker_noemt_elke_regel_in_echte_grammen(self) -> None:
        """Zout 2 -> 2,5 % bij een vaste batch, zonder regel die blijft staan: bloem, water en gist
        zakken elk een fractie. De batch is gelijk, dus er wordt niet omgerekend: de lijst noemt
        wat de bakker op het scherm zag veranderen (seed, 4 dec 2026)."""
        w = [{"soort": "regel", "naam": "Zout", "veld": "maat", "oud": "2", "nieuw": "2.5"}]
        oud = {
            "totaal_deeg": "52000.17",
            "regels": [
                {"recept_id": 1, "naam": "Patentbloem", "gram": "29673.59"},
                {"recept_id": 1, "naam": "Water", "gram": "21288.01"},
                {"recept_id": 1, "naam": "Zout", "gram": "593.47"},
                {"recept_id": 1, "naam": "Gist", "gram": "445.10"},
            ],
        }
        nieuw = {
            "totaal_deeg": "52000.17",
            "regels": [
                {"recept_id": 1, "naam": "Patentbloem", "gram": "29589.16"},
                {"recept_id": 1, "naam": "Water", "gram": "21227.44"},
                {"recept_id": 1, "naam": "Zout", "gram": "739.73"},
                {"recept_id": 1, "naam": "Gist", "gram": "443.84"},
            ],
        }

        uit = met_grammen(w, 1, oud, nieuw)

        self.assertEqual(sorted(x["naam"] for x in uit), ["Gist", "Patentbloem", "Water", "Zout"])
        zout = next(x for x in uit if x["naam"] == "Zout")
        self.assertEqual((zout["gram_oud"], zout["gram_nieuw"]), ("593.47", "739.73"))

    def test_afronding_volgt_het_scherm_onder_20_g_een_decimaal_halven_naar_boven(self) -> None:
        """R6 en koude blik R3 punt 5: 2,50 -> 2,40 g toont het scherm als 2,5 -> 2,4 (wel in de
        lijst); 10,92 en 10,94 tonen allebei 10,9 (niet in de lijst)."""
        w = [
            {"soort": "regel", "naam": "Gist", "veld": "maat", "oud": "0.64", "nieuw": "0.62"},
            {"soort": "regel", "naam": "Zout", "veld": "maat", "oud": "2.80", "nieuw": "2.81"},
        ]
        oud = {
            "regels": [
                {"recept_id": 1, "naam": "Gist", "gram": "2.50"},
                {"recept_id": 1, "naam": "Zout", "gram": "10.92"},
            ]
        }
        nieuw = {
            "regels": [
                {"recept_id": 1, "naam": "Gist", "gram": "2.40"},
                {"recept_id": 1, "naam": "Zout", "gram": "10.94"},
            ]
        }

        uit = met_grammen(w, 1, oud, nieuw)

        self.assertEqual([x["naam"] for x in uit], ["Gist"])
        self.assertEqual(_op_scherm("2.45"), Decimal("2.5"))
        self.assertEqual(_op_scherm("20.5"), Decimal("21"))

    def test_overzicht_noemt_wie_de_versie_maakte(self) -> None:
        maak_proef(self.brood, "nat", actor=self.user)
        door = {v["naam"]: v["door"] for v in versies_overzicht(self.brood)}
        self.assertTrue(door["nat"])


class VersieGrammenApiTests(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])

    def test_grammen_van_een_versie_en_404_zonder_schakelaar(self) -> None:
        proef = maak_proef(self.brood, "nat")
        url = reverse("recipes:api_recept_versie_grammen", args=[self.brood.pk, proef.pk])

        antwoord = self.client.get(url)
        self.assertEqual(antwoord.status_code, 200)
        self.assertEqual(antwoord.json()["nummer"], proef.nummer)
        self.assertTrue(antwoord.json()["regels"])

        self.tenant.receptversies_aan = False
        self.tenant.save(update_fields=["receptversies_aan"])
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_desem_in_procenten_die_meeschuift_staat_in_de_wijzigingen(self) -> None:
        """Klikproef 9 dec 2026, ronde 4: water 70 -> 72 % bij een vast stuk. De desem blijft 12 %
        van het meel en wordt 60 -> 59 g; de lijst noemde hem niet (alleen een regel kreeg zo'n
        gram-wijziging erbij)."""
        w = [{"soort": "regel", "naam": "Water", "veld": "maat", "oud": "70", "nieuw": "72"}]
        oud = {
            "totaal_deeg": "920.00",
            "regels": [
                {"recept_id": 1, "naam": "Tarwebloem", "gram": "400.00"},
                {"recept_id": 1, "naam": "Water", "gram": "350.00"},
                {"recept_id": 1, "naam": "Zout", "gram": "10.00"},
            ],
            "onderdelen": {"1": "920.00", "896": "60.00"},
        }
        nieuw = {
            "totaal_deeg": "920.00",
            "regels": [
                {"recept_id": 1, "naam": "Tarwebloem", "gram": "394.84"},
                {"recept_id": 1, "naam": "Water", "gram": "355.30"},
                {"recept_id": 1, "naam": "Zout", "gram": "9.87"},
            ],
            "onderdelen": {"1": "920.00", "896": "59.22"},
        }

        uit = met_grammen(w, 1, oud, nieuw, {"Tarwedesem": 896})

        desem = [x for x in uit if x["naam"] == "Tarwedesem"]
        self.assertEqual(len(desem), 1)
        self.assertEqual(desem[0]["soort"], "koppeling")
        self.assertEqual((desem[0]["gram_oud"], desem[0]["gram_nieuw"]), ("60.00", "59.22"))

    def test_koppeling_met_gelijk_gewicht_blijft_weg(self) -> None:
        w = [{"soort": "regel", "naam": "Zout", "veld": "maat", "oud": "2", "nieuw": "2.5"}]
        oud = {
            "regels": [{"recept_id": 1, "naam": "Zout", "gram": "8.00"}],
            "onderdelen": {"7": "100.00"},
        }
        nieuw = {
            "regels": [{"recept_id": 1, "naam": "Zout", "gram": "10.00"}],
            "onderdelen": {"7": "100.00"},
        }
        uit = met_grammen(w, 1, oud, nieuw, {"Poolish": 7})
        self.assertEqual([x["naam"] for x in uit], ["Zout"])
