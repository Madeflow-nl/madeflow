"""Doorsturen naar de boekhouder vanuit de wizard (PLAN_BOEKHOUDWIZARD, COMMIT_9a2)."""

from __future__ import annotations

from typing import Any

from django.core import mail
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import AccountantInvite, AccountingConfig, AccountingSetupDraft
from orders.tests_services_setup_wizard_snelstart import _credentials

_URL = reverse("orders:setup_wizard")
_INVITE = reverse("orders:setup_wizard_invite")
_REVOKE = reverse("orders:setup_wizard_revoke")


class AccountantInviteViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="snelstart", is_active=True, credentials=_credentials()
        )
        AccountingSetupDraft.objects.create(
            tenant=self.tenant, package="snelstart", answers={}, route="accountant"
        )

    def _send(self, **data: object) -> Any:
        payload: dict[str, object] = {
            "email": "boekhouder@example.com",
            "steps": ["revenue_vat", "money"],
        }
        payload.update(data)
        return self.client.post(f"{_INVITE}?step=4", payload)

    def test_venster_op_de_boekhouderstap_met_alle_stappen_aangevinkt(self) -> None:
        resp = self.client.get(f"{_URL}?step=4")
        self.assertContains(resp, "Laat je boekhouder dit invullen")
        self.assertContains(resp, 'value="money"')
        self.assertNotContains(resp, 'value="administration"')

    def test_versturen_en_dan_wachten_op_de_boekhouder(self) -> None:
        resp = self._send()
        self.assertRedirects(resp, f"{_URL}?step=4", fetch_redirect_response=False)
        self.assertEqual(len(mail.outbox), 1)
        page = self.client.get(f"{_URL}?step=4")
        self.assertContains(page, "{ duration: 600000 }")
        self.assertContains(page, "Wacht op je boekhouder")
        self.assertContains(page, "boekhouder@example.com")

    def test_intrekken(self) -> None:
        self._send()
        self.client.post(f"{_REVOKE}?step=4")
        self.assertTrue(AccountantInvite.objects.get().revoked_at)
        self.assertContains(self.client.get(f"{_URL}?step=4"), "Stuur de code")

    def test_zonder_stappen_niets_verstuurd(self) -> None:
        resp = self._send(steps=[])
        self.assertContains(resp, "Kies minstens één stap.")
        self.assertFalse(AccountantInvite.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_niet_eigenaar_kan_niet_uitnodigen_of_intrekken(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        self.assertEqual(self.client.post(_INVITE, {"email": "x@example.com"}).status_code, 403)
        self.assertEqual(self.client.post(_REVOKE).status_code, 403)
        self.assertFalse(AccountantInvite.objects.exists())

    def test_get_mag_niet(self) -> None:
        self.assertEqual(self.client.get(_INVITE).status_code, 405)
        self.assertEqual(self.client.get(_REVOKE).status_code, 405)

    def test_eigenaar_ziet_dat_de_boekhouder_klaar_is(self) -> None:
        from orders.services.setup_wizard.invite import finish_invite

        self._send()
        import re

        from orders.services.setup_wizard.invite import normalize_code

        found = re.search(r"[A-Z0-9]{4}-[A-Z0-9]{4}-[A-Z0-9]{4}", str(mail.outbox[0].body))
        assert found is not None
        raw = normalize_code(found.group(0))
        with self.captureOnCommitCallbacks(execute=True):
            self.assertTrue(finish_invite(tenant=self.tenant, raw_token=raw))
        self.assertContains(self.client.get(f"{_URL}?step=4"), "Je boekhouder is klaar.")
