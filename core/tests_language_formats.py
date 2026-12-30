"""Expliciete taal voor datum- en bedragpresentatie in mails (COMMIT_82).

Datums en bedragen in een mail volgen de presentatietaal, die alleen gezet is binnen een
render met vastgelegde taal (queue-worker en directe verzending met context). Daarbuiten
blijft het NL, ook als een medewerker in het Engels werkt. Het machine-invoercontract
(`DutchDecimalField`) en de bedragen zelf veranderen nooit.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django import forms
from django.utils import translation

from core.forms import DutchDecimalField
from core.test_base import MadeFlowTestCase
from notifications.context._helpers import _format_dutch_date, _format_price
from notifications.email_queue.render_language import (
    huidige_presentatietaal,
    presentatietaal,
    render_in_mail_language,
)

WOENSDAG = date(2026, 4, 1)


class _BedragForm(forms.Form):
    bedrag = DutchDecimalField(max_digits=8, decimal_places=2)


class LanguageFormatsTests(MadeFlowTestCase):
    def test_outside_a_mail_render_dates_and_amounts_stay_dutch(self) -> None:
        with translation.override("en"):  # medewerker werkt in het Engels
            self.assertEqual(huidige_presentatietaal(), "nl")
            self.assertEqual(_format_dutch_date(WOENSDAG), "woensdag 1 april")
            self.assertEqual(_format_price(Decimal("12.5")), "12,50")

    def test_explicit_presentation_language_per_language(self) -> None:
        verwacht = {
            "nl": ("woensdag 1 april", "12,50"),
            "en": ("Wednesday 1 April", "12.50"),
            "de": ("Mittwoch, 1. April", "12,50"),  # komma en punt (76T018)
            "fr": ("mercredi 1 avril", "12,50"),
        }
        for language, (datum, bedrag) in verwacht.items():
            with self.subTest(language=language), presentatietaal(language):
                self.assertEqual(_format_dutch_date(WOENSDAG), datum)
                self.assertEqual(_format_price(Decimal("12.50")), bedrag)

    def test_amount_value_and_rounding_never_change(self) -> None:
        # Zelfde afronding als vóór COMMIT_82 (f"{v:.2f}"); alleen het scheidingsteken verschilt.
        for value in (Decimal("1234.565"), Decimal("0.005"), Decimal("7.125")):
            oud = f"{value:.2f}"
            with presentatietaal("en"):
                self.assertEqual(_format_price(value), oud)
            self.assertEqual(_format_price(value), oud.replace(".", ","))
        self.assertEqual(_format_price(None), "")

    def test_language_and_presentation_reset_after_exception(self) -> None:
        before = translation.get_language()
        with self.assertRaises(RuntimeError), presentatietaal("fr"):
            raise RuntimeError("render faalt")
        self.assertEqual(translation.get_language(), before)
        self.assertEqual(huidige_presentatietaal(), "nl")
        self.assertEqual(_format_dutch_date(WOENSDAG), "woensdag 1 april")

    def test_queue_render_sets_the_presentation_language(self) -> None:
        seen: list[str] = []
        with patch("notifications.email_queue.render_language.mail_language", return_value="de"):
            with render_in_mail_language(self.tenant.pk, {}, "klant@example.com") as taal:
                seen.append(taal)
                seen.append(huidige_presentatietaal())
        self.assertEqual(seen, ["de", "de"])
        self.assertEqual(huidige_presentatietaal(), "nl")

    def test_machine_input_contract_is_language_independent(self) -> None:
        for language in ("nl", "en", "de", "fr"):
            for raw in ("12,50", "12.50"):
                with self.subTest(language=language, raw=raw), translation.override(language):
                    form: Any = _BedragForm({"bedrag": raw})
                    self.assertTrue(form.is_valid(), form.errors)
                    self.assertEqual(form.cleaned_data["bedrag"], Decimal("12.50"))
