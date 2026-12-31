"""Het vulcommando vul_kennisartikelen (docs/features/winkelpaginas.md, "Artikelen").

Wat hier vastligt: de droogloop schrijft niets en toont nieuw/gewijzigd/gelijk, --apply schrijft
via stdin, twee keer draaien geeft geen dubbel artikel, alles of niets, en de meegeleverde lijst
is geldig.
"""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError

from core.test_base import INTERNE_CHECKOUT
from shop.management.commands.vul_kennisvragen import laad
from shop.models import KennisArtikel
from shop.services.kennisartikelen import blokken, schone_knoppen
from shop.tests_winkelpagina import WinkelpaginaBasis


class VulKennisartikelenTests(WinkelpaginaBasis):
    def _lijst(self, **extra: Any) -> str:
        return json.dumps(
            [
                {
                    "slug": "biologisch-en-lokaal-graan",
                    "titel": "Waarom wij bakken met biologisch en lokaal graan",
                    "beschrijving": "Biologisch en lokaal.",
                    "tekst": "Rond 1800.\n\n## Vrij kiezen\nZelf kiezen.",
                    "onderwerp": "bloem",
                    "knoppen": [{"tekst": "Bloemkiezer", "url": "/winkel/bloemkiezer/"}],
                    "gepubliceerd": True,
                    **extra,
                }
            ]
        )

    def _draai(self, tekst: str, *args: str) -> str:
        uit = StringIO()
        with patch("sys.stdin", StringIO(tekst)):
            call_command(
                "vul_kennisartikelen",
                "--tenant",
                "korenschoof",
                "--bestand",
                "-",
                *args,
                stdout=uit,
            )
        return uit.getvalue()

    def test_droogloop_schrijft_niets_en_toont_verschil(self) -> None:
        self.assertIn("biologisch-en-lokaal-graan: nieuw", self._draai(self._lijst()))
        self.assertFalse(KennisArtikel.objects.exists())
        self._draai(self._lijst(), "--apply")
        self.assertIn(": gelijk", self._draai(self._lijst()))
        self.assertIn(": gewijzigd: tekst", self._draai(self._lijst(tekst="Anders.")))

    def test_twee_keer_apply_geeft_een_artikel(self) -> None:
        self.assertIn("1 artikelen, 1 live", self._draai(self._lijst(), "--apply"))
        self._draai(self._lijst(), "--apply")
        self.assertEqual(KennisArtikel.objects.count(), 1)

    def test_fout_schrijft_niets(self) -> None:
        with self.assertRaises(CommandError):
            self._draai(self._lijst(knoppen=[{"tekst": "x", "url": "https://x"}]), "--apply")
        with self.assertRaises(CommandError):
            self._draai(self._lijst(slug=""), "--apply")
        self.assertFalse(KennisArtikel.objects.exists())

    def test_meegeleverde_lijsten_zijn_geldig(self) -> None:
        lijsten = sorted((Path(settings.BASE_DIR) / "shop/data").glob("kennisartikelen_*.json"))
        # De open versie levert deze lijsten niet mee; alleen daar mag de controle overslaan.
        if not lijsten and not INTERNE_CHECKOUT:
            self.skipTest("open versie: geen meegeleverde lijsten")
        self.assertTrue(lijsten)
        for lijst in lijsten:
            for regel in laad(str(lijst)):
                self.assertLessEqual(len(regel["beschrijving"]), 160)
                self.assertTrue(any(b.kop for b in blokken(regel["tekst"])))
                self.assertEqual(len(schone_knoppen(regel["knoppen"])), len(regel["knoppen"]))
