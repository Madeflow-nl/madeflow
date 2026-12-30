"""Boekhoudspiegel: een echte dag van een bron-bakkerij als boeking van een ander pakket, vergeleken.

PLAN_BOEKHOUD_SPIEGEL COMMIT_2. De spiegel rekent de pakketboeking terug naar tarief en betaalwijze
en legt dat naast wat de bron-dag zelf zegt (``vat_breakdown``, ``payment_breakdown``). Geen
aanroep naar een pakket, niets opgeslagen.
"""

from __future__ import annotations

import time
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, DailyRevenue
from orders.services import accounting_mirror as mirror
from orders.services.providers import snelstart_setup as ss

KAS = "94c5a88c-0000-4000-8000-000000000001"
OMZET9 = "7bd53734-0000-4000-8000-000000000003"
OMZET21 = "298fe306-0000-4000-8000-000000000004"
OMZET0 = "735d0ad1-0000-4000-8000-000000000005"
PIN = "791d8881-0000-4000-8000-000000000006"
ONLINE = "8313a057-0000-4000-8000-000000000007"
_HTTP = "orders.services.providers.snelstart._request_with_retry"


class MirrorBase(TwoTenantTestCase):
    """``other_tenant`` speelt de bron-bakkerij (zoals Korenschoof), ``tenant`` de testadministratie."""

    def setUp(self) -> None:
        super().setUp()
        self.target = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            books_from=date(2026, 11, 1),
            credentials={
                "primary_key": "pk",
                "client_key": "ck",
                "bearer_token": "bt",
                "bearer_token_expires_at": int(time.time()) + 100_000,
                "selected_admin_id": "adm-1",
                ss.SETUP_KEY: {
                    "revenue_journal": KAS,
                    "payment_accounts": {"pin": PIN, "mollie": ONLINE},
                    "vat": {
                        "0.0900": {"revenue_account": OMZET9},
                        "0.2100": {"revenue_account": OMZET21},
                        "0.0000": {"revenue_account": OMZET0},
                    },
                },
            },
        )

    def _day(
        self,
        *,
        lines: list[tuple[str, str, str]],
        pay: list[tuple[str, str]],
        day: date = date(2026, 11, 12),
        **kw: Any,
    ) -> DailyRevenue:
        base = sum((Decimal(b) for _r, b, _v in lines), Decimal("0"))
        vat = sum((Decimal(v) for _r, _b, v in lines), Decimal("0"))
        return DailyRevenue.objects.create(
            tenant=self.other_tenant,
            date=day,
            order_count=3,
            total_excl_vat=base,
            total_vat=vat,
            total_incl_vat=base + vat,
            vat_breakdown=[{"rate": r, "base": b, "amount": v} for r, b, v in lines],
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": r, "base": b, "amount": v} for r, b, v in lines
            ],
            payment_breakdown=[{"method": m, "amount": a} for m, a in pay],
            **kw,
        )


class MirrorDayTests(MirrorBase):
    def test_gewone_dag_klopt_per_tarief_en_betaalwijze(self) -> None:
        row = self._day(
            lines=[("0.0900", "100.00", "9.00"), ("0.2100", "10.00", "2.10")],
            pay=[("mollie", "60.00"), ("contant", "30.00"), ("pin", "31.10")],
        )
        with patch(_HTTP) as http:
            result = mirror.mirror_day(self.target, row)
        http.assert_not_called()
        self.assertEqual(result.status, mirror.KLOPT, result.lines)
        self.assertIn(("omzet 9%", Decimal("100.00"), Decimal("100.00")), result.compared)
        self.assertIn(("btw 21%", Decimal("2.10"), Decimal("2.10")), result.compared)
        self.assertIn(("contant", Decimal("30.00"), Decimal("30.00")), result.compared)

    def test_rembours_volgt_online(self) -> None:
        row = self._day(lines=[("0.0900", "10.00", "0.90")], pay=[("cod", "10.90")])
        result = mirror.mirror_day(self.target, row)
        self.assertEqual(result.status, mirror.KLOPT, result.lines)
        self.assertIn(("mollie", Decimal("10.90"), Decimal("10.90")), result.compared)

    def test_correctie_met_min_bedragen(self) -> None:
        row = self._day(
            lines=[("0.0900", "-7.00", "-0.63")], pay=[("mollie", "-7.63")], is_correction=True
        )
        result = mirror.mirror_day(self.target, row)
        self.assertEqual(result.status, mirror.KLOPT, result.lines)
        self.assertIn(("omzet 9%", Decimal("-7.00"), Decimal("-7.00")), result.compared)

    def test_betaalwijze_zonder_rekening_is_niet_te_boeken_zonder_aanroep(self) -> None:
        row = self._day(lines=[("0.0900", "10.00", "0.90")], pay=[("bitcoin", "10.90")])
        with patch(_HTTP) as http:
            result = mirror.mirror_day(self.target, row)
        http.assert_not_called()
        self.assertEqual(result.status, mirror.NIET_TE_BOEKEN)
        self.assertIn("bitcoin", " ".join(result.lines))

    def test_bron_die_niet_sluit_geeft_verschil(self) -> None:
        """Een bron-dag waarvan betaald en omzet niet sluiten, is niet te boeken: gemeld, geen crash."""
        row = self._day(lines=[("0.0900", "10.00", "0.90")], pay=[("pin", "11.00")])
        result = mirror.mirror_day(self.target, row)
        self.assertEqual(result.status, mirror.NIET_TE_BOEKEN)

    def test_boekdatum_en_btw_periode_in_het_verslag(self) -> None:
        row = self._day(
            lines=[("0.0900", "10.00", "0.90")],
            pay=[("pin", "10.90")],
            day=date(2026, 11, 30),
            booking_date=date(2026, 12, 1),
        )
        result = mirror.mirror_day(self.target, row)
        self.assertEqual(
            (result.revenue_date, result.booking_date), (date(2026, 11, 30), date(2026, 12, 1))
        )
        self.assertEqual(result.vat_period, "2026-12")


class MirrorMonthTests(MirrorBase):
    def test_maand_telt_per_status_en_per_btw_periode(self) -> None:
        self._day(
            lines=[("0.0900", "100.00", "9.00")], pay=[("pin", "109.00")], day=date(2026, 11, 3)
        )
        self._day(
            lines=[("0.2100", "10.00", "2.10")], pay=[("contant", "12.10")], day=date(2026, 11, 4)
        )
        self._day(
            lines=[("0.0900", "10.00", "0.90")], pay=[("bitcoin", "10.90")], day=date(2026, 11, 5)
        )
        report = mirror.mirror_month(self.target, self.other_tenant, date(2026, 11, 1))
        self.assertEqual(report.counts, {mirror.KLOPT: 2, mirror.NIET_TE_BOEKEN: 1})
        self.assertEqual(report.vat_by_period["2026-11"]["21%"], Decimal("2.10"))
        self.assertEqual(report.vat_by_period["2026-11"]["9%"], Decimal("9.00"))


class MirrorDetectsTests(MirrorBase):
    def test_fout_in_de_bouwer_valt_op(self) -> None:
        """Boekt de stekker een cent te weinig omzet, dan zegt de spiegel "verschil"."""
        from orders.services.providers import snelstart_daily_revenue as rev

        row = self._day(lines=[("0.0900", "100.00", "9.00")], pay=[("pin", "109.00")])
        real = rev.amounts_of

        def scheef(payload: dict) -> dict:  # type: ignore[type-arg]
            amounts = real(payload)
            key = next(k for k in amounts if OMZET9 in k)
            amounts[key] += Decimal("0.01")
            return amounts

        with patch.object(rev, "amounts_of", side_effect=scheef):
            result = mirror.mirror_day(self.target, row)
        self.assertEqual(result.status, mirror.VERSCHIL)
        self.assertIn("omzet 9%: bron 100.00, pakket 99.99", result.lines)
