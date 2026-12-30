"""Afdrukbare inrichtlijst voor de boekhouder (PLAN_BOEKHOUDWIZARD, COMMIT_10a)."""

from __future__ import annotations

from datetime import date

from django.test import Client
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.setup_wizard import registry
from orders.services.setup_wizard.contract import ChecklistPlug
from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup

_LIST = reverse("orders:setup_wizard_checklist")


class ChecklistTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        AccountingSetupDraft.objects.create(
            tenant=self.tenant,
            package="exact",
            answers={"kruisposten_account": "k", "kasverschil_account": "v"},
        )
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            books_from=date(2027, 1, 1),
        )
        attach_token_chain(config)
        with_setup(config)

    def test_toont_de_inrichting_van_deze_bakkerij(self) -> None:
        resp = self.client.get(_LIST)
        self.assertEqual(resp.status_code, 200)
        books_from = AccountingConfig.objects.get(tenant=self.tenant).books_from
        assert books_from is not None
        month = books_from.strftime("%m-%Y")
        for text in ("Kasboek", "Verkoopboek", "8010", "Omzet laag tarief", month):
            self.assertContains(resp, text)

    def test_vaste_afspraken_voor_de_boekhouder(self) -> None:
        resp = self.client.get(_LIST)
        for text in (
            "Contant staat in het kasboek",
            "kastekort",
            "Letter af op de tussenrekeningen",
            "Koppeling verlopen",
            "beginsaldo",
            "Verwerken",
            "btw-aangifte",
            "Wijzig of verwijder die boekingen niet",
            "boekjaar",
            "Kasboekingen invoeren",
        ):
            self.assertContains(resp, text)

    def test_afdracht_uit_het_concept_telt_ook_voor_opslaan(self) -> None:
        """Eerste inrichting: 20000 staat alleen in het concept (koude blik 7 dec 2026)."""
        resp = self.client.get(_LIST)
        self.assertContains(resp, "boek die afdracht niet zelf")
        self.assertNotContains(resp, "boek die afdracht dan zelf")

    def test_zonder_kasverschil_geen_zin_over_kastekort(self) -> None:
        AccountingSetupDraft.objects.filter(tenant=self.tenant).update(
            answers={"kruisposten_account": "k", "kasverschil_account": ""}
        )
        resp = self.client.get(_LIST)
        self.assertNotContains(resp, "kastekort")

    def test_zonder_afdracht_boekt_de_boekhouder_kas_zelf(self) -> None:
        AccountingSetupDraft.objects.filter(tenant=self.tenant).update(answers={})
        resp = self.client.get(_LIST)
        self.assertContains(resp, "boek die afdracht dan zelf in het kasboek")
        self.assertContains(resp, "Contante uitgaven uit de kassalade boek je ook zelf")
        self.assertNotContains(resp, "kastekort")

    def test_alleen_de_eigenaar(self) -> None:
        TenantStaff.objects.filter(user=self.user).update(role=TenantStaff.ROLE_BAKER)
        self.assertEqual(self.client.get(_LIST).status_code, 403)

    def test_zonder_koppeling_terug_naar_de_wizard(self) -> None:
        AccountingConfig.objects.filter(tenant=self.tenant).update(is_active=False)
        resp = self.client.get(_LIST)
        self.assertEqual(resp.status_code, 302)

    def test_andere_bakkerij_ziet_haar_eigen_lijst_niet_die_van_a(self) -> None:
        other = Client(HTTP_HOST=self.other_tenant.get_backoffice_domain())
        other.force_login(self.other_user)
        resp = other.get(_LIST)
        self.assertNotContains(resp, "MadeFlow dagomzet", status_code=resp.status_code)

    def test_knop_op_de_controlestap(self) -> None:
        resp = self.client.get(reverse("orders:setup_wizard") + "?step=8")
        self.assertContains(resp, f'href="{_LIST}"')

    def test_alleen_exact_heeft_een_eigen_lijst(self) -> None:
        self.assertIsInstance(registry.plug_for("exact"), ChecklistPlug)
        self.assertNotIsInstance(registry.plug_for("moneybird"), ChecklistPlug)


class ChecklistPerPackageTests(TwoTenantTestCase):
    def test_snelstart_krijgt_geen_teksten_van_exact(self) -> None:
        from orders.tests_services_setup_wizard_snelstart import _credentials

        AccountingConfig.objects.create(
            tenant=self.tenant, provider="snelstart", is_active=True, credentials=_credentials()
        )
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="snelstart", answers={})
        resp = self.client.get(_LIST)
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "tussenrekening voor contant")
        self.assertNotContains(resp, "Verwerken")

    def test_exact_noemt_kruisposten_en_het_boekjaar_uit_het_concept(self) -> None:
        from orders.services.providers import exact_setup

        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            books_from=date(2026, 1, 1),
        )
        attach_token_chain(config)
        with_setup(config)
        creds = config.credentials
        creds[exact_setup.SETUP_KEY]["kruisposten_account"] = "x"
        config.save(update_fields=["credentials"])
        AccountingSetupDraft.objects.create(
            tenant=self.tenant, package="exact", answers={"books_from": "2027-01-01"}
        )
        resp = self.client.get(_LIST)
        self.assertContains(resp, "het getelde geld uit het kasboek naar de rekening voor afdracht")
        self.assertContains(resp, "(2027)")
        self.assertContains(resp, "de ontvangsten op facturen en de kastellingen in je kasboek")
