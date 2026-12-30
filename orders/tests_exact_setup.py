"""Inrichting Exact: wat mag gekozen worden, fail-closed opslag, onvolledig is niets boeken."""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import MagicMock, patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.providers import exact_setup
from orders.tests_exact_fixtures import (
    DIVISION,
    GL,
    GL_ACCOUNTS,
    JOURNALS,
    SETUP,
    VAT_CODES,
    attach_token_chain,
    with_setup,
)

_ROWS = "orders.services.providers.exact_setup.client.get_rows"
_POST = "orders.services.providers.exact_setup.client.post"


def _rows_for(journals: list[dict[str, Any]]) -> Any:
    def fake(config: Any, path: str) -> list[dict[str, Any]]:
        if path.startswith("financial/Journals"):
            return journals
        if path.startswith("vat/VATCodes"):
            return VAT_CODES
        return GL_ACCOUNTS

    return fake


class SetupBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
        )
        attach_token_chain(self.config)

    def _setup(self) -> dict[str, Any]:
        return copy.deepcopy(SETUP)


class FetchListsTests(SetupBase):
    @patch(_ROWS)
    def test_lijsten_zonder_volgspaties_en_zonder_geblokkeerde_codes(self, rows: MagicMock) -> None:
        rows.side_effect = _rows_for(JOURNALS)
        lists = exact_setup.fetch_lists(self.config)
        codes = [v["code"] for v in lists["vat_codes"]]
        self.assertEqual(codes, ["0", "1", "2", "3", "4", "5", "13", "20"])
        laag = next(v for v in lists["vat_codes"] if v["code"] == "3")
        self.assertEqual((laag["rate"], laag["sales"]), ("0.0900", True))
        inkoop = next(v for v in lists["vat_codes"] if v["code"] == "13")
        self.assertFalse(inkoop["sales"])
        self.assertEqual(len(lists["accounts"]), len(GL_ACCOUNTS))
        # Alleen kasboeken, zonder eis op "btw toegestaan" (PLAN_EXACT_KASBOEK).
        self.assertEqual([j["code"] for j in exact_setup.revenue_journals(self.config)], ["10"])

    @patch(_ROWS)
    def test_de_rekening_van_het_kasboek_wordt_bewaard(self, rows: MagicMock) -> None:
        rows.side_effect = _rows_for(JOURNALS)
        lists = exact_setup.fetch_lists(self.config)
        kasboek = next(j for j in lists["journals"] if j["code"] == "10")
        self.assertEqual(kasboek["gl_account"], GL["1000"])
        self.assertIn("GLAccount", rows.call_args_list[0].args[1])

    @patch(_ROWS, return_value=[])
    def test_lege_respons_laat_de_bestaande_lijsten_staan(self, rows: MagicMock) -> None:
        with_setup(self.config)
        with self.assertRaises(AccountingSyncError):
            exact_setup.fetch_lists(self.config)
        self.assertEqual(len(self.config.credentials[exact_setup.ACCOUNTS_KEY]), len(GL_ACCOUNTS))


class ValidateSetupTests(SetupBase):
    def setUp(self) -> None:
        super().setUp()
        with_setup(self.config)

    def _errors(self, setup: dict[str, Any], **kwargs: Any) -> str:
        return " ".join(exact_setup.validate_setup(self.config, setup, **kwargs))

    def test_volledige_inrichting_is_geldig(self) -> None:
        self.assertEqual(exact_setup.validate_setup(self.config, self._setup()), [])
        self.assertEqual(exact_setup.setup_missing(self.config), [])

    def test_alleen_een_kasboek_mag_voor_de_kassadag(self) -> None:
        setup = self._setup() | {"revenue_journal": "90"}
        self.assertIn("moet een kasboek zijn", self._errors(setup))

    def test_kasboek_zonder_rekening_vraagt_de_lijsten_te_verversen(self) -> None:
        # Een lijst van vóór PLAN_EXACT_KASBOEK kent de rekening van het kasboek niet.
        creds = self.config.credentials
        for journal in creds[exact_setup.JOURNALS_KEY]:
            journal.pop("gl_account", None)
        self.assertIn(exact_setup.REFRESH_LISTS, self._errors(self._setup()))

    def test_exclusief_code_en_geen_btw_code_worden_geweigerd(self) -> None:
        setup = self._setup()
        setup["vat"]["0.0900"]["vat_code"] = "1"
        self.assertIn("Kies voor 9% een btw-code die inclusief rekent", self._errors(setup))
        setup["vat"]["0.0900"]["vat_code"] = "0"
        self.assertIn("niet in de aangifte komt", self._errors(setup))

    def test_nul_procent_is_optioneel_maar_moet_een_nul_procent_code_zijn(self) -> None:
        setup = self._setup()
        setup["vat"]["0.0000"] = {"vat_code": "1", "revenue_account": GL["8020"]}
        self.assertIn("Btw-code 1 rekent 9%. Kies voor 0% een code van 0%.", self._errors(setup))
        setup["vat"]["0.0000"]["vat_code"] = "20"
        self.assertEqual(self._errors(setup), "")

    def test_kasrekening_mag_geen_tussenrekening_zijn(self) -> None:
        setup = self._setup()
        setup["payment_accounts"]["pin"] = GL["1000"]
        self.assertIn("kas- of bankrekening", self._errors(setup))

    def test_contant_vraagt_geen_rekening(self) -> None:
        # Contant staat op de rekening van het kasboek (PLAN_EXACT_KASBOEK).
        setup = self._setup()
        self.assertNotIn("contant", setup["payment_accounts"])
        self.assertEqual(self._errors(setup), "")

    def test_bitcoin_alleen_verplicht_als_de_zaak_bitcoin_aanbiedt(self) -> None:
        self.assertEqual(self._errors(self._setup(), bitcoin=False), "")
        self.assertIn("rekening voor bitcoin", self._errors(self._setup(), bitcoin=True))

    def test_rekening_buiten_de_eigen_lijst_wordt_geweigerd(self) -> None:
        setup = self._setup()
        setup["vat"]["0.2100"]["revenue_account"] = "33333333-vreemd-id"
        self.assertIn("omzetrekening voor 21%", self._errors(setup))

    def test_een_ongeldige_keuze_blokkeert_de_hele_opslag(self) -> None:
        setup = self._setup()
        setup["sales_journal"] = "71"
        setup["payment_accounts"]["pin"] = GL["1290"]
        with self.assertRaises(AccountingSyncError):
            exact_setup.save_setup(self.config, setup)
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials[exact_setup.SETUP_KEY], SETUP)

    def test_rekeningen_zonder_type_uit_een_oudere_lijst_laten_de_kaart_niet_crashen(self) -> None:
        # Zo vulde de koppelflow de lijst tot de koude blik van 21 nov 2026: zonder "type".
        self.config.credentials[exact_setup.ACCOUNTS_KEY] = [
            {"id": a["id"], "code": a["code"], "name": a["name"]}
            for a in self.config.credentials[exact_setup.ACCOUNTS_KEY]
        ]
        state = exact_setup.setup_state(self.config)
        self.assertTrue(state["payment_accounts"])
        self.assertEqual(exact_setup.validate_setup(self.config, self._setup()), [])

    def test_verdwenen_rekening_maakt_de_inrichting_onvolledig(self) -> None:
        self.config.credentials[exact_setup.ACCOUNTS_KEY] = [
            a for a in self.config.credentials[exact_setup.ACCOUNTS_KEY] if a["id"] != GL["1296"]
        ]
        self.assertIn("rekening voor pin", " ".join(exact_setup.setup_missing(self.config)))


class KasladeExactSetupTests(MadeFlowTestCase):
    """Eén kasboek voor alle lades bij Exact (PLAN_EXACT_KASBOEK, keuze 7 dec 2026)."""

    def test_een_rekening_per_la_wordt_geweigerd(self) -> None:
        from orders.services.accounting_setup_facts import SetupFacts

        facts = SetupFacts(lades=(("7", "Markt"),))
        accounts: dict[str, dict[str, Any]] = {"tussen": {"id": "tussen", "type": 90}}
        bad = exact_setup._kasla_errors({"kasla": {"7": "tussen"}}, accounts, facts)
        self.assertTrue(bad and "één kasboek" in bad[0])
        self.assertEqual(exact_setup._kasla_errors({"kasla": {}}, accounts, facts), [])
        # Een la die de bakkerij niet heeft, telt niet.
        self.assertEqual(exact_setup._kasla_errors({"kasla": {"8": "tussen"}}, accounts, facts), [])
