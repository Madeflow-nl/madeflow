"""Vóór het koppelen: wat de login moet kunnen en de mail aan de boekhouder (V4, 3 dec 2026)."""

from __future__ import annotations

from django.core import mail
from django.urls import reverse

from core.models import ActivityLog, TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import AccountingSetupDraft
from orders.services.setup_wizard.flow import wizard_state
from orders.services.setup_wizard.login_request import (
    NoLoginToAsk,
    login_help,
    send_login_request,
)
from orders.services.setup_wizard.registry import packages

_STEP = f"{reverse('orders:setup_wizard')}?step=2"
_ASK = reverse("orders:setup_wizard_login_request")


class LoginRequestTests(MadeFlowTestCase):
    def _draft(self, package: str) -> None:
        AccountingSetupDraft.objects.update_or_create(
            tenant=self.tenant, defaults={"package": package, "answers": {}}
        )

    def test_elk_pakket_zegt_waar_je_een_login_krijgt(self) -> None:
        for package in packages():
            with self.subTest(package=package):
                self._draft(package)
                uitleg = login_help(wizard_state(self.tenant))
                assert uitleg is not None
                self.assertTrue(all(link.url.startswith("https://") for link in uitleg.links))
                self.assertContains(self.client.get(_STEP), uitleg.links[0].url)

    def test_exact_noemt_de_eisen_voor_het_koppelen(self) -> None:
        self._draft("exact")
        page = self.client.get(_STEP)
        self.assertContains(page, "Dit moet je login kunnen")
        self.assertContains(page, "Een MijnKantoor-gebruiker werkt niet.")
        self.assertContains(page, "Vraag je boekhouder om een login")

    def test_mail_noemt_de_eisen_en_vraagt_geen_wachtwoord(self) -> None:
        self._draft("exact")
        resp = self.client.post(_ASK, {"email": "boekhouder@example.com"})
        self.assertRedirects(resp, _STEP, fetch_redirect_response=False)
        sent = mail.outbox[0]
        self.assertEqual(sent.to, ["boekhouder@example.com"])
        body = sent.body + "".join(str(alt[0]) for alt in getattr(sent, "alternatives", []))
        self.assertIn("Kasboekingen invoeren, bewerken en verwijderen", body)
        self.assertIn("niet aan MadeFlow", body)
        self.assertNotIn("bestelling hebt geplaatst", body)
        self.assertTrue(ActivityLog.objects.filter(action="accountant_login_requested").exists())

    def test_pakket_zonder_eisen_verstuurt_niets(self) -> None:
        self._draft("moneybird")
        with self.assertRaises(NoLoginToAsk):
            send_login_request(tenant=self.tenant, email="b@example.com", actor=self.user)
        self.assertEqual(len(mail.outbox), 0)

    def test_ongeldig_adres_of_medewerker_verstuurt_niets(self) -> None:
        self._draft("exact")
        self.client.post(_ASK, {"email": "geen-adres"})
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        self.assertEqual(self.client.post(_ASK, {"email": "b@example.com"}).status_code, 403)
        self.assertEqual(len(mail.outbox), 0)
