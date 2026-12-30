"""Boekhoudwizard: wie vult het in, met per route eigen stappen (keuze eigenaar 3 dec 2026)."""

from __future__ import annotations

from datetime import date, timedelta

from django.urls import reverse
from django.utils import timezone

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from orders.models import AccountantInvite, AccountingConfig, AccountingSetupDraft
from orders.services.setup_wizard.flow import wizard_state
from orders.tests_services_setup_wizard_snelstart import _answers, _credentials

_URL = reverse("orders:setup_wizard")
_ROUTE = reverse("orders:setup_wizard_route")


class RouteTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials=_credentials(),
            books_from=date(2026, 11, 1),
        )

    def _choose(self, route: str) -> None:
        self.client.post(_URL, {"package": "snelstart", "route": route})

    def _kinds(self) -> list[str]:
        return [step.kind for step in wizard_state(self.tenant).steps]

    def test_pakketstap_vraagt_wie_het_invult(self) -> None:
        self.assertContains(self.client.get(f"{_URL}?step=1"), "Wie vult de boekhouding in?")

    def test_boekhouder_geeft_vijf_stappen(self) -> None:
        self._choose("accountant")
        self.assertEqual(
            self._kinds(), ["package", "connect", "administration", "accountant", "review"]
        )

    def test_zelf_houdt_alle_stappen(self) -> None:
        self._choose("self")
        self.assertIn("money", self._kinds())
        self.assertNotIn("accountant", self._kinds())

    def test_oud_concept_zonder_keuze_is_zelf(self) -> None:
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="snelstart", answers={})
        self.assertNotIn("accountant", self._kinds())

    def test_wisselen_houdt_de_antwoorden(self) -> None:
        self._choose("accountant")
        AccountingSetupDraft.objects.update(answers=_answers())
        resp = self.client.post(_ROUTE, {"route": "self", "kind": "money"})
        number = wizard_state(self.tenant).number_of("money")
        self.assertRedirects(resp, f"{_URL}?step={number}", fetch_redirect_response=False)
        draft = AccountingSetupDraft.objects.get()
        self.assertEqual((draft.route, draft.answers), ("self", _answers()))

    def test_lopende_code_houdt_de_eigenaar_op_wachten(self) -> None:
        self._choose("accountant")
        AccountingSetupDraft.objects.update(answers=_answers())
        invite = AccountantInvite.objects.create(
            tenant=self.tenant,
            email="b@example.com",
            steps=["money"],
            token_hash="x" * 64,
            expires_at=timezone.now() + timedelta(days=14),
        )
        state = wizard_state(self.tenant)
        self.assertEqual(state.steps[state.first_open - 1].kind, "accountant")
        self.assertContains(self.client.get(_URL), "Jij hoeft nu niets te doen.")
        invite.used_at = timezone.now()
        invite.save(update_fields=["used_at"])
        state = wizard_state(self.tenant)
        self.assertEqual(state.steps[state.first_open - 1].kind, "review")
        page = self.client.get(_URL)
        self.assertContains(page, "Opslaan en starten")
        self.assertContains(page, "Omzetrekening 9%")

    def test_onbekende_route_of_medewerker_verandert_niets(self) -> None:
        self._choose("accountant")
        self.client.post(_ROUTE, {"route": "iets"})
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        self.assertEqual(self.client.post(_ROUTE, {"route": "self"}).status_code, 403)
        self.assertEqual(AccountingSetupDraft.objects.get().route, "accountant")
