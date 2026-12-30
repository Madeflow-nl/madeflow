"""Tests voor de provider-brede grootboek-mapping-editor (COMMIT_3).

Dekt de ``ledger_options``/``ledger_mapping_rows``-helper, de fail-closed
save-view (``accounting_save_ledger_mapping``), tenant-isolatie en de
editor-render op het Boekhouding-tab.
"""

from __future__ import annotations

import json
from typing import Any

from django.urls import reverse

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import AccountingConfig
from orders.services.accounting_ledger_options import (
    BITCOIN_LEDGER_KEY,
    SYSTEM_LEDGER_KEYS,
    ledger_mapping_rows,
    ledger_options,
    system_ledger_rows,
)
from orders.services.providers.moneybird import _debet_account_for_method as _mb_debet_account
from products.models import ProductCategory


class LedgerOptionsHelperTests(MadeFlowTestCase):
    def test_moneybird_options(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [
                    {"id": "mb1", "account_id": "8400", "name": "Omzet brood"},
                    {"id": "mb2", "account_id": "8401", "name": "Omzet banket"},
                ]
            },
        )
        opts = ledger_options(config)
        self.assertEqual(opts[0], {"id": "mb1", "label": "8400 - Omzet brood"})
        self.assertEqual(opts[1], {"id": "mb2", "label": "8401 - Omzet banket"})

    def test_exact_options(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="exact",
            is_active=True,
            credentials={
                "ledger_accounts": [
                    {"id": "ex1", "code": "8000", "name": "Omzet algemeen"},
                ]
            },
        )
        opts = ledger_options(config)
        self.assertEqual(opts, [{"id": "ex1", "label": "8000 - Omzet algemeen"}])

    def test_snelstart_options_uses_other_cache_key(self) -> None:
        # SnelStart gebruikt ledger_accounts_cache (niet ledger_accounts) + nummer/omschrijving.
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "ledger_accounts_cache": [
                    {"id": "ss1", "nummer": "8400", "omschrijving": "Omzet brood"},
                ]
            },
        )
        opts = ledger_options(config)
        self.assertEqual(opts, [{"id": "ss1", "label": "8400 - Omzet brood"}])

    def test_empty_cache_returns_empty_list(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        self.assertEqual(ledger_options(config), [])

    def test_item_without_id_skipped(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"ledger_accounts": [{"account_id": "8400", "name": "Geen id"}]},
        )
        self.assertEqual(ledger_options(config), [])

    def test_mapping_rows_distinct_per_ledger_category(self) -> None:
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        ProductCategory.objects.create(
            tenant=self.tenant, name="Stokbrood", slug="stokbrood", ledger_category="8400"
        )
        ProductCategory.objects.create(
            tenant=self.tenant, name="Geen rubriek", slug="geen", ledger_category=""
        )
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"ledger_accounts_mapping": {"8400": "mb1"}},
        )
        rows = ledger_mapping_rows(config, self.tenant)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["code"], "8400")
        self.assertIn("Brood", rows[0]["names"])
        self.assertIn("Stokbrood", rows[0]["names"])
        self.assertEqual(rows[0]["current_id"], "mb1")


class SaveLedgerMappingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("orders:accounting_save_ledger_mapping")
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [{"id": "mb1", "account_id": "8400", "name": "Omzet brood"}]
            },
        )

    def _post(self, payload: dict[str, str]) -> Any:
        return self.client.post(self.url, data=json.dumps(payload), content_type="application/json")

    def test_happy_path_saves_mapping(self) -> None:
        resp = self._post({"8400": "mb1"})
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts_mapping"], {"8400": "mb1"})

    def test_empty_value_skipped_not_saved(self) -> None:
        resp = self._post({"8400": ""})
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts_mapping"], {})

    def test_unknown_category_rejected(self) -> None:
        resp = self._post({"9999": "mb1"})
        self.assertEqual(resp.status_code, 400)
        self.config.refresh_from_db()
        self.assertNotIn("ledger_accounts_mapping", self.config.credentials)

    def test_value_not_in_cache_rejected(self) -> None:
        resp = self._post({"8400": "evil_id"})
        self.assertEqual(resp.status_code, 400)
        self.config.refresh_from_db()
        self.assertNotIn("ledger_accounts_mapping", self.config.credentials)

    def test_one_bad_value_blocks_whole_save(self) -> None:
        # Fail-closed: een geldige + een ongeldige -> niets opgeslagen.
        ProductCategory.objects.create(
            tenant=self.tenant, name="Banket", slug="banket", ledger_category="8401"
        )
        resp = self._post({"8400": "mb1", "8401": "evil_id"})
        self.assertEqual(resp.status_code, 400)
        self.config.refresh_from_db()
        self.assertNotIn("ledger_accounts_mapping", self.config.credentials)

    def test_save_rejected_when_cache_empty(self) -> None:
        # Provider zonder grootboek-cache: ledger_options is leeg, dus elke value
        # wordt geweigerd (fail-closed), ook al is de rubriek geldig.
        self.config.credentials = {}  # geen ledger_accounts meer
        self.config.save(update_fields=["credentials"])
        resp = self._post({"8400": "mb1"})
        self.assertEqual(resp.status_code, 400)
        self.config.refresh_from_db()
        self.assertNotIn("ledger_accounts_mapping", self.config.credentials)

    def test_save_rejects_stale_id_after_provider_switch(self) -> None:
        # Na een provider-wissel/cache-refresh bestaat een eerder geldig id niet meer:
        # de save weigert dat id (het zit niet meer in ledger_options).
        self.config.credentials = {
            "ledger_accounts": [{"id": "mb2", "account_id": "8400", "name": "Nieuw grootboek"}]
        }
        self.config.save(update_fields=["credentials"])
        resp = self._post({"8400": "mb1"})  # mb1 is verdwenen uit de cache
        self.assertEqual(resp.status_code, 400)
        self.config.refresh_from_db()
        self.assertNotIn("ledger_accounts_mapping", self.config.credentials)

    def test_system_key_saved_with_valid_value(self) -> None:
        # 1300 is een vaste systeemsleutel: was eerst 400 "Onbekende rubriek",
        # nu via de allowlist opgeslagen.
        resp = self._post({"1300": "mb1"})
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts_mapping"], {"1300": "mb1"})

    def test_unknown_system_key_rejected(self) -> None:
        resp = self._post({"9999": "mb1"})
        self.assertEqual(resp.status_code, 400)
        self.config.refresh_from_db()
        self.assertNotIn("ledger_accounts_mapping", self.config.credentials)

    def test_system_value_not_in_cache_rejected(self) -> None:
        resp = self._post({"1300": "evil_id"})
        self.assertEqual(resp.status_code, 400)
        self.config.refresh_from_db()
        self.assertNotIn("ledger_accounts_mapping", self.config.credentials)

    def test_empty_system_value_skipped(self) -> None:
        resp = self._post({"1300": ""})
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["ledger_accounts_mapping"], {})

    def test_mixed_category_and_system_both_saved(self) -> None:
        resp = self._post({"8400": "mb1", "1300": "mb1"})
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertEqual(
            self.config.credentials["ledger_accounts_mapping"],
            {"8400": "mb1", "1300": "mb1"},
        )

    def test_existing_system_key_survives_category_only_post(self) -> None:
        # Merge-guard regressie: een al opgeslagen systeemsleutel mag niet
        # verdwijnen als de POST alleen een rubriek bevat.
        self.config.credentials["ledger_accounts_mapping"] = {"1300": "oud-id"}
        self.config.save(update_fields=["credentials"])
        resp = self._post({"8400": "mb1"})
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertEqual(
            self.config.credentials["ledger_accounts_mapping"],
            {"1300": "oud-id", "8400": "mb1"},
        )

    def test_onverstuurde_sleutels_blijven_staan(self) -> None:
        """10c3 (2 dec 2026): de tab stuurt alleen 1600 en bitcoin mee; wat de wizard koos
        (rubrieken, omzet per tarief, 1300) mag dan niet verdwijnen."""
        self.config.credentials["ledger_accounts_mapping"] = {
            "8400": "mb1",
            "omzet_9": "mb1",
            "1300": "mb1",
        }
        self.config.save(update_fields=["credentials"])
        resp = self._post({"1600": "mb1"})
        self.assertEqual(resp.status_code, 200)
        self.config.refresh_from_db()
        self.assertEqual(
            self.config.credentials["ledger_accounts_mapping"],
            {"8400": "mb1", "omzet_9": "mb1", "1300": "mb1", "1600": "mb1"},
        )


class SaveLedgerMappingIsolationTests(TwoTenantTestCase):
    def test_tenant_a_cannot_use_tenant_b_ledger_id(self) -> None:
        url = reverse("orders:accounting_save_ledger_mapping")
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        # Tenant A's cache kent alleen 'a1'. 'b1' hoort bij tenant B.
        config_a = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [{"id": "a1", "account_id": "8400", "name": "A brood"}]
            },
        )
        AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [{"id": "b1", "account_id": "8400", "name": "B brood"}]
            },
        )
        resp = self.client.post(
            url, data=json.dumps({"8400": "b1"}), content_type="application/json"
        )
        self.assertEqual(resp.status_code, 400)
        config_a.refresh_from_db()
        self.assertNotIn("ledger_accounts_mapping", config_a.credentials)

    def test_tenant_a_cannot_use_tenant_b_ledger_id_as_system_value(self) -> None:
        url = reverse("orders:accounting_save_ledger_mapping")
        # Tenant A's cache kent alleen 'a1'; 'b1' hoort bij tenant B. A probeert
        # b1 als systeemwaarde (1300) op te slaan -> geweigerd.
        config_a = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [{"id": "a1", "account_id": "8400", "name": "A brood"}]
            },
        )
        AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [{"id": "b1", "account_id": "8400", "name": "B brood"}]
            },
        )
        resp = self.client.post(
            url, data=json.dumps({"1300": "b1"}), content_type="application/json"
        )
        self.assertEqual(resp.status_code, 400)
        config_a.refresh_from_db()
        self.assertNotIn("ledger_accounts_mapping", config_a.credentials)


class SystemLedgerRowsHelperTests(MadeFlowTestCase):
    def test_rows_from_shared_constant(self) -> None:
        """Zonder bitcoin-bakker: alle gedeelde entries behalve de bitcoin-rij."""
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        verwacht = [e for e in SYSTEM_LEDGER_KEYS if e["key"] != BITCOIN_LEDGER_KEY]
        rows = system_ledger_rows(config)
        self.assertEqual([r["key"] for r in rows], [e["key"] for e in verwacht])
        self.assertEqual([r["label"] for r in rows], [e["label"] for e in verwacht])
        self.assertEqual([r["hint"] for r in rows], [e["hint"] for e in verwacht])

    # De bitcoin-gating van system_ledger_rows staat in tests_services_ledger_options.py
    # (service-laag), niet hier: dit bestand dekt de editor en de save-view.

    def test_current_id_filled_and_empty(self) -> None:
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"ledger_accounts_mapping": {"1300": "mb1"}},
        )
        rows = {r["key"]: r["current_id"] for r in system_ledger_rows(config)}
        self.assertEqual(rows["1300"], "mb1")  # gevuld
        self.assertEqual(rows["1600"], "")  # niet gekozen -> leeg
        self.assertEqual(rows["kas"], "")


class LedgerEditorRenderTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])

    def test_editor_renders_row_prefilled(self) -> None:
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [{"id": "mb1", "account_id": "8400", "name": "Omzet brood"}],
                "ledger_accounts_mapping": {"8400": "mb1"},
            },
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # Sinds 10c3b (2 dec 2026) kiest de eigenaar de rubrieken in de wizard.
        self.assertContains(response, "Lijsten en oude boekingen")
        self.assertNotContains(response, 'data-ledger-category="8400"')

    def test_empty_cache_message(self) -> None:
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        response = self.client.get(self.url)
        self.assertContains(response, "Geen grootboeken opgehaald")

    def test_no_editor_when_not_connected(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=False, credentials={}
        )
        response = self.client.get(self.url)
        self.assertNotContains(response, "Grootboek-koppeling per rubriek")

    def test_system_rows_render_prefilled_for_moneybird(self) -> None:
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [{"id": "mb1", "account_id": "8400", "name": "Omzet brood"}],
                "ledger_accounts_mapping": {"1300": "mb1"},
            },
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # Sinds 10c3b (2 dec 2026) alleen de rekeningen van het oude memoriaal.
        self.assertContains(response, 'data-ledger-system="1600"')
        self.assertNotContains(response, 'data-ledger-system="1300"')
        self.assertNotContains(response, 'data-ledger-system="omzet_9"')

    def test_system_rows_absent_for_snelstart(self) -> None:
        # Borgt keuze A2 permanent: SnelStart leest 1300/1600/kas niet, dus geen
        # dode systeem-dropdowns. Sinds PLAN_SNELSTART_LIJST toont SnelStart de inrichtkaart
        # (zoals Exact) in plaats van de rubriek-editor.
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="snelstart",
            is_active=True,
            credentials={
                "ledger_accounts_cache": [
                    {"id": "ss1", "nummer": "8400", "omschrijving": "Omzet brood"}
                ],
                "ledger_accounts_mapping": {"8400": "ss1"},
            },
        )
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        # De inrichtkaart rendert (sinds 10c2 de stand met de knop naar de wizard).
        self.assertContains(response, 'data-testid="naar-wizard"')
        # Specifiek op de gerenderde subsectie (de Alpine-save-JS noemt de term ook
        # in een comment/selector, die staat los van de daadwerkelijke rijen).
        self.assertNotContains(response, 'id="ledger_sys_1300"')
        self.assertNotContains(response, 'data-ledger-system="1300"')
        self.assertNotContains(response, "Waar zet je je online-omzet")

    def test_system_rows_absent_when_not_connected(self) -> None:
        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=False, credentials={}
        )
        response = self.client.get(self.url)
        # Hele card (incl. Alpine-script) rendert niet zonder actieve koppeling.
        self.assertNotContains(response, "Vaste systeemrekeningen")
        self.assertNotContains(response, 'id="ledger_sys_1300"')

    def test_system_select_value_saved_via_view(self) -> None:
        # Integratie: de waarde die de systeem-select levert, gaat via de
        # gezamenlijke save-view naar de mapping (knop stuurt systeemrijen mee).
        ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood", ledger_category="8400"
        )
        config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "ledger_accounts": [{"id": "mb1", "account_id": "8400", "name": "Omzet brood"}]
            },
        )
        save_url = reverse("orders:accounting_save_ledger_mapping")
        resp = self.client.post(
            save_url,
            data=json.dumps({"8400": "mb1", "1300": "mb1"}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        config.refresh_from_db()
        self.assertEqual(
            config.credentials["ledger_accounts_mapping"], {"8400": "mb1", "1300": "mb1"}
        )


class BitcoinDebetAccountTests(MadeFlowTestCase):
    """De dagomzet-tegenrekening per betaalmethode, voor beide providers.

    De kern: bitcoin mag NOOIT stil op 1300 landen. Daar hoort een
    Mollie-uitbetaling tegenover te staan die op de bank binnenkomt, en die komt
    bij bitcoin nooit -> de tussenrekening zou eindeloos oplopen met bedragen die
    niet af te letteren zijn.
    """

    MAPPING = {"1300": "mollie-rek", "kas": "kas-rek", BITCOIN_LEDGER_KEY: "btc-rek"}

    def test_moneybird_bitcoin_krijgt_eigen_rekening(self) -> None:
        self.assertEqual(_mb_debet_account("bitcoin", self.MAPPING), "btc-rek")

    def test_balie_naar_kas_rest_naar_de_tussenrekening(self) -> None:
        """Aan de balie voldaan hoort in de kas; al het andere op 1300.

        Tot 7 sep 2026 stond het omgekeerd: ``cod`` ging naar de kas en ``pin``
        naar 1300. ``cod`` is echter een besteloptie ("afrekenen bij afhalen"),
        geen betaalinstrument - zulke orders blijken in de praktijk alsnog via
        een betaallink voldaan. Zie tests_daily_revenue_betaalmethode.py.
        """
        for debet in (_mb_debet_account,):
            self.assertEqual(debet("contant", self.MAPPING), "kas-rek")
            self.assertEqual(debet("pin", self.MAPPING), "kas-rek")
            self.assertEqual(debet("mollie", self.MAPPING), "mollie-rek")
            self.assertEqual(debet("cod", self.MAPPING), "mollie-rek")

    def test_bitcoin_valt_niet_terug_op_1300(self) -> None:
        """Zonder bitcoin-mapping: leeg (caller faalt fail-closed), NIET 1300.

        Dit is de hele bug. Een terugval op 1300 zou de fout stil maken.
        """
        zonder_btc = {"1300": "mollie-rek", "kas": "kas-rek"}
        for debet in (_mb_debet_account,):
            self.assertEqual(debet("bitcoin", zonder_btc), "")
            # ... terwijl een andere methode wel gewoon 1300 pakt.
            self.assertEqual(debet("mollie", zonder_btc), "mollie-rek")
