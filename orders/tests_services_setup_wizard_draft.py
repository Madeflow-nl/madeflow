"""Concept en bevestigen van de boekhoudwizard (PLAN_BOEKHOUDWIZARD, W6)."""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest import mock

from core.exceptions import AccountingSyncError
from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig, AccountingSetupDraft
from orders.services.providers import exact_rights, exact_setup
from orders.services.setup_wizard import registry
from orders.services.setup_wizard.contract import (
    STEP_CONNECT,
    STEP_MONEY,
    STEP_REVENUE_VAT,
    STEP_START_DATE,
    Field,
    Option,
    PlugFacts,
    RightsHelp,
    RightsReport,
    Step,
    Suggestion,
)
from orders.services.setup_wizard.draft import (
    DraftNotFound,
    DraftRefused,
    confirm_draft,
    get_draft,
    save_answers,
)
from orders.services.setup_wizard.registry import UnknownSetupPackage
from orders.tests_exact_fixtures import DIVISION, attach_token_chain, with_setup
from orders.tests_services_setup_wizard_exact import _answers as exact_answers


class FakePlug:
    """Verzonnen pakket: één verplichte rekening; bewaart in de credentials."""

    def __init__(self, fail_on_save: bool = False) -> None:
        self.fail_on_save = fail_on_save

    def steps(self, config: Any, facts: PlugFacts) -> list[Step]:
        return [
            Step(STEP_CONNECT),
            Step(STEP_START_DATE, (Field("books_from", "Startdatum", required=False),)),
            Step(STEP_REVENUE_VAT, (Field("omzet", "Omzet"),)),
            Step(STEP_MONEY, (Field("kas", "Kas", required=False),)),
        ]

    def options(self, config: Any, field: Field) -> list[Option]:
        return []

    def suggest(self, config: Any, field: Field) -> Suggestion | None:
        return None

    def fits(self, config: Any, field: Field, option: Option) -> bool:
        return True

    def current(self, config: Any) -> dict[str, Any]:
        return {}

    def validate(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> list[str]:
        return [] if answers.get("omzet") != "fout" else ["Omzetrekening bestaat niet."]

    def save(self, config: Any, answers: dict[str, Any], facts: PlugFacts) -> None:
        config.credentials = {**(config.credentials or {}), "proef": answers["omzet"]}
        config.save(update_fields=["credentials", "updated_at"])
        if self.fail_on_save:
            raise AccountingSyncError("Pakket weigert")


class DraftBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.plug = FakePlug()
        patcher = mock.patch.dict(registry._PLUGS, {"proefpakket": self.plug})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="proefpakket", is_active=True, credentials={}
        )

    def _reload(self) -> AccountingConfig:
        return AccountingConfig.objects.get(pk=self.config.pk)


class SaveAnswersTests(DraftBase):
    def test_concept_raakt_de_koppeling_niet(self) -> None:
        save_answers(self.tenant, "proefpakket", {"omzet": "8010"}, actor=self.user)
        save_answers(self.tenant, "proefpakket", {"kas": "1290"}, actor=self.user)
        draft = get_draft(self.tenant)
        assert draft is not None
        self.assertEqual(draft.answers, {"omzet": "8010", "kas": "1290"})
        self.assertEqual(draft.updated_by, self.user)
        self.assertEqual(self._reload().credentials, {})

    def test_ander_pakket_begint_leeg(self) -> None:
        save_answers(self.tenant, "proefpakket", {"omzet": "8010"}, actor=self.user)
        with mock.patch.dict(registry._PLUGS, {"ander": FakePlug()}):
            draft = save_answers(self.tenant, "ander", {"kas": "1"}, actor=self.user)
        self.assertEqual((draft.package, draft.answers), ("ander", {"kas": "1"}))
        self.assertEqual(AccountingSetupDraft.objects.for_tenant(self.tenant).count(), 1)

    def test_onbekend_pakket_geen_concept(self) -> None:
        with self.assertRaises(UnknownSetupPackage):
            save_answers(self.tenant, "bestaatniet", {}, actor=self.user)
        self.assertIsNone(get_draft(self.tenant))


class ConfirmTests(DraftBase):
    def test_bevestigen_bewaart_logt_en_ruimt_op(self) -> None:
        save_answers(
            self.tenant,
            "proefpakket",
            {"omzet": "8010", "books_from": "2027-01-01"},
            actor=self.user,
        )
        confirm_draft(self.tenant, actor=self.user)
        config = self._reload()
        self.assertEqual(config.credentials["proef"], "8010")
        self.assertEqual(config.books_from, date(2027, 1, 1))
        self.assertIsNone(get_draft(self.tenant))
        log = ActivityLog.objects.filter(tenant=self.tenant, target_id=config.pk).latest("id")
        self.assertIn("Boekhoudwizard", log.target_label)

    def test_lege_startdatum_blijft_leeg(self) -> None:
        save_answers(self.tenant, "proefpakket", {"omzet": "8010"}, actor=self.user)
        confirm_draft(self.tenant, actor=self.user)
        self.assertIsNone(self._reload().books_from)

    def test_verplichte_stap_leeg_weigert_en_bewaart_niets(self) -> None:
        save_answers(self.tenant, "proefpakket", {"kas": "1290"}, actor=self.user)
        with self.assertRaises(DraftRefused) as ctx:
            confirm_draft(self.tenant, actor=self.user)
        self.assertIn("Vul in: Omzet.", ctx.exception.errors)
        self.assertEqual(self._reload().credentials, {})
        self.assertIsNotNone(get_draft(self.tenant))

    def test_tweede_laag_vangt_wat_de_stekker_afkeurt(self) -> None:
        save_answers(self.tenant, "proefpakket", {"omzet": "fout"}, actor=self.user)
        with self.assertRaises(DraftRefused):
            confirm_draft(self.tenant, actor=self.user)

    def test_fout_tijdens_opslaan_draait_alles_terug(self) -> None:
        self.plug.fail_on_save = True
        save_answers(
            self.tenant,
            "proefpakket",
            {"omzet": "8010", "books_from": "2027-01-01"},
            actor=self.user,
        )
        with self.assertRaises(AccountingSyncError):
            confirm_draft(self.tenant, actor=self.user)
        config = self._reload()
        self.assertEqual((config.credentials, config.books_from), ({}, None))
        self.assertIsNotNone(get_draft(self.tenant))

    def test_ander_pakket_dan_de_koppeling_weigert(self) -> None:
        with mock.patch.dict(registry._PLUGS, {"ander": FakePlug()}):
            save_answers(self.tenant, "ander", {"omzet": "8010"}, actor=self.user)
            with self.assertRaises(DraftRefused):
                confirm_draft(self.tenant, actor=self.user)

    def test_ongeldige_startdatum_weigert(self) -> None:
        save_answers(
            self.tenant, "proefpakket", {"omzet": "8010", "books_from": "morgen"}, actor=self.user
        )
        with self.assertRaises(DraftRefused):
            confirm_draft(self.tenant, actor=self.user)

    def test_tenant_isolatie_concept_van_a_niet_te_bevestigen_als_b(self) -> None:
        save_answers(self.tenant, "proefpakket", {"omzet": "8010"}, actor=self.user)
        AccountingConfig.objects.create(
            tenant=self.other_tenant, provider="proefpakket", credentials={}
        )
        self.assertIsNone(get_draft(self.other_tenant))
        with self.assertRaises(DraftNotFound):
            confirm_draft(self.other_tenant, actor=self.other_user)
        self.assertIsNotNone(get_draft(self.tenant))


class ConfirmExactTests(TwoTenantTestCase):
    def test_exact_door_de_wizard_bewaart_de_inrichting(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": DIVISION}
        )
        attach_token_chain(config)
        with_setup(config)
        exact_rights._store(config, RightsReport("x"))
        creds = config.credentials
        creds[exact_setup.SETUP_KEY] = {}
        config.save(update_fields=["credentials"])
        save_answers(
            self.tenant, "exact", exact_answers() | {"books_from": "2026-01-01"}, actor=self.user
        )
        confirm_draft(self.tenant, actor=self.user)
        config.refresh_from_db()
        self.assertEqual(config.credentials[exact_setup.SETUP_KEY]["sales_journal"], "70")

    def test_wat_af_is_via_de_koppeling_hoeft_niet_in_het_concept(self) -> None:
        """Tripwire 7b: administratie en startdatum staan op de koppeling, niet in het concept."""
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={"division": DIVISION},
            books_from=date(2026, 1, 1),
        )
        attach_token_chain(config)
        with_setup(config)
        exact_rights._store(config, RightsReport("x"))
        answers = {k: v for k, v in exact_answers().items() if k != "division"}
        save_answers(self.tenant, "exact", answers, actor=self.user)
        confirm_draft(self.tenant, actor=self.user)
        self.assertFalse(AccountingSetupDraft.objects.exists())


class RightsFakePlug(FakePlug):
    """Verzonnen pakket dat rechten kan controleren; ``report`` is de laatste uitkomst."""

    report: RightsReport | None = None
    fresh: RightsReport = RightsReport("nu")
    asked = 0

    def check_rights(self, config: Any) -> RightsReport:
        self.asked += 1
        return self.fresh

    def rights(self, config: Any) -> RightsReport | None:
        return self.report

    def rights_help(self, report: RightsReport) -> RightsHelp:
        return RightsHelp(consequences=(), steps=())


class ConfirmRightsTests(TwoTenantTestCase):
    """Een ontbrekend recht houdt het starten tegen, een storing niet (keuze eigenaar 3 dec)."""

    def setUp(self) -> None:
        super().setUp()
        self.plug = RightsFakePlug()
        patcher = mock.patch.dict(registry._PLUGS, {"proefpakket": self.plug})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="proefpakket", is_active=True, credentials={}
        )
        save_answers(self.tenant, "proefpakket", {"omzet": "8000"}, actor=self.user)

    def test_ontbrekend_recht_weigert_en_bewaart_niets(self) -> None:
        self.plug.report = RightsReport(checked_on="x", missing=("Boeken",))
        with self.assertRaises(DraftRefused) as raised:
            confirm_draft(self.tenant, actor=self.user)
        self.assertIn("Boeken", raised.exception.errors[0])
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials, {})
        self.assertIsNotNone(get_draft(self.tenant))

    def test_in_orde_of_onleesbaar_mag_starten_zonder_te_vragen(self) -> None:
        for report in (RightsReport("x"), RightsReport("x", error="storing")):
            with self.subTest(report=report):
                save_answers(self.tenant, "proefpakket", {"omzet": "8000"}, actor=self.user)
                self.plug.report = report
                confirm_draft(self.tenant, actor=self.user)
                self.assertIsNone(get_draft(self.tenant))
        self.assertEqual(self.plug.asked, 0)

    def test_zonder_geldige_controle_eerst_nu_controleren(self) -> None:
        """Nooit of tegen een oude rechtenlijst gecontroleerd (koude blik 7 dec 2026)."""
        self.plug.report = None
        self.plug.fresh = RightsReport("nu", missing=("Kasboekingen invoeren",))
        with self.assertRaises(DraftRefused) as raised:
            confirm_draft(self.tenant, actor=self.user)
        self.assertIn("Kasboekingen invoeren", raised.exception.errors[0])
        self.assertEqual(self.plug.asked, 1)
        self.plug.fresh = RightsReport("nu", error="storing")
        confirm_draft(self.tenant, actor=self.user)
        self.assertIsNone(get_draft(self.tenant))
