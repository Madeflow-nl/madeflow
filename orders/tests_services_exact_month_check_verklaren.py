"""Tests: eindtoets Exact op de controlepagina, koude blik ronde 4 (26 nov 2026).

"Niet uitgevoerd" staat open op de pagina, een maand met een verschil blijft getoetst tot hij
klopt (ook buiten het venster), en een verschil is per afwijking in totaal te verklaren.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.core.exceptions import ValidationError

from orders.models import AccountingDriftFinding
from orders.services.accounting_drift import drift_findings_for_screen
from orders.services.drift_ack import acknowledge_drift_finding
from orders.services.providers import exact_month_check as month_check
from orders.tests_services_exact_month_check import _MAINTENANCE, MonthCheckTests

MAART = 202703


class EindtoetsVerklarenTests(MonthCheckTests):
    def _maart(self) -> AccountingDriftFinding:
        return AccountingDriftFinding.objects.get(
            tenant=self.tenant, record_type="exact_month", record_id=MAART
        )

    def _shift(self, amount: float) -> None:
        book = self.exact._book(self.entry_id)
        assert book is not None  # noqa: S101
        book["lines"][0]["AmountFC"] += amount

    def _screen(self) -> tuple[list[Any], list[Any]]:
        open_rows, explained, _last = drift_findings_for_screen(self.tenant)
        return (
            [f.record_id for f in open_rows if f.record_type == "exact_month"],
            [f.record_id for f in explained if f.record_type == "exact_month"],
        )

    def test_niet_uitgevoerd_staat_open_op_de_controlepagina(self) -> None:
        from django.urls import reverse

        with patch(_MAINTENANCE, return_value=True):
            month_check.run_month_checks(self.config, date(2027, 3, 20))
        self.assertEqual(self._maart().status, "unchecked")
        self.assertIn(MAART, self._screen()[0])
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        page = self.client.get(reverse("orders:boekhouding_controle")).content.decode()
        self.assertNotIn("Alles sluit aan", page)
        self.assertIn("Niet uitgevoerd", page)

    def test_maand_buiten_het_venster_blijft_getoetst_tot_hij_klopt(self) -> None:
        self._shift(1.0)
        month_check.run_month_checks(self.config, date(2027, 3, 20))
        self.assertEqual(self._maart().status, "amount_mismatch")
        month_check.run_month_checks(self.config, date(2027, 5, 20))
        self.assertEqual(self._maart().status, "amount_mismatch")
        self._shift(-1.0)
        month_check.run_month_checks(self.config, date(2027, 5, 20))
        self.assertEqual(self._maart().status, "ok")

    def test_verschil_is_te_verklaren_en_komt_terug_als_het_verandert(self) -> None:
        self._shift(1.0)
        month_check.run_month_checks(self.config, date(2027, 3, 20))
        finding = self._maart()
        self.assertEqual((finding.expected_total, finding.booked_total), (0, Decimal("1.00")))
        acknowledge_drift_finding(self.tenant, "exact_month", MAART, user=self.user)
        self.assertEqual(self._screen(), ([], [MAART]))
        self._shift(1.0)
        month_check.run_month_checks(self.config, date(2027, 3, 20))
        self.assertEqual(self._screen(), ([MAART], []))

    def test_niet_aangekomen_dag_is_niet_te_verklaren(self) -> None:
        self._shift(1.0)
        with patch.object(month_check, "_not_arrived", return_value=1):
            month_check.run_month_checks(self.config, date(2027, 3, 20))
        self.assertIsNone(self._maart().booked_total)
        with self.assertRaises(ValidationError):
            acknowledge_drift_finding(self.tenant, "exact_month", MAART, user=self.user)


class ControlepaginaRondeVijfTests(EindtoetsVerklarenTests):
    """Koude blik ronde 5: geen 500 bij een niet te verklaren maand, geen "Geboekt None"."""

    def _page(self) -> str:
        from django.urls import reverse

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        return self.client.get(reverse("orders:boekhouding_controle")).content.decode()

    def test_niet_te_verklaren_maand_heeft_geen_knop_en_post_geeft_geen_500(self) -> None:
        from django.urls import reverse

        from core.models import ReconciliationAck

        self._shift(1.0)
        with patch.object(month_check, "_not_arrived", return_value=1):
            month_check.run_month_checks(self.config, date(2027, 3, 20))
        self.assertNotIn(f'name="record_id" value="{MAART}"', self._page())
        resp = self.client.post(
            reverse("orders:boekhouding_controle"),
            {"record_type": "exact_month", "record_id": MAART},
        )
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(ReconciliationAck.objects.filter(scope="drift_exact_month").exists())

    def test_verklaarde_maand_toont_geen_none(self) -> None:
        self._shift(1.0)
        month_check.run_month_checks(self.config, date(2027, 3, 20))
        acknowledge_drift_finding(self.tenant, "exact_month", MAART, user=self.user)
        page = self._page()
        self.assertIn("eindtoets Exact maart 2027", page)
        self.assertNotIn("None", page)
