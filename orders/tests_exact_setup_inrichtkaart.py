"""Inrichtkaart Exact (COMMIT_8b): inclusief-codes met toets, het fooi-paar, rekening voor CCV."""

from __future__ import annotations

from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers import exact_setup
from orders.tests_exact_fixtures import GL, with_setup
from orders.tests_exact_setup import SetupBase

FOOI = SetupFacts(tip_category="9900")


class Base(SetupBase):
    def setUp(self) -> None:
        super().setUp()
        with_setup(self.config)

    def _errors(self, setup: dict[str, Any], **kwargs: Any) -> str:
        return " ".join(exact_setup.validate_setup(self.config, setup, **kwargs))

    def _with_tip(self, **tip: str) -> dict[str, Any]:
        base = {"category": "9900", "account": GL["1296"], "vat_code": ""}
        return self._setup() | {"tip": base | tip}


class BtwCodeToetsTests(Base):
    def test_code_van_een_ander_percentage_wordt_geweigerd(self) -> None:
        setup = self._setup()
        setup["vat"]["0.0900"]["vat_code"] = "4"
        self.assertIn("Btw-code 4 rekent 21%. Kies voor 9% een code van 9%.", self._errors(setup))

    def test_inkoopcode_en_verlegd_code_worden_geweigerd(self) -> None:
        for code in ("13", "5"):
            with self.subTest(code=code):
                setup = self._setup()
                setup["vat"]["0.0900"]["vat_code"] = code
                self.assertIn(f"Btw-code {code} is geen verkoopcode", self._errors(setup))

    def test_lijst_zonder_percentage_vraagt_om_verversen_en_gokt_niet(self) -> None:
        for code in self.config.credentials[exact_setup.VAT_CODES_KEY]:
            code.pop("rate"), code.pop("sales")
        self.assertIn("Ververs de lijsten uit Exact Online", self._errors(self._setup()))

    def test_nul_procent_is_verplicht_als_er_op_nul_procent_verkocht_wordt(self) -> None:
        facts = SetupFacts(zero_rate=True)
        self.assertIn("Je verkoopt producten op 0%", self._errors(self._setup(), facts=facts))
        setup = self._setup()
        setup["vat"]["0.0000"] = {"vat_code": "20", "revenue_account": GL["8020"]}
        self.assertEqual(self._errors(setup, facts=facts), "")

    def test_keuzelijst_per_tarief_toont_alleen_wat_mag(self) -> None:
        rows = exact_setup.setup_state(self.config, facts=SetupFacts(zero_rate=True))["vat_rows"]
        self.assertEqual([[c["code"] for c in r["codes"]] for r in rows], [["3"], ["4"], ["20"]])
        self.assertTrue(rows[2]["required"])


class FooiPaarTests(Base):
    def test_zonder_fooi_knop_is_er_geen_fooi_stap_en_geen_eis(self) -> None:
        self.assertEqual(self._errors(self._setup()), "")
        self.assertIsNone(exact_setup.setup_state(self.config)["tip_row"])

    def test_fooi_knop_zonder_rekening_is_onvolledig_en_bij_naam_genoemd(self) -> None:
        self.assertEqual(
            exact_setup.setup_missing(self.config, facts=FOOI),
            ["Je kassa heeft een fooi-knop. Kies de rekening voor fooi."],
        )

    def test_volledig_paar_is_geldig_en_geen_btw_code_mag(self) -> None:
        self.assertEqual(self._errors(self._with_tip(), facts=FOOI), "")
        self.assertEqual(self._errors(self._with_tip(vat_code="0"), facts=FOOI), "")
        self.assertEqual(self._errors(self._with_tip(vat_code="20"), facts=FOOI), "")

    def test_btw_code_met_een_percentage_mag_niet_bij_fooi(self) -> None:
        self.assertIn("btw-code van 0%", self._errors(self._with_tip(vat_code="3"), facts=FOOI))

    def test_andere_rubriek_dan_de_fooi_knop_is_onvolledig(self) -> None:
        errors = self._errors(self._with_tip(category="8500"), facts=FOOI)
        self.assertIn("De fooi-knop heeft een andere rubriek gekregen", errors)

    def test_rubriek_gedeeld_met_producten_is_onvolledig(self) -> None:
        facts = SetupFacts(tip_category="9900", tip_shared=True)
        self.assertIn(
            "dezelfde rubriek als je producten", self._errors(self._with_tip(), facts=facts)
        )

    def test_kasrekening_en_vreemde_rekening_worden_geweigerd(self) -> None:
        self.assertIn(
            "kas- of bankrekening", self._errors(self._with_tip(account=GL["1000"]), facts=FOOI)
        )
        errors = self._errors(self._with_tip(account="33333333-vreemd-id"), facts=FOOI)
        self.assertIn("Kies de rekening voor fooi", errors)

    def test_opslaan_legt_de_rubriek_van_de_fooi_knop_vast(self) -> None:
        setup = self._setup() | {"tip": {"account": GL["1296"], "vat_code": ""}}
        exact_setup.save_setup(self.config, setup, facts=FOOI)
        self.config.refresh_from_db()
        self.assertEqual(
            self.config.credentials[exact_setup.SETUP_KEY]["tip"],
            {"category": "9900", "account": GL["1296"], "vat_code": ""},
        )
        self.assertEqual(exact_setup.setup_missing(self.config, facts=FOOI), [])

    def test_opslaan_zonder_fooi_knop_laat_een_eerder_paar_staan(self) -> None:
        exact_setup.save_setup(self.config, self._with_tip(), facts=FOOI)
        exact_setup.save_setup(self.config, self._setup())
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials[exact_setup.SETUP_KEY]["tip"]["category"], "9900")

    def test_fooi_stap_toont_rubriek_rekeningen_en_alleen_codes_zonder_btw(self) -> None:
        row = exact_setup.setup_state(self.config, facts=FOOI)["tip_row"]
        self.assertEqual(row["category"], "9900")
        self.assertEqual([c["code"] for c in row["codes"]], ["0", "20"])
        self.assertNotIn("1000", [a["code"] for a in row["accounts"]])


class CcvRekeningTests(Base):
    def test_zonder_ccv_terminal_geen_rij_en_geen_eis(self) -> None:
        roles = [r["role"] for r in exact_setup.setup_state(self.config)["payment_rows"]]
        self.assertEqual(roles, ["pin", "mollie"])
        self.assertEqual(self._errors(self._setup()), "")

    def test_met_ccv_terminal_is_de_rekening_verplicht_en_instelbaar(self) -> None:
        facts = SetupFacts(ccv=True)
        self.assertIn(
            "Kies een rekening voor pin via de eigen pinterminal (CCV of Pin Vandaag).",
            exact_setup.setup_missing(self.config, facts=facts),
        )
        setup = self._setup()
        setup["payment_accounts"]["ccv"] = GL["1295"]
        exact_setup.save_setup(self.config, setup, facts=facts)
        self.assertEqual(exact_setup.setup_missing(self.config, facts=facts), [])
        roles = [
            r["role"] for r in exact_setup.setup_state(self.config, facts=facts)["payment_rows"]
        ]
        self.assertEqual(roles, ["pin", "ccv", "mollie"])

    def test_ongeldige_ccv_rekening_blokkeert_de_hele_opslag(self) -> None:
        setup = self._setup()
        setup["payment_accounts"]["ccv"] = GL["1000"]
        with self.assertRaises(AccountingSyncError):
            exact_setup.save_setup(self.config, setup, facts=SetupFacts(ccv=True))
