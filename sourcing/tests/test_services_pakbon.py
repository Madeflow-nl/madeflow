"""Tests voor de pakbon-extractie-service (sourcing C3).

Met een FAKE client - geen echte Claude-call (die draait pas op de feature/prod-server).
De beeldvoorbewerking wordt gemockt zodat er geen echt beeldbestand nodig is; die service
heeft haar eigen tests in ``test_services_pakbon_beeld.py``.
"""

from __future__ import annotations

import base64
from typing import Any
from unittest.mock import patch

from core.test_base import MadeFlowTestCase
from sourcing.services.pakbon_extract import (
    EFFORT,
    LAAGSTE_MAX_LANGE_ZIJDE,
    MAX_LANGE_ZIJDE,
    MAX_TOKENS,
    MODEL,
    MODEL_MAX_LANGE_ZIJDE,
    PakbonExtractError,
    PakbonExtractie,
    build_pakbon_content,
    build_request,
    default_client,
    extract_json,
    extract_pakbon,
)
from sourcing.services.pakbon_prompt import PAKBON_PROMPT, PAKBON_SCHEMA, PROMPT_VERSION

# De voorbewerking wordt in de extractie-tests gemockt: die tests gaan over het mappen van
# de respons, niet over Pillow (dat staat in test_services_pakbon_beeld.py).
_FAKE_JPEG = b"fake-jpeg-bytes"


class _FakeClient:
    """Geeft een vaste payload terug i.p.v. de echte API te bellen."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def extract(self, content: list[dict[str, Any]]) -> dict[str, Any]:
        return self._payload


class PakbonExtractServiceTests(MadeFlowTestCase):
    def test_maps_readable_pakbon_to_regels(self) -> None:
        """Een leesbare pakbon wordt netjes naar regels gemapt."""
        payload: dict[str, Any] = {
            "leverancier": "Meneba",
            "leveringsdatum": "2026-06-14",
            "leesbaar": True,
            "regels": [
                {
                    "ruwe_naam": "Tarwebloem T65",
                    "hoeveelheid": 25,
                    "eenheid": "kg",
                    "is_organic": True,
                    "zeker": True,
                }
            ],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("pakbon.jpg", client=_FakeClient(payload))

        self.assertIsInstance(result, PakbonExtractie)
        self.assertEqual(result.leverancier, "Meneba")
        self.assertEqual(result.leveringsdatum, "2026-06-14")
        self.assertTrue(result.leesbaar)
        self.assertEqual(len(result.regels), 1)
        regel = result.regels[0]
        self.assertEqual(regel.ruwe_naam, "Tarwebloem T65")
        self.assertEqual(regel.hoeveelheid, 25.0)
        self.assertEqual(regel.eenheid, "kg")
        self.assertTrue(regel.is_organic)

    def test_reads_inhoud_and_price_suggestions(self) -> None:
        """De meegelezen inhoud-per-stuk + prijs komen door als suggesties op de regel."""
        payload: dict[str, Any] = {
            "leverancier": "Graanbroeders",
            "leveringsdatum": "2026-06-16",
            "leesbaar": True,
            "regels": [
                {
                    "ruwe_naam": "Tarwebloem BIO 25kg",
                    "hoeveelheid": 12,
                    "eenheid": "stuks",
                    "is_organic": True,
                    "inhoud_per_stuk": 25,
                    "inhoud_eenheid": "kg",
                    "prijs": 18.5,
                    "prijs_soort": "per_kg",
                    "zeker": True,
                }
            ],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("pakbon.jpg", client=_FakeClient(payload))

        regel = result.regels[0]
        self.assertEqual(regel.inhoud_per_stuk, 25.0)
        self.assertEqual(regel.inhoud_eenheid, "kg")
        self.assertEqual(regel.prijs, 18.5)
        self.assertEqual(regel.prijs_soort, "per_kg")

    def test_missing_suggestions_default_to_empty(self) -> None:
        """Fail-closed: een regel zonder inhoud/prijs -> None/"" (geen crash, niets verzonnen)."""
        payload: dict[str, Any] = {
            "leverancier": "X",
            "leveringsdatum": None,
            "leesbaar": True,
            "regels": [
                {
                    "ruwe_naam": "Doos vormpjes",
                    "hoeveelheid": 3,
                    "eenheid": "dozen",
                    "is_organic": False,
                    "zeker": True,
                }
            ],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("pakbon.jpg", client=_FakeClient(payload))

        regel = result.regels[0]
        self.assertIsNone(regel.inhoud_per_stuk)
        self.assertEqual(regel.inhoud_eenheid, "")
        self.assertIsNone(regel.prijs)
        self.assertEqual(regel.prijs_soort, "")

    def test_unreadable_pakbon_yields_no_regels(self) -> None:
        """Fail-closed: onleesbaar -> leesbaar=False, geen verzonnen regels."""
        payload: dict[str, Any] = {
            "leverancier": None,
            "leveringsdatum": None,
            "leesbaar": False,
            "regels": [],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("wazig.jpg", client=_FakeClient(payload))

        self.assertFalse(result.leesbaar)
        self.assertEqual(result.regels, [])

    def test_unreadable_number_stays_none(self) -> None:
        """Een onleesbaar getal komt als None terug (niet verzonnen) + onzeker."""
        payload: dict[str, Any] = {
            "leverancier": "X",
            "leveringsdatum": None,
            "leesbaar": True,
            "regels": [
                {
                    "ruwe_naam": "Bloem",
                    "hoeveelheid": None,
                    "eenheid": "zak",
                    "is_organic": False,
                    "zeker": False,
                }
            ],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("pakbon.jpg", client=_FakeClient(payload))

        self.assertIsNone(result.regels[0].hoeveelheid)
        self.assertFalse(result.regels[0].zeker)

    def test_leest_de_drie_niveaus_bedrag_en_regelsoort(self) -> None:
        """AxB eenheid, de bedrag-kolom en de soort regel komen als velden binnen."""
        payload: dict[str, Any] = {
            "leverancier": "BD-Totaal",
            "leveringsdatum": None,
            "leesbaar": True,
            "totaalbedrag": 1235.68,
            "regels": [
                {
                    "ruwe_naam": "Haverdrank Barista",
                    "hoeveelheid": 10,
                    "eenheid": "doos",
                    "is_organic": True,
                    "zeker": True,
                    "stuks_per_colli": 6,
                    "inhoud_per_stuk": 1,
                    "inhoud_eenheid": "l",
                    "prijs": 2.03,
                    "prijs_soort": "per_stuk",
                    "bedrag": 121.80,
                    "regel_soort": "product",
                }
            ],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("pakbon.jpg", client=_FakeClient(payload))

        self.assertEqual(result.totaalbedrag, 1235.68)
        regel = result.regels[0]
        self.assertEqual(regel.stuks_per_colli, 6.0)
        self.assertEqual(regel.bedrag, 121.80)
        self.assertEqual(regel.regel_soort, "product")

    def test_nieuwe_velden_zijn_optioneel_voor_de_v1_prompt(self) -> None:
        """De huidige prompt leest ze nog niet: afwezig = None/"" en geen crash."""
        payload: dict[str, Any] = {
            "leverancier": "X",
            "leveringsdatum": None,
            "leesbaar": True,
            "regels": [
                {
                    "ruwe_naam": "Bloem",
                    "hoeveelheid": 1,
                    "eenheid": "zak",
                    "is_organic": False,
                    "zeker": True,
                }
            ],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("pakbon.jpg", client=_FakeClient(payload))

        self.assertIsNone(result.totaalbedrag)
        self.assertIsNone(result.regels[0].stuks_per_colli)
        self.assertIsNone(result.regels[0].bedrag)
        self.assertEqual(result.regels[0].regel_soort, "")

    def test_tekst_in_een_nieuw_getalveld_blijft_none(self) -> None:
        payload: dict[str, Any] = {
            "leverancier": "X",
            "leveringsdatum": None,
            "leesbaar": True,
            "totaalbedrag": "onleesbaar",
            "regels": [
                {
                    "ruwe_naam": "Bloem",
                    "hoeveelheid": 1,
                    "eenheid": "zak",
                    "is_organic": False,
                    "zeker": True,
                    "stuks_per_colli": "zes",
                    "bedrag": "-",
                }
            ],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("pakbon.jpg", client=_FakeClient(payload))

        self.assertIsNone(result.totaalbedrag)
        self.assertIsNone(result.regels[0].stuks_per_colli)
        self.assertIsNone(result.regels[0].bedrag)

    def test_ruwe_respons_blijft_letterlijk_bewaard(self) -> None:
        """Feedback-lus: ``ruw`` is exact wat het model teruggaf, ook wat we niet mappen."""
        payload: dict[str, Any] = {
            "leverancier": "BD-Totaal",
            "leveringsdatum": "2026-09-09",
            "leesbaar": True,
            "document_bio": True,
            "onbekend_veld": "blijft staan",
            "regels": [
                {
                    "ruwe_naam": "Roomboter",
                    "hoeveelheid": 1,
                    "eenheid": "doos",
                    "is_organic": True,
                    "zeker": True,
                    "prijs": 82.88,
                }
            ],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("pakbon.jpg", client=_FakeClient(payload))

        self.assertEqual(result.ruw, payload)

    def test_ruwe_respons_ook_bij_onleesbaar(self) -> None:
        """Juist een onleesbare bon wil je nakijken: ``ruw`` blijft dan staan."""
        payload: dict[str, Any] = {
            "leverancier": None,
            "leveringsdatum": None,
            "leesbaar": False,
            "regels": [],
        }
        with patch("sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG):
            result = extract_pakbon("wazig.jpg", client=_FakeClient(payload))

        self.assertFalse(result.leesbaar)
        self.assertEqual(result.ruw, payload)

    def test_default_client_fail_closed_without_key(self) -> None:
        """Zonder ANTHROPIC_API_KEY wordt er niets verstuurd (fail-closed)."""
        with patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}, clear=False):
            with self.assertRaises(PakbonExtractError):
                default_client()


class PakbonRequestTests(MadeFlowTestCase):
    def test_build_request_denkt_mee_en_dwingt_het_schema_af(self) -> None:
        """Omgedraaid ten opzichte van juni: het model mag nu nadenken.

        De eerste versie verbood thinking expres ("dit is extractie, geen redeneerwerk").
        De bon van 9 september liet zien dat het wél redeneerwerk is: welke prijs bij welke
        regel hoort volgt uit de bedrag-kolom. Structured outputs werken naast thinking, dus
        het schema blijft afgedwongen. Zie de tripwires van 16 en 18 september in het plan.
        """
        req = build_request([{"type": "text", "text": "x"}])

        self.assertEqual(req["model"], MODEL)
        self.assertEqual(req["thinking"], {"type": "adaptive"})
        self.assertEqual(req["output_config"]["effort"], EFFORT)
        self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
        # budget_tokens bestaat niet meer op deze modellen (400 als je het stuurt).
        self.assertNotIn("budget_tokens", req["thinking"])
        self.assertNotIn("temperature", req)

    def test_build_request_neemt_een_andere_effort_over(self) -> None:
        req = build_request([{"type": "text", "text": "x"}], effort="max")

        self.assertEqual(req["output_config"]["effort"], "max")

    def test_max_tokens_is_ruim_genoeg_voor_denkwerk_plus_antwoord(self) -> None:
        # Thinking deelt het budget met het antwoord: krap betekent een afgekapte bon.
        self.assertGreaterEqual(MAX_TOKENS, 16000)

    def test_de_beeldlimiet_volgt_het_gekozen_model(self) -> None:
        self.assertEqual(MAX_LANGE_ZIJDE, MODEL_MAX_LANGE_ZIJDE[MODEL])

    def test_een_onbekend_model_valt_terug_op_de_laagste_beeldlimiet(self) -> None:
        # Fail-closed: te klein kost leeskwaliteit, te groot is een API-fout.
        self.assertEqual(
            MODEL_MAX_LANGE_ZIJDE.get("claude-verzonnen-7", LAAGSTE_MAX_LANGE_ZIJDE), 1568
        )

    def test_sonnet_vijf_en_opus_vijf_mogen_scherper_beeld(self) -> None:
        self.assertEqual(MODEL_MAX_LANGE_ZIJDE["claude-sonnet-5"], 2576)
        self.assertEqual(MODEL_MAX_LANGE_ZIJDE["claude-opus-5"], 2576)

    def test_build_pakbon_content_stuurt_het_voorbewerkte_beeld(self) -> None:
        """Een .jpg levert een image-block met de VOORBEWERKTE bytes, niet de bestandsbytes."""
        with patch(
            "sourcing.services.pakbon_extract.voorbewerk", return_value=_FAKE_JPEG
        ) as voorbewerk:
            content = build_pakbon_content("pakbon.jpg")

        voorbewerk.assert_called_once_with("pakbon.jpg", max_lange_zijde=MAX_LANGE_ZIJDE)
        self.assertEqual(content[0]["type"], "image")
        self.assertEqual(content[0]["source"]["media_type"], "image/jpeg")
        self.assertEqual(
            content[0]["source"]["data"], base64.standard_b64encode(_FAKE_JPEG).decode("ascii")
        )
        self.assertEqual(content[1]["type"], "text")

    def test_build_pakbon_content_pdf_uses_document_block(self) -> None:
        """Een .pdf gaat als document-block (niet image)."""
        dummy_doc: dict[str, Any] = {"type": "document"}
        with patch("sourcing.services.pakbon_extract.to_document_block", return_value=dummy_doc):
            content = build_pakbon_content("pakbon.pdf")

        self.assertEqual(content[0], dummy_doc)


class PakbonPromptV2Tests(MadeFlowTestCase):
    """De prompt en het schema zijn bevroren afspraken: hier vastgelegd wat erin moet staan."""

    def test_promptversie_is_opgehoogd(self) -> None:
        # Zonder nieuwe versie is niet terug te zien met welke instructie een bon gelezen is.
        self.assertNotEqual(PROMPT_VERSION, "2026-06-18a")

    def test_prompt_legt_de_axb_notatie_uit(self) -> None:
        self.assertIn("A x B eenheid", PAKBON_PROMPT)
        self.assertIn("6x1 ltr", PAKBON_PROMPT)

    def test_prompt_vraagt_bedrag_en_totaalbedrag(self) -> None:
        self.assertIn("Bedrag-kolom", PAKBON_PROMPT)
        self.assertIn("totaalbedrag", PAKBON_PROMPT)

    def test_prompt_benoemt_de_vier_regelsoorten(self) -> None:
        for woord in ("product", "kosten", "emballage", "niet_geleverd", "Niet geleverde"):
            self.assertIn(woord, PAKBON_PROMPT)

    def test_prompt_benoemt_de_vier_prijssoorten(self) -> None:
        for woord in ("per_stuk", "per_kg", "per_colli", "regel_totaal"):
            self.assertIn(woord, PAKBON_PROMPT)

    def test_prompt_laat_een_handgeschreven_correctie_voorgaan(self) -> None:
        """Regel van (18 sep): staat er iets met de hand bij, dan geldt dat.

        Op de afleverbon van 15 september is het gedrukte "14 Zakken" doorgestreept en staat
        er met de hand "10" met initialen ernaast. Aan de deur is geteld: het handschrift is
        de levering, het gedrukte getal was de bestelling.
        """
        self.assertIn("HANDGESCHREVEN getal", PAKBON_PROMPT)
        self.assertIn("doorgestreept", PAKBON_PROMPT)
        self.assertIn("was de\n    bestelling", PAKBON_PROMPT)

    def test_prompt_noemt_een_handgeschreven_correctie_niet_onzeker(self) -> None:
        # De oude tekst zette elk handschrift op onzeker; dat is juist omgekeerd.
        self.assertNotIn("vaag, handgeschreven of dubbelzinnig", PAKBON_PROMPT)
        self.assertIn("handgeschreven correctie is juist wel zeker", PAKBON_PROMPT)

    def test_prompt_verbiedt_een_prijs_van_een_andere_regel(self) -> None:
        # De kern van de bug van 9 sep: de prijs van de regel erboven waaide over.
        self.assertIn("NOOIT de prijs van een andere regel", PAKBON_PROMPT)

    def test_prompt_normaliseert_ltr_naar_l(self) -> None:
        # 'ltr' kent de eenheden-map niet; het model schrijft het daarom als 'l'.
        self.assertIn('Schrijf "ltr" en "lt" als "l"', PAKBON_PROMPT)

    def test_schema_heeft_de_nieuwe_regelvelden_en_blijft_strikt(self) -> None:
        regel = PAKBON_SCHEMA["properties"]["regels"]["items"]

        for veld in ("stuks_per_colli", "bedrag", "regel_soort"):
            self.assertIn(veld, regel["properties"])
            self.assertIn(veld, regel["required"])
        self.assertFalse(regel["additionalProperties"])
        # Elk property is verplicht: een half antwoord is geen antwoord.
        self.assertEqual(set(regel["required"]), set(regel["properties"]))

    def test_schema_heeft_totaalbedrag_op_kopniveau(self) -> None:
        self.assertIn("totaalbedrag", PAKBON_SCHEMA["properties"])
        self.assertIn("totaalbedrag", PAKBON_SCHEMA["required"])
        self.assertFalse(PAKBON_SCHEMA["additionalProperties"])
        self.assertEqual(set(PAKBON_SCHEMA["required"]), set(PAKBON_SCHEMA["properties"]))


class PakbonExtractJsonTests(MadeFlowTestCase):
    def test_extract_json_reads_text_block(self) -> None:
        """De JSON uit het text-block wordt geparset."""
        resp = {"content": [{"type": "text", "text": '{"leesbaar": true, "regels": []}'}]}

        data = extract_json(resp)

        self.assertTrue(data["leesbaar"])

    def test_extract_json_refusal_is_fail_closed(self) -> None:
        """Een refusal is fail-closed (geen stille lege uitslag)."""
        with self.assertRaises(PakbonExtractError):
            extract_json({"stop_reason": "refusal", "content": []})

    def test_extract_json_slaat_een_thinking_block_over(self) -> None:
        """Met adaptive thinking komt er een thinking-block vóór het antwoord."""
        resp = {
            "content": [
                {"type": "thinking", "thinking": "De bedrag-kolom zegt 52,20, dus per stuk."},
                {"type": "text", "text": '{"leesbaar": true, "regels": []}'},
            ]
        }

        data = extract_json(resp)

        self.assertTrue(data["leesbaar"])

    def test_extract_json_alleen_een_thinking_block_is_fail_closed(self) -> None:
        # max_tokens op tijdens het denken: geen halve regels, gewoon mislukt.
        resp = {
            "stop_reason": "max_tokens",
            "content": [{"type": "thinking", "thinking": "..."}],
        }

        with self.assertRaises(PakbonExtractError):
            extract_json(resp)

    def test_extract_json_without_text_block_raises(self) -> None:
        """Geen text-block -> fail-closed."""
        with self.assertRaises(PakbonExtractError):
            extract_json({"content": []})
