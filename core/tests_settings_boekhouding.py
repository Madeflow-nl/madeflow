"""Tests voor het Boekhouding-instellingen-tab.

COMMIT_1 leverde de lege shell. COMMIT_2 verhuisde de boekhoud-kaarten
(Boekhoudpakket / Boekhoudexport / Boekhoudkoppeling) hierheen vanuit de
Facturatie-tab + verplaatste ``accounting_export_format`` naar ``BoekhoudingForm``.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from core.views_settings_base import SettingsTabView


class SettingsBoekhoudingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})

    def test_get_renders_moved_cards_for_owner(self) -> None:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Boekhoudpakket")
        self.assertContains(response, "Boekhoudexport")
        self.assertContains(response, "accounting_export_format")

    def test_koppeling_card_shown_when_accounting_enabled(self) -> None:
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        response = self.client.get(self.url)
        self.assertContains(response, "Boekhoudkoppeling")

    def test_test_verbinding_leest_het_adres_van_de_kaart(self) -> None:
        """De knop zit in de kaart: ``$el`` is de knop zelf, het adres staat op ``$root``.

        Met ``$el`` was het adres leeg en gaf "Test verbinding" altijd "Test mislukt", voor elk
        pakket (gevonden 1 dec 2026 bij de proef met de Exact-productieapp).
        """
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        body = self.client.get(self.url).content.decode()
        self.assertIn('data-test-url="/orders/settings/api/accounting/test/"', body)
        self.assertIn("self.$root.dataset.testUrl", body)
        self.assertNotIn("$el.dataset.testUrl", body)

    def test_koppeling_card_hidden_when_accounting_disabled(self) -> None:
        # Default accounting_enabled=False -> de API-koppelkaart is verborgen.
        response = self.client.get(self.url)
        self.assertNotContains(response, "Boekhoudkoppeling")

    def test_gekoppeld_zonder_schakelaar_toont_toch_ontkoppelen(self) -> None:
        """Anders zit de eigenaar vast: de wizard verwijst hierheen om te ontkoppelen (3 dec)."""
        from orders.models import AccountingConfig

        AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, credentials={}
        )
        response = self.client.get(self.url)
        self.assertContains(response, "Boekhoudkoppeling")
        self.assertContains(response, 'data-testid="ontkoppel-bevestiging"')

    def test_failed_count_includes_failed_permanent(self) -> None:
        # De teller telt zowel `failed` als `failed_permanent`, gelijk aan het
        # belletje en de doorklik-filter (geen uiteenlopende getallen).
        from datetime import date, timedelta
        from decimal import Decimal

        from orders.models import Invoice

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        today = date.today()
        for number, status in [
            ("F-2026-0001", "failed"),
            ("F-2026-0002", "failed_permanent"),
            ("F-2026-0003", "synced"),
        ]:
            Invoice.objects.create(
                tenant=self.tenant,
                invoice_number=number,
                invoice_date=today,
                due_date=today + timedelta(days=14),
                total_excl_vat=Decimal("100.00"),
                total_vat=Decimal("9.00"),
                total_incl_vat=Decimal("109.00"),
                accounting_sync_status=status,
            )
        response = self.client.get(self.url)
        self.assertEqual(response.context["accounting_failed_count"], 2)

    def test_tab_shown_in_sidebar(self) -> None:
        response = self.client.get(self.url)
        self.assertContains(response, 'href="/settings/boekhouding/"')

    def test_boekhouding_in_valid_tabs(self) -> None:
        self.assertIn("boekhouding", SettingsTabView.VALID_TABS)

    def test_post_saves_accounting_export_format(self) -> None:
        self.client.post(self.url, {"accounting_export_format": "snelstart"})
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.accounting_export_format, "snelstart")

    def test_post_empty_clears_export_format(self) -> None:
        self.tenant.accounting_export_format = "snelstart"
        self.tenant.save(update_fields=["accounting_export_format"])
        self.client.post(self.url, {"accounting_export_format": ""})
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.accounting_export_format, "")

    def _baker_client(self) -> Client:
        baker_user = User.objects.create_user(username="baker", password="bakerpass")
        TenantStaff.objects.create(
            user=baker_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_BAKER,
        )
        client = Client()
        client.login(username="baker", password="bakerpass")
        return client

    def test_non_owner_denied_get(self) -> None:
        """Zelfde role-gate als de andere settings-tabs (router vereist OWNER)."""
        response = self._baker_client().get(self.url)
        self.assertEqual(response.status_code, 403)

    def test_non_owner_denied_post(self) -> None:
        response = self._baker_client().post(self.url, {"accounting_export_format": "snelstart"})
        self.assertEqual(response.status_code, 403)
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.accounting_export_format, "")

    def test_anonymous_redirected(self) -> None:
        anon = Client()
        response = anon.get(self.url)
        self.assertEqual(response.status_code, 302)


class SnelstartOpnieuwKoppelenTests(MadeFlowTestCase):
    """Opnieuw koppelen zonder te ontkoppelen (3 dec 2026)."""

    def _body(self, provider: str, error: str = "") -> str:
        from orders.models import AccountingConfig

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(
            tenant=self.tenant, provider=provider, is_active=True, last_error=error
        )
        url = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
        return self.client.get(url).content.decode()

    def test_knop_met_akkoord_bij_actieve_snelstart_koppeling(self) -> None:
        body = self._body("snelstart")
        self.assertIn('data-testid="snelstart-opnieuw"', body)
        form = body.split('data-testid="snelstart-opnieuw"')[1].split("</form>")[0]
        self.assertIn('name="scopes_akkoord"', form)
        self.assertIn("Opnieuw koppelen met SnelStart", form)

    def test_geweigerde_sleutel_toont_fout_met_het_blok_open(self) -> None:
        from orders.services.providers.snelstart import KEY_REFUSED

        body = self._body("snelstart", KEY_REFUSED)
        self.assertIn(KEY_REFUSED, body)
        self.assertIn("badge--danger", body)
        self.assertIn('<details class="mb-md" open>', body)
        self.assertNotIn("MadeFlow boekt elke nacht de dagomzet", body)

    def test_moneybird_fout_heeft_een_link_om_opnieuw_te_koppelen(self) -> None:
        body = self._body("moneybird", "Token verlopen - koppel opnieuw via Instellingen")
        self.assertIn(f'href="{reverse("orders:moneybird_oauth_start")}">Opnieuw koppelen', body)

    def test_niet_bij_een_ander_pakket(self) -> None:
        self.assertNotIn("snelstart-opnieuw", self._body("moneybird"))


class VerstuurkeuzeDagomzetTests(MadeFlowTestCase):
    """Bij een pakket dat vanaf de boekingenlijst verstuurt geldt de keuze alleen voor facturen."""

    HINT = "Deze keuze geldt alleen voor facturen"

    def setUp(self) -> None:
        super().setUp()
        from orders.models import AccountingConfig

        self.url = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        AccountingConfig.objects.create(tenant=self.tenant, provider="moneybird", is_active=True)

    def test_tekst_alleen_bij_een_pakket_dat_vanaf_de_lijst_verstuurt(self) -> None:
        from unittest.mock import patch

        self.assertNotContains(self.client.get(self.url), self.HINT)
        with patch("orders.services.accounting_sync.sends_from_list", return_value=True):
            self.assertContains(self.client.get(self.url), self.HINT)
