"""De boekhoudwizard in de backoffice: stap 1 tot en met 5 (PLAN_BOEKHOUDWIZARD, W7)."""

from __future__ import annotations

import re
from datetime import date
from unittest import mock

from django.contrib.staticfiles import finders
from django.urls import reverse

from core.models import TenantStaff
from core.services.oauth_state import RETURN_TO_ACCOUNTING_WIZARD
from core.test_base import MadeFlowTestCase, vereist_app
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.providers import exact_rights
from orders.services.setup_wizard.registry import info_for, packages
from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup
from orders.tests_services_setup_wizard_snelstart import _credentials
from orders.tests_snelstart_list_setup import KAS, MEMO, OMZET_LAAG
from orders.views.accounting_oauth import _accounting_return_url

_URL = reverse("orders:setup_wizard")
_OAUTH = reverse("orders:setup_wizard_oauth_start")
_ACTIVATE = reverse("orders:setup_wizard_activate")


class SetupWizardViewTests(MadeFlowTestCase):
    def _draft(self, package: str) -> None:
        AccountingSetupDraft.objects.create(tenant=self.tenant, package=package, answers={})

    def test_alleen_de_eigenaar(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        for method, url in (("get", _URL), ("post", _URL), ("get", _OAUTH), ("post", _ACTIVATE)):
            with self.subTest(url=url, method=method):
                self.assertEqual(getattr(self.client, method)(url).status_code, 403)
        self.assertFalse(AccountingSetupDraft.objects.exists())

    def test_stap_1_toont_de_pakketten(self) -> None:
        resp = self.client.get(_URL)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Met welk boekhoudpakket werk je?")
        self.assertContains(resp, 'value="moneybird"')

    def test_stap_overslaan_via_url_gaat_terug_naar_eerste_open_stap(self) -> None:
        self.assertRedirects(self.client.get(f"{_URL}?step=5"), f"{_URL}?step=1")
        self._draft("moneybird")
        self.assertRedirects(self.client.get(f"{_URL}?step=4"), f"{_URL}?step=2")

    def test_pakket_kiezen_bewaart_alleen_het_concept(self) -> None:
        resp = self.client.post(_URL, {"package": "exact"})
        self.assertRedirects(resp, f"{_URL}?step=2", fetch_redirect_response=False)
        self.assertEqual(AccountingSetupDraft.objects.get(tenant=self.tenant).package, "exact")
        self.assertFalse(AccountingConfig.objects.exists())

    def test_ongeldig_pakket_toont_de_fout(self) -> None:
        resp = self.client.post(_URL, {"package": "bestaatniet"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'id="sw-package-error"')
        self.assertFalse(AccountingSetupDraft.objects.exists())

    def test_koppelen_via_inloggen_keert_terug_naar_de_wizard(self) -> None:
        self._draft("moneybird")
        self.assertContains(self.client.get(f"{_URL}?step=2"), _OAUTH)
        with mock.patch(
            "orders.views.setup_wizard.build_accounting_authorize_url",
            return_value="https://pakket.invalid/inloggen",
        ) as build:
            resp = self.client.get(_OAUTH)
        self.assertRedirects(resp, "https://pakket.invalid/inloggen", fetch_redirect_response=False)
        self.assertEqual(build.call_args.args[1:], ("moneybird", RETURN_TO_ACCOUNTING_WIZARD))

    def test_niet_koppelen_over_een_ander_pakket_heen(self) -> None:
        AccountingConfig.objects.create(tenant=self.tenant, provider="exact", is_active=True)
        self._draft("moneybird")
        self.assertContains(self.client.get(f"{_URL}?step=2"), "Ontkoppel dat eerst")
        with mock.patch("orders.views.setup_wizard.build_accounting_authorize_url") as build:
            self.assertRedirects(
                self.client.get(_OAUTH), f"{_URL}?step=2", fetch_redirect_response=False
            )
        build.assert_not_called()

    def test_activatielink_keert_terug_naar_stap_2(self) -> None:
        self._draft("snelstart")
        with mock.patch(
            "orders.views.setup_wizard.activation_url", return_value="https://pakket.invalid/a"
        ) as activate:
            resp = self.client.post(_ACTIVATE, {"scopes_akkoord": "on"})
        self.assertContains(resp, "https://pakket.invalid/a")
        self.assertTrue(activate.call_args.args[1].endswith(f"{_URL}?step=2"))
        self.assertTrue(activate.call_args.kwargs["scopes_akkoord"])

    def test_verkeerde_koppelwijze_wordt_geweigerd(self) -> None:
        self._draft("exact")
        with mock.patch("orders.views.setup_wizard.activation_url") as activate:
            resp = self.client.post(_ACTIVATE, {"scopes_akkoord": "on"})
        self.assertRedirects(resp, f"{_URL}?step=2", fetch_redirect_response=False)
        activate.assert_not_called()

    def test_callback_url_van_de_wizard(self) -> None:
        url = _accounting_return_url(self.tenant, RETURN_TO_ACCOUNTING_WIZARD, "exact", "gelukt")
        self.assertTrue(url.endswith(f"{_URL}?step=2"))


class SetupWizardChoiceStepTests(MadeFlowTestCase):
    """Stap 3 tot en met 5 met een gekoppelde SnelStart (lijsten uit de testcache)."""

    def setUp(self) -> None:
        super().setUp()
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="snelstart", is_active=True, credentials=_credentials()
        )

    def _start(self) -> None:
        AccountingConfig.objects.filter(tenant=self.tenant).update(books_from=date(2026, 11, 1))

    def _answers(self) -> dict[str, str]:
        return dict(AccountingSetupDraft.objects.get(tenant=self.tenant).answers)

    def test_administratie_alleen_bevestigen(self) -> None:
        resp = self.client.get(f"{_URL}?step=3")
        self.assertContains(resp, "Proefadministratie")
        self.assertContains(resp, 'name="administration"')
        self.assertContains(resp, 'value="adm-1"')
        resp = self.client.post(f"{_URL}?step=3", {"administration": "adm-1"})
        self.assertRedirects(resp, f"{_URL}?step=4", fetch_redirect_response=False)
        self.assertEqual(self._answers(), {"administration": "adm-1"})

    def test_andere_administratie_geweigerd(self) -> None:
        resp = self.client.post(f"{_URL}?step=3", {"administration": "adm-vreemd"})
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(AccountingSetupDraft.objects.exists())

    def test_startdatum_en_dagboek_bewaren(self) -> None:
        self.client.post(f"{_URL}?step=4", {"books_from": "bestaatniet"})
        self.assertFalse(AccountingSetupDraft.objects.exists())
        resp = self.client.get(f"{_URL}?step=4")
        self.assertContains(resp, "Vanaf welke maand boekt MadeFlow?")
        month = resp.context["step_form"].fields["books_from"].choices[1][0]
        self.client.post(f"{_URL}?step=4", {"books_from": month})
        self.assertContains(self.client.get(f"{_URL}?step=5"), "In welke dagboeken boekt MadeFlow?")
        journals = {"revenue_journal": KAS, "receipts_journal": MEMO}
        resp = self.client.post(f"{_URL}?step=5", journals)
        self.assertRedirects(resp, f"{_URL}?step=6", fetch_redirect_response=False)
        self.assertEqual(self._answers(), {"books_from": month, **journals})

    def test_geen_keuze_buiten_de_lijst_van_de_stap(self) -> None:
        self._start()
        resp = self.client.post(f"{_URL}?step=5", {"revenue_journal": OMZET_LAAG})
        self.assertContains(resp, "Kies uit de lijst.")
        self.assertFalse(AccountingSetupDraft.objects.exists())

    def test_niet_bewaren_voorbij_de_open_stap_of_zonder_koppeling(self) -> None:
        self.assertRedirects(
            self.client.post(f"{_URL}?step=5", {}), f"{_URL}?step=4", fetch_redirect_response=False
        )
        AccountingConfig.objects.filter(tenant=self.tenant).update(is_active=False)
        self.client.post(f"{_URL}?step=3", {"administration": "adm-1"})
        self.assertFalse(AccountingSetupDraft.objects.exists())

    def test_onleesbare_lijsten_geen_formulier(self) -> None:
        AccountingConfig.objects.filter(tenant=self.tenant).update(
            credentials={"selected_admin_id": "adm-1"}
        )
        self._start()
        resp = self.client.get(f"{_URL}?step=5")
        self.assertNotContains(resp, "Opslaan en verder")
        self.client.post(f"{_URL}?step=5", {"revenue_journal": KAS})
        self.assertFalse(AccountingSetupDraft.objects.exists())

    def test_moneybird_slaat_administratie_en_dagboeken_over(self) -> None:
        AccountingConfig.objects.filter(tenant=self.tenant).update(provider="moneybird")
        resp = self.client.get(f"{_URL}?step=3")
        self.assertContains(resp, "Vanaf welke maand boekt MadeFlow?")


_RIGHTS = reverse("orders:setup_wizard_rights")
_GET_BODY = "orders.services.providers.exact_rights.client.get_body"


class SetupWizardRightsTests(MadeFlowTestCase):
    """Stap 2 zegt welke rechten de Exact-gebruiker mist (W2b)."""

    def setUp(self) -> None:
        super().setUp()
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": DIVISION}
        )
        attach_token_chain(self.config)
        with_setup(self.config)

    def test_alleen_de_eigenaar_laat_controleren(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        with mock.patch(_GET_BODY) as get:
            self.assertEqual(self.client.post(_RIGHTS).status_code, 403)
        get.assert_not_called()

    def test_laden_vraagt_niets_aan_exact(self) -> None:
        with mock.patch(_GET_BODY) as get:
            resp = self.client.get(f"{_URL}?step=2")
        get.assert_not_called()
        self.assertContains(resp, "Nog niet gecontroleerd")
        self.assertContains(resp, "Rechten controleren")
        # Ontkoppelen staat in de koppelstap zelf en gaat naar de tab met de bevestiging.
        self.assertContains(resp, "Ontkoppelen")

    def test_controleren_toont_wat_ontbreekt(self) -> None:
        def answer(_config: object, path: str) -> dict[str, object]:
            return {"d": {"UserHasRights": "CashEntries'&action='POST" not in path}}

        with mock.patch(_GET_BODY, side_effect=answer):
            resp = self.client.post(_RIGHTS)
        self.assertRedirects(resp, f"{_URL}?step=2", fetch_redirect_response=False)
        page = self.client.get(f"{_URL}?step=2")
        self.assertContains(page, "Kasboekingen invoeren")
        self.assertContains(page, "Opnieuw controleren")
        self.assertContains(page, "Daarna controleer je opnieuw.")
        self.assertContains(page, "Zonder dit recht komt je kassadag niet in het kasboek in Exact.")
        self.assertContains(page, "Gebruik een volledige gebruiker")

    def test_ontbrekend_recht_zet_opslaan_en_starten_uit(self) -> None:
        self.config.credentials = {
            **(self.config.credentials or {}),
            "setup_rights": {
                "checks": exact_rights.checked_list(),
                "checked_on": "x",
                "missing": ["Boeken"],
                "error": "",
            },
        }
        self.config.books_from = date(2027, 1, 1)
        self.config.save()
        page = self.client.get(f"{_URL}?step=8").content.decode()
        # Witruimte rond de knoptekst hangt af van djLint; zoek de knop die de tekst bevat.
        button = re.search(r"<button(?:(?!</button>).)*?Opslaan en starten\s*</button>", page, re.S)
        assert button is not None
        self.assertIn("disabled", button.group(0))

    def test_alles_in_orde(self) -> None:
        with mock.patch(_GET_BODY, return_value={"d": True}):
            self.client.post(_RIGHTS)
        self.assertContains(self.client.get(f"{_URL}?step=2"), "In orde")

    def test_zonder_koppeling_geen_aanroep(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(is_active=False)
        with mock.patch(_GET_BODY) as get:
            self.client.post(_RIGHTS)
        get.assert_not_called()

    def test_get_mag_niet(self) -> None:
        self.assertEqual(self.client.get(_RIGHTS).status_code, 405)


class WizardEntryOnTabTests(MadeFlowTestCase):
    """De tab Boekhouding heeft een knop naar de wizard, alleen voor de eigenaar (COMMIT_7b)."""

    _TAB = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})

    def test_eigenaar_ziet_de_knop(self) -> None:
        resp = self.client.get(self._TAB)
        self.assertContains(resp, f'href="{_URL}"')
        self.assertContains(resp, "Boekhouding inrichten")

    def test_niet_eigenaar_ziet_hem_niet(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        resp = self.client.get(self._TAB)
        if resp.status_code == 200:
            self.assertNotContains(resp, f'href="{_URL}"')


class PackageLogoTests(MadeFlowTestCase):
    """Het merklogo staat bij elk pakket; de open versie heeft die bestanden niet."""

    @vereist_app("landing")
    def test_elk_pakket_heeft_een_bestaand_logo(self) -> None:
        page = self.client.get(f"{_URL}?step=1")
        for name in packages():
            with self.subTest(package=name):
                logo = info_for(name).logo
                self.assertTrue(finders.find(logo))
                self.assertContains(page, logo.rsplit("/", 1)[1].removesuffix(".png"))

    def test_zonder_de_verkoopsite_geen_logo(self) -> None:
        with mock.patch(
            "orders.services.setup_wizard.registry.apps.is_installed", return_value=False
        ):
            self.assertEqual([info_for(name).logo for name in packages()], ["", "", ""])
