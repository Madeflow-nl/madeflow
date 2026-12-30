"""Exact koppelen: administratie kiezen, nooit half gekoppeld, inrichting behouden of wissen."""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

from django.urls import reverse

from core.exceptions import AccountingSyncError
from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.exact_connect import (
    begin_connection,
    choose_division,
    pending_division_choices,
)
from orders.tests_exact_fixtures import attach_token_chain

_ROWS = "orders.services.exact_connect.get_rows"
_LEDGERS = "orders.views.accounting_oauth.exact_setup.fetch_lists"
EEN = [{"Code": 100200, "Description": "IJssalon Voorbeeld", "CustomerName": "Voorbeeld"}]
TWEE = [*EEN, {"Code": 100300, "Description": "Bakkerij De Korenaar", "CustomerName": "Korenaar"}]


class ExactConnectBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(tenant=self.tenant, provider="exact")
        attach_token_chain(self.config)


class BeginConnectionTests(ExactConnectBase):
    @patch(_ROWS, return_value=EEN)
    def test_ook_een_administratie_kiest_de_eigenaar_zelf(self, rows: MagicMock) -> None:
        """Een login die alleen bij een andere zaak kan mag niet stil gekoppeld worden (3 dec)."""
        self.assertFalse(begin_connection(self.config, "100200"))
        self.assertFalse(self.config.is_active)
        self.config.save()
        self.assertEqual(len(pending_division_choices(self.config)), 1)

    @patch(_ROWS, return_value=EEN)
    def test_opnieuw_koppelen_met_dezelfde_vraagt_niets(self, rows: MagicMock) -> None:
        self.config.credentials = {"division_bound": "100200"}
        self.assertTrue(begin_connection(self.config, "100200"))
        self.assertTrue(self.config.is_active)
        self.assertEqual(self.config.credentials["division_name"], "IJssalon Voorbeeld")

    def test_keuze_in_de_wizard_komt_terug_in_de_wizard(self) -> None:
        with patch(_ROWS, return_value=EEN):
            begin_connection(self.config, "100200")
        self.config.save()
        AccountingSetupDraft.objects.create(tenant=self.tenant, package="exact", answers={})
        wizard = f"{reverse('orders:setup_wizard')}?step=2"
        self.assertContains(self.client.get(wizard), "toegang tot 1 administratie.")
        with patch(_LEDGERS, return_value={"accounts": []}), patch(_AFTER):
            resp = self.client.post(
                reverse("orders:accounting_exact_choose_division"),
                {"division": "100200", "wizard": "on"},
            )
        self.assertRedirects(resp, wizard, fetch_redirect_response=False)
        self.config.refresh_from_db()
        self.assertTrue(self.config.is_active)

    @patch(_ROWS, return_value=TWEE)
    def test_meerdere_administraties_niet_actief_tot_er_gekozen_is(self, rows: MagicMock) -> None:
        self.assertFalse(begin_connection(self.config, "100300"))
        self.assertFalse(self.config.is_active)
        self.assertEqual(self.config.credentials["division"], "")
        self.config.save()
        namen = [d["name"] for d in pending_division_choices(self.config)]
        self.assertEqual(namen, ["Bakkerij De Korenaar", "IJssalon Voorbeeld"])

    @patch(_ROWS, return_value=[])
    def test_geen_administraties_is_een_fout(self, rows: MagicMock) -> None:
        with self.assertRaises(AccountingSyncError):
            begin_connection(self.config, "100200")

    def test_zonder_huidige_administratie_geen_aanroep(self) -> None:
        with patch(_ROWS) as rows, self.assertRaises(AccountingSyncError):
            begin_connection(self.config, "")
        rows.assert_not_called()


class ChooseDivisionTests(ExactConnectBase):
    def setUp(self) -> None:
        super().setUp()
        with patch(_ROWS, return_value=TWEE):
            begin_connection(self.config, "100200")
        self.config.save()

    def test_keuze_uit_de_lijst_activeert_en_wordt_gelogd(self) -> None:
        choose_division(self.config, "100300", actor=self.user)
        self.config.refresh_from_db()
        self.assertTrue(self.config.is_active)
        self.assertEqual(self.config.credentials["division"], "100300")
        self.assertEqual(pending_division_choices(self.config), [])
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="accounting_division_chosen"
            ).exists()
        )

    def test_administratie_buiten_de_lijst_wordt_geweigerd(self) -> None:
        with self.assertRaises(AccountingSyncError):
            choose_division(self.config, "999999", actor=self.user)
        self.config.refresh_from_db()
        self.assertFalse(self.config.is_active)

    def test_andere_administratie_wist_de_inrichting_dezelfde_behoudt_hem(self) -> None:
        choose_division(self.config, "100200", actor=self.user)
        self.config.credentials["ledger_accounts_mapping"] = {"8000": "rek-1"}
        self.config.save()
        choose_division(self.config, "100200", actor=self.user)
        self.assertEqual(self.config.credentials["ledger_accounts_mapping"], {"8000": "rek-1"})
        self.config.credentials["exact_setup"] = {"revenue_journal": "91"}
        self.config.credentials["exact_journals"] = [{"code": "91"}]
        self.config.credentials["setup_rights"] = {"checked_on": "x", "missing": [], "error": ""}
        self.config.books_from = date(2027, 1, 1)
        self.config.save()
        choose_division(self.config, "100300", actor=self.user)
        self.config.refresh_from_db()
        for key in ("ledger_accounts_mapping", "exact_setup", "exact_journals", "setup_rights"):
            self.assertNotIn(key, self.config.credentials)
        self.assertIsNone(self.config.books_from)


class ChooseDivisionViewTests(ExactConnectBase):
    def setUp(self) -> None:
        super().setUp()
        with patch(_ROWS, return_value=TWEE):
            begin_connection(self.config, "100200")
        self.config.save()
        self.url = reverse("orders:accounting_exact_choose_division")

    @patch(_LEDGERS, return_value={"accounts": []})
    def test_eigenaar_kiest_en_komt_terug_op_de_boekhoudtab(self, ledgers: MagicMock) -> None:
        resp = self.client.post(self.url, {"division": "100300"})
        self.assertEqual(resp.status_code, 302)
        self.assertIn("boekhouding", resp["Location"])
        self.config.refresh_from_db()
        self.assertTrue(self.config.is_active)
        self.assertEqual(self.config.credentials["division"], "100300")

    @patch(_LEDGERS, side_effect=AccountingSyncError("Exact Online storing"))
    def test_rekeningen_ophalen_mislukt_laat_geen_actieve_koppeling_achter(
        self, ledgers: MagicMock
    ) -> None:
        self.client.post(self.url, {"division": "100300"})
        self.config.refresh_from_db()
        self.assertFalse(self.config.is_active)

    def test_onbekende_administratie_via_het_formulier_geweigerd(self) -> None:
        self.client.post(self.url, {"division": "999999"})
        self.config.refresh_from_db()
        self.assertFalse(self.config.is_active)
        self.client.post(self.url, {"division": "x' or 1 eq 1"})
        self.config.refresh_from_db()
        self.assertFalse(self.config.is_active)

    def test_keuzeblok_staat_op_de_boekhoudtab_met_de_tekst_uit_het_anker(self) -> None:
        resp = self.client.get(reverse("core:settings_tab", kwargs={"tab": "boekhouding"}))
        self.assertContains(resp, "In welke boekt MadeFlow voor deze zaak?")
        self.assertContains(resp, "Bakkerij De Korenaar (nr. 100300)")
        self.assertContains(resp, "MadeFlow boekt pas nadat je hier hebt gekozen")


_AFTER = "orders.services.providers.exact_rights.check_rights"


class RightsAfterConnectTests(ExactConnectBase):
    """W2b: de rechtencontrole draait direct na het koppelen, niet pas op de knop (2 dec)."""

    def setUp(self) -> None:
        super().setUp()
        with patch(_ROWS, return_value=TWEE):
            begin_connection(self.config, "100200")
        self.config.save()
        self.url = reverse("orders:accounting_exact_choose_division")

    @patch(_LEDGERS, return_value={"accounts": []})
    def test_administratie_kiezen_controleert_de_rechten(self, ledgers: MagicMock) -> None:
        with patch(_AFTER) as check:
            self.client.post(self.url, {"division": "100300"})
        check.assert_called_once()

    @patch(_LEDGERS, side_effect=AccountingSyncError("Exact Online storing"))
    def test_mislukt_koppelen_controleert_niets(self, ledgers: MagicMock) -> None:
        with patch(_AFTER) as check:
            self.client.post(self.url, {"division": "100300"})
        check.assert_not_called()

    @patch(_LEDGERS, return_value={"accounts": []})
    def test_onverwachte_fout_in_de_controle_laat_de_koppeling_staan(
        self, ledgers: MagicMock
    ) -> None:
        with patch(_AFTER, side_effect=RuntimeError("stuk")):
            self.client.post(self.url, {"division": "100300"})
        self.config.refresh_from_db()
        self.assertTrue(self.config.is_active)
