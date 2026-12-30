"""De pagina voor de boekhouder (PLAN_BOEKHOUDWIZARD, COMMIT_9b2): openbaar, alleen met de link."""

from __future__ import annotations

from typing import Any
from unittest import mock

from django.core import mail
from django.test import Client
from django.urls import reverse

from core.test_base import TwoTenantTestCase
from orders.models import AccountantInvite, AccountingConfig, AccountingSetupDraft
from orders.services.setup_wizard import invite as inv
from orders.services.setup_wizard.contract import STEP_MONEY, STEP_REVENUE_VAT
from orders.tests_services_setup_wizard_snelstart import _credentials
from orders.tests_snelstart_list_setup import OMZET_HOOG, OMZET_LAAG, ONLINE, PIN

_FILLED = {
    "revenue_0900": OMZET_LAAG,
    "revenue_2100": OMZET_HOOG,
    "pay_pin": PIN,
    "pay_mollie": ONLINE,
}


class AccountantPageBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="snelstart", is_active=True, credentials=_credentials()
        )
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="snelstart", answers={})
        self.issued = inv.create_invite(
            tenant=self.tenant,
            email="boekhouder@example.com",
            steps=[STEP_REVENUE_VAT, STEP_MONEY],
            actor=self.user,
        )
        self.url = reverse("orders:setup_wizard_accountant", args=[self.issued.raw_token])
        self.anon = Client()

    def _answers(self) -> dict[str, str]:
        return dict(AccountingSetupDraft.objects.get(tenant=self.tenant).answers)

    def _post(self, action: str, data: dict[str, str] | None = None, client: Any = None) -> Any:
        with self.captureOnCommitCallbacks(execute=True):
            return (client or self.anon).post(self.url, {**(data or _FILLED), "action": action})


class AccountantPageTests(AccountantPageBase):
    def test_pad_is_dat_uit_de_mail(self) -> None:
        self.assertEqual(self.url, inv.ACCOUNTANT_PATH.format(token=self.issued.raw_token))

    def test_alleen_de_gekozen_stappen_zonder_inloggen(self) -> None:
        resp = self.anon.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Omzet en btw")
        self.assertContains(resp, 'name="pay_pin"')
        self.assertNotContains(resp, 'name="revenue_journal"')
        self.assertNotContains(resp, "Opslaan en starten")
        self.assertNotIn("_auth_user_id", self.anon.session)

    def test_geen_aanroep_naar_het_pakket(self) -> None:
        with mock.patch("requests.request") as call, mock.patch("requests.Session.request") as s:
            self.anon.get(self.url)
            self._post("save")
        call.assert_not_called()
        s.assert_not_called()

    def test_privé_kopregels(self) -> None:
        resp = self.anon.get(self.url)
        self.assertEqual(resp["Cache-Control"], "no-store, private")
        self.assertEqual(resp["Referrer-Policy"], "strict-origin")
        self.assertIn("noindex", resp["X-Robots-Tag"])

    def test_tussendoor_bewaren_houdt_de_link_levend(self) -> None:
        resp = self._post("save")
        self.assertContains(resp, "Bewaard.")
        self.assertEqual(self._answers()["pay_pin"], PIN)
        self.assertIsNotNone(inv.find_invite(tenant=self.tenant, raw_token=self.issued.raw_token))

    def test_klaar_stuurt_terug_en_dan_is_de_link_dood(self) -> None:
        mail.outbox.clear()
        resp = self._post("finish")
        self.assertContains(resp, "doorgestuurd")
        self.assertTrue(AccountantInvite.objects.get().used_at)
        self.assertEqual(self.anon.get(self.url).status_code, 404)
        config = AccountingConfig.objects.get(tenant=self.tenant)
        self.assertNotIn("snelstart_setup", config.credentials)

    def test_klaar_met_een_lege_vraag_bewaart_niets(self) -> None:
        resp = self._post("finish", {k: v for k, v in _FILLED.items() if k != "pay_pin"})
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(AccountantInvite.objects.get().used_at)
        self.assertNotIn("revenue_0900", self._answers())

    def test_verlopen_gebruikt_ingetrokken_of_onzin_geeft_404(self) -> None:
        unknown = reverse("orders:setup_wizard_accountant", args=["A" * 12])
        self.assertEqual(self.anon.get(unknown).status_code, 404)
        inv.revoke_invites(tenant=self.tenant, actor=self.user)
        resp = self.anon.get(self.url)
        self.assertEqual(resp.status_code, 404)
        self.assertContains(resp, "Deze code is verlopen of al gebruikt.", status_code=404)

    def test_link_van_tenant_a_bij_tenant_b_is_404(self) -> None:
        other = Client(HTTP_HOST=self.other_tenant.get_backoffice_domain())
        self.assertEqual(other.get(self.url).status_code, 404)

    def test_post_zonder_csrf_is_403(self) -> None:
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(self._post("save", client=strict).status_code, 403)
        self.assertNotIn("pay_pin", self._answers())

    def test_eigenaar_kan_hier_niet_starten(self) -> None:
        self._post("finish", client=self.client)
        self.assertTrue(AccountingSetupDraft.objects.filter(tenant=self.tenant).exists())
        self.assertNotIn(
            "snelstart_setup", AccountingConfig.objects.get(tenant=self.tenant).credentials
        )

    def test_uitleg_per_uitbetaler_en_geen_opnieuw_controleren(self) -> None:
        resp = self.anon.get(self.url)
        self.assertContains(resp, "eigen tussenrekening")
        self.assertNotContains(resp, "Daarna controleer je opnieuw.")

    def test_twee_uitbetalers_op_een_rekening_waarschuwt_ook_de_boekhouder(self) -> None:
        resp = self._post("save", {**_FILLED, "pay_mollie": PIN})
        self.assertContains(resp, "dezelfde rekening")

    def test_zonder_lijsten_ziet_de_boekhouder_het_en_klaar_weigert(self) -> None:
        AccountingConfig.objects.filter(tenant=self.tenant).update(
            credentials={"selected_admin_id": "adm-1"}
        )
        page = self.anon.get(self.url)
        self.assertContains(page, "de lijsten uit het pakket ontbreken")
        resp = self._post("finish", {})
        self.assertContains(resp, "Nog niet alles kan worden ingevuld.")
        self.assertIsNone(AccountantInvite.objects.get().used_at)


class AccountantRightsTextTests(TwoTenantTestCase):
    """De boekhouder krijgt zijn eigen zin over rechten, niet die voor de eigenaar."""

    def test_eigen_zin_voor_de_boekhouder(self) -> None:
        from orders.services.providers import exact_rights
        from orders.services.setup_wizard.contract import RightsReport
        from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup

        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": DIVISION}
        )
        attach_token_chain(config)
        with_setup(config)
        exact_rights._store(
            config, RightsReport(checked_on="02-12-2026 10:00", missing=("Dagboeken aanmaken",))
        )
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        issued = inv.create_invite(
            tenant=self.tenant, email="b@example.com", steps=[STEP_MONEY], actor=self.user
        )
        resp = Client().get(reverse("orders:setup_wizard_accountant", args=[issued.raw_token]))
        self.assertContains(resp, "Zet deze rechten bij de gebruiker van de koppeling")
        self.assertNotContains(resp, "Vraag je boekhouder")


class CodeEntryTests(AccountantPageBase):
    """Vast adres /boekhouder/: de code uit de mail invullen (keuze eigenaar 2 dec 2026)."""

    _ENTRY = "/boekhouder/"

    def test_pagina_zonder_inloggen_en_niet_te_bewaren(self) -> None:
        resp = self.anon.get(self._ENTRY)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Cache-Control"], "no-store, private")
        self.assertContains(resp, 'name="code"')

    def test_goede_code_ook_met_kleine_letters_en_spaties(self) -> None:
        typed = inv.format_code(self.issued.raw_token).lower().replace("-", " ")
        resp = self.anon.post(self._ENTRY, {"code": typed})
        self.assertRedirects(resp, self.url, fetch_redirect_response=False)

    def test_verkeerde_code_geeft_een_melding(self) -> None:
        resp = self.anon.post(self._ENTRY, {"code": "AAAA-AAAA-AAAA"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Deze code werkt niet")

    def test_code_van_een_andere_bakkerij_werkt_hier_niet(self) -> None:
        other = Client(HTTP_HOST=self.other_tenant.get_backoffice_domain())
        resp = other.post(self._ENTRY, {"code": self.issued.raw_token})
        self.assertContains(resp, "Deze code werkt niet")
