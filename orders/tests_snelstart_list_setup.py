"""De inrichting van SnelStart voor de boekingenlijst (PLAN_SNELSTART_LIJST, C2)."""

from __future__ import annotations

import time
from typing import Any
from unittest.mock import patch

from core.exceptions import AccountingSyncError
from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_setup_facts import SetupFacts
from orders.services.providers import snelstart_setup as ss

KAS = "kas-1"
MEMO = "memo-1"
BANK = "bank-1"
OMZET_LAAG = "gb-8010"
OMZET_HOOG = "gb-8000"
OMZET_NUL = "gb-8040"
PIN = "gb-1202"
ONLINE = "gb-1203"
BITCOIN = "gb-2000"
KAS_REKENING = "gb-1000"
UIT = "gb-9999"


def _account(
    gid: str, nummer: int, functie: str, soorten: list[str], actief: bool = True
) -> dict[str, Any]:
    return {
        "id": gid,
        "code": str(nummer),
        "name": f"Rekening {nummer}",
        "function": functie,
        "vat_kinds": soorten,
        "active": actief,
    }


ACCOUNTS = [
    _account(OMZET_LAAG, 8010, "VerkopenOmzetLaag", ["Laag"]),
    _account(OMZET_HOOG, 8000, "VerkopenOmzetHoog", ["Hoog"]),
    _account(OMZET_NUL, 8040, "Diversen", ["Geen"]),
    _account(PIN, 1202, "Kruisposten", ["Geen"]),
    _account(ONLINE, 1203, "TussenrekeningBetalingen", ["Geen"]),
    _account(BITCOIN, 2000, "TussenrekeningBetalingen", ["Geen"]),
    _account(KAS_REKENING, 1000, "DagboekKas", ["Geen"]),
    _account(UIT, 9999, "Diversen", ["Geen"], actief=False),
]
JOURNALS = [
    {"code": KAS, "name": "Kas", "kind": "Kas", "number": 1000, "active": True},
    {"code": BANK, "name": "Bank", "kind": "Bank", "number": 1100, "active": True},
    {"code": MEMO, "name": "Memoriaal", "kind": "Memoriaal", "number": 2011, "active": True},
]


def _good_setup() -> dict[str, Any]:
    return {
        "revenue_journal": KAS,
        "receipts_journal": MEMO,
        "vat": {
            "0.0900": {"revenue_account": OMZET_LAAG},
            "0.2100": {"revenue_account": OMZET_HOOG},
        },
        "payment_accounts": {"pin": PIN, "mollie": ONLINE},
    }


class SnelStartSetupBase(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "primary_key": "pk",
                "client_key": "ck",
                "bearer_token": "bt",
                "bearer_token_expires_at": int(time.time()) + 100_000,
                "selected_admin_id": "adm-1",
                "administrations_cache": [{"id": "adm-1", "naam": "Proefadministratie"}],
                ss.JOURNALS_KEY: JOURNALS,
                ss.ACCOUNTS_KEY: ACCOUNTS,
            },
        )


class ValidateSetupTests(SnelStartSetupBase):
    def test_complete_setup_has_no_errors(self) -> None:
        self.assertEqual(ss.validate_setup(self.config, _good_setup()), [])

    def test_journal_must_be_an_active_cash_journal(self) -> None:
        setup = {**_good_setup(), "revenue_journal": BANK}
        errors = ss.validate_setup(self.config, setup)
        self.assertTrue(any("kasdagboek" in e for e in errors))

    def test_unknown_journal_is_refused(self) -> None:
        setup = {**_good_setup(), "revenue_journal": "van-buiten"}
        self.assertIn(
            "Kies het kasdagboek voor de dagomzet.", ss.validate_setup(self.config, setup)
        )

    def test_revenue_account_must_know_the_vat_kind_of_the_rate(self) -> None:
        """BOE-0082: de btw-soort van de regel moet passen bij het grootboek."""
        setup = _good_setup()
        setup["vat"]["0.0900"] = {"revenue_account": OMZET_HOOG}
        errors = ss.validate_setup(self.config, setup)
        self.assertTrue(any("btw-soort Laag" in e for e in errors))

    def test_zero_rate_required_when_bakery_sells_at_zero(self) -> None:
        errors = ss.validate_setup(self.config, _good_setup(), facts=SetupFacts(zero_rate=True))
        self.assertTrue(any("0%" in e for e in errors))

    def test_payment_account_cannot_be_a_journal_account(self) -> None:
        """BOE-0075: geen kasboekingsregel op de rekening van een dagboek."""
        setup = _good_setup()
        setup["payment_accounts"]["pin"] = KAS_REKENING
        errors = ss.validate_setup(self.config, setup)
        self.assertTrue(any("tussenrekening" in e for e in errors))

    def test_inactive_account_is_refused(self) -> None:
        setup = _good_setup()
        setup["payment_accounts"]["mollie"] = UIT
        self.assertTrue(ss.validate_setup(self.config, setup))

    def test_ccv_and_bitcoin_rows_appear_only_when_needed(self) -> None:
        errors = ss.validate_setup(
            self.config, _good_setup(), bitcoin=True, facts=SetupFacts(ccv=True)
        )
        self.assertTrue(any("ccv" in e.lower() for e in errors))
        self.assertTrue(any("bitcoin" in e.lower() for e in errors))

    def test_no_cash_account_is_asked(self) -> None:
        """Contant gaat via het kasdagboek zelf; er is geen rij voor contant."""
        state = ss.setup_state(self.config)
        self.assertNotIn("contant", [row["role"] for row in state["payment_rows"]])

    def test_tip_needs_an_account_without_vat(self) -> None:
        facts = SetupFacts(tip_category="fooi")
        setup = {**_good_setup(), "tip": {"account": OMZET_LAAG, "category": "fooi"}}
        errors = ss.validate_setup(self.config, setup, facts=facts)
        self.assertTrue(any("fooi" in e for e in errors))
        setup["tip"]["account"] = OMZET_NUL
        self.assertEqual(ss.validate_setup(self.config, setup, facts=facts), [])


class SaveSetupTests(SnelStartSetupBase):
    def test_save_stores_only_known_keys(self) -> None:
        setup = _good_setup()
        setup["extra"] = "niet bewaren"
        ss.save_setup(self.config, setup)
        self.config.refresh_from_db()
        stored = self.config.credentials[ss.SETUP_KEY]
        self.assertEqual(stored["revenue_journal"], KAS)
        self.assertEqual(stored["receipts_journal"], MEMO)
        self.assertEqual(stored["vat"]["0.0900"], {"revenue_account": OMZET_LAAG})
        self.assertNotIn("extra", stored)
        self.assertEqual(ss.setup_missing(self.config), [])

    def test_receipts_journal_is_required(self) -> None:
        setup = {**_good_setup(), "receipts_journal": ""}
        self.assertIn(
            "Kies het memoriaaldagboek voor ontvangsten op facturen.",
            ss.validate_setup(self.config, setup),
        )

    def test_receipts_journal_must_be_a_memorial(self) -> None:
        setup = {**_good_setup(), "receipts_journal": BANK}
        self.assertIn(
            "Het dagboek voor ontvangsten moet een actief memoriaaldagboek zijn.",
            ss.validate_setup(self.config, setup),
        )

    def test_invalid_setup_saves_nothing(self) -> None:
        setup = {**_good_setup(), "revenue_journal": ""}
        with self.assertRaises(AccountingSyncError):
            ss.save_setup(self.config, setup)
        self.config.refresh_from_db()
        self.assertNotIn(ss.SETUP_KEY, self.config.credentials)

    @patch(
        "orders.services.accounting_delivery_state.journal_locked",
        return_value="MadeFlow heeft al geboekt in een ander dagboek.",
    )
    def test_journal_locked_after_a_delivery(self, _locked: Any) -> None:
        with self.assertRaises(AccountingSyncError):
            ss.save_setup(self.config, _good_setup())


class SetupStateTests(SnelStartSetupBase):
    def test_state_has_the_shape_of_the_card(self) -> None:
        state = ss.setup_state(self.config)
        self.assertEqual(state["division_name"], "Proefadministratie")
        self.assertTrue(state["needs_receipts_journal"])
        self.assertEqual([j["code"] for j in state["receipts_journals"]], [MEMO])
        self.assertTrue(state["cash_in_journal"])
        self.assertEqual([j["code"] for j in state["revenue_journals"]], [KAS])
        laag = next(r for r in state["vat_rows"] if r["rate"] == "0.0900")
        self.assertEqual(laag["vat_code"], "Laag")
        self.assertEqual([a["id"] for a in laag["accounts"]], [OMZET_LAAG])
        # Dagboekrekeningen en non-actieve rekeningen staan niet in de keuzelijsten.
        ids = {a["id"] for a in state["payment_accounts"]}
        self.assertNotIn(KAS_REKENING, ids)
        self.assertNotIn(UIT, ids)


class FetchListsTests(SnelStartSetupBase):
    @patch("orders.services.accounting_snelstart_setup._fetch_list")
    def test_lists_are_cached_in_card_form(self, fetch: Any) -> None:
        fetch.side_effect = [
            [{"id": "d1", "omschrijving": "Kas", "soort": "Kas", "nummer": 1000}],
            [
                {
                    "id": "g1",
                    "nummer": 8010,
                    "omschrijving": "Omzet laag",
                    "grootboekfunctie": "VerkopenOmzetLaag",
                    "btwSoort": ["Laag"],
                    "nonactief": False,
                }
            ],
        ]
        lists = ss.fetch_lists(self.config)
        self.assertEqual(lists["journals"][0]["kind"], "Kas")
        self.assertEqual(lists["accounts"][0]["vat_kinds"], ["Laag"])

    @patch("orders.services.accounting_snelstart_setup._fetch_list", return_value=[])
    def test_empty_answer_keeps_the_cache(self, _fetch: Any) -> None:
        with self.assertRaises(AccountingSyncError):
            ss.fetch_lists(self.config)
        self.assertEqual(self.config.credentials[ss.JOURNALS_KEY], JOURNALS)


class KasladeSetupTests(SnelStartSetupBase):
    """Inrichting per kasla (PLAN_KASLADES COMMIT_5)."""

    MARKT = SetupFacts(lades=(("7", "Markt"),))

    def _setup(self, **kasla: Any) -> dict[str, Any]:
        return {**_good_setup(), **kasla}

    def test_zonder_keuze_niets_nodig(self) -> None:
        self.assertEqual(ss.validate_setup(self.config, _good_setup(), facts=self.MARKT), [])

    def test_eigen_kasdagboek_vraagt_een_tussenrekening(self) -> None:
        setup = self._setup(kasla={"7": "kas-markt"})
        self.config.credentials[ss.JOURNALS_KEY] = [
            *JOURNALS,
            {
                "code": "kas-markt",
                "name": "Kas markt",
                "kind": "Kas",
                "number": 1001,
                "active": True,
            },
        ]
        errors = ss.validate_setup(self.config, setup, facts=self.MARKT)
        self.assertTrue(any("tussenrekening" in e for e in errors))
        setup["kasla_tussen"] = PIN
        self.assertEqual(ss.validate_setup(self.config, setup, facts=self.MARKT), [])

    def test_bankdagboek_is_geen_kas_voor_een_la(self) -> None:
        setup = self._setup(kasla={"7": BANK}, kasla_tussen=PIN)
        errors = ss.validate_setup(self.config, setup, facts=self.MARKT)
        self.assertIn("Het dagboek voor kassalade Markt is geen actief kasdagboek.", errors)

    def test_opslaan_bewaart_alleen_bestaande_lades(self) -> None:
        self.config.credentials[ss.JOURNALS_KEY] = [
            *JOURNALS,
            {
                "code": "kas-markt",
                "name": "Kas markt",
                "kind": "Kas",
                "number": 1001,
                "active": True,
            },
        ]
        setup = self._setup(kasla={"7": "kas-markt", "99": "kas-markt"}, kasla_tussen=PIN)
        with patch.object(ss, "_journal_locked", return_value=""):
            ss.save_setup(self.config, setup, facts=self.MARKT)
        stored = ss.current_setup(self.config)
        self.assertEqual(stored["kasla_journals"], {"7": "kas-markt"})
        self.assertEqual(stored["kasla_tussen"], PIN)
        rows = ss.setup_state(self.config, facts=self.MARKT)["kasla_rows"]
        self.assertEqual(rows, [{"la": "7", "naam": "Markt", "value": "kas-markt"}])
