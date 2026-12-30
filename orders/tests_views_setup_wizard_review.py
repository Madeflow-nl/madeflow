"""Boekhoudwizard stap controleren: alles zien, wijzigen, opslaan en starten (COMMIT_7b2)."""

from __future__ import annotations

from datetime import date

from django.urls import reverse

from core.models import ActivityLog, TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.providers import snelstart_setup as ss
from orders.tests_services_setup_wizard_snelstart import _answers, _credentials
from orders.tests_snelstart_list_setup import OMZET_LAAG

_URL = reverse("orders:setup_wizard")
_CONFIRM = reverse("orders:setup_wizard_confirm")
_REVIEW = f"{_URL}?step=8"


def _draft_answers() -> dict[str, str]:
    """Alles behalve de administratie: die is af via de koppeling en staat niet in het concept."""
    return {k: v for k, v in _answers().items() if k != "administration"}


class ReviewStepTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials=_credentials(),
            books_from=date(2026, 11, 1),
        )
        AccountingSetupDraft.objects.create(
            tenant=self.tenant, package="snelstart", answers=_draft_answers()
        )

    def test_toont_alle_keuzes_met_wijzig(self) -> None:
        resp = self.client.get(_REVIEW)
        self.assertContains(resp, "Kijk alles na")
        self.assertContains(resp, "Omzetrekening 9%")
        self.assertContains(resp, "Proefadministratie")
        self.assertContains(resp, f"{_URL}?step=6")
        self.assertContains(resp, "Opslaan en starten")

    def test_opslaan_en_starten_bewaart_ook_wat_al_via_de_koppeling_af_was(self) -> None:
        resp = self.client.post(_CONFIRM)
        self.assertEqual(resp.status_code, 302)
        self.config.refresh_from_db()
        setup = self.config.credentials[ss.SETUP_KEY]
        self.assertEqual(setup["vat"]["0.0900"]["revenue_account"], OMZET_LAAG)
        self.assertFalse(AccountingSetupDraft.objects.exists())
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, target_label__startswith="Boekhoudwizard"
            ).exists()
        )

    def test_twee_keer_klikken_is_een_bevestiging(self) -> None:
        self.client.post(_CONFIRM)
        resp = self.client.post(_CONFIRM)
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(
            ActivityLog.objects.filter(
                tenant=self.tenant, target_label__startswith="Boekhoudwizard"
            ).count(),
            1,
        )

    def test_ontbrekende_keuze_bewaart_niets_en_zegt_wat(self) -> None:
        AccountingSetupDraft.objects.filter(tenant=self.tenant).update(
            answers={k: v for k, v in _draft_answers().items() if k != "pay_pin"}
        )
        self.client.post(_CONFIRM)
        self.config.refresh_from_db()
        self.assertNotIn(ss.SETUP_KEY, self.config.credentials)
        self.assertTrue(AccountingSetupDraft.objects.exists())

    def test_alleen_de_eigenaar(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        self.assertEqual(self.client.post(_CONFIRM).status_code, 403)
        self.assertTrue(AccountingSetupDraft.objects.exists())

    def test_get_mag_niet(self) -> None:
        self.assertEqual(self.client.get(_CONFIRM).status_code, 405)

    def test_controlestap_toont_alleen_de_stand_geen_formulier(self) -> None:
        from orders.services.setup_wizard.invite import create_invite

        review = self.client.get(_REVIEW)
        self.assertNotContains(review, "Stuur de code")
        self.assertNotContains(review, "Laat je boekhouder dit invullen")
        create_invite(tenant=self.tenant, email="b@example.com", steps=["money"], actor=self.user)
        review = self.client.get(_REVIEW)
        self.assertContains(review, "Wacht op je boekhouder")
        self.assertNotContains(review, "Stuur de code")
