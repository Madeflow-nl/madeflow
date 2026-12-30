"""Voorstellen en 'past niet' (PLAN_BOEKHOUDWIZARD, W5): gedeelde matching en de drie stekkers."""

from __future__ import annotations

from django.test import SimpleTestCase

from core.test_base import MadeFlowTestCase
from orders import tests_snelstart_list_setup as ss_fixture
from orders.models import AccountingConfig
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers import exact_setup
from orders.services.providers import snelstart_setup as ss
from orders.services.setup_wizard.contract import Field, Option, PlugFacts
from orders.services.setup_wizard.exact_plug import ExactPlug
from orders.services.setup_wizard.moneybird_plug import MoneybirdPlug
from orders.services.setup_wizard.snelstart_plug import SnelStartPlug
from orders.services.setup_wizard.suggest import Rule, fits_kind, suggest
from orders.tests_exact_fixtures import DIVISION, GL, attach_token_chain, with_setup

_BITCOIN = "22222222-aaaa-4bbb-8ccc-000000001297"
_FOOI = "22222222-aaaa-4bbb-8ccc-000000002300"
_STRIPE = "22222222-aaaa-4bbb-8ccc-000000001298"


def _opt(oid: str, code: str, name: str, kind: str = "90") -> Option:
    return Option(id=oid, code=code, name=name, kind=kind)


class SuggestTests(SimpleTestCase):
    def test_nummer_gaat_voor_naam(self) -> None:
        options = [_opt("a", "8010", "Omzet"), _opt("b", "8099", "Omzet laag extra")]
        found = suggest(options, Rule(codes=("8010",), words=("laag",)))
        self.assertEqual(found.option_id if found else None, "a")

    def test_twee_kandidaten_geen_voorstel(self) -> None:
        options = [_opt("a", "1", "Kassalade"), _opt("b", "2", "Kassalade winkel 2")]
        self.assertIsNone(suggest(options, Rule(words=("kassalade",))))

    def test_nul_kandidaten_geen_voorstel(self) -> None:
        self.assertIsNone(suggest([_opt("a", "1", "Bank")], Rule(words=("kassalade",))))

    def test_enige_keuze_alleen_als_de_regel_dat_toestaat(self) -> None:
        options = [_opt("a", "3", "BTW laag inclusief")]
        self.assertIsNone(suggest(options, Rule()))
        found = suggest(options, Rule(only_one=True))
        self.assertEqual(found.option_id if found else None, "a")

    def test_past_niet_alleen_bij_een_bekende_andere_soort(self) -> None:
        rule = Rule(kinds=("110",))
        self.assertTrue(fits_kind(_opt("a", "8010", "Omzet", "110"), rule))
        self.assertFalse(fits_kind(_opt("a", "1290", "Kassalade", "90"), rule))
        self.assertTrue(fits_kind(_opt("a", "1290", "Kassalade", "0"), rule))
        self.assertTrue(fits_kind(_opt("a", "1290", "Kassalade", "90"), Rule()))


class ExactSuggestTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": DIVISION}
        )
        attach_token_chain(self.config)
        with_setup(self.config)
        creds = self.config.credentials
        creds[exact_setup.ACCOUNTS_KEY] += [
            {"id": _BITCOIN, "code": "1297", "name": "Tussenrekening bitcoin", "type": 90},
            {"id": _FOOI, "code": "2300", "name": "Te betalen fooi", "type": 27},
            {"id": _STRIPE, "code": "1298", "name": "Stripe-saldo", "type": 16},
        ]
        self.config.save(update_fields=["credentials"])
        self.plug = ExactPlug()
        facts = PlugFacts(setup=SetupFacts(tip_category="Fooi", zero_rate=True), bitcoin=True)
        self.fields = {f.key: f for s in self.plug.steps(self.config, facts) for f in s.fields}

    def _suggested(self, key: str) -> str | None:
        found = self.plug.suggest(self.config, self.fields[key])
        return found.option_id if found else None

    def test_standaard_rekeningschema(self) -> None:
        expected = {
            "revenue_0900": GL["8010"],
            "revenue_2100": GL["8000"],
            "revenue_0000": GL["8020"],
            "pay_pin": GL["1296"],
            "pay_mollie": GL["1295"],
            "pay_bitcoin": _BITCOIN,
            "tip_account": _FOOI,
            "vat_code_0900": "3",
            "vat_code_2100": "4",
            # Het enige kasboek; contant krijgt geen eigen rekening (PLAN_EXACT_KASBOEK).
            "revenue_journal": "10",
            "sales_journal": "70",
        }
        for key, option_id in expected.items():
            with self.subTest(key=key):
                self.assertEqual(self._suggested(key), option_id)

    def test_twee_kasboeken_geen_voorstel(self) -> None:
        self.config.credentials[exact_setup.JOURNALS_KEY].append(
            {"code": "11", "name": "Kas markt", "type": 10, "allow_vat": False, "gl_account": "x"}
        )
        self.assertIsNone(self._suggested("revenue_journal"))

    def test_geen_vraag_voor_contant(self) -> None:
        self.assertNotIn("pay_contant", self.fields)

    def _fits(self, key: str, option_id: str) -> bool:
        field: Field = self.fields[key]
        option = next(o for o in self.plug.options(self.config, field) if o.id == option_id)
        return self.plug.fits(self.config, field, option)

    def test_past_niet_bij_een_rekening_buiten_de_soort(self) -> None:
        self.assertTrue(self._fits("revenue_0900", GL["8010"]))
        self.assertFalse(self._fits("revenue_0900", GL["1290"]))
        self.assertFalse(self._fits("pay_pin", GL["1300"]))
        self.assertFalse(self._fits("pay_pin", GL["8010"]))

    def test_betaaldienst_past_wel_als_tussenrekening(self) -> None:
        self.assertTrue(self._fits("pay_mollie", _STRIPE))


class SnelStartSuggestTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        accounts = [
            *ss_fixture.ACCOUNTS,
            ss_fixture._account("gb-1204", 1204, "TussenrekeningBetalingen", ["Geen"]),
        ]
        accounts[-1]["name"] = "Tussenrekening Mollie"
        accounts[3] = {**accounts[3], "name": "Kruisposten pin"}
        accounts[5] = {**accounts[5], "name": "Bitcoin-wallet"}
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "selected_admin_id": "adm-1",
                "administrations_cache": [{"id": "adm-1", "naam": "Proef"}],
                ss.JOURNALS_KEY: ss_fixture.JOURNALS,
                ss.ACCOUNTS_KEY: accounts,
            },
        )
        self.plug = SnelStartPlug()
        steps = self.plug.steps(self.config, PlugFacts(bitcoin=True))
        self.fields = {f.key: f for s in steps for f in s.fields}

    def _suggested(self, key: str) -> str | None:
        found = self.plug.suggest(self.config, self.fields[key])
        return found.option_id if found else None

    def test_voorstellen_op_functie_en_naam(self) -> None:
        expected = {
            "administration": "adm-1",
            "revenue_journal": ss_fixture.KAS,
            "revenue_0900": ss_fixture.OMZET_LAAG,
            "revenue_2100": ss_fixture.OMZET_HOOG,
            "pay_pin": ss_fixture.PIN,
            "pay_mollie": "gb-1204",
            "pay_bitcoin": ss_fixture.BITCOIN,
        }
        for key, option_id in expected.items():
            with self.subTest(key=key):
                self.assertEqual(self._suggested(key), option_id)

    def test_omzet_van_een_ander_tarief_past_niet(self) -> None:
        field = self.fields["revenue_0000"]
        options = {o.id: o for o in self.plug.options(self.config, field)}
        self.assertTrue(self.plug.fits(self.config, field, options[ss_fixture.OMZET_NUL]))
        hoog = Option(id=ss_fixture.OMZET_HOOG, code="8000", name="x", kind="VerkopenOmzetHoog")
        self.assertFalse(self.plug.fits(self.config, field, hoog))


class MoneybirdSuggestTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [
                    {"id": "L1300", "account_id": "1300", "name": "Debiteuren"},
                    {"id": "L8001", "account_id": "8001", "name": "Omzet laag tarief"},
                    {"id": "L8002", "account_id": "8002", "name": "Omzet hoog tarief"},
                ],
                "financial_accounts": [
                    {"id": "F1", "name": "Kas"},
                    {"id": "F2", "name": "Bitcoin (Strike)"},
                    {"id": "F3", "name": "Rabobank"},
                ],
                "ledger_accounts_mapping": {},
            },
        )
        self.plug = MoneybirdPlug()
        steps = self.plug.steps(self.config, PlugFacts(bitcoin=True))
        self.fields = {f.key: f for s in steps for f in s.fields}

    def _suggested(self, key: str) -> str | None:
        found = self.plug.suggest(self.config, self.fields[key])
        return found.option_id if found else None

    def test_geld_op_nummer_en_naam(self) -> None:
        self.assertEqual(self._suggested("1300"), "L1300")
        self.assertEqual(self._suggested("cash_financial_account_id"), "F1")
        self.assertEqual(self._suggested("bitcoin_financial_account_id"), "F2")

    def test_omzet_per_tarief_geen_voorstel_als_de_bakker_per_categorie_boekt(self) -> None:
        self.assertIsNone(self._suggested("omzet_9"))
        self.config.credentials["ledger_accounts_mapping"] = {"omzet_21": "L8002"}
        self.assertEqual(self._suggested("omzet_9"), "L8001")
