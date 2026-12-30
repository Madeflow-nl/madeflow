"""Waar staat de bakker in de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W7)."""

from __future__ import annotations

from datetime import date

from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.setup_wizard.contract import ALL_STEP_KINDS, STEP_ADMINISTRATION
from orders.services.setup_wizard.flow import review, shared_accounts, wizard_state


class WizardStateTests(TwoTenantTestCase):
    def _config(self, package: str, active: bool = True) -> AccountingConfig:
        config: AccountingConfig = AccountingConfig.objects.create(
            tenant=self.tenant, provider=package, is_active=active, credentials={}
        )
        return config

    def _draft(self, package: str) -> None:
        AccountingSetupDraft.objects.create(tenant=self.tenant, package=package, answers={})

    def test_zonder_pakket_alle_stappen_en_stap_1_open(self) -> None:
        state = wizard_state(self.tenant)
        self.assertEqual(state.package, "")
        self.assertEqual([s.kind for s in state.steps], list(ALL_STEP_KINDS))
        self.assertEqual(state.first_open, 1)

    def test_gekozen_pakket_zonder_koppeling_stap_2_open_en_niets_bewaard(self) -> None:
        self._draft("moneybird")
        state = wizard_state(self.tenant)
        self.assertFalse(state.connected)
        self.assertEqual(state.first_open, 2)
        self.assertNotIn(STEP_ADMINISTRATION, [s.kind for s in state.steps])  # overgeslagen
        self.assertFalse(AccountingConfig.objects.for_tenant(self.tenant).exists())

    def test_bestaande_koppeling_zonder_concept_is_het_pakket(self) -> None:
        self._config("moneybird")
        state = wizard_state(self.tenant)
        self.assertEqual(state.package, "moneybird")
        self.assertTrue(state.connected)
        self.assertGreater(state.first_open, 2)

    def test_gekoppeld_met_ander_pakket(self) -> None:
        self._config("exact")
        self._draft("moneybird")
        state = wizard_state(self.tenant)
        self.assertFalse(state.connected)
        self.assertEqual(state.other_package, "exact")
        self.assertEqual(state.first_open, 2)

    def test_koppeling_niet_af(self) -> None:
        config = self._config("snelstart", active=False)
        config.credentials = {"selected_admin_id": "1"}
        config.save(update_fields=["credentials"])
        self._draft("snelstart")
        state = wizard_state(self.tenant)
        self.assertTrue(state.unfinished)
        self.assertEqual(state.other_package, "")

    def test_na_gewoon_ontkoppelen_is_het_een_nieuw_begin(self) -> None:
        """Wat ontkoppelen bewust bewaart (de inrichting) is geen halve koppeling (3 dec 2026)."""
        config = self._config("exact", active=False)
        config.credentials = {"division_bound": "1", "exact_setup": {"revenue_journal": "92"}}
        config.save(update_fields=["credentials"])
        self._draft("exact")
        self.assertFalse(wizard_state(self.tenant).unfinished)

    def test_concept_van_andere_bakkerij_telt_niet(self) -> None:
        AccountingSetupDraft.objects.create(tenant=self.other_tenant, package="exact", answers={})
        self.assertEqual(wizard_state(self.tenant).package, "")

    def test_startdatum_van_de_koppeling_staat_al_ingevuld(self) -> None:
        config = self._config("moneybird")
        config.books_from = date(2026, 11, 1)
        config.save(update_fields=["books_from"])
        self.assertEqual(wizard_state(self.tenant).answers["books_from"], "2026-11-01")


class ReviewTests(TwoTenantTestCase):
    def test_leesbare_keuzes_en_wat_nog_ontbreekt(self) -> None:
        from orders.tests_services_setup_wizard_snelstart import _credentials
        from orders.tests_snelstart_list_setup import KAS

        AccountingConfig.objects.create(
            tenant=self.tenant, provider="snelstart", is_active=True, credentials=_credentials()
        )
        AccountingSetupDraft.objects.create(
            tenant=self.tenant, package="snelstart", answers={"revenue_journal": KAS}
        )
        lines = {
            line.label: line for step in review(wizard_state(self.tenant)) for line in step.lines
        }
        self.assertIn("Proefadministratie", lines["Administratie"].value)
        self.assertFalse(lines["Kasdagboek dagomzet"].missing)
        self.assertTrue(lines["Memoriaal ontvangsten"].missing)

    def test_lege_optionele_vraag_zegt_wat_leeg_betekent(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        lines = {
            line.label: line for step in review(wizard_state(self.tenant)) for line in step.lines
        }
        self.assertIn("boekt alles wat nog niet geboekt is", lines["Startdatum"].value)
        self.assertFalse(lines["Startdatum"].missing)

    def test_zonder_koppeling_niets_na_te_kijken(self) -> None:
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="snelstart", answers={})
        self.assertEqual(review(wizard_state(self.tenant)), [])


class SharedAccountsTests(TwoTenantTestCase):
    """Remco (1 dec): elke uitbetaler een eigen tussenrekening; dezelfde rekening = waarschuwing."""

    def setUp(self) -> None:
        super().setUp()
        from orders.tests_services_setup_wizard_snelstart import _credentials

        AccountingConfig.objects.create(
            tenant=self.tenant, provider="snelstart", is_active=True, credentials=_credentials()
        )

    def _draft(self, answers: dict[str, str]) -> None:
        AccountingSetupDraft.objects.create(
            tenant=self.tenant, package="snelstart", answers=answers
        )

    def test_twee_uitbetalers_op_een_rekening(self) -> None:
        from orders.tests_snelstart_list_setup import PIN

        self._draft({"pay_pin": PIN, "pay_mollie": PIN})
        warnings = shared_accounts(wizard_state(self.tenant))
        self.assertEqual(len(warnings), 1)
        self.assertIn("dezelfde rekening", warnings[0])

    def test_eigen_rekening_per_uitbetaler(self) -> None:
        from orders.tests_snelstart_list_setup import ONLINE, PIN

        self._draft({"pay_pin": PIN, "pay_mollie": ONLINE})
        self.assertEqual(shared_accounts(wizard_state(self.tenant)), [])

    def test_afdracht_en_kasverschil_zijn_geen_uitbetaler(self) -> None:
        """Proef testserver 2 dec: 'Afdracht naar de bank' heette een uitbetaler."""
        from orders.tests_snelstart_list_setup import ONLINE, PIN

        self._draft({"pay_pin": PIN, "pay_mollie": ONLINE, "kruisposten_account": PIN})
        self.assertEqual(shared_accounts(wizard_state(self.tenant)), [])

    def test_maand_zonder_dubbele_code(self) -> None:
        self._draft({"books_from": "2027-01-01"})
        lines = {x.label: x for step in review(wizard_state(self.tenant)) for x in step.lines}
        self.assertEqual(lines["Startdatum"].value, "01-2027")


class ReviewEmptyMidSentenceTests(TwoTenantTestCase):
    def test_leeg_halverwege_de_uitleg(self) -> None:
        """Kastelling: optioneel; leeg betekent dat MadeFlow geen tellingen boekt."""
        from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup

        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            books_from=date(2026, 11, 1),
        )
        attach_token_chain(config)
        with_setup(config)
        lines = {
            line.label: line for step in review(wizard_state(self.tenant)) for line in step.lines
        }
        self.assertEqual(
            lines["Afdracht naar de bank"].value,
            "Leeg: MadeFlow boekt geen tellingen; telt de bakkerij de kassalade in MadeFlow, "
            "dan blijven die wachten tot hier een rekening staat.",
        )


class ReviewAdministrationNameTests(TwoTenantTestCase):
    def test_naam_met_nummer(self) -> None:
        """Proef op test 4 dec 2026: de controlestap liet alleen het nummer zien."""
        from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup

        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION, "division_name": "Bakkerij Proef"},
            books_from=date(2026, 11, 1),
        )
        attach_token_chain(config)
        with_setup(config)
        AccountingSetupDraft.objects.update_or_create(
            tenant=self.tenant, defaults={"package": "exact", "answers": {"division": DIVISION}}
        )
        lines = {
            line.label: line for step in review(wizard_state(self.tenant)) for line in step.lines
        }
        self.assertEqual(lines["Administratie"].value, f"Bakkerij Proef ({DIVISION})")
