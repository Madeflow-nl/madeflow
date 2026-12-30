"""Tests voor notifications-forms (mail-queue nooit-kwijt COMMIT_5b)."""

from __future__ import annotations

from django.test import SimpleTestCase

from notifications.forms import DeadLetterListForm


class DeadLetterListFormTests(SimpleTestCase):
    def test_geldig_paginanummer(self) -> None:
        self.assertTrue(DeadLetterListForm({"page": "2"}).is_valid())

    def test_lege_query_is_geldig(self) -> None:
        # page is optioneel; lege query valt in de view terug op pagina 1.
        self.assertTrue(DeadLetterListForm({}).is_valid())

    def test_pagina_nul_is_ongeldig(self) -> None:
        self.assertFalse(DeadLetterListForm({"page": "0"}).is_valid())
