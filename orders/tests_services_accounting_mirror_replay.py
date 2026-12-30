"""Boekhoudspiegel nabootsen: bron-dag en -factuur in een testbakkerij (PLAN_BOEKHOUD_SPIEGEL COMMIT_3)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from core.test_base import TwoTenantTestCase
from orders.models import DailyRevenue, Invoice
from orders.services import accounting_mirror_replay as replay
from products.models import VatCategory


class ReplayBase(TwoTenantTestCase):
    """``other_tenant`` is de bron (zoals Korenschoof), ``tenant`` de testbakkerij."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.slug = "snelstart-test"
        self.tenant.kvk_number, self.tenant.btw_number = "12345678", "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()
        for name, rate in (("Laag", "0.09"), ("Hoog", "0.21"), ("Vrijgesteld", "0.00")):
            VatCategory.objects.get_or_create(
                tenant=self.tenant, name=name, defaults={"rate": Decimal(rate)}
            )


class ReplayDayTests(ReplayBase):
    def test_bedragen_gaan_mee_op_de_nieuwe_dag(self) -> None:
        bron = DailyRevenue.objects.create(
            tenant=self.other_tenant,
            date=date(2026, 11, 12),
            order_count=4,
            total_excl_vat=Decimal("100.00"),
            total_vat=Decimal("9.00"),
            total_incl_vat=Decimal("109.00"),
            vat_breakdown=[{"rate": "0.0900", "base": "100.00", "amount": "9.00"}],
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "100.00", "amount": "9.00"}
            ],
            payment_breakdown=[{"method": "pin", "amount": "109.00"}],
        )
        kopie = replay.replay_day(bron, self.tenant, date(2026, 12, 2))
        self.assertEqual((kopie.tenant_id, kopie.date), (self.tenant.pk, date(2026, 12, 2)))
        self.assertEqual(kopie.payment_breakdown, bron.payment_breakdown)
        self.assertEqual(kopie.total_incl_vat, Decimal("109.00"))

    def test_echte_bakkerij_wordt_geweigerd(self) -> None:
        bron = DailyRevenue.objects.create(
            tenant=self.other_tenant, date=date(2026, 11, 12), order_count=0
        )
        with self.assertRaises(replay.NotATestTenant):
            replay.replay_day(bron, self.other_tenant, date(2026, 12, 2))


class ReplayInvoiceTests(ReplayBase):
    def _bron(self, email: str = "horeca@example.org", nummer: str = "BRON-1") -> Invoice:
        lines = [
            {"type": "order_header", "order_number": "B-1"},
            {
                "order_reference": "B-1",
                "quantity": 3,
                "unit_price": "5.23",
                "line_total": "15.69",
                "tax_rate": "0.0900",
                "line_tax": "1.41",
                "is_shipping": False,
            },
            {
                "order_reference": "B-2",
                "quantity": 1,
                "unit_price": "10.00",
                "line_total": "10.00",
                "tax_rate": "0.2100",
                "line_tax": "2.10",
                "is_shipping": True,
            },
        ]
        return Invoice.objects.create(
            tenant=self.other_tenant,
            invoice_number=nummer,
            invoice_date=date(2026, 11, 20),
            due_date=date(2026, 11, 20) + timedelta(days=14),
            total_excl_vat=Decimal("25.69"),
            total_vat=Decimal("3.51"),
            total_incl_vat=Decimal("29.20"),
            line_items=lines,
            vat_breakdown=[],
            recipient_snapshot={"person": "Echte Naam", "email": email},
        )

    def test_zelfde_bedragen_nepklant_en_geen_echte_naam(self) -> None:
        bron = self._bron()
        factuur, verschillen = replay.replay_invoice(bron, self.tenant)
        self.assertEqual(verschillen, [])
        self.assertEqual(factuur.tenant_id, self.tenant.pk)
        self.assertEqual(factuur.total_incl_vat, Decimal("29.20"))
        snapshot = str(factuur.recipient_snapshot)
        self.assertNotIn("Echte Naam", snapshot)
        self.assertNotIn("horeca@example.org", snapshot)
        self.assertIn("spiegel-", snapshot)
        self.assertEqual(factuur.orders.count(), 2)

    def test_zelfde_bronklant_zelfde_nepklant_andere_bronklant_andere(self) -> None:
        a, _ = replay.replay_invoice(self._bron("a@example.org", "B1"), self.tenant)
        b, _ = replay.replay_invoice(self._bron("a@example.org", "B2"), self.tenant)
        c, _ = replay.replay_invoice(self._bron("c@example.org", "B3"), self.tenant)
        self.assertEqual(a.orders.first().customer_id, b.orders.first().customer_id)
        self.assertNotEqual(a.orders.first().customer_id, c.orders.first().customer_id)

    def test_echte_bakkerij_wordt_geweigerd(self) -> None:
        with self.assertRaises(replay.NotATestTenant):
            replay.replay_invoice(self._bron(), self.other_tenant)


class MirrorCommandTests(ReplayBase):
    def test_verslag_zonder_boeken_doet_geen_aanroep(self) -> None:
        import time
        from io import StringIO
        from unittest.mock import patch

        from django.core.management import call_command

        from orders.models import AccountingConfig
        from orders.services.providers import snelstart_setup as ss

        self.other_tenant.slug = "bron"
        self.other_tenant.save()
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "bearer_token": "bt",
                "bearer_token_expires_at": int(time.time()) + 100_000,
                ss.SETUP_KEY: {"payment_accounts": {"pin": "791d8881-0000-4000-8000-000000000006"}},
            },
        )
        DailyRevenue.objects.create(
            tenant=self.other_tenant,
            date=date(2026, 11, 12),
            order_count=1,
            total_excl_vat=Decimal("10.00"),
            total_vat=Decimal("0.90"),
            total_incl_vat=Decimal("10.90"),
            vat_breakdown=[{"rate": "0.0900", "base": "10.00", "amount": "0.90"}],
            ledger_vat_breakdown=[
                {"ledger_category": "8001", "rate": "0.0900", "base": "10.00", "amount": "0.90"}
            ],
            payment_breakdown=[{"method": "pin", "amount": "10.90"}],
        )
        out = StringIO()
        with patch("orders.services.providers.snelstart._request_with_retry") as http:
            call_command("mirror_accounting", "--bron", "bron", "--dag", "2026-11-12", stdout=out)
        http.assert_not_called()
        self.assertIn("dagomzet", out.getvalue())
        self.assertEqual(DailyRevenue.objects.filter(tenant=self.tenant).count(), 0)


class ProefDayTests(ReplayBase):
    def test_volgorde_en_grenzen(self) -> None:
        self.assertIsNone(replay.proef_day(date(2026, 12, 1)))
        self.assertEqual(replay.proef_day(date(2026, 12, 2)), date(2026, 11, 1))
        self.assertEqual(replay.proef_day(date(2026, 12, 3)), date(2026, 11, 9))
        laatste = replay.PROEF_START + timedelta(days=len(replay.PROEF_DAGEN) - 1)
        self.assertEqual(replay.proef_day(laatste), replay.PROEF_DAGEN[-1])
        self.assertIsNone(replay.proef_day(laatste + timedelta(days=1)))

    def test_proefdag_draait_een_keer_per_dag(self) -> None:
        from io import StringIO
        from unittest.mock import patch

        from django.core.cache import cache
        from django.core.management import call_command

        cache.clear()
        with patch("django.utils.timezone.localdate", return_value=date(2026, 12, 1)):
            out = StringIO()
            call_command("mirror_accounting", "--proefdag", stdout=out)
        self.assertIn("vandaag geen dag", out.getvalue())
        cache.add("spiegel-proefdag-2026-12-02", 1)
        with patch("django.utils.timezone.localdate", return_value=date(2026, 12, 2)):
            out = StringIO()
            call_command("mirror_accounting", "--proefdag", stdout=out)
        self.assertIn("al gedraaid", out.getvalue())
