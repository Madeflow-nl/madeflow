"""Exact-stekker van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W2): omhulsel om exact_setup."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from core.exceptions import AccountingSyncError
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers import exact_setup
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
from orders.services.setup_wizard.exact_plug import ExactPlug
from orders.tests_exact_fixtures import DIVISION, GL, SETUP, attach_token_chain, with_setup

_TIP = SetupFacts(tip_category="Fooi")


def _answers() -> dict[str, Any]:
    """De geldige inrichting uit de fixtures, plat zoals de wizard hem post."""
    return {
        "division": DIVISION,
        "revenue_journal": "10",
        "sales_journal": "70",
        "vat_code_0900": "3",
        "revenue_0900": GL["8010"],
        "vat_code_2100": "4",
        "revenue_2100": GL["8000"],
        "pay_pin": GL["1296"],
        "pay_mollie": GL["1295"],
    }


class ExactPlugBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
        )
        attach_token_chain(self.config)
        with_setup(self.config)
        self.plug = ExactPlug()

    def _step(self, kind: str, facts: PlugFacts | None = None) -> Step:
        steps = self.plug.steps(self.config, facts or PlugFacts())
        return next(s for s in steps if s.kind == kind)

    def _keys(self, kind: str, facts: PlugFacts | None = None) -> list[str]:
        return [f.key for f in self._step(kind, facts).fields]


class StepsTests(ExactPlugBase):
    def test_voldoet_aan_het_contract_en_staat_in_het_register(self) -> None:
        self.assertIsInstance(self.plug, SetupPlug)
        self.assertIsInstance(registry.plug_for("exact"), ExactPlug)
        kinds = [s.kind for s in wizard_steps(self.plug, self.config, PlugFacts())]
        self.assertIn(STEP_JOURNALS, kinds)

    def test_zonder_bijzonderheden_alleen_de_vaste_vragen(self) -> None:
        self.assertEqual(self._keys(STEP_JOURNALS), ["revenue_journal", "sales_journal"])
        money = self._keys(STEP_MONEY)
        self.assertEqual(
            money,
            # Contant gaat via de kasrekening van het kasboek: geen eigen vraag (7 dec 2026).
            ["pay_pin", "pay_mollie", "kruisposten_account", "kasverschil_account"],
        )
        # Zonder producten op 0% geen 0%-rij: anders raadt de boekhouder (de boekhouder, 4 dec 2026).
        self.assertEqual(
            self._keys(STEP_REVENUE_VAT),
            ["vat_code_0900", "revenue_0900", "vat_code_2100", "revenue_2100"],
        )

    def test_feiten_bepalen_de_vragen(self) -> None:
        facts = PlugFacts(
            setup=SetupFacts(zero_rate=True, ccv=True, tip_category="Fooi"), bitcoin=True
        )
        money = self._keys(STEP_MONEY, facts)
        self.assertEqual(
            money,
            [
                "pay_pin",
                "pay_ccv",
                "pay_mollie",
                "pay_bitcoin",
                "tip_account",
                "tip_vat_code",
                "kruisposten_account",
                "kasverschil_account",
            ],
        )
        zero = [f for f in self._step(STEP_REVENUE_VAT, facts).fields if f.key.endswith("0000")]
        self.assertTrue(all(f.required for f in zero))

    def test_lege_lijsten_geven_een_melding_en_geen_keuzes(self) -> None:
        self.config.credentials = {"division": DIVISION}
        self.config.save(update_fields=["credentials"])
        step = self._step(STEP_REVENUE_VAT)
        self.assertIn("niet te lezen", step.notice)
        field = step.fields[0]
        self.assertEqual(self.plug.options(self.config, field), [])


class OptionsTests(ExactPlugBase):
    def _options(self, key: str, facts: PlugFacts | None = None) -> list[str]:
        steps = self.plug.steps(self.config, facts or PlugFacts(setup=_TIP))
        field = next(f for s in steps for f in s.fields if f.key == key)
        return [o.code for o in self.plug.options(self.config, field)]

    def test_geldrekening_nooit_kas_of_bank(self) -> None:
        codes = self._options("pay_pin")
        self.assertNotIn("1000", codes)
        self.assertIn("1296", codes)
        self.assertNotIn("1000", self._options("tip_account"))

    def test_btw_codes_per_tarief_alleen_inclusief_verkoop_met_dat_percentage(self) -> None:
        self.assertEqual(self._options("vat_code_0900"), ["3"])
        self.assertEqual(self._options("vat_code_2100"), ["4"])

    def test_dagboeken_per_soort(self) -> None:
        self.assertEqual(self._options("revenue_journal"), ["10"])
        self.assertEqual(self._options("sales_journal"), ["70"])

    def test_fits_alleen_voor_een_optie_uit_de_lijst(self) -> None:
        steps = self.plug.steps(self.config, PlugFacts())
        field = next(f for s in steps for f in s.fields if f.key == "pay_pin")
        options = self.plug.options(self.config, field)
        self.assertTrue(self.plug.fits(self.config, field, options[0]))
        kas = replace(options[0], id=GL["1000"], code="1000")
        self.assertFalse(self.plug.fits(self.config, field, kas))


class ZeroRateTests(ExactPlugBase):
    """Een 0%-keuze uit een concept telt alleen als de bakkerij op 0% verkoopt."""

    def _zero(self) -> dict[str, Any]:
        codes = self.plug.options(
            self.config,
            next(
                f
                for s in self.plug.steps(self.config, PlugFacts(setup=SetupFacts(zero_rate=True)))
                for f in s.fields
                if f.key == "vat_code_0000"
            ),
        )
        return {**_answers(), "vat_code_0000": codes[0].id, "revenue_0000": GL["8020"]}

    def test_niet_nodig_dan_niet_bewaard(self) -> None:
        self.plug.save(self.config, self._zero(), PlugFacts())
        self.config.refresh_from_db()
        self.assertNotIn("0.0000", self.config.credentials[exact_setup.SETUP_KEY]["vat"])

    def test_nodig_dan_wel_bewaard(self) -> None:
        facts = PlugFacts(setup=SetupFacts(zero_rate=True))
        self.plug.save(self.config, self._zero(), facts)
        self.config.refresh_from_db()
        self.assertIn("0.0000", self.config.credentials[exact_setup.SETUP_KEY]["vat"])


class JournalAndStartTests(ExactPlugBase):
    """de boekhouder (4 dec 2026) koos het gewone memoriaal en startdatum 12-2025."""

    def _field(self, key: str) -> Any:
        return next(
            f for s in self.plug.steps(self.config, PlugFacts()) for f in s.fields if f.key == key
        )

    def test_memoriaal_is_geen_keuze_alleen_een_kasboek(self) -> None:
        """PLAN_EXACT_KASBOEK: de kassadag gaat naar het kasboek, nooit meer naar een memoriaal."""
        creds = self.config.credentials
        creds[exact_setup.JOURNALS_KEY].append(
            {"code": "90", "name": "Memoriaal", "type": 90, "allow_vat": True}
        )
        self.config.save(update_fields=["credentials"])
        field = self._field("revenue_journal")
        options = {o.code: o for o in self.plug.options(self.config, field)}
        self.assertNotIn("90", options)
        self.assertTrue(self.plug.fits(self.config, field, options["10"]))
        creds = self.config.credentials
        creds[exact_setup.JOURNALS_KEY] = [
            j for j in creds[exact_setup.JOURNALS_KEY] if j["code"] != "10"
        ]
        self.config.save(update_fields=["credentials"])
        self.assertIsNone(self.plug.suggest(self.config, field))

    def test_btw_rekening_met_laag_in_de_naam_is_geen_omzetvoorstel(self) -> None:
        creds = self.config.credentials
        creds[exact_setup.ACCOUNTS_KEY] = [
            a for a in creds[exact_setup.ACCOUNTS_KEY] if a["code"] != "8010"
        ] + [{"id": "btw-laag", "code": "18150", "name": "Btw leveringen laag tarief", "type": 24}]
        self.config.save(update_fields=["credentials"])
        self.assertIsNone(self.plug.suggest(self.config, self._field("revenue_0900")))

    def test_startdatum_niet_voor_deze_maand(self) -> None:
        from django.utils import timezone

        self.config.books_from = None
        self.config.save(update_fields=["books_from"])
        first = timezone.localdate().replace(day=1)
        months = [o.id for o in self.plug.options(self.config, self._field("books_from"))]
        self.assertEqual(months[0], first.isoformat())
        earlier = first.replace(year=first.year - 1).isoformat()
        errors = self.plug.validate(self.config, {**_answers(), "books_from": earlier}, PlugFacts())
        self.assertTrue(any("vanaf deze maand" in e for e in errors), errors)
        ok = self.plug.validate(
            self.config, {**_answers(), "books_from": first.isoformat()}, PlugFacts()
        )
        self.assertEqual(ok, [])

    def test_bestaande_eerdere_startdatum_blijft_kiesbaar(self) -> None:
        from datetime import date

        self.config.books_from = date(2020, 1, 1)
        self.config.save(update_fields=["books_from"])
        months = [o.id for o in self.plug.options(self.config, self._field("books_from"))]
        self.assertEqual(months[0], "2020-01-01")


class VoucherTests(ExactPlugBase):
    """Ventoso (4 dec 2026): de gekozen cadeaubon-rekening kwam niet in de inrichting."""

    def test_cadeaubonrekening_wordt_doorgegeven_en_bewaard(self) -> None:
        facts = PlugFacts(setup=SetupFacts(voucher=True))
        keys = [f.key for s in self.plug.steps(self.config, facts) for f in s.fields]
        self.assertIn("pay_cadeaubon", keys)
        answers = {**_answers(), "pay_cadeaubon": GL["1295"]}
        self.assertEqual(self.plug.validate(self.config, answers, facts), [])
        self.plug.save(self.config, answers, facts)
        self.config.refresh_from_db()
        stored = self.config.credentials[exact_setup.SETUP_KEY]["payment_accounts"]
        self.assertEqual(stored["cadeaubon"], GL["1295"])


class CurrentTests(ExactPlugBase):
    def test_huidige_inrichting_plat_terug(self) -> None:
        self.assertEqual(self.plug.current(self.config), _answers())


class ValidateAndSaveTests(ExactPlugBase):
    def test_geldige_antwoorden_bewaren_hetzelfde_als_de_inrichtkaart(self) -> None:
        self.assertEqual(self.plug.validate(self.config, _answers(), PlugFacts()), [])
        self.plug.save(self.config, _answers(), PlugFacts())
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials[exact_setup.SETUP_KEY], SETUP)

    def test_wat_de_wizard_niet_vraagt_blijft_staan(self) -> None:
        """Kastelling (inrichtkaart, feature): de wizard wist de rekening voor afdracht niet."""
        creds = self.config.credentials
        creds[exact_setup.SETUP_KEY] = {**SETUP, "kruisposten_account": GL["1296"]}
        self.config.save(update_fields=["credentials"])
        facts = PlugFacts(setup=SetupFacts(lades=(("7", "Terras"),)))
        # Zoals confirm_draft: eerst wat er al staat, dan de antwoorden uit het concept.
        answers = {**self.plug.current(self.config), **_answers()}
        self.assertEqual(self.plug.validate(self.config, answers, facts), [])
        self.plug.save(self.config, answers, facts)
        self.config.refresh_from_db()
        stored = self.config.credentials[exact_setup.SETUP_KEY]
        self.assertEqual(stored["kruisposten_account"], GL["1296"])

    def test_rekening_van_een_andere_administratie_wordt_geweigerd(self) -> None:
        answers = _answers() | {"pay_pin": "99999999-aaaa-4bbb-8ccc-000000000000"}
        self.assertTrue(self.plug.validate(self.config, answers, PlugFacts()))
        with self.assertRaises(AccountingSyncError):
            self.plug.save(self.config, answers, PlugFacts())
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials[exact_setup.SETUP_KEY], SETUP)

    def test_fout_bewaart_niets_alles_of_niets(self) -> None:
        answers = _answers() | {"pay_pin": GL["1000"], "revenue_journal": "70"}
        with self.assertRaises(AccountingSyncError):
            self.plug.save(self.config, answers, PlugFacts())
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials[exact_setup.SETUP_KEY], SETUP)

    def test_lege_lijsten_slaan_niets_als_geldig_op(self) -> None:
        self.config.credentials = {"division": DIVISION}
        self.config.save(update_fields=["credentials"])
        errors = self.plug.validate(self.config, _answers(), PlugFacts())
        self.assertIn("niet te lezen", errors[0])

    def test_fooi_verplicht_zodra_de_kassa_een_fooiknop_heeft(self) -> None:
        facts = PlugFacts(setup=_TIP)
        self.assertTrue(self.plug.validate(self.config, _answers(), facts))
        answers = _answers() | {"tip_account": GL["1295"]}
        self.assertEqual(self.plug.validate(self.config, answers, facts), [])
        self.plug.save(self.config, answers, facts)
        self.config.refresh_from_db()
        tip = self.config.credentials[exact_setup.SETUP_KEY]["tip"]
        self.assertEqual((tip["category"], tip["account"]), ("Fooi", GL["1295"]))

    def test_andere_administratie_dan_gekoppeld_wordt_geweigerd(self) -> None:
        answers = _answers() | {"division": "999999"}
        self.assertTrue(self.plug.validate(self.config, answers, PlugFacts()))

    def test_tenant_isolatie_rekening_van_een_andere_bakkerij_telt_niet(self) -> None:
        foreign = AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="exact",
            is_active=True,
            credentials={"division": "777"},
        )
        self.assertEqual(self.plug.options(foreign, self._step(STEP_MONEY).fields[0]), [])
        self.assertTrue(self.plug.validate(foreign, _answers(), PlugFacts()))


class KasladeAndCountTests(ExactPlugBase):
    """Kastelling in de wizard; sinds PLAN_EXACT_KASBOEK (keuze 2a, 7 dec) één kasboek voor alle lades."""

    _FACTS = PlugFacts(setup=SetupFacts(lades=(("7", "Terras"),)))

    def test_velden_alleen_optioneel_en_zonder_voorstel(self) -> None:
        step = self._step(STEP_MONEY, self._FACTS)
        fields = {f.key: f for f in step.fields}
        for key in ("kruisposten_account", "kasverschil_account"):
            self.assertFalse(fields[key].required, key)
            self.assertIsNone(self.plug.suggest(self.config, fields[key]), key)
        # Ook met een tweede kassalade geen rekening per la: alles gaat door hetzelfde kasboek.
        self.assertNotIn("kasla_7", fields)

    def test_afdracht_op_de_kas_zelf_wordt_geweigerd(self) -> None:
        """De afdracht is de tegenrekening van de kas; op de kas zelf zou hij tegen zichzelf boeken."""
        answers = {**_answers(), "kruisposten_account": GL["1000"]}
        errors = self.plug.validate(self.config, answers, self._FACTS)
        self.assertTrue(any("kas- of bankrekening" in e for e in errors), errors)
        with self.assertRaises(AccountingSyncError):
            self.plug.save(self.config, answers, self._FACTS)

    def test_kiezen_bewaren_en_weer_leegmaken(self) -> None:
        answers = {
            **_answers(),
            "kruisposten_account": GL["1296"],
            "kasverschil_account": GL["1295"],
        }
        self.assertEqual(self.plug.validate(self.config, answers, self._FACTS), [])
        self.plug.save(self.config, answers, self._FACTS)
        self.config.refresh_from_db()
        stored = self.config.credentials[exact_setup.SETUP_KEY]
        self.assertEqual(stored["kruisposten_account"], GL["1296"])
        self.assertEqual(stored["kasverschil_account"], GL["1295"])
        self.assertEqual(self.plug.current(self.config)["kasverschil_account"], GL["1295"])
        cleared = {**answers, "kruisposten_account": "", "kasverschil_account": ""}
        self.plug.save(self.config, cleared, self._FACTS)
        self.config.refresh_from_db()
        stored = self.config.credentials[exact_setup.SETUP_KEY]
        self.assertNotIn("kasla_accounts", stored)
        self.assertNotIn("kruisposten_account", stored)
        self.assertNotIn("kasverschil_account", stored)
