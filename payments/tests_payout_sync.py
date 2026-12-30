"""Tests voor het MolliePayout-model (COMMIT_5): uniciteit, tenant-scoping, str.

De ophaal-service en aansluiting komen later (COMMIT_6/7); dit dekt het model.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.utils import timezone
from mollie.api.error import Error as MollieError

from core.services.encrypted_credentials import set_secret
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Invoice, Order
from payments.models import MolliePayout, Payment, TenantPaymentSettings
from payments.mollie_oauth import MollieOAuthError
from payments.payout_sync import PayoutSyncResult, _match_payments, sync_payouts_for_tenant

_GET_CLIENT = "payments.payout_sync.get_valid_mollie_client"

_CLIENT = "payments.payout_sync.MollieClient"
_SYNC = "payments.payout_sync.sync_payouts_for_tenant"


class MolliePayoutModelTests(TwoTenantTestCase):
    def _make_payout(
        self, *, settlement_id: str, tenant: Any = None, **kwargs: Any
    ) -> MolliePayout:
        return MolliePayout.objects.create(
            tenant=tenant or self.tenant,
            settlement_id=settlement_id,
            status=MolliePayout.STATUS_PAIDOUT,
            **kwargs,
        )

    def test_str_contains_id_and_net_amount(self) -> None:
        payout = self._make_payout(settlement_id="stl_1", net_amount=Decimal("100.00"))
        self.assertIn("stl_1", str(payout))
        self.assertIn("100.00", str(payout))

    def test_same_settlement_id_across_tenants_allowed(self) -> None:
        self._make_payout(settlement_id="stl_x")
        self._make_payout(settlement_id="stl_x", tenant=self.other_tenant)
        self.assertEqual(MolliePayout.objects.filter(settlement_id="stl_x").count(), 2)

    def test_duplicate_settlement_id_same_tenant_raises(self) -> None:
        self._make_payout(settlement_id="stl_dup")
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._make_payout(settlement_id="stl_dup")

    def test_tenant_scoping_excludes_other_tenant(self) -> None:
        mine = self._make_payout(settlement_id="stl_mine")
        self._make_payout(settlement_id="stl_theirs", tenant=self.other_tenant)
        scoped = list(MolliePayout.objects.for_tenant(self.tenant))
        self.assertEqual(scoped, [mine])


class MollieSettlementsTokenFieldTests(MadeFlowTestCase):
    def test_token_default_blank_and_round_trips(self) -> None:
        ps, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        self.assertEqual(ps.mollie_settlements_token, "")
        ps.mollie_settlements_token = "access_test123"
        ps.save(update_fields=["mollie_settlements_token"])
        ps.refresh_from_db()
        self.assertEqual(ps.mollie_settlements_token, "access_test123")


def _page(items: list[Any]) -> MagicMock:
    """Mock Mollie-PaginationList: herhaalbaar itereerbaar, één pagina."""
    page = MagicMock()
    page.__iter__.side_effect = lambda: iter(items)
    page.has_next.return_value = False
    return page


class PayoutSyncTests(TwoTenantTestCase):
    """sync_payouts_for_tenant met de Mollie-client volledig gemockt."""

    def _set_token(self, *, token: str = "access_test", tenant: Any = None) -> None:  # noqa: S107
        ps, _ = TenantPaymentSettings.objects.get_or_create(tenant=tenant or self.tenant)
        ps.mollie_settlements_token = token
        ps.save(update_fields=["mollie_settlements_token"])

    def _local_payment(
        self,
        *,
        mollie_id: str,
        amount: str,
        paid_day: datetime,
        tenant: Any = None,
        customer: Any = None,
    ) -> Payment:
        order = Order.objects.create(
            tenant=tenant or self.tenant,
            customer=customer or self.customer,
            order_number=f"PO-{mollie_id}",
            order_date=paid_day,
            total=Decimal(amount),
            total_tax=Decimal("0.00"),
            status="completed",
            payment_method="mollie",
        )
        return Payment.objects.create(
            order=order,
            mollie_payment_id=mollie_id,
            status="paid",
            amount=Decimal(amount),
            paid_at=paid_day,
        )

    def _invoice(
        self, *, number: str, total: str, is_paid: bool = True, tenant: Any = None
    ) -> Invoice:
        return Invoice.objects.create(
            tenant=tenant or self.tenant,
            invoice_number=number,
            invoice_date=date(2026, 6, 1),
            due_date=date(2026, 6, 15),
            total_excl_vat=Decimal(total),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal(total),
            is_paid=is_paid,
        )

    def _settlement(
        self,
        *,
        sid: str,
        status: str = "paidout",
        settled_at: Any = "2026-06-02T00:00:00+00:00",
        net: str = "0.00",
        periods: dict[str, Any] | None = None,
        payment_ids: tuple[str, ...] = (),
        payment_settlements: dict[str, str] | None = None,
        descriptions: dict[str, str] | None = None,
        refunds: tuple[str, ...] = (),
        chargebacks: tuple[str, ...] = (),
    ) -> MagicMock:
        ps = payment_settlements or {}
        desc = descriptions or {}
        s = MagicMock()
        s.id = sid
        s.status = status
        s.settled_at = settled_at
        s.amount = {"value": net, "currency": "EUR"}
        s.periods = periods or {}
        s.payments.list.return_value = _page(
            [
                MagicMock(
                    id=pid,
                    settlement_amount={"value": ps.get(pid, "0.00"), "currency": "EUR"},
                    description=desc.get(pid, ""),
                )
                for pid in payment_ids
            ]
        )
        s.refunds.list.return_value = _page(
            [MagicMock(settlement_amount={"value": v, "currency": "EUR"}) for v in refunds]
        )
        s.chargebacks.list.return_value = _page(
            [MagicMock(settlement_amount={"value": v, "currency": "EUR"}) for v in chargebacks]
        )
        return s

    def _client(self, mock_cls: MagicMock, settlements: list[Any]) -> MagicMock:
        client = MagicMock()
        client.settlements.list.return_value = _page(settlements)
        mock_cls.return_value = client
        return client

    @patch(_CLIENT)
    def test_happy_two_settlements_matched_per_day(self, mock_cls: MagicMock) -> None:
        self._set_token()
        day = timezone.make_aware(datetime(2026, 6, 1, 12, 0))
        self._local_payment(mollie_id="tr_a", amount="50.00", paid_day=day)
        s1 = self._settlement(
            sid="stl_1",
            net="49.50",
            periods={
                "2026": {
                    "06": {
                        "revenue": [{"amountGross": {"value": "50.00"}}],
                        "costs": [{"amountGross": {"value": "0.50"}}],
                    }
                }
            },
            payment_ids=("tr_a",),
        )
        s2 = self._settlement(sid="stl_2", net="0.00")
        self._client(mock_cls, [s1, s2])

        result = sync_payouts_for_tenant(self.tenant)

        self.assertEqual(result.synced, 2)
        self.assertEqual(MolliePayout.objects.filter(tenant=self.tenant).count(), 2)
        rec = MolliePayout.objects.get(tenant=self.tenant, settlement_id="stl_1")
        self.assertEqual(rec.net_amount, Decimal("49.50"))
        self.assertEqual(rec.gross_amount, Decimal("50.00"))
        self.assertEqual(rec.cost_amount, Decimal("0.50"))
        self.assertEqual(rec.periods["matched_days"]["2026-06-01"]["count"], 1)
        self.assertEqual(rec.periods["matched_days"]["2026-06-01"]["amount"], "50.00")

    @patch(_CLIENT)
    def test_idempotent_second_run_no_duplicate(self, mock_cls: MagicMock) -> None:
        self._set_token()
        self._client(mock_cls, [self._settlement(sid="stl_1", net="10.00")])
        sync_payouts_for_tenant(self.tenant)
        sync_payouts_for_tenant(self.tenant)
        self.assertEqual(
            MolliePayout.objects.filter(tenant=self.tenant, settlement_id="stl_1").count(), 1
        )

    @patch(_CLIENT)
    def test_status_change_open_to_paidout_followed(self, mock_cls: MagicMock) -> None:
        self._set_token()
        s1 = self._settlement(sid="stl_1", status="open", settled_at=None, net="0.00")
        self._client(mock_cls, [s1])
        sync_payouts_for_tenant(self.tenant)
        self.assertEqual(MolliePayout.objects.get(settlement_id="stl_1").status, "open")

        s1.status = "paidout"
        s1.settled_at = "2026-06-02T00:00:00+00:00"
        sync_payouts_for_tenant(self.tenant)
        rec = MolliePayout.objects.get(settlement_id="stl_1")
        self.assertEqual(rec.status, "paidout")
        self.assertIsNotNone(rec.settled_at)

    @patch(_CLIENT)
    def test_api_error_propagates(self, mock_cls: MagicMock) -> None:
        self._set_token()
        client = MagicMock()
        client.settlements.list.side_effect = MollieError("boom")
        mock_cls.return_value = client
        with self.assertRaises(MollieError):
            sync_payouts_for_tenant(self.tenant)

    @patch(_CLIENT)
    def test_unknown_payment_marked_outside_madeflow(self, mock_cls: MagicMock) -> None:
        self._set_token()
        self._client(mock_cls, [self._settlement(sid="stl_1", payment_ids=("tr_unknown",))])
        result = sync_payouts_for_tenant(self.tenant)
        self.assertEqual(result.unmatched_payments, 1)
        rec = MolliePayout.objects.get(settlement_id="stl_1")
        self.assertEqual(rec.periods["unmatched_payments"], 1)
        self.assertEqual(rec.periods["matched_days"], {})

    @patch(_CLIENT)
    def test_no_token_skips_without_api_calls(self, mock_cls: MagicMock) -> None:
        # Geen OAuth-creds en geen plak-token (default "") -> fail-closed.
        result = sync_payouts_for_tenant(self.tenant)
        self.assertTrue(result.skipped)
        self.assertIn("token", result.skip_reason.lower())
        mock_cls.assert_not_called()

    def _set_oauth(self, *, access: str = "acc_oauth", tenant: Any = None) -> None:
        ps, _ = TenantPaymentSettings.objects.get_or_create(tenant=tenant or self.tenant)
        set_secret(ps.mollie_oauth_credentials, "access_token", access)
        ps.save(update_fields=["mollie_oauth_credentials"])

    @patch(_GET_CLIENT)
    @patch(_CLIENT)
    def test_uses_oauth_client_when_connected(
        self, mock_cls: MagicMock, mock_get_client: MagicMock
    ) -> None:
        # OAuth-creds aanwezig -> sync gebruikt de OAuth-client (geen plak-token nodig).
        self._set_oauth()
        oauth_client = MagicMock()
        oauth_client.settlements.list.return_value = _page(
            [self._settlement(sid="stl_o", net="5.00")]
        )
        mock_get_client.return_value = oauth_client

        result = sync_payouts_for_tenant(self.tenant)

        mock_get_client.assert_called_once_with(self.tenant)
        mock_cls.assert_not_called()  # plak-token-client niet gebouwd
        self.assertEqual(result.synced, 1)

    @patch(_GET_CLIENT, side_effect=MollieOAuthError("geen oauth"))
    @patch(_CLIENT)
    def test_falls_back_to_plak_token_when_no_oauth(
        self, mock_cls: MagicMock, _mock_get_client: MagicMock
    ) -> None:
        # Geen geldige OAuth -> terugval op het plak-token.
        self._set_token(token="plak_xyz")
        client = self._client(mock_cls, [self._settlement(sid="stl_p", net="3.00")])

        result = sync_payouts_for_tenant(self.tenant)

        client.set_access_token.assert_called_once_with("plak_xyz")
        self.assertEqual(result.synced, 1)

    @patch(_GET_CLIENT, side_effect=MollieOAuthError("config ontbreekt"))
    @patch(_CLIENT)
    def test_oauth_unusable_and_no_plak_token_skips_not_crashes(
        self, mock_cls: MagicMock, _mock_get_client: MagicMock
    ) -> None:
        # is_mollie_connected=True via opgeslagen OAuth-creds, maar de OAuth-client is
        # onbruikbaar (bv. ontbrekende MOLLIE_OAUTH_*-config in de cron-context) en er
        # is geen plak-token: netjes overslaan i.p.v. set_access_token("") (de prod-crash
        # die KRS's nachtsync stillegde, 2026-06-15).
        self._set_oauth(access="acc_present")  # -> is_mollie_connected True

        result = sync_payouts_for_tenant(self.tenant)

        self.assertTrue(result.skipped)
        self.assertIn("auth", result.skip_reason.lower())
        mock_cls.assert_not_called()  # nooit een plak-token-client met "" gebouwd

    @patch(_GET_CLIENT)
    def test_invalid_oauth_token_error_propagates_per_tenant(
        self, mock_get_client: MagicMock
    ) -> None:
        # Ongeldig/verlopen OAuth-token -> de Mollie-fout propageert zodat de caller
        # (command) deze tenant isoleert en de rest niet meesleept.
        self._set_oauth(access="acc_bad")
        oauth_client = MagicMock()
        oauth_client.settlements.list.side_effect = MollieError("401 unauthorized")
        mock_get_client.return_value = oauth_client

        with self.assertRaises(MollieError):
            sync_payouts_for_tenant(self.tenant)

    @patch(_CLIENT)
    def test_tenant_b_payment_never_matched_for_a(self, mock_cls: MagicMock) -> None:
        self._set_token()
        day = timezone.make_aware(datetime(2026, 6, 1, 12, 0))
        # Lokale betaling hoort bij tenant B.
        self._local_payment(
            mollie_id="tr_b",
            amount="99.00",
            paid_day=day,
            tenant=self.other_tenant,
            customer=self.other_customer,
        )
        self._client(mock_cls, [self._settlement(sid="stl_1", payment_ids=("tr_b",))])
        result = sync_payouts_for_tenant(self.tenant)
        self.assertEqual(result.unmatched_payments, 1)  # niet gematcht voor tenant A
        rec = MolliePayout.objects.get(tenant=self.tenant, settlement_id="stl_1")
        self.assertEqual(rec.periods["matched_days"], {})

    @patch(_CLIENT)
    def test_empty_payment_id_skipped(self, mock_cls: MagicMock) -> None:
        self._set_token()
        self._client(mock_cls, [self._settlement(sid="stl_1", payment_ids=("",))])
        result = sync_payouts_for_tenant(self.tenant)
        self.assertEqual(result.unmatched_payments, 0)  # lege id overgeslagen, geen unmatched

    @patch(_CLIENT)
    def test_dry_run_writes_no_records(self, mock_cls: MagicMock) -> None:
        self._set_token()
        self._client(mock_cls, [self._settlement(sid="stl_1", net="10.00")])
        result = sync_payouts_for_tenant(self.tenant, dry_run=True)
        self.assertEqual(result.synced, 1)
        self.assertEqual(MolliePayout.objects.filter(tenant=self.tenant).count(), 0)

    @patch(_CLIENT)
    def test_successful_run_stamps_last_sync(self, mock_cls: MagicMock) -> None:
        """De koppelkaart leest dit veld; zonder stempel liegt hij over de gezondheid."""
        self._set_token()
        self._client(mock_cls, [self._settlement(sid="stl_1", net="10.00")])

        sync_payouts_for_tenant(self.tenant)

        ps = TenantPaymentSettings.objects.get(tenant=self.tenant)
        self.assertIsNotNone(ps.mollie_oauth_last_sync_at)

    @patch(_CLIENT)
    def test_dry_run_does_not_stamp_last_sync(self, mock_cls: MagicMock) -> None:
        self._set_token()
        self._client(mock_cls, [self._settlement(sid="stl_1", net="10.00")])

        sync_payouts_for_tenant(self.tenant, dry_run=True)

        ps = TenantPaymentSettings.objects.get(tenant=self.tenant)
        self.assertIsNone(ps.mollie_oauth_last_sync_at)

    @patch(_CLIENT)
    def test_reconciliation_inputs_captured(self, mock_cls: MagicMock) -> None:
        self._set_token()
        day = timezone.make_aware(datetime(2026, 6, 1, 12, 0))
        self._local_payment(mollie_id="tr_a", amount="50.00", paid_day=day)
        s1 = self._settlement(
            sid="stl_1",
            net="48.50",
            payment_ids=("tr_a", "tr_x"),  # tr_a gematcht, tr_x onbekend (buiten-periode)
            payment_settlements={"tr_a": "50.00", "tr_x": "20.00"},
            refunds=("-10.00",),
            chargebacks=("-5.00",),
        )
        self._client(mock_cls, [s1])
        sync_payouts_for_tenant(self.tenant)
        rec = MolliePayout.objects.get(settlement_id="stl_1").periods["reconciliation"]
        self.assertEqual(rec["matched_settlement"], "50.00")
        self.assertEqual(rec["buiten_periode"], "20.00")
        self.assertEqual(rec["refunds"], "-10.00")
        self.assertEqual(rec["chargebacks"], "-5.00")

    @patch(_CLIENT)
    def test_factuur_betaling_telt_als_matched_facturen(self, mock_cls: MagicMock) -> None:
        # Betaling zonder lokale order maar mét betaalde factuur -> matched_facturen
        # (niet buiten_periode), per stuk bewaard.
        self._set_token()
        self._invoice(number="KRS-2026-0031", total="138.00")
        self._client(
            mock_cls,
            [
                self._settlement(
                    sid="stl_1",
                    net="138.00",
                    payment_ids=("tr_inv",),
                    payment_settlements={"tr_inv": "138.00"},
                    descriptions={"tr_inv": "Factuur KRS-2026-0031"},
                )
            ],
        )
        result = sync_payouts_for_tenant(self.tenant)
        self.assertEqual(result.unmatched_payments, 0)
        rec = MolliePayout.objects.get(settlement_id="stl_1").periods["reconciliation"]
        self.assertEqual(rec["matched_facturen"], "138.00")
        self.assertEqual(rec["buiten_periode"], "0.00")
        self.assertEqual(rec["facturen"], [{"nummer": "KRS-2026-0031", "bedrag": "138.00"}])

    @patch(_CLIENT)
    def test_factuur_lookalike_zonder_betaalde_invoice_blijft_buiten_periode(
        self, mock_cls: MagicMock
    ) -> None:
        # Omschrijving "Factuur ..." maar geen betaalde Invoice -> fail-safe -> buiten_periode.
        self._set_token()
        self._client(
            mock_cls,
            [
                self._settlement(
                    sid="stl_1",
                    net="50.00",
                    payment_ids=("tr_x",),
                    payment_settlements={"tr_x": "50.00"},
                    descriptions={"tr_x": "Factuur KRS-2026-9999"},
                )
            ],
        )
        result = sync_payouts_for_tenant(self.tenant)
        self.assertEqual(result.unmatched_payments, 1)
        rec = MolliePayout.objects.get(settlement_id="stl_1").periods["reconciliation"]
        self.assertEqual(rec["matched_facturen"], "0.00")
        self.assertEqual(rec["buiten_periode"], "50.00")
        self.assertEqual(rec["facturen"], [])

    @patch(_CLIENT)
    def test_order_match_heeft_voorrang_op_factuur_match(self, mock_cls: MagicMock) -> None:
        # Een betaling die een lokale order matcht wordt nooit als factuur geteld,
        # ook al ziet de omschrijving eruit als "Factuur ...".
        self._set_token()
        day = timezone.make_aware(datetime(2026, 6, 1, 12, 0))
        self._local_payment(mollie_id="tr_a", amount="50.00", paid_day=day)
        self._invoice(number="KRS-2026-0031", total="50.00")
        self._client(
            mock_cls,
            [
                self._settlement(
                    sid="stl_1",
                    net="50.00",
                    payment_ids=("tr_a",),
                    payment_settlements={"tr_a": "50.00"},
                    descriptions={"tr_a": "Factuur KRS-2026-0031"},
                )
            ],
        )
        sync_payouts_for_tenant(self.tenant)
        rec = MolliePayout.objects.get(settlement_id="stl_1").periods["reconciliation"]
        self.assertEqual(rec["matched_settlement"], "50.00")
        self.assertEqual(rec["matched_facturen"], "0.00")
        self.assertEqual(rec["facturen"], [])

    @patch(_CLIENT)
    def test_factuur_andere_tenant_niet_gematcht(self, mock_cls: MagicMock) -> None:
        # Factuur van tenant B; tenant A's payout mag 'm nooit als factuur herkennen.
        self._set_token()
        self._invoice(number="KRS-2026-0031", total="138.00", tenant=self.other_tenant)
        self._client(
            mock_cls,
            [
                self._settlement(
                    sid="stl_1",
                    net="138.00",
                    payment_ids=("tr_inv",),
                    payment_settlements={"tr_inv": "138.00"},
                    descriptions={"tr_inv": "Factuur KRS-2026-0031"},
                )
            ],
        )
        result = sync_payouts_for_tenant(self.tenant)
        self.assertEqual(result.unmatched_payments, 1)
        rec = MolliePayout.objects.get(tenant=self.tenant, settlement_id="stl_1").periods[
            "reconciliation"
        ]
        self.assertEqual(rec["matched_facturen"], "0.00")
        self.assertEqual(rec["buiten_periode"], "138.00")

    def test_factuur_lookup_geen_n_plus_one(self) -> None:
        # _match_payments doet alleen een Invoice-lookup voor "Factuur ..."-kandidaten,
        # niet per betaling: 4 betalingen (3 niet-factuur + 1 factuur) -> 4 Payment-
        # lookups + 1 Invoice-lookup = 5 queries. Zonder de short-circuit zou het 8 zijn.
        self._invoice(number="KRS-2026-0031", total="138.00")
        settlement = self._settlement(
            sid="stl_1",
            payment_ids=("a", "b", "c", "tr_inv"),
            payment_settlements={"a": "1.00", "b": "1.00", "c": "1.00", "tr_inv": "138.00"},
            descriptions={
                "a": "Bestelling 1",
                "b": "Bestelling 2",
                "c": "Bestelling 3",
                "tr_inv": "Factuur KRS-2026-0031",
            },
        )
        with self.assertNumQueries(5):
            result = _match_payments(self.tenant, settlement)
        self.assertEqual(result.matched_facturen, Decimal("138.00"))
        self.assertEqual(result.unmatched_count, 3)


class SyncMolliePayoutsCommandTests(TwoTenantTestCase):
    """Command-orchestratie met de payout-service gemockt."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.save(update_fields=["is_demo"])

    def test_dry_run_flag_passed_to_service(self) -> None:
        result = PayoutSyncResult(tenant_id=self.tenant.pk, synced=2)
        with patch(_SYNC, return_value=result) as mock_sync:
            call_command(
                "sync_mollie_payouts", "--tenant", self.tenant.slug, "--dry-run", stdout=StringIO()
            )
        mock_sync.assert_called_once()
        self.assertTrue(mock_sync.call_args.kwargs["dry_run"])

    def test_exception_for_one_tenant_does_not_stop_others(self) -> None:
        with patch(_SYNC, side_effect=RuntimeError("boom")) as mock_sync:
            call_command("sync_mollie_payouts", stdout=StringIO(), stderr=StringIO())
        # Beide non-demo tenants geprobeerd ondanks de fout bij de eerste.
        self.assertEqual(mock_sync.call_count, 2)

    def test_skip_reason_printed(self) -> None:
        out = StringIO()
        skipped = PayoutSyncResult(
            tenant_id=self.tenant.pk, skipped=True, skip_reason="Geen Mollie settlements-token."
        )
        with patch(_SYNC, return_value=skipped):
            call_command("sync_mollie_payouts", "--tenant", self.tenant.slug, stdout=out)
        self.assertIn("Geen Mollie settlements-token", out.getvalue())
