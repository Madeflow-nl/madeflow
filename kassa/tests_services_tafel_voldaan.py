"""De bonnen nadat een rekening aan de kassa voldaan is."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from django.test import SimpleTestCase

from kassa.services.tafel_voldaan import bonnen_na_voldaan


class BonnenNaVoldaanTests(SimpleTestCase):
    def _roep(self, is_balie: bool) -> tuple[Any, Any]:
        order: Any = SimpleNamespace(receipt_email="klant@example.com")
        table: Any = SimpleNamespace(is_balie=is_balie, tenant=None, naam="X")
        niemand: Any = None
        with (
            patch("orders.services.receipt.enqueue_receipt") as mail,
            patch("kassa.services.kassaprint.na_afrekenen") as druk,
        ):
            bonnen_na_voldaan(
                table=table,
                order=order,
                actor=niemand,
                toestel=None,
                contant=True,
            )
        return mail, druk

    def test_de_balie_mailt_de_bon_en_een_tafel_niet(self) -> None:
        for is_balie in (True, False):
            mail, druk = self._roep(is_balie)
            self.assertEqual(mail.called, is_balie)
            druk.assert_called_once()
