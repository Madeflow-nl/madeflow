"""Rechtencontrole van de Exact-gebruiker bij het koppelen (PLAN_BOEKHOUDWIZARD, W2b)."""

from __future__ import annotations

from typing import Any
from unittest import mock

from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig
from orders.services.providers import exact_rights
from orders.services.providers.exact_client import ExactNoAnswer, ExactRejected
from orders.services.providers.exact_scopes import CALLS
from orders.services.setup_wizard import registry
from orders.services.setup_wizard.contract import RightsPlug, RightsReport
from orders.tests_exact_fixtures import DIVISION, attach_token_chain

_GET = "orders.services.providers.exact_rights.client.get_body"


def _answers(denied: set[tuple[str, str]], shape: str = "plain") -> Any:
    """Nagespeeld antwoord per aanroep: alles mag, behalve ``denied``."""

    def answer(_config: Any, path: str) -> Any:
        allowed = not any(f"endpoint='{r}'&action='{m}'" in path for r, m in denied)
        if shape == "results":
            return {"d": {"results": [{"UserHasRights": allowed}]}}
        return {"d": {"UserHasRights": allowed}}

    return answer


class ExactRightsTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="exact", is_active=True, credentials={"division": DIVISION}
        )
        attach_token_chain(self.config)

    def test_elke_aanroep_uit_de_rechtentabel_heeft_een_zin_voor_de_bakker(self) -> None:
        self.assertEqual(set(exact_rights.checks()) - set(exact_rights.LABELS), set())
        self.assertEqual(set(exact_rights.LABELS) - set(exact_rights.checks()), set())
        self.assertIn(exact_rights.USER_HAS_RIGHTS, CALLS)

    def test_alles_toegestaan_is_in_orde_en_bewaard(self) -> None:
        with mock.patch(_GET, side_effect=_answers(set())) as get:
            report = exact_rights.check_rights(self.config)
        self.assertTrue(report.ok)
        self.assertEqual(get.call_count, len(exact_rights.checks()))
        self.config.refresh_from_db()
        self.assertEqual(exact_rights.stored_rights(self.config), report)

    def test_ontbrekende_rechten_in_gewone_taal_zonder_dubbelen(self) -> None:
        denied = {
            ("financialtransaction/CashEntries", "POST"),
            ("documents/Documents", "POST"),
            ("documents/DocumentAttachments", "POST"),
        }
        with mock.patch(_GET, side_effect=_answers(denied, shape="results")):
            report = exact_rights.check_rights(self.config)
        self.assertFalse(report.ok)
        self.assertEqual(
            sorted(report.missing),
            ["Documenten toevoegen", "Kasboekingen invoeren"],
        )

    def test_madeflow_maakt_geen_dagboek_meer_aan(self) -> None:
        """Sinds PLAN_EXACT_KASBOEK: geen POST op dagboeken, dus geen stamgegevens beheren."""
        self.assertNotIn(("financial/Journals", "POST"), exact_rights.checks())
        self.assertNotIn("Dagboeken aanmaken", exact_rights.LABELS.values())
        self.assertFalse(
            any("stamgegevens beheren" in r for r in exact_rights.LOGIN_HELP.requirements)
        )

    def test_uitleg_begint_bij_een_volledige_gebruiker(self) -> None:
        report = RightsReport(checked_on="x", missing=("Kasboekingen invoeren",))
        self.assertIn("volledige gebruiker", exact_rights.rights_help(report).steps[0])

    def test_memoriaal_is_niet_meer_nodig(self) -> None:
        """Sinds PLAN_EXACT_KASBOEK boekt MadeFlow niets meer in een memoriaal."""
        self.assertFalse(any("Memoriaal" in r for r in exact_rights.LOGIN_HELP.requirements))
        self.assertFalse(any("Memoriaal" in label for label in exact_rights.LABELS.values()))

    def test_uitleg_kasboek_noemt_gevolg_en_het_echte_vinkje(self) -> None:
        """Proef 7 dec 2026 (Proefadministratie): zonder dit vinkje geeft Exact 403 op een kasboeking."""
        report = RightsReport(checked_on="x", missing=("Kasboekingen invoeren",))
        uitleg = exact_rights.rights_help(report)
        self.assertEqual(
            uitleg.consequences,
            ("Zonder dit recht komt je kassadag niet in het kasboek in Exact.",),
        )
        self.assertIn(
            'Zet op het tabblad Financieel in elk geval "Kasboekingen invoeren, bewerken en '
            'verwijderen" aan.',
            uitleg.steps,
        )

    def test_inloghulp_noemt_het_kasboekvinkje(self) -> None:
        self.assertTrue(
            any("Kasboekingen invoeren" in r for r in exact_rights.LOGIN_HELP.requirements)
        )

    def test_uitleg_noemt_tabblad_en_rol_zonder_dubbelen(self) -> None:
        """Rollen volgens Exact-support (05753331, 3 dec 2026)."""
        missing = ("Boekjaren bekijken", "Documenten toevoegen", "Documenten verwijderen")
        steps = exact_rights.rights_help(RightsReport(checked_on="x", missing=missing)).steps
        self.assertEqual(sum("Documenten aanmaken, bijwerken" in s for s in steps), 1)
        self.assertIn(
            'Zet op het tabblad Financieel in elk geval "Financiële stamgegevens bekijken" aan.',
            steps,
        )

    def test_elke_rol_hoort_bij_een_recht_dat_de_controle_kent(self) -> None:
        self.assertEqual(set(exact_rights._ROLES) - set(exact_rights.LABELS.values()), set())

    def test_uitleg_bij_een_recht_zonder_bekende_rol_noemt_geen_vinkje(self) -> None:
        report = RightsReport(checked_on="x", missing=("Btw-codes bekijken",))
        uitleg = exact_rights.rights_help(report)
        self.assertEqual(len(uitleg.consequences), 1)
        self.assertNotIn("tabblad Financieel", " ".join(uitleg.steps))

    def test_vraagt_per_resource_en_methode(self) -> None:
        with mock.patch(_GET, return_value={"d": True}) as get:
            self.assertTrue(exact_rights.has_right(self.config, "financial/Journals", "POST"))
        get.assert_called_once_with(
            self.config, "users/UserHasRights?endpoint='financial/Journals'&action='POST'"
        )

    def test_onleesbaar_antwoord_is_nooit_in_orde(self) -> None:
        bodies: list[Any] = [{"d": "true"}, {"d": {}}, {"d": {"A": True, "B": True}}, None, []]
        for body in bodies:
            with self.subTest(body=body), mock.patch(_GET, return_value=body):
                report = exact_rights.check_rights(self.config)
                self.assertFalse(report.ok)
                self.assertEqual(report.error, exact_rights.UNREADABLE)

    def test_weigering_of_storing_van_exact_is_nooit_in_orde(self) -> None:
        for exc in (ExactRejected("HTTP 403", status_code=403), ExactNoAnswer("time-out")):
            with self.subTest(exc=exc), mock.patch(_GET, side_effect=exc):
                report = exact_rights.check_rights(self.config)
                self.assertFalse(report.ok)
                self.assertTrue(report.error)

    def test_bewaren_laat_intussen_gewijzigde_gegevens_staan(self) -> None:
        AccountingConfig.objects.filter(pk=self.config.pk).update(
            credentials={"division": DIVISION, "exact_setup": {"x": 1}}
        )
        with mock.patch(_GET, side_effect=_answers(set())):
            exact_rights.check_rights(self.config)
        stored = AccountingConfig.objects.get(pk=self.config.pk).credentials
        self.assertEqual(stored["exact_setup"], {"x": 1})
        self.assertIn(exact_rights.RIGHTS_KEY, stored)

    def test_alleen_de_eigen_koppeling(self) -> None:
        other = AccountingConfig.objects.create(
            tenant=self.other_tenant, provider="exact", is_active=True, credentials={}
        )
        with mock.patch(_GET, side_effect=_answers(set())):
            exact_rights.check_rights(self.config)
        other.refresh_from_db()
        self.assertIsNone(exact_rights.stored_rights(other))

    def test_nog_niet_gecontroleerd(self) -> None:
        self.assertIsNone(exact_rights.stored_rights(self.config))

    def test_alleen_exact_kan_rechten_controleren(self) -> None:
        self.assertIsInstance(registry.plug_for("exact"), RightsPlug)
        self.assertNotIsInstance(registry.plug_for("snelstart"), RightsPlug)
        self.assertNotIsInstance(registry.plug_for("moneybird"), RightsPlug)


class StaleRightsTests(TwoTenantTestCase):
    """Een controle tegen een oudere rechtenlijst telt niet (koude blik 7 dec 2026)."""

    def test_uitkomst_van_voor_de_kasboekrechten_is_niet_gecontroleerd(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={
                "division": DIVISION,
                exact_rights.RIGHTS_KEY: {"checked_on": "04-12-2026", "missing": [], "error": ""},
            },
        )
        self.assertIsNone(exact_rights.stored_rights(config))
        with mock.patch(_GET, side_effect=_answers(set())):
            exact_rights.check_rights(config)
        config.refresh_from_db()
        report = exact_rights.stored_rights(config)
        assert report is not None
        self.assertTrue(report.ok)
