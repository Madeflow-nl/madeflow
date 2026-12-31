"""Het vulcommando vul_kennisvragen (docs/features/winkelpaginas.md, "Vraagpagina's").

Wat hier vastligt: zonder --apply niets geschreven, met --apply alles via stdin, alles of niets,
en de meegeleverde voorbeeldlijst is geldig.
"""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError

from core.test_base import INTERNE_CHECKOUT
from shop.models import KennisVraag
from shop.tests_services_kennisvragen import KennisvraagBasis


class VulKennisvragenTests(KennisvraagBasis):
    def _lijst(self, **extra: Any) -> str:
        return json.dumps(
            [
                {
                    "slug": "wat-is-t65",
                    "onderwerp": "bloem",
                    "vraag": "Wat is T65 in Nederland?",
                    "antwoord": "Een goede tarwebloem van de molen.",
                    "producten": [self.lennox.slug],
                    "gepubliceerd": True,
                    **extra,
                }
            ]
        )

    def _draai(self, tekst: str, *args: str) -> str:
        uit = StringIO()
        with patch("sys.stdin", StringIO(tekst)):
            call_command(
                "vul_kennisvragen", "--tenant", "korenschoof", "--bestand", "-", *args, stdout=uit
            )
        return uit.getvalue()

    def test_zonder_apply_niets_geschreven(self) -> None:
        self.assertIn("niets geschreven", self._draai(self._lijst()))
        self.assertFalse(KennisVraag.objects.exists())

    def test_apply_schrijft_en_logt(self) -> None:
        self.assertIn("1 vragen, 1 live", self._draai(self._lijst(), "--apply"))
        self.assertEqual(KennisVraag.objects.get().slug, "wat-is-t65")

    def test_fout_schrijft_niets(self) -> None:
        with self.assertRaises(CommandError):
            self._draai(self._lijst(producten=["bestaat-niet"]), "--apply")
        self.assertFalse(KennisVraag.objects.exists())

    def test_meegeleverde_lijsten_zijn_geldig(self) -> None:
        from django.conf import settings

        from shop.management.commands.vul_kennisvragen import laad

        lijsten = sorted((Path(settings.BASE_DIR) / "shop/data").glob("kennisvragen_*.json"))
        # De open versie levert deze lijsten niet mee; alleen daar mag de controle overslaan.
        if not lijsten and not INTERNE_CHECKOUT:
            self.skipTest("open versie: geen meegeleverde lijsten")
        self.assertTrue(lijsten)
        for lijst in lijsten:
            regels = laad(str(lijst))
            self.assertGreaterEqual(len(regels), 20, lijst.name)
            for regel in regels:
                self.assertIn(regel["onderwerp"], dict(KennisVraag.ONDERWERPEN))
                self.assertTrue(regel["vraag"].endswith("?"))
                self.assertTrue(regel["antwoord"])

    def test_bestand_is_verplicht(self) -> None:
        with self.assertRaises(CommandError):
            call_command("vul_kennisvragen", "--tenant", "korenschoof", stdout=StringIO())
