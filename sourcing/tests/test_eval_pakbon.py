"""Tests voor de eval-set: de vergelijker en het ``eval_pakbon``-command.

Geen netwerk en geen model-call: de vergelijker is puur en het command leest alleen
bestanden. De eval-run zelf (blinde agent per bon) staat nooit in deze suite.
"""

from __future__ import annotations

import json
import tempfile
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError

from core.test_base import MadeFlowTestCase
from sourcing.eval.vergelijk import VELDEN, naar_invoer_uit_waarheid, vergelijk_bon
from sourcing.management.commands.eval_pakbon import kies_bonnen, laad_bonnen, lees_antwoord
from sourcing.services.pakbon_controle import BonStatus, controleer_bon

_WAARHEID = Path(__file__).resolve().parents[1] / "eval" / "waarheid.json"
# In de interne checkout (herkenbaar aan deploy/madeflow.mk) moet de set er wel zijn.
_INTERN = (Path(__file__).resolve().parents[2] / "deploy" / "madeflow.mk").is_file()


def _waarheid_regel(**velden: Any) -> dict[str, Any]:
    """Een waarheid-regel met alle velden gevuld; de test zet alleen wat afwijkt."""
    basis: dict[str, Any] = {
        "ruwe_naam": "Roomboter 10 kg",
        "hoeveelheid": 2,
        "eenheid": "doos",
        "stuks_per_colli": 1,
        "inhoud_per_stuk": 10,
        "inhoud_eenheid": "kg",
        "prijs": 82.88,
        "prijs_soort": "per_colli",
        "bedrag": 165.76,
        "regel_soort": "product",
    }
    basis.update(velden)
    return basis


def _gelezen(**velden: Any) -> SimpleNamespace:
    """Wat het model ervan maakte; standaard exact gelijk aan ``_waarheid_regel``."""
    return SimpleNamespace(**_waarheid_regel(**velden))


def _bon(regels: list[dict[str, Any]], bon_id: int = 10) -> dict[str, Any]:
    return {"bon_id": bon_id, "transcriptie": "geverifieerd", "regels": regels}


class VergelijkBonTests(MadeFlowTestCase):
    def test_perfecte_bon_heeft_geen_enkele_fout(self) -> None:
        score = vergelijk_bon(_bon([_waarheid_regel()]), [_gelezen()])

        self.assertTrue(score.rond)
        self.assertEqual(score.velden_fout, 0)
        self.assertEqual(score.velden_totaal, len(VELDEN))

    def test_naam_mag_afwijken_zolang_de_canonieke_sleutel_gelijk_is(self) -> None:
        # 'BIO Roomboter 10kg' en 'Roomboter 10 kg' zijn hetzelfde product.
        score = vergelijk_bon(_bon([_waarheid_regel()]), [_gelezen(ruwe_naam="BIO Roomboter 10kg")])

        self.assertNotIn("ruwe_naam", score.regels[0].fouten)

    def test_enkelvoud_en_meervoud_van_een_eenheid_zijn_gelijk(self) -> None:
        # De ene bon drukt "Zakken", de andere "zak"; dat is dezelfde eenheid.
        waarheid = _waarheid_regel(eenheid="zak")

        score = vergelijk_bon(_bon([waarheid]), [_gelezen(eenheid="Zakken")])

        self.assertNotIn("eenheid", score.regels[0].fouten)

    def test_een_echt_andere_eenheid_blijft_fout(self) -> None:
        score = vergelijk_bon(_bon([_waarheid_regel(eenheid="zak")]), [_gelezen(eenheid="doos")])

        self.assertIn("eenheid", score.regels[0].fouten)

    def test_een_afgekapte_omschrijving_mag_voluit_of_korter(self) -> None:
        # Op het papier staat "Verwerkingsappel (De Merkens"; het product is
        # "Verwerkingsappel". Elke lezing daartussenin is goed.
        waarheid = _waarheid_regel(
            ruwe_naam="Verwerkingsappel", naam_gedrukt="Verwerkingsappel (De Merkens"
        )
        for gelezen_naam in (
            "Verwerkingsappel",
            "Verwerkingsappel (De",
            "Verwerkingsappel (De Merkens",
        ):
            score = vergelijk_bon(_bon([waarheid]), [_gelezen(ruwe_naam=gelezen_naam)])

            self.assertNotIn("ruwe_naam", score.regels[0].fouten, gelezen_naam)

    def test_korter_dan_de_productnaam_blijft_fout(self) -> None:
        # "Rietsuiker" waar "Rietsuiker Light" staat is een ander product en dus een andere
        # alias; dat mag de kolombreedte-regel niet goedkeuren.
        waarheid = _waarheid_regel(ruwe_naam="Rietsuiker Light", naam_gedrukt="Rietsuiker Light")

        score = vergelijk_bon(_bon([waarheid]), [_gelezen(ruwe_naam="Rietsuiker")])

        self.assertIn("ruwe_naam", score.regels[0].fouten)

    def test_tekst_uit_een_andere_kolom_erbij_is_fout(self) -> None:
        # De merknaam staat in zijn eigen kolom; die erbij plakken levert een andere alias.
        waarheid = _waarheid_regel(
            ruwe_naam="Sinaasappel schilsch", naam_gedrukt="Sinaasappel schilsch"
        )

        score = vergelijk_bon(
            _bon([waarheid]), [_gelezen(ruwe_naam="Sinaasappel schilsch Valencia")]
        )

        self.assertIn("ruwe_naam", score.regels[0].fouten)

    def test_bij_een_regel_van_nul_euro_is_elke_passende_soort_goed(self) -> None:
        # Emballageregel: prijs 0,00 en bedrag 0,00. Dan valt er geen soort vast te stellen
        # (waarheid leeg) en is elke lezing die rondrekent goed.
        waarheid = _waarheid_regel(
            ruwe_naam="Veilingkrat groot",
            hoeveelheid=7,
            stuks_per_colli=None,
            inhoud_per_stuk=None,
            inhoud_eenheid="",
            prijs=0.00,
            prijs_soort="",
            bedrag=0.00,
            regel_soort="emballage",
        )

        score = vergelijk_bon(
            _bon([waarheid]), [_gelezen(**{**waarheid, "prijs_soort": "per_colli"})]
        )

        self.assertNotIn("prijs_soort", score.regels[0].fouten)

    def test_getal_klopt_tot_op_de_duizendste(self) -> None:
        binnen = vergelijk_bon(_bon([_waarheid_regel()]), [_gelezen(prijs=82.8805)])
        buiten = vergelijk_bon(_bon([_waarheid_regel()]), [_gelezen(prijs=82.882)])

        self.assertNotIn("prijs", binnen.regels[0].fouten)
        self.assertEqual(buiten.regels[0].fouten["prijs"], ("82.88", "82.882"))

    def test_verkeerde_prijs_soort_is_fout(self) -> None:
        # Eieren: per colli gelezen geeft 1 x 0,58 = 0,58 en het bedrag is 52,20. Die lezing
        # rekent niet rond, dus is het een echte leesfout.
        eieren = {
            "ruwe_naam": "Eieren bruin 90 stuk",
            "hoeveelheid": 1,
            "eenheid": "",
            "stuks_per_colli": 1,
            "inhoud_per_stuk": 90,
            "inhoud_eenheid": "stuks",
            "prijs": 0.58,
            "prijs_soort": "per_stuk",
            "bedrag": 52.20,
            "regel_soort": "product",
        }
        gelezen = SimpleNamespace(**{**eieren, "prijs_soort": "per_colli"})

        score = vergelijk_bon(_bon([eieren]), [gelezen])

        self.assertEqual(score.regels[0].fouten["prijs_soort"], ("per_stuk", "per_colli"))
        self.assertFalse(score.rond)

    def test_een_soort_die_net_zo_goed_rondrekent_is_geen_fout(self) -> None:
        # Roomboter 2 x 1x10 kg, 82,88, bedrag 165,76: "per stuk" en "per colli" geven
        # hetzelfde getal. Dan is het label een woordkeuze, geen leesfout.
        score = vergelijk_bon(_bon([_waarheid_regel()]), [_gelezen(prijs_soort="per_stuk")])

        self.assertNotIn("prijs_soort", score.regels[0].fouten)
        self.assertTrue(score.rond)

    def test_niet_gelezen_veld_telt_als_fout(self) -> None:
        # Prompt v1 leest geen bedrag: dat moet de nulmeting laten zien, niet wegvallen.
        score = vergelijk_bon(_bon([_waarheid_regel()]), [_gelezen(bedrag=None)])

        self.assertEqual(score.regels[0].fouten["bedrag"], ("165.76", "leeg"))

    def test_verschoven_prijs_geeft_een_fout_per_verschoven_veld(self) -> None:
        # De bon van 9 sep: de prijs van de regel erboven waait over naar de volgende regel.
        waarheid = [
            _waarheid_regel(ruwe_naam="Roomboter 10 kg", prijs=82.88, bedrag=165.76),
            _waarheid_regel(ruwe_naam="Eieren bruin 90 stuk", prijs=0.58, bedrag=52.20),
        ]
        gelezen = [
            _gelezen(ruwe_naam="Roomboter 10 kg", prijs=82.88, bedrag=None),
            _gelezen(ruwe_naam="Eieren bruin 90 stuk", prijs=82.88, bedrag=None),
        ]

        score = vergelijk_bon(_bon(waarheid), gelezen)

        self.assertEqual(set(score.regels[0].fouten), {"bedrag"})
        self.assertEqual(set(score.regels[1].fouten), {"prijs", "bedrag"})

    def test_regels_worden_op_volgorde_en_op_naam_gematcht(self) -> None:
        # Een regel te veel schuift alles op: dat mag nooit één stille afwijking zijn.
        waarheid = [
            _waarheid_regel(ruwe_naam="Roomboter 10 kg"),
            _waarheid_regel(ruwe_naam="Eieren bruin 90 stuk"),
        ]
        gelezen = [
            _gelezen(ruwe_naam="Eieren bruin 90 stuk"),
            _gelezen(ruwe_naam="Roomboter 10 kg"),
        ]

        score = vergelijk_bon(_bon(waarheid), gelezen)

        self.assertIn("ruwe_naam", score.regels[0].fouten)
        self.assertIn("ruwe_naam", score.regels[1].fouten)
        self.assertTrue(score.regels[0].verschoven)
        self.assertTrue(score.regels[1].verschoven)

    def test_ontbrekende_regel_telt_als_fout_op_de_bon(self) -> None:
        waarheid = [_waarheid_regel(), _waarheid_regel(ruwe_naam="Eieren bruin 90 stuk")]

        score = vergelijk_bon(_bon(waarheid), [_gelezen()])

        self.assertEqual(score.ontbrekende_regels, 1)
        self.assertFalse(score.rond)

    def test_extra_regel_telt_als_fout_op_de_bon(self) -> None:
        score = vergelijk_bon(_bon([_waarheid_regel()]), [_gelezen(), _gelezen()])

        self.assertEqual(score.extra_regels, 1)
        self.assertFalse(score.rond)

    def test_bon_zonder_antwoord_is_niet_gelezen(self) -> None:
        score = vergelijk_bon(_bon([_waarheid_regel()]), None)

        self.assertFalse(score.gelezen)
        self.assertFalse(score.rond)


class WaarheidBestandTests(MadeFlowTestCase):
    def test_meegeleverde_waarheid_is_leesbaar_en_heeft_negen_bonnen(self) -> None:
        if not _INTERN and not _WAARHEID.is_file():
            self.skipTest("de eigen evaluatieset (waarheid.json) zit niet in de open versie")
        bonnen = laad_bonnen()

        self.assertEqual(len(bonnen), 9)
        self.assertEqual({str(b["bon_id"]) for b in bonnen}, {str(i) for i in range(4, 13)})

    def test_alleen_geverifieerde_bonnen_tellen_mee(self) -> None:
        bonnen = [
            {"bon_id": 1, "transcriptie": "geverifieerd", "regels": []},
            {"bon_id": 2, "transcriptie": "concept", "regels": []},
            {"bon_id": 3, "regels": []},
        ]

        gekozen, meldingen = kies_bonnen(bonnen)

        self.assertEqual([b["bon_id"] for b in gekozen], [1])
        self.assertEqual(len(meldingen), 2)
        self.assertIn("nog concept", meldingen[0])
        self.assertIn("nog open", meldingen[1])

    def test_bon_filter_kiest_op_id_of_bestandsnaam(self) -> None:
        bonnen = [
            {"bon_id": 10, "bestand": "a.jpg", "transcriptie": "geverifieerd", "regels": []},
            {"bon_id": 11, "bestand": "b.jpg", "transcriptie": "geverifieerd", "regels": []},
        ]

        op_id, _ = kies_bonnen(bonnen, bon_filter="11")
        op_naam, _ = kies_bonnen(bonnen, bon_filter="a.jpg")

        self.assertEqual([b["bon_id"] for b in op_id], [11])
        self.assertEqual([b["bon_id"] for b in op_naam], [10])


class LeesAntwoordTests(MadeFlowTestCase):
    """Het agent-antwoord gaat door dezelfde map-weg als de worker, niet door een eigen parser."""

    def test_antwoord_wordt_genormaliseerd_zoals_de_worker_doet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bon_map = Path(tmp)
            (bon_map / "antwoord.json").write_text(
                json.dumps(
                    {
                        "leverancier": "BD-Totaal",
                        "leesbaar": True,
                        "document_bio": True,
                        "regels": [
                            {
                                "ruwe_naam": "Tarwebloem BIO 25kg",
                                "hoeveelheid": 2,
                                "eenheid": "zak",
                                "is_organic": False,
                                "zeker": True,
                            }
                        ],
                    }
                )
            )

            regels = lees_antwoord(bon_map)

        assert regels is not None
        self.assertEqual(len(regels), 1)
        # Normalisatie: maat uit de naam naar inhoud, bio-woord eruit, document_bio telt.
        self.assertEqual(regels[0].ruwe_naam, "Tarwebloem")
        self.assertEqual(regels[0].inhoud_per_stuk, 25.0)
        self.assertEqual(regels[0].inhoud_eenheid, "kg")
        self.assertTrue(regels[0].is_organic)

    def test_ontbrekend_antwoord_is_niet_gelezen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(lees_antwoord(Path(tmp)))

    def test_ongeldige_json_is_niet_gelezen_en_crasht_niet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "antwoord.json").write_text("{dit is geen json")

            self.assertIsNone(lees_antwoord(Path(tmp)))

    def test_onleesbaar_verklaarde_bon_is_niet_gelezen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "antwoord.json").write_text(json.dumps({"leesbaar": False, "regels": []}))

            self.assertIsNone(lees_antwoord(Path(tmp)))


class EvalCommandTests(MadeFlowTestCase):
    def _waarheid(self, tmp: Path, bonnen: list[dict[str, Any]]) -> Path:
        pad = tmp / "waarheid.json"
        pad.write_text(json.dumps({"bonnen": bonnen}))
        return pad

    def test_pakket_zonder_fotos_meldt_en_crasht_niet(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            waarheid = self._waarheid(
                root,
                [
                    {
                        "bon_id": 10,
                        "bestand": "ontbreekt.jpg",
                        "transcriptie": "geverifieerd",
                        "regels": [],
                    }
                ],
            )
            uit = StringIO()
            with (
                patch("sourcing.management.commands.eval_pakbon.WAARHEID_PAD", waarheid),
                patch("sourcing.management.commands.eval_pakbon.BONNEN_DIR", root / "bonnen"),
            ):
                call_command("eval_pakbon", "pakket", "--uit", str(root / "pakket"), stdout=uit)

        uitvoer = uit.getvalue()
        self.assertIn("foto ontbreekt", uitvoer)
        self.assertIn("haal_eval_bonnen.sh", uitvoer)

    def test_pakket_schrijft_prompt_schema_beeld_en_instructie(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bonnen_dir = root / "bonnen"
            bonnen_dir.mkdir()
            (bonnen_dir / "bon.jpg").write_bytes(b"fake-jpeg-bytes")
            waarheid = self._waarheid(
                root,
                [
                    {
                        "bon_id": 10,
                        "bestand": "bon.jpg",
                        "transcriptie": "geverifieerd",
                        "regels": [],
                    }
                ],
            )
            doel = root / "pakket"
            with (
                patch("sourcing.management.commands.eval_pakbon.WAARHEID_PAD", waarheid),
                patch("sourcing.management.commands.eval_pakbon.BONNEN_DIR", bonnen_dir),
                patch(
                    "sourcing.management.commands.eval_pakbon.voorbewerk",
                    return_value=b"voorbewerkte-bytes",
                ),
            ):
                call_command("eval_pakbon", "pakket", "--uit", str(doel), stdout=StringIO())

            bon_map = doel / "bon_10"
            self.assertTrue((bon_map / "prompt.txt").is_file())
            self.assertTrue((bon_map / "schema.json").is_file())
            self.assertTrue((bon_map / "instructie.md").is_file())
            # Het beeld gaat voorbewerkt mee (rechtop, op de modellimiet), niet als
            # bestandsbytes: anders meet de eval iets anders dan de app verstuurt.
            self.assertEqual((bon_map / "beeld.jpg").read_bytes(), b"voorbewerkte-bytes")
            # De agent mag de waarheid nooit in het pakket vinden.
            self.assertEqual(list(doel.rglob("waarheid.json")), [])

    def test_score_met_waarheid_in_de_map_wordt_geweigerd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            waarheid = self._waarheid(
                root, [{"bon_id": 10, "transcriptie": "geverifieerd", "regels": []}]
            )
            lek = root / "pakket"
            (lek / "bon_10").mkdir(parents=True)
            (lek / "bon_10" / "waarheid.json").write_text("{}")
            with (
                patch("sourcing.management.commands.eval_pakbon.WAARHEID_PAD", waarheid),
                self.assertRaises(CommandError) as ctx,
            ):
                call_command("eval_pakbon", "score", "--in", str(lek), stdout=StringIO())

        self.assertIn("blind", str(ctx.exception))

    def test_score_met_ontbrekend_antwoord_telt_de_bon_als_niet_gelezen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            waarheid = self._waarheid(
                root,
                [
                    {
                        "bon_id": 10,
                        "transcriptie": "geverifieerd",
                        "regels": [_waarheid_regel()],
                    }
                ],
            )
            leeg = root / "pakket"
            leeg.mkdir()
            uit = StringIO()
            with patch("sourcing.management.commands.eval_pakbon.WAARHEID_PAD", waarheid):
                call_command("eval_pakbon", "score", "--in", str(leeg), stdout=uit)

        self.assertIn("niet gelezen", uit.getvalue())

    def test_score_print_de_tabel_per_veld(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            waarheid = self._waarheid(
                root,
                [
                    {
                        "bon_id": 10,
                        "transcriptie": "geverifieerd",
                        "regels": [_waarheid_regel(ruwe_naam="Tarwebloem", inhoud_eenheid="kg")],
                    }
                ],
            )
            pakket = root / "pakket" / "bon_10"
            pakket.mkdir(parents=True)
            (pakket / "antwoord.json").write_text(
                json.dumps(
                    {
                        "leesbaar": True,
                        "regels": [
                            {
                                "ruwe_naam": "Tarwebloem",
                                "hoeveelheid": 2,
                                "eenheid": "doos",
                                "is_organic": False,
                                "zeker": True,
                                "inhoud_per_stuk": 10,
                                "inhoud_eenheid": "kg",
                                "prijs": 82.88,
                                "prijs_soort": "per_colli",
                            }
                        ],
                    }
                )
            )
            uit = StringIO()
            with patch("sourcing.management.commands.eval_pakbon.WAARHEID_PAD", waarheid):
                call_command("eval_pakbon", "score", "--in", str(root / "pakket"), stdout=uit)

        uitvoer = uit.getvalue()
        self.assertIn("Per veld:", uitvoer)
        self.assertIn(f"{'ruwe_naam':<18} 1/1", uitvoer)
        # bedrag en regel_soort kent de lezing nog niet: 0 van de 1 goed.
        self.assertIn(f"{'bedrag':<18} 0/1", uitvoer)
        self.assertIn(f"{'regel_soort':<18} 0/1", uitvoer)
        self.assertIn(f"{'prijs':<18} 1/1", uitvoer)
        self.assertIn("Totaal: 0/1 bonnen helemaal goed", uitvoer)

    def test_niet_geverifieerde_bon_wordt_overgeslagen(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            waarheid = self._waarheid(
                root, [{"bon_id": 10, "transcriptie": "concept", "regels": []}]
            )
            pakket = root / "pakket"
            pakket.mkdir()
            uit = StringIO()
            with patch("sourcing.management.commands.eval_pakbon.WAARHEID_PAD", waarheid):
                call_command("eval_pakbon", "score", "--in", str(pakket), stdout=uit)

        self.assertIn("nog concept, overgeslagen", uit.getvalue())
        self.assertIn("Niets te scoren", uit.getvalue())

    def test_pakket_zonder_uit_is_een_fout(self) -> None:
        with self.assertRaises(CommandError):
            call_command("eval_pakbon", "pakket", stdout=StringIO())


class WaarheidRekentZelfRondTests(MadeFlowTestCase):
    """Zelfcontrole op de eval-set: een geverifieerde waarheid moet zelf rondrekenen.

    Dit is de wacht bij de deur van de lat. Een transcriptiefout in `waarheid.json` zou de
    hele meting vergiftigen, en precies dat is één keer gebeurd: de eerste transcriptie van
    bon 10 lijnde de prijs-kolom een regel verkeerd uit en kwam 0,43 naast het gedrukte
    totaal uit. Nu faalt deze test bij zo'n fout.
    """

    def test_elke_geverifieerde_bon_rekent_rond_of_heeft_geen_prijzen(self) -> None:
        if not _INTERN and not _WAARHEID.is_file():
            self.skipTest("de eigen evaluatieset (waarheid.json) zit niet in de open versie")
        bonnen = [b for b in laad_bonnen() if b.get("transcriptie") == "geverifieerd"]
        self.assertTrue(bonnen, "er is geen enkele geverifieerde bon meer")

        for bon in bonnen:
            with self.subTest(bon=bon["bon_id"]):
                regels = [naar_invoer_uit_waarheid(r) for r in bon["regels"]]
                totaal = Decimal(str(bon["totaalbedrag"])) if bon.get("totaalbedrag") else None

                uitslag = controleer_bon(regels, totaal)

                self.assertEqual(uitslag.aantal_rood, 0, f"rode regels: {uitslag.regels}")
                self.assertIn(
                    uitslag.status,
                    (BonStatus.ROND, BonStatus.GEEN_PRIJZEN),
                    f"bon {bon['bon_id']} is {uitslag.status}, verschil {uitslag.verschil}",
                )
