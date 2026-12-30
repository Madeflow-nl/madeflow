"""Tests: betaald per bank uit het boekhoudpakket (COMMIT_15)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.utils import timezone

from core.exceptions import AccountingSyncError
from core.models.activity import ActivityLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig, Invoice
from orders.services.accounting_paid_sync import mark_paid_from_accounting

EXT = "aaaaaaaa-0000-4000-8000-000000000001"
EXT2 = "bbbbbbbb-0000-4000-8000-000000000002"


def _invoice(tenant, number: str, ext: str, **extra) -> Invoice:  # type: ignore[no-untyped-def]
    fields = {
        "tenant": tenant,
        "invoice_number": number,
        "invoice_date": date(2026, 11, 2),
        "due_date": date(2026, 11, 16),
        "total_excl_vat": Decimal("100.00"),
        "total_vat": Decimal("9.00"),
        "total_incl_vat": Decimal("109.00"),
        "sent_at": timezone.now(),
        "recipient_snapshot": {"name": "Klant", "email": "klant@example.com"},
        "line_items": [],
        "accounting_sync_status": "synced",
        "accounting_provider": "exact",
        "accounting_external_id": ext,
    }
    return Invoice.objects.create(**(fields | extra))


def _provider(paid: set[str]) -> SimpleNamespace:
    return SimpleNamespace(
        capabilities=SimpleNamespace(open_invoices=True),
        paid_invoice_ids=MagicMock(return_value=paid),
    )


class PaidSyncTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={}
        )

    def test_afgeletterde_factuur_gaat_op_betaald_met_bron_en_logregel(self) -> None:
        invoice = _invoice(self.tenant, "MF-2026-0001", EXT)
        result = mark_paid_from_accounting(self.config, _provider({EXT}))
        invoice.refresh_from_db()
        self.assertTrue(invoice.is_paid)
        self.assertIsNotNone(invoice.paid_at)
        self.assertEqual(result.marked, ["MF-2026-0001"])
        log = ActivityLog.objects.get(action="invoice_paid_from_accounting")
        self.assertEqual(log.changes, {"bron": "Exact Online"})
        # Het geld staat al in Exact: er gaat geen ontvangst terug.
        self.assertEqual(invoice.accounting_payment_status, "skipped")

    def test_niet_afgeletterd_blijft_open(self) -> None:
        invoice = _invoice(self.tenant, "MF-2026-0001", EXT)
        mark_paid_from_accounting(self.config, _provider(set()))
        invoice.refresh_from_db()
        self.assertFalse(invoice.is_paid)

    def test_een_aanroep_voor_alle_facturen(self) -> None:
        _invoice(self.tenant, "MF-2026-0001", EXT)
        _invoice(self.tenant, "MF-2026-0002", EXT2)
        provider = _provider(set())
        mark_paid_from_accounting(self.config, provider)
        provider.paid_invoice_ids.assert_called_once()
        self.assertEqual(sorted(provider.paid_invoice_ids.call_args.args[1]), [EXT, EXT2])

    def test_al_betaald_concept_creditnota_en_ander_pakket_worden_niet_gevraagd(self) -> None:
        _invoice(self.tenant, "MF-2026-0001", EXT, is_paid=True)
        _invoice(self.tenant, "MF-2026-0002", EXT2, sent_at=None)
        _invoice(self.tenant, "MF-2026-0003", "c" * 36, accounting_provider="moneybird")
        origineel = _invoice(self.tenant, "MF-2026-0004", "d" * 36)
        _invoice(self.tenant, "MF-2026-0005", "e" * 36, is_credit_note=True, credit_for=origineel)
        provider = _provider(set())
        result = mark_paid_from_accounting(self.config, provider)
        self.assertEqual(result.checked, 0)
        provider.paid_invoice_ids.assert_not_called()

    def test_pakketfout_wijzigt_niets(self) -> None:
        invoice = _invoice(self.tenant, "MF-2026-0001", EXT)
        provider = _provider(set())
        provider.paid_invoice_ids.side_effect = AccountingSyncError("Exact onbereikbaar")
        with self.assertRaises(AccountingSyncError):
            mark_paid_from_accounting(self.config, provider)
        invoice.refresh_from_db()
        self.assertFalse(invoice.is_paid)

    def test_query_budget_zonder_betaalde_facturen(self) -> None:
        _invoice(self.tenant, "MF-2026-0001", EXT)
        _invoice(self.tenant, "MF-2026-0002", EXT2)
        with self.assertNumQueries(1):
            mark_paid_from_accounting(self.config, _provider(set()))

    def test_command_slaat_het_onderhoudsvenster_over(self) -> None:
        invoice = _invoice(self.tenant, "MF-2026-0001", EXT)
        with (
            patch(
                "orders.management.commands.sync_accounting_paid.exact_client.in_maintenance_window",
                return_value=True,
            ),
            patch("orders.services.providers.exact_paid.fully_paid_entry_ids") as lees,
        ):
            call_command("sync_accounting_paid", stdout=MagicMock())
        lees.assert_not_called()
        invoice.refresh_from_db()
        self.assertFalse(invoice.is_paid)

    def test_command_zet_betaald_via_exact(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        invoice = _invoice(self.tenant, "MF-2026-0001", EXT)
        with (
            patch(
                "orders.management.commands.sync_accounting_paid.exact_client.in_maintenance_window",
                return_value=False,
            ),
            patch("orders.services.providers.exact_paid.fully_paid_entry_ids", return_value={EXT}),
        ):
            call_command("sync_accounting_paid", stdout=MagicMock())
        invoice.refresh_from_db()
        self.assertTrue(invoice.is_paid)


class PaidSyncTenantTests(TwoTenantTestCase):
    def test_factuur_van_een_andere_bakkerij_blijft_ongemoeid(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={}
        )
        vreemd = _invoice(self.other_tenant, "MF-2026-0001", EXT)
        provider = _provider({EXT})
        result = mark_paid_from_accounting(config, provider)
        vreemd.refresh_from_db()
        self.assertFalse(vreemd.is_paid)
        self.assertEqual(result.checked, 0)
