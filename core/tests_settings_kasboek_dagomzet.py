"""Boekhouding-tab: kasboek voor de dagomzet en omzetrekening per btw-tarief (COMMIT_8).

ADR-0014: vanaf 1 okt 2026 gaat de dagomzet als externe factuur naar Moneybird. Contant en
pin komen op een gekozen kasboek; de omzet kan per btw-tarief op een rekening. De oude
rij "Kasboek" (memoriaal) verdwijnt bij Moneybird, niet bij Exact.
"""

from __future__ import annotations

from django.urls import reverse

from core.test_base import MadeFlowTestCase
from orders.models import AccountingConfig
from orders.services.accounting_ledger_options import SYSTEM_LEDGER_KEY_SET, system_ledger_rows

_ACCOUNTS = [
    {"id": "kas-1", "name": "Bakkerijwinkel", "type": "CashBookAccount", "identifier": ""},
    {"id": "bank-1", "name": "", "type": "BankAccount", "identifier": "NL02ABNA0123456789"},
]


class SystemLedgerRowsRevenueTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", credentials={}
        )

    def test_moneybird_omzet_bovenaan_en_geen_oud_kasboek(self) -> None:
        keys = [r["key"] for r in system_ledger_rows(self.config, provider="moneybird")]
        self.assertEqual(keys, ["omzet_9", "omzet_21", "omzet_0", "1300", "1600", "0000"])

    def test_exact_houdt_kasboek_en_krijgt_geen_omzetrijen(self) -> None:
        keys = [r["key"] for r in system_ledger_rows(self.config, provider="exact")]
        self.assertEqual(keys, ["1300", "1600", "kas", "0000"])

    def test_omzetsleutels_in_de_save_allowlist(self) -> None:
        self.assertTrue({"omzet_9", "omzet_21", "omzet_0", "kas"} <= SYSTEM_LEDGER_KEY_SET)


class BoekhoudingTabCashCardTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "financial_accounts": _ACCOUNTS,
                "ledger_accounts_mapping": {"kas": "oud-kas"},
            },
        )

    def test_kaart_zichtbaar_bij_moneybird(self) -> None:
        response = self.client.get(self.url)
        # Sinds 10c3 (2 dec 2026) staat deze keuze in de wizard; de tab verwijst ernaar.
        self.assertContains(response, 'data-testid="naar-wizard"')
        self.assertNotContains(response, "Contante en pin-omzet boeken op")

    def test_kaart_verborgen_zonder_actieve_koppeling(self) -> None:
        self.config.is_active = False
        self.config.save(update_fields=["is_active"])
        self.assertNotContains(self.client.get(self.url), "Kasboek voor de dagomzet")

    def test_oude_velden_slaan_niets_meer_op(self) -> None:
        """10c4b (2 dec 2026): kasboek en kasboek per kassalade kiest de eigenaar in de wizard."""
        self.client.post(self.url, {"cash_financial_account_id": "kas-1", "kasla_cash_1": "kas-1"})
        self.config.refresh_from_db()
        self.assertNotIn("cash_financial_account_id", self.config.credentials)
        self.assertNotIn("kasla_financial_accounts", self.config.credentials)

    def test_bitcoin_post_laat_kasboek_staan(self) -> None:
        self.config.credentials["cash_financial_account_id"] = "kas-1"
        self.config.save(update_fields=["credentials"])
        self.client.post(self.url, {"accounting_export_format": "snelstart"})
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["cash_financial_account_id"], "kas-1")

    def test_andere_tenant_ziet_de_kaart_niet(self) -> None:
        from core.models import Tenant

        other = Tenant.objects.create(name="Ander", slug="ander-kas")
        AccountingConfig.objects.create(
            tenant=other,
            provider="moneybird",
            is_active=True,
            credentials={"cash_financial_account_id": "x"},
        )
        self.assertNotContains(self.client.get(self.url), 'value="x"')


class BoekhoudingTabKasladeTests(BoekhoudingTabCashCardTests):
    """Per kasla een eigen kasboek bij Moneybird (PLAN_KASLADES COMMIT_5)."""

    def setUp(self) -> None:
        super().setUp()
        from kassa.models import Kaslade

        self.markt = Kaslade.objects.create(tenant=self.tenant, naam="Markt")

    def test_zonder_lades_geen_rij(self) -> None:
        self.markt.delete()
        self.assertNotContains(self.client.get(self.url), "Contant uit kassalade")
