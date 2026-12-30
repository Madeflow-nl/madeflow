"""Stuur je boekhouder de vraag om ontbrekende rechten (opmerking eigenaar 2 dec 2026).

Bij ontbrekende rechten staat in "Wat je nu doet" een invulveld: de eigenaar hoeft niet zelf uit te
zoeken wat hij moet vragen. De mail noemt de rechten en waar ze in het pakket staan.
"""

from __future__ import annotations

from datetime import date

from django.core import mail
from django.test import Client
from django.urls import reverse

from core.models import ActivityLog, TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.providers.exact_rights import RIGHTS_KEY, checked_list
from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup

_URL = reverse("orders:setup_wizard")
_ASK = reverse("orders:setup_wizard_rights_request")
_MISSING = ["Kasboekingen invoeren", "Dagboeken aanmaken"]


class RightsRequestTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            books_from=date(2027, 1, 1),
        )
        attach_token_chain(self.config)
        with_setup(self.config)
        self._rights(_MISSING)

    def _rights(self, missing: list[str]) -> None:
        creds = self.config.credentials
        creds[RIGHTS_KEY] = {
            "checks": checked_list(),
            "checked_on": "02-12-2026 09:00",
            "missing": missing,
            "error": "",
        }
        AccountingConfig.objects.filter(pk=self.config.pk).update(credentials=creds)

    def test_invulveld_staat_bij_wat_je_nu_doet(self) -> None:
        page = self.client.get(f"{_URL}?step=2")
        self.assertContains(page, f'action="{_ASK}?step=2"')
        self.assertContains(page, "Stuur je boekhouder de vraag")

    def test_mail_noemt_de_rechten_en_waar_ze_staan(self) -> None:
        resp = self.client.post(_ASK, {"email": "remco@example.com"}, follow=True)
        self.assertContains(resp, "remco@example.com")
        self.assertEqual(len(mail.outbox), 1)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ["remco@example.com"])
        body = sent.body + "".join(str(alt[0]) for alt in getattr(sent, "alternatives", []))
        for label in _MISSING:
            self.assertIn(label, body)
        self.assertIn("rollen van die gebruiker", body)
        # Geen bestelmail: de voettekst zegt waarom de boekhouder dit krijgt.
        self.assertNotIn("bestelling hebt geplaatst", body)
        self.assertIn("je vraagt rechten te zetten in Exact Online", body)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="accountant_rights_requested"
            ).exists()
        )

    def test_ongeldig_adres_stuurt_niets(self) -> None:
        resp = self.client.post(_ASK, {"email": "geen-adres"}, follow=True)
        self.assertEqual(len(mail.outbox), 0)
        self.assertContains(resp, "Stuur je boekhouder de vraag")

    def test_niets_te_vragen_stuurt_niets(self) -> None:
        self._rights([])
        self.client.post(_ASK, {"email": "remco@example.com"})
        self.assertEqual(len(mail.outbox), 0)

    def test_alleen_de_eigenaar(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        resp = self.client.post(_ASK, {"email": "remco@example.com"})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(len(mail.outbox), 0)

    def test_andere_bakkerij_kan_niets_vragen_namens_deze(self) -> None:
        other = Client(HTTP_HOST=self.other_tenant.get_backoffice_domain())
        other.force_login(self.other_user)
        other.post(_ASK, {"email": "remco@example.com"})
        self.assertEqual(len(mail.outbox), 0)
