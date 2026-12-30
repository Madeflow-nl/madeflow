"""Moneybird-stekker van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W4): boekpad ongewijzigd."""

from __future__ import annotations

import copy
from typing import Any

from core.exceptions import AccountingSyncError
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig
from orders.services.providers.registry import uses_contract
from orders.services.setup_wizard import registry
from orders.services.setup_wizard.contract import (
    STEP_ADMINISTRATION,
    STEP_JOURNALS,
    PlugFacts,
    SetupPlug,
    wizard_steps,
)
from orders.services.setup_wizard.moneybird_plug import MoneybirdPlug

# Prod-vormig: rubrieken, systeemsleutels, onbekende sleutels en een int-id.
_CREDS: dict[str, Any] = {
    "access_token": "nep-token",
    "administration_id": "123456",
    "ledger_accounts": [
        {"id": "L8001", "account_id": "8001", "name": "Omzet brood"},
        {"id": "L1300", "account_id": "1300", "name": "Debiteuren"},
        {"id": "L1600", "account_id": "1600", "name": "Te betalen btw"},
        {"id": "L8009", "account_id": "8009", "name": "Omzet laag"},
    ],
    "financial_accounts": [
        {"id": "F1", "name": "Kas", "type": "Cash"},
        {"id": "F2", "name": "Strike", "type": "Other"},
    ],
    "ledger_accounts_mapping": {"8001": "L8001", "1300": 1300, "1600": "L1600", "kas": "L8001"},
    "cash_financial_account_id": "F1",
    "iets_onbekends": {"blijft": True},
}


class MoneybirdPlugBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        creds = copy.deepcopy(_CREDS)
        creds["ledger_accounts"].append({"id": "1300", "account_id": "1300b", "name": "Oud"})
        self.creds = creds
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials=copy.deepcopy(creds),
            auto_book_invoices=True,
        )
        self.plug = MoneybirdPlug()


class StepsTests(MoneybirdPlugBase):
    def test_voldoet_aan_het_contract_maar_niet_aan_de_boekafspraak(self) -> None:
        self.assertIsInstance(self.plug, SetupPlug)
        self.assertIsInstance(registry.plug_for("moneybird"), MoneybirdPlug)
        self.assertFalse(uses_contract("moneybird"))

    def test_geen_administratie_en_geen_dagboeken(self) -> None:
        kinds = [s.kind for s in wizard_steps(self.plug, self.config, PlugFacts())]
        self.assertNotIn(STEP_ADMINISTRATION, kinds)
        self.assertNotIn(STEP_JOURNALS, kinds)

    def _keys(self, facts: PlugFacts) -> list[str]:
        return [f.key for s in self.plug.steps(self.config, facts) for f in s.fields]

    def test_bitcoin_alleen_als_het_aan_staat(self) -> None:
        self.assertNotIn("bitcoin_financial_account_id", self._keys(PlugFacts()))
        self.assertIn("bitcoin_financial_account_id", self._keys(PlugFacts(bitcoin=True)))


class SaveTests(MoneybirdPlugBase):
    def _reload(self) -> AccountingConfig:
        return AccountingConfig.objects.get(pk=self.config.pk)

    def test_zonder_wijziging_byte_gelijk_en_geen_opslag(self) -> None:
        before = self._reload().updated_at
        answers = self.plug.current(self.config)
        self.assertEqual(self.plug.validate(self.config, answers, PlugFacts()), [])
        self.plug.save(self.config, answers, PlugFacts())
        after = self._reload()
        self.assertEqual(after.credentials, self.creds)
        self.assertEqual(after.updated_at, before)
        self.assertIsNone(after.books_from)

    def test_omzet_per_tarief_aanvullend_andere_sleutels_blijven(self) -> None:
        answers = self.plug.current(self.config) | {"omzet_9": "L8009", "omzet_21": "L8001"}
        self.plug.save(self.config, answers, PlugFacts())
        creds = self._reload().credentials
        mapping = creds["ledger_accounts_mapping"]
        self.assertEqual((mapping["omzet_9"], mapping["omzet_21"]), ("L8009", "L8001"))
        for key in ("8001", "1600", "kas"):
            self.assertEqual(mapping[key], self.creds["ledger_accounts_mapping"][key])
        self.assertEqual(mapping["1300"], 1300)
        self.assertEqual(creds["iets_onbekends"], {"blijft": True})

    def test_omzet_per_tarief_leeg_zet_het_uit(self) -> None:
        self.plug.save(
            self.config, self.plug.current(self.config) | {"omzet_9": "L8009"}, PlugFacts()
        )
        answers = self.plug.current(self.config)
        answers.pop("omzet_9")
        self.plug.save(self.config, answers, PlugFacts())
        self.assertNotIn("omzet_9", self._reload().credentials["ledger_accounts_mapping"])

    def test_geld_en_facturen(self) -> None:
        answers = self.plug.current(self.config) | {
            "1300": "L1300",
            "bitcoin_financial_account_id": "F2",
            "auto_book_invoices": "0",
        }
        self.plug.save(self.config, answers, PlugFacts(bitcoin=True))
        config = self._reload()
        self.assertEqual(config.credentials["ledger_accounts_mapping"]["1300"], "L1300")
        self.assertEqual(config.credentials["bitcoin_financial_account_id"], "F2")
        self.assertEqual(config.credentials["cash_financial_account_id"], "F1")
        self.assertFalse(config.auto_book_invoices)

    def test_onbekende_rekening_bewaart_niets(self) -> None:
        answers = self.plug.current(self.config) | {"omzet_9": "van-buiten", "1300": "L1300"}
        with self.assertRaises(AccountingSyncError):
            self.plug.save(self.config, answers, PlugFacts())
        self.assertEqual(self._reload().credentials, self.creds)

    def test_verplicht_kasboek_online_en_bitcoin(self) -> None:
        errors = self.plug.validate(
            self.config, {"auto_book_invoices": "1"}, PlugFacts(bitcoin=True)
        )
        self.assertEqual(len(errors), 3)

    def test_tenant_isolatie_rekeningen_van_een_andere_bakkerij_tellen_niet(self) -> None:
        foreign = AccountingConfig.objects.create(
            tenant=self.other_tenant, provider="moneybird", is_active=True, credentials={}
        )
        self.assertTrue(self.plug.validate(foreign, self.plug.current(self.config), PlugFacts()))


class RubriekTests(MoneybirdPlugBase):
    """Keuze eigenaar 2 dec (1a): wie niet per tarief boekt, kiest een rekening per rubriek.

    De lopende Moneybird-boeking (verkoopfactuur sinds 1 okt) zoekt elke regel op via de rubriek
    van de productcategorie, of ``0000`` zonder rubriek; zonder rekening stopt de nacht.
    """

    def setUp(self) -> None:
        from products.models import ProductCategory

        super().setUp()
        ProductCategory.objects.create(tenant=self.tenant, name="Brood", ledger_category="8001")
        ProductCategory.objects.create(tenant=self.tenant, name="Koek", ledger_category="8002")
        ProductCategory.objects.create(tenant=self.tenant, name="Los", ledger_category="")
        ProductCategory.objects.create(
            tenant=self.other_tenant, name="Vreemd", ledger_category="8099"
        )

    def _revenue_keys(self) -> list[str]:
        step = next(
            s
            for s in self.plug.steps(self.config, PlugFacts())
            if s.fields and "omzet_9" in {f.key for f in s.fields}
        )
        return [f.key for f in step.fields]

    def test_rubrieken_van_deze_bakkerij_en_overig_in_de_omzetstap(self) -> None:
        keys = self._revenue_keys()
        self.assertEqual(keys, ["omzet_9", "omzet_21", "omzet_0", "8001", "8002", "0000"])

    def test_huidige_rubrieken_staan_vooraf_ingevuld(self) -> None:
        self.assertEqual(self.plug.current(self.config)["8001"], "L8001")

    def test_niet_per_tarief_dan_elke_rubriek_en_overig_verplicht(self) -> None:
        errors = self.plug.validate(self.config, self.plug.current(self.config), PlugFacts())
        self.assertEqual(len(errors), 2)
        self.assertIn("8002", " ".join(errors))
        self.assertIn("Overig", " ".join(errors))

    def test_per_tarief_dan_rubrieken_niet_nodig(self) -> None:
        answers = self.plug.current(self.config) | {"omzet_9": "L8009", "omzet_21": "L8001"}
        self.assertEqual(self.plug.validate(self.config, answers, PlugFacts()), [])

    def test_rubrieken_aanvullend_bewaard(self) -> None:
        answers = self.plug.current(self.config) | {"8002": "L8009", "0000": "L8001"}
        self.plug.save(self.config, answers, PlugFacts())
        mapping = AccountingConfig.objects.get(pk=self.config.pk).credentials[
            "ledger_accounts_mapping"
        ]
        self.assertEqual((mapping["8002"], mapping["0000"]), ("L8009", "L8001"))
        self.assertEqual(mapping["1600"], "L1600")


class ReadableTests(MoneybirdPlugBase):
    def test_rekeningnummer_niet_dubbel(self) -> None:
        from orders.services.setup_wizard.contract import Field

        field = Field("1300", "Online", kind="ledger")
        option = next(o for o in self.plug.options(self.config, field) if o.id == "L8001")
        self.assertEqual((option.code, option.name), ("8001", "Omzet brood"))


class KasladeTests(MoneybirdPlugBase):
    """10c1 (2 dec): het kasboek per kassalade stond alleen op de oude kasboekkaart."""

    def _facts(self) -> PlugFacts:
        from orders.services.accounting_setup_facts import SetupFacts

        return PlugFacts(setup=SetupFacts(lades=(("7", "Terras"),)))

    def test_vraag_per_kassalade_optioneel(self) -> None:
        fields = {f.key: f for s in self.plug.steps(self.config, self._facts()) for f in s.fields}
        self.assertFalse(fields["kasla_7"].required)
        self.assertEqual(fields["kasla_7"].kind, "financial")
        self.assertNotIn("kasla_7", self._keys_zonder_lades())

    def _keys_zonder_lades(self) -> list[str]:
        return [f.key for s in self.plug.steps(self.config, PlugFacts()) for f in s.fields]

    def test_kiezen_bewaren_en_leegmaken(self) -> None:
        from orders.services.daily_revenue_payment_sync import KASLA_ACCOUNTS_KEY

        answers = self.plug.current(self.config) | {"kasla_7": "F2"}
        self.plug.save(self.config, answers, self._facts())
        creds = AccountingConfig.objects.get(pk=self.config.pk).credentials
        self.assertEqual(creds[KASLA_ACCOUNTS_KEY], {"7": "F2"})
        self.config.refresh_from_db()
        self.assertEqual(self.plug.current(self.config)["kasla_7"], "F2")
        answers["kasla_7"] = ""
        self.plug.save(self.config, answers, self._facts())
        creds = AccountingConfig.objects.get(pk=self.config.pk).credentials
        self.assertEqual(creds[KASLA_ACCOUNTS_KEY], {})

    def test_onbekend_kasboek_geweigerd(self) -> None:
        answers = self.plug.current(self.config) | {"kasla_7": "van-buiten"}
        self.assertTrue(self.plug.validate(self.config, answers, self._facts()))


class KastellingTests(MoneybirdPlugBase):
    """PLAN_MONEYBIRD_KASTELLINGEN: afdracht en kasverschil, optioneel in de stap geld."""

    def setUp(self) -> None:
        super().setUp()
        creds = dict(self.config.credentials)
        creds["ledger_accounts"] = [
            *creds["ledger_accounts"],
            {"id": "LKAS", "account_id": "", "name": "Kas", "financial_account_id": "F1"},
            {"id": "LKRUIS", "account_id": "1100", "name": "Kruisposten"},
        ]
        self.config.credentials = creds
        self.config.save(update_fields=["credentials"])

    def _fields(self) -> dict[str, Any]:
        return {f.key: f for s in self.plug.steps(self.config, PlugFacts()) for f in s.fields}

    def test_twee_optionele_velden_zonder_kasboek_grootboek(self) -> None:
        fields = self._fields()
        kruis = fields["kruisposten_ledger_id"]
        self.assertFalse(kruis.required)
        self.assertFalse(fields["kasverschil_ledger_id"].required)
        ids = {o.id for o in self.plug.options(self.config, kruis)}
        self.assertIn("LKRUIS", ids)
        self.assertNotIn("LKAS", ids)
        self.assertIsNone(self.plug.suggest(self.config, kruis))

    def test_kiezen_bewaren_en_leegmaken(self) -> None:
        answers = self.plug.current(self.config) | {
            "kruisposten_ledger_id": "LKRUIS",
            "kasverschil_ledger_id": "L8001",
        }
        self.plug.save(self.config, answers, PlugFacts())
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["kruisposten_ledger_id"], "LKRUIS")
        self.assertEqual(self.plug.current(self.config)["kasverschil_ledger_id"], "L8001")
        answers["kasverschil_ledger_id"] = ""
        self.plug.save(self.config, answers, PlugFacts())
        self.config.refresh_from_db()
        self.assertNotIn("kasverschil_ledger_id", self.config.credentials)
        self.assertEqual(self.config.credentials["kruisposten_ledger_id"], "LKRUIS")

    def test_kasboek_of_twee_keer_hetzelfde_geweigerd(self) -> None:
        base = self.plug.current(self.config)
        for kruis, verschil in (("LKAS", ""), ("LKRUIS", "LKRUIS"), ("van-buiten", "")):
            answers = base | {"kruisposten_ledger_id": kruis, "kasverschil_ledger_id": verschil}
            self.assertTrue(self.plug.validate(self.config, answers, PlugFacts()))
            with self.assertRaises(AccountingSyncError):
                self.plug.save(self.config, answers, PlugFacts())

    def test_zonder_de_vraag_blijft_een_keuze_staan(self) -> None:
        self.config.credentials["kruisposten_ledger_id"] = "LKRUIS"
        self.config.save(update_fields=["credentials"])
        answers = {k: v for k, v in self.plug.current(self.config).items() if "ledger_id" not in k}
        self.plug.save(self.config, answers, PlugFacts())
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["kruisposten_ledger_id"], "LKRUIS")
