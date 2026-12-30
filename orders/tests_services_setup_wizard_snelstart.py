"""SnelStart-stekker van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W3): omhulsel om snelstart_setup."""

from __future__ import annotations

from typing import Any

from core.exceptions import AccountingSyncError
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers import snelstart_setup as ss
from orders.services.setup_wizard import registry
from orders.services.setup_wizard.contract import (
    STEP_JOURNALS,
    STEP_MONEY,
    STEP_REVENUE_VAT,
    PlugFacts,
    SetupPlug,
    Step,
    wizard_steps,
)
from orders.services.setup_wizard.snelstart_plug import SnelStartPlug
from orders.tests_snelstart_list_setup import (
    ACCOUNTS,
    BITCOIN,
    JOURNALS,
    KAS,
    KAS_REKENING,
    MEMO,
    OMZET_HOOG,
    OMZET_LAAG,
    OMZET_NUL,
    ONLINE,
    PIN,
)


def _answers() -> dict[str, Any]:
    return {
        "administration": "adm-1",
        "revenue_journal": KAS,
        "receipts_journal": MEMO,
        "revenue_0900": OMZET_LAAG,
        "revenue_2100": OMZET_HOOG,
        "pay_pin": PIN,
        "pay_mollie": ONLINE,
    }


def _credentials(admin: str = "adm-1") -> dict[str, Any]:
    return {
        "selected_admin_id": admin,
        "administrations_cache": [{"id": "adm-1", "naam": "Proefadministratie"}],
        ss.JOURNALS_KEY: JOURNALS,
        ss.ACCOUNTS_KEY: ACCOUNTS,
    }


class SnelStartPlugBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="snelstart", is_active=True, credentials=_credentials()
        )
        self.plug = SnelStartPlug()

    def _step(self, kind: str, facts: PlugFacts | None = None) -> Step:
        return next(s for s in self.plug.steps(self.config, facts or PlugFacts()) if s.kind == kind)

    def _keys(self, kind: str, facts: PlugFacts | None = None) -> list[str]:
        return [f.key for f in self._step(kind, facts).fields]

    def _options(self, key: str, facts: PlugFacts | None = None) -> list[str]:
        steps = self.plug.steps(self.config, facts or PlugFacts())
        field = next(f for s in steps for f in s.fields if f.key == key)
        return [o.id for o in self.plug.options(self.config, field)]


class StepsTests(SnelStartPlugBase):
    def test_voldoet_aan_het_contract_en_staat_in_het_register(self) -> None:
        self.assertIsInstance(self.plug, SetupPlug)
        self.assertIsInstance(registry.plug_for("snelstart"), SnelStartPlug)
        self.assertTrue(wizard_steps(self.plug, self.config, PlugFacts()))

    def test_geen_verkoopboek_en_geen_rekening_voor_contant(self) -> None:
        self.assertEqual(self._keys(STEP_JOURNALS), ["revenue_journal", "receipts_journal"])
        self.assertEqual(
            self._keys(STEP_MONEY),
            ["pay_pin", "pay_mollie", "kruisposten_account", "kasverschil_account"],
        )

    def test_betaalrollen_volgen_de_feiten(self) -> None:
        facts = PlugFacts(setup=SetupFacts(ccv=True, tip_category="Fooi"), bitcoin=True)
        self.assertEqual(
            self._keys(STEP_MONEY, facts),
            [
                "pay_ccv",
                "pay_pin",
                "pay_mollie",
                "pay_bitcoin",
                "tip_account",
                "kruisposten_account",
                "kasverschil_account",
            ],
        )

    def test_alleen_omzetrekening_per_tarief(self) -> None:
        self.assertEqual(
            self._keys(STEP_REVENUE_VAT), ["revenue_0900", "revenue_2100", "revenue_0000"]
        )

    def test_lege_lijsten_geven_een_melding(self) -> None:
        self.config.credentials = {"selected_admin_id": "adm-1"}
        self.assertIn("niet te lezen", self._step(STEP_MONEY).notice)
        self.assertEqual(self._options("pay_pin"), [])


class OptionsTests(SnelStartPlugBase):
    def test_omzetrekening_per_tarief_alleen_met_die_btw_soort(self) -> None:
        self.assertEqual(self._options("revenue_0900"), [OMZET_LAAG])
        self.assertIn(OMZET_NUL, self._options("revenue_0000"))

    def test_geldrekening_zonder_btw_en_geen_dagboekrekening(self) -> None:
        options = self._options("pay_pin")
        self.assertIn(PIN, options)
        self.assertNotIn(KAS_REKENING, options)
        self.assertNotIn(OMZET_LAAG, options)

    def test_alleen_kasdagboeken(self) -> None:
        self.assertEqual(self._options("revenue_journal"), [KAS])

    def test_ontvangsten_alleen_in_memoriaaldagboeken(self) -> None:
        self.assertEqual(self._options("receipts_journal"), [MEMO])


class ValidateAndSaveTests(SnelStartPlugBase):
    def test_huidige_inrichting_terug_na_opslaan(self) -> None:
        self.assertEqual(self.plug.validate(self.config, _answers(), PlugFacts()), [])
        self.plug.save(self.config, _answers(), PlugFacts())
        self.config.refresh_from_db()
        self.assertEqual(self.plug.current(self.config), _answers())

    def test_wat_de_wizard_niet_vraagt_blijft_staan(self) -> None:
        """Kassalades en kastelling (inrichtkaart, feature): de wizard wist ze niet."""
        self.plug.save(self.config, _answers(), PlugFacts())
        self.config.refresh_from_db()
        creds = self.config.credentials
        creds[ss.SETUP_KEY] = {
            **creds[ss.SETUP_KEY],
            "kasla_journals": {"7": KAS},
            "kasla_tussen": PIN,
            "kasverschil_account": PIN,
        }
        self.config.save(update_fields=["credentials"])
        facts = PlugFacts(setup=SetupFacts(lades=(("7", "Terras"),)))
        # Zoals confirm_draft: eerst wat er al staat, dan de antwoorden uit het concept.
        self.plug.save(self.config, {**self.plug.current(self.config), **_answers()}, facts)
        self.config.refresh_from_db()
        stored = self.config.credentials[ss.SETUP_KEY]
        self.assertEqual(stored["kasla_journals"], {"7": KAS})
        self.assertEqual(stored["kasla_tussen"], PIN)
        self.assertEqual(stored["kasverschil_account"], PIN)

    def test_administratie_niet_gekozen_bewaart_niets(self) -> None:
        self.config.credentials = _credentials(admin="")
        self.config.save(update_fields=["credentials"])
        self.assertIn("administratie", self.plug.validate(self.config, _answers(), PlugFacts())[0])
        with self.assertRaises(AccountingSyncError):
            self.plug.save(self.config, _answers(), PlugFacts())
        self.config.refresh_from_db()
        self.assertNotIn(ss.SETUP_KEY, self.config.credentials)

    def test_fout_bewaart_niets(self) -> None:
        answers = _answers() | {"pay_pin": KAS_REKENING}
        with self.assertRaises(AccountingSyncError):
            self.plug.save(self.config, answers, PlugFacts())
        self.config.refresh_from_db()
        self.assertNotIn(ss.SETUP_KEY, self.config.credentials)

    def test_bitcoin_en_fooi_verplicht_naar_feiten(self) -> None:
        facts = PlugFacts(setup=SetupFacts(tip_category="Fooi"), bitcoin=True)
        self.assertEqual(len(self.plug.validate(self.config, _answers(), facts)), 2)
        answers = _answers() | {"pay_bitcoin": BITCOIN, "tip_account": ONLINE}
        self.assertEqual(self.plug.validate(self.config, answers, facts), [])
        self.plug.save(self.config, answers, facts)
        self.config.refresh_from_db()
        tip = self.config.credentials[ss.SETUP_KEY]["tip"]
        self.assertEqual((tip["category"], tip["account"]), ("Fooi", ONLINE))

    def test_tenant_isolatie_lijsten_van_een_andere_bakkerij_tellen_niet(self) -> None:
        foreign = AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="snelstart",
            is_active=True,
            credentials={"selected_admin_id": "adm-1"},
        )
        self.assertTrue(self.plug.validate(foreign, _answers(), PlugFacts()))


class KasladeAndCountTests(SnelStartPlugBase):
    """PLAN_KASLADES in de wizard (keuze eigenaar 2 dec, 2a)."""

    _FACTS = PlugFacts(setup=SetupFacts(lades=(("7", "Terras"),)))

    def test_velden_alleen_optioneel(self) -> None:
        step = next(s for s in self.plug.steps(self.config, self._FACTS) if s.kind == STEP_MONEY)
        fields = {f.key: f for f in step.fields}
        for key in ("kasla_7", "kasla_tussen", "kruisposten_account", "kasverschil_account"):
            self.assertFalse(fields[key].required, key)

    def test_eigen_kasdagboek_per_kassalade_bewaren(self) -> None:
        answers = {**_answers(), "kasla_7": KAS, "kasla_tussen": PIN, "kasverschil_account": PIN}
        self.plug.save(self.config, answers, self._FACTS)
        self.config.refresh_from_db()
        stored = self.config.credentials[ss.SETUP_KEY]
        self.assertEqual(stored["kasverschil_account"], PIN)
        self.assertEqual(self.plug.current(self.config)["kasverschil_account"], PIN)
