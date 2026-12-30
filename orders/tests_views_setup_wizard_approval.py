"""Schermen van de eigenaar bij een koppeling van de boekhouder (PLAN_BOEKHOUDWIZARD V6e)."""

from __future__ import annotations

from unittest import mock

from django.core import mail
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models import AccountantInvite, AccountingConfig, AccountingSetupDraft

_WIZARD = reverse("orders:setup_wizard")
_APPROVE = reverse("orders:setup_wizard_approve")
_INVITE = "orders.services.setup_wizard.invite"
_BOUND = {"division": "111", "division_bound": "111", "division_name": "Bakkerij Proef"}


class OwnerApprovalViewTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        AccountingSetupDraft.objects.create(
            tenant=self.tenant, package="exact", answers={}, route="accountant"
        )

    def _pending(self) -> AccountingConfig:
        return AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            approval_pending=True,
            credentials=dict(_BOUND),
        )

    def test_koppelstap_biedt_de_boekhouder_koppelen_aan(self) -> None:
        page = self.client.get(f"{_WIZARD}?step=2")
        self.assertContains(page, "Of laat je boekhouder koppelen en invullen")
        self.assertContains(page, "koppelt je boekhouder het pakket met de eigen login")

    def test_eerder_verstuurd_dan_geen_koppelen_door_de_boekhouder(self) -> None:
        """Proef op test 4 dec: de eigenaar kon een code sturen die nooit kon koppelen."""
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact", credentials={})
        with mock.patch(f"{_INVITE}.last_place", return_value=("123", "70")):
            page = self.client.get(f"{_WIZARD}?step=2")
            resp = self.client.post(
                reverse("orders:setup_wizard_invite") + "?step=2",
                {"email": "boekhouder@example.com", "steps": ["money"]},
            )
        self.assertNotContains(page, "Of laat je boekhouder koppelen en invullen")
        self.assertEqual(resp.status_code, 302)
        self.assertFalse(AccountantInvite.objects.filter(tenant=self.tenant).exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_na_ontkoppelen_geen_boekhouder_is_klaar(self) -> None:
        """Proef op test 4 dec 2026: een oude, afgeronde code liet "klaar" staan na ontkoppelen."""
        from datetime import timedelta

        from django.utils import timezone

        AccountantInvite.objects.create(
            tenant=self.tenant,
            email="boekhouder@example.com",
            steps=["money"],
            token_hash="x" * 64,
            expires_at=timezone.now() + timedelta(days=1),
            used_at=timezone.now(),
        )
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact", credentials={})
        page = self.client.get(f"{_WIZARD}?step=2")
        self.assertContains(page, "Of laat je boekhouder koppelen en invullen")
        self.assertNotContains(page, "Je boekhouder is klaar.")

    def test_code_sturen_zonder_koppeling_mag_hij_koppelen(self) -> None:
        resp = self.client.post(
            reverse("orders:setup_wizard_invite") + "?step=2",
            {"email": "boekhouder@example.com", "steps": ["money"]},
        )
        self.assertEqual(resp.status_code, 302)
        invite = AccountantInvite.objects.get(tenant=self.tenant)
        self.assertTrue(invite.may_connect)
        self.assertEqual(len(mail.outbox), 1)

    def test_bevestigkaart_en_opslaan_uit(self) -> None:
        self._pending()
        review = self.client.get(f"{_WIZARD}?step=2")
        self.assertContains(review, "Is dit jouw administratie?")
        self.assertContains(review, "Bakkerij Proef (111)")

    def test_bevestigen_vraagt_het_vinkje(self) -> None:
        config = self._pending()
        self.client.post(_APPROVE, {"administration": "Bakkerij Proef (111)"})
        config.refresh_from_db()
        self.assertTrue(config.approval_pending)
        self.client.post(_APPROVE, {"mine": "on", "administration": "Bakkerij Proef (111)"})
        config.refresh_from_db()
        self.assertFalse(config.approval_pending)

    def test_alleen_de_eigenaar(self) -> None:
        config = self._pending()
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        resp = self.client.post(_APPROVE, {"mine": "on", "administration": "Bakkerij Proef (111)"})
        self.assertEqual(resp.status_code, 403)
        config.refresh_from_db()
        self.assertTrue(config.approval_pending)

    def test_boekhouder_kiest_nog(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            approval_pending=True,
            credentials={"access_token": "x"},
        )
        page = self.client.get(f"{_WIZARD}?step=2")
        self.assertContains(page, "kiest nu de administratie")
        self.assertNotContains(page, "De koppeling is nog niet af")
