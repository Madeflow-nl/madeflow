"""Adres opzoeken via PDOK (docs/features/checkout-post.md, punt 6); HTTP altijd gemockt."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import requests
from django.core.cache import cache

from core.test_base import MadeFlowTestCase
from orders.services.postcode_opzoeken import (
    GevondenAdres,
    normaliseer_postcode,
    zoek_adres,
)

_GET = "orders.services.postcode_opzoeken.requests.get"


def _antwoord(docs: object, status: int = 200) -> MagicMock:
    antwoord = MagicMock()
    antwoord.json.return_value = {"response": {"numFound": 1, "docs": docs}}
    antwoord.raise_for_status.side_effect = requests.HTTPError("fout") if status >= 400 else None
    return antwoord


class PostcodeOpzoekenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def test_normaliseer(self) -> None:
        self.assertEqual(normaliseer_postcode(" 6721 sv "), "6721SV")
        for onzin in ("0721SV", "6721S", "67210SV", "abcd ef", "", "6721SV; drop"):
            with self.subTest(onzin=onzin):
                self.assertIsNone(normaliseer_postcode(onzin))

    @patch(_GET)
    def test_gevonden_met_alleen_postcode_en_huisnummer_naar_pdok(self, get: MagicMock) -> None:
        get.return_value = _antwoord([{"straatnaam": "Mariënhoven", "woonplaatsnaam": "Bennekom"}])
        self.assertEqual(zoek_adres("6721 sv", 6), GevondenAdres("Mariënhoven", "Bennekom"))
        params = get.call_args.kwargs["params"]
        self.assertIn(("fq", "postcode:6721SV"), params)
        self.assertIn(("fq", "huisnummer:6"), params)
        self.assertEqual(get.call_args.kwargs["timeout"], 2)

    @patch(_GET)
    def test_cache_hit_geen_tweede_aanroep(self, get: MagicMock) -> None:
        get.return_value = _antwoord([{"straatnaam": "Dam", "woonplaatsnaam": "Amsterdam"}])
        zoek_adres("1012JS", 1)
        self.assertEqual(zoek_adres("1012 js", 1), GevondenAdres("Dam", "Amsterdam"))
        self.assertEqual(get.call_count, 1)

    @patch(_GET)
    def test_niet_gevonden_leeg_en_gecachet(self, get: MagicMock) -> None:
        get.return_value = _antwoord([])
        self.assertIsNone(zoek_adres("1234AB", 99))
        self.assertIsNone(zoek_adres("1234AB", 99))
        self.assertEqual(get.call_count, 1)

    @patch(_GET)
    def test_timeout_en_fouten_leeg_zonder_cache(self, get: MagicMock) -> None:
        for fout in (requests.Timeout("traag"), requests.ConnectionError("weg")):
            with self.subTest(fout=type(fout).__name__):
                get.side_effect = fout
                self.assertIsNone(zoek_adres("1234AB", 1))
        get.side_effect = None
        get.return_value = _antwoord([], status=503)
        self.assertIsNone(zoek_adres("1234AB", 1))
        self.assertEqual(get.call_count, 3)  # fouten worden niet gecachet

    @patch(_GET)
    def test_rommel_of_html_leeg(self, get: MagicMock) -> None:
        html = MagicMock()
        html.raise_for_status.return_value = None
        html.json.side_effect = ValueError("geen json")
        get.return_value = html
        self.assertIsNone(zoek_adres("1234AB", 1))
        get.return_value = _antwoord("geen lijst")
        self.assertIsNone(zoek_adres("1234AB", 2))
        get.return_value = _antwoord([{"straatnaam": ""}, "rommel"])
        self.assertIsNone(zoek_adres("1234AB", 3))

    @patch(_GET)
    def test_onzin_invoer_geen_aanroep(self, get: MagicMock) -> None:
        self.assertIsNone(zoek_adres("onzin", 1))
        self.assertIsNone(zoek_adres("1234AB", 0))
        self.assertIsNone(zoek_adres("1234AB", 100000))
        get.assert_not_called()
