"""De eigenaar bevestigt de administratie die de boekhouder koppelde (PLAN_BOEKHOUDWIZARD V6e)."""

from __future__ import annotations

from core.models import ActivityLog
from core.services.activity_log import log_activity
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.accounting_sync import get_accounting_config
from orders.services.setup_wizard import approval
from orders.services.setup_wizard.draft import DraftRefused, confirm_draft

_BOUND = {"division": "111", "division_bound": "111", "division_name": "Bakkerij Proef"}
_LABEL = "Bakkerij Proef (111)"


class ApprovalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            approval_pending=True,
            credentials=dict(_BOUND),
        )

    def test_eigenaar_ziet_naam_en_nummer_en_wanneer(self) -> None:
        log_activity(
            tenant=self.tenant,
            actor=None,
            action="accountant_connected",
            target_type="accountant_invite",
        )
        pending = approval.pending_approval(self.tenant)
        assert pending is not None
        self.assertEqual(pending.label, "Bakkerij Proef (111)")
        self.assertIsNotNone(pending.connected_on)

    def test_bevestigen_haalt_het_slot_eraf_en_logt(self) -> None:
        label = approval.approve(self.tenant, seen=_LABEL, actor=self.user)
        self.assertEqual(label, "Bakkerij Proef (111)")
        self.config.refresh_from_db()
        self.assertFalse(self.config.approval_pending)
        self.assertEqual(get_accounting_config(self.tenant), self.config)
        self.assertIsNone(approval.pending_approval(self.tenant))
        logged = ActivityLog.objects.get(action="accounting_administration_approved")
        self.assertEqual(logged.actor, self.user)

    def test_intussen_andere_administratie_dan_geldt_het_vinkje_niet(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(
            credentials={**_BOUND, "division": "222", "division_name": "Ander"}
        )
        with self.assertRaises(approval.NothingToApprove):
            approval.approve(self.tenant, seen=_LABEL, actor=self.user)
        self.config.refresh_from_db()
        self.assertTrue(self.config.approval_pending)

    def test_ontkoppelen_trekt_de_code_van_de_boekhouder_in(self) -> None:
        from orders.services.accounting_disconnect import disconnect
        from orders.services.setup_wizard import invite as inv

        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        issued = inv.create_invite(
            tenant=self.tenant, email="b@example.com", steps=["money"], actor=self.user
        )
        disconnect(self.tenant, self.user)
        self.assertIsNone(inv.find_invite(tenant=self.tenant, raw_token=issued.raw_token))

    def test_slot_laat_wachten_in_plaats_van_overslaan(self) -> None:
        """Koude blik 4 dec, 2: facturen tijdens het slot komen op 'pending', niet 'skipped'."""
        from orders.services.providers.exact_client import APPROVAL_PENDING
        from orders.services.providers.registry import provider_for

        self.assertEqual(get_accounting_config(self.tenant), self.config)
        self.assertEqual(provider_for(self.config).setup_missing(self.config)[0], APPROVAL_PENDING)
        from orders.services.providers.exact_provider import ExactProvider

        missing = ExactProvider().cash_count_setup_missing(self.config)
        self.assertEqual(missing[0], APPROVAL_PENDING)

    def test_twee_keer_bevestigen_niets_te_doen(self) -> None:
        approval.approve(self.tenant, seen=_LABEL, actor=self.user)
        with self.assertRaises(approval.NothingToApprove):
            approval.approve(self.tenant, seen=_LABEL, actor=self.user)

    def test_nog_niet_gekozen_is_niets_te_bevestigen(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(is_active=False)
        self.assertIsNone(approval.pending_approval(self.tenant))
        self.assertTrue(approval.accountant_choosing(self.tenant))
        with self.assertRaises(approval.NothingToApprove):
            approval.approve(self.tenant, seen=_LABEL, actor=self.user)

    def test_eigen_koppeling_van_de_eigenaar_hoeft_niets(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(approval_pending=False)
        self.assertIsNone(approval.pending_approval(self.tenant))
        self.assertFalse(approval.accountant_choosing(self.tenant))

    def test_andere_bakkerij_ziet_niets(self) -> None:
        self.assertIsNone(approval.pending_approval(self.other_tenant))
        with self.assertRaises(approval.NothingToApprove):
            approval.approve(self.other_tenant, seen=_LABEL, actor=self.other_user)
        self.config.refresh_from_db()
        self.assertTrue(self.config.approval_pending)

    def test_opslaan_en_starten_weigert_tot_bevestigd(self) -> None:
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        with self.assertRaises(DraftRefused) as refused:
            confirm_draft(self.tenant, actor=self.user)
        self.assertEqual(refused.exception.errors, [approval.APPROVE_FIRST])
        self.assertTrue(AccountingSetupDraft.objects.filter(tenant=self.tenant).exists())
