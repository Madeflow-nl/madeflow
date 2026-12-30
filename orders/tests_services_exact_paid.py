"""Tests: welke facturen zijn in Exact volledig betaald (COMMIT_15, spike-toets A)."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from orders.services.providers import exact_paid

A = "aaaaaaaa-0000-4000-8000-000000000001"
B = "bbbbbbbb-0000-4000-8000-000000000002"
REST = "cccccccc-0000-4000-8000-000000000003"
_ROWS = "orders.services.providers.exact_paid.client.get_rows"


POST1 = "dddddddd-0000-4000-8000-000000000004"


def _row(entry_id: str, paid: bool, post: str = POST1) -> dict[str, Any]:
    """Een post in Receivables: eigen EntryID, het boeking-id in TransactionEntryID."""
    return {"EntryID": post, "TransactionEntryID": entry_id, "IsFullyPaid": paid}


class FullyPaidTests(SimpleTestCase):
    @patch(_ROWS)
    def test_volledig_afgeletterd_is_betaald(self, rows: MagicMock) -> None:
        rows.return_value = [_row(A, True)]
        self.assertEqual(exact_paid.fully_paid_entry_ids(None, [A]), {A})
        self.assertIn(f"TransactionEntryID eq guid'{A}'", rows.call_args.args[1])

    @patch(_ROWS)
    def test_post_heeft_een_ander_entryid_dan_de_boeking(self, rows: MagicMock) -> None:
        """Ketenproef 30 nov: alleen TransactionEntryID wijst naar onze verkoopboeking."""
        rows.return_value = [{"EntryID": A, "TransactionEntryID": B, "IsFullyPaid": True}]
        self.assertEqual(exact_paid.fully_paid_entry_ids(None, [A]), set())

    @patch(_ROWS)
    def test_deelbetaling_met_gesplitste_rest_is_niet_betaald(self, rows: MagicMock) -> None:
        """Exact zet de oude post op betaald en maakt een nieuwe rij voor de rest."""
        rows.return_value = [_row(A, True), _row(A, False, post=REST)]
        self.assertEqual(exact_paid.fully_paid_entry_ids(None, [A]), set())

    @patch(_ROWS)
    def test_lege_lijst_bewijst_niets(self, rows: MagicMock) -> None:
        """Geen leesrecht geeft HTTP 200 met een lege lijst: dan is niets betaald."""
        rows.return_value = []
        self.assertEqual(exact_paid.fully_paid_entry_ids(None, [A, B]), set())
        self.assertEqual(rows.call_count, 1)

    @patch(_ROWS)
    def test_alleen_gevraagde_kenmerken_tellen(self, rows: MagicMock) -> None:
        """Een betaalde post van een andere boeking zet niets op betaald (tenant-isolatie)."""
        rows.return_value = [_row(B, True)]
        self.assertEqual(exact_paid.fully_paid_entry_ids(None, [A]), set())

    @patch(_ROWS)
    def test_geen_guid_komt_niet_in_het_filter(self, rows: MagicMock) -> None:
        self.assertEqual(exact_paid.fully_paid_entry_ids(None, ["x' or '1' eq '1"]), set())
        rows.assert_not_called()

    @patch(_ROWS)
    def test_veel_facturen_in_een_paar_aanroepen(self, rows: MagicMock) -> None:
        ids = [f"{i:08x}-0000-4000-8000-000000000000" for i in range(45)]
        rows.return_value = []
        exact_paid.fully_paid_entry_ids(None, ids)
        self.assertEqual(rows.call_count, 3)  # 45 kenmerken in blokken van 20
