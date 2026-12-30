"""Bedrag met euroteken in de paginataal, alleen weergave (COMMIT_46C002)."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.template import Context, Template
from django.test import SimpleTestCase
from django.utils import translation

from core.templatetags.core_tags import _BEDRAG_VORM, bedrag, bedrag_heel


class BedragFilterTests(SimpleTestCase):
    def test_nl_met_duizendpunt(self) -> None:
        # Besluit eigenaar 3 dec 2026 (NL-13a): duizendpunt in het Nederlands, ook in de webshop.
        # Wijzigt deze tabel, wijzig dan ook tests-browser/unit/bo-bedrag.spec.js (NL-23a).
        with translation.override("nl"):
            self.assertEqual(bedrag(Decimal("4.5")), "€ 4,50")
            self.assertEqual(bedrag(Decimal("12.5")), "€ 12,50")
            self.assertEqual(bedrag(Decimal("1128.55")), "€ 1.128,55")
            self.assertEqual(bedrag("1234.555"), "€ 1.234,56")
            self.assertEqual(bedrag(Decimal("-1128.55")), "-€ 1.128,55")
            self.assertEqual(bedrag("1234567.8"), "€ 1.234.567,80")
            self.assertEqual(bedrag(0), "€ 0,00")

    def test_en_de_fr_volgen_de_gewone_notatie(self) -> None:
        verwacht = {
            "en": ["€4.50", "€1,234.56", "-€4.50"],
            "de": ["4,50 €", "1.234,56 €", "-4,50 €"],
            "fr": ["4,50 €", "1 234,56 €", "-4,50 €"],
        }
        for taal, uitkomst in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                waarden = [Decimal("4.50"), Decimal("1234.555"), Decimal("-4.5")]
                self.assertEqual([bedrag(w) for w in waarden], uitkomst)

    def test_ongeldig_is_leeg_en_template_default(self) -> None:
        self.assertEqual(bedrag(None), "")
        self.assertEqual(bedrag("abc"), "")
        template = Template("{% load core_tags %}{{ prijs|default:0|bedrag }}")
        with translation.override("de"):
            self.assertEqual(template.render(Context({"prijs": None})), "0,00 €")

    def test_bedrag_heel_breekt_niet_af(self) -> None:
        verwacht = {
            "nl": "€\u00a012,59",
            "en": "€1,234.56",
            "de": "12,59\u00a0€",
            "fr": "1\u00a0234,56\u00a0€",
        }
        waarden = {"nl": "12.59", "en": "1234.56", "de": "12.59", "fr": "1234.56"}
        for taal, uitkomst in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(bedrag_heel(waarden[taal]), uitkomst)
        self.assertEqual(bedrag_heel(None), "")


class BedragScriptGelijkTests(SimpleTestCase):
    """Filter en backoffice-script geven dezelfde tekst (NL-23a); beide wijzigen samen."""

    def test_vormen_in_het_script_zijn_die_van_het_filter(self) -> None:
        bron = (Path(settings.BASE_DIR) / "static/js/backoffice/bedrag.js").read_text("utf-8")
        regels = re.findall(
            r"^\s+(\w\w): \{ duizend: '(.*)', komma: '(.*)', voor: '(.*)', na: '(.*)' \},$",
            bron,
            flags=re.MULTILINE,
        )
        # Het script schrijft de harde spatie als \u00a0; het filter heeft het teken zelf.
        script = {
            taal: tuple(re.sub(r"\\u00a0", "\u00a0", deel) for deel in vorm)
            for taal, *vorm in regels
        }
        self.assertEqual(script, _BEDRAG_VORM)

    def test_filter_volgt_de_gedeelde_tabel_van_de_scripttest(self) -> None:
        # Dezelfde tabel als tests-browser/unit/bo-bedrag.spec.js: script en filter letterlijk gelijk.
        pad = Path(settings.BASE_DIR) / "tests-browser/unit/bo-bedrag.tabel.json"
        tabel = json.loads(pad.read_text("utf-8"))
        self.assertEqual(set(tabel["verwacht"]), set(_BEDRAG_VORM))
        for taal, verwacht in tabel["verwacht"].items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual([bedrag(waarde) for waarde in tabel["waarden"]], verwacht)
