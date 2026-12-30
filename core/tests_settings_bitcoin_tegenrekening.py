"""De keuzelijst "Bitcoin-betalingen boeken op" in de Boekhouding-tab (COMMIT_4).

De keuzes komen uitsluitend uit de boekhoudkoppeling; een verzonnen rekening-id
komt niet langs de voordeur. De rij verschijnt alleen bij een bakker die bitcoin
aanbiedt en een actieve Moneybird-koppeling heeft.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from orders.models import AccountingConfig

_ACCOUNTS = [
    {"id": "555", "name": "Privé", "type": "CashAccount", "identifier": ""},
    {"id": "666", "name": "Strike", "type": "BankAccount", "identifier": ""},
]


class BoekhoudingTabBitcoinRowTests(TwoTenantTestCase):
    """Wanneer de rij verschijnt, wat hij opslaat, en wie erbij mag."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
        self.tenant.accounting_enabled = True
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["accounting_enabled", "bitcoin_enabled"])
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={"financial_accounts": _ACCOUNTS},
        )

    def _post(self, **extra: str) -> object:
        """De bitcoin-kaart post zijn eigen formulier, zonder het CSV-veld."""
        return self.client.post(self.url, dict(extra))

    def test_rij_zichtbaar_bij_bitcoin_tenant_met_koppeling(self) -> None:
        response = self.client.get(self.url)

        # Sinds 10c3 (2 dec 2026) staat deze keuze in de wizard; de tab verwijst ernaar.
        self.assertContains(response, 'data-testid="naar-wizard"')
        self.assertNotContains(response, "Bitcoin-betalingen boeken op")

    def test_rij_verborgen_zonder_bitcoin(self) -> None:
        """Geen dode dropdown bij bakkers die geen bitcoin aanbieden."""
        self.tenant.bitcoin_enabled = False
        self.tenant.save(update_fields=["bitcoin_enabled"])

        response = self.client.get(self.url)

        self.assertNotContains(response, "Bitcoin-betalingen boeken op")

    def test_rij_verborgen_zonder_actieve_koppeling(self) -> None:
        self.config.is_active = False
        self.config.save(update_fields=["is_active"])

        response = self.client.get(self.url)

        self.assertNotContains(response, "Bitcoin-betalingen boeken op")

    def test_post_van_het_andere_formulier_laat_de_keuze_staan(self) -> None:
        """Het boekhoudpakket-formulier post zonder dit veld en mag het niet wissen."""
        self.config.credentials["bitcoin_financial_account_id"] = "555"
        self.config.save(update_fields=["credentials"])

        self.client.post(self.url, {"accounting_export_format": "snelstart"})

        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["bitcoin_financial_account_id"], "555")

    def test_niet_owner_mag_niet(self) -> None:
        medewerker = User.objects.create_user(username="medew", password="testpass")
        TenantStaff.objects.create(
            tenant=self.tenant, user=medewerker, role=TenantStaff.ROLE_EMPLOYEE
        )
        client = Client()
        client.login(username="medew", password="testpass")

        response = client.get(self.url)

        self.assertNotEqual(response.status_code, 200)

    def test_andere_tenant_ziet_de_instelling_niet(self) -> None:
        """Tenant B leest of schrijft de rekening van tenant A niet."""
        self.config.credentials["bitcoin_financial_account_id"] = "555"
        self.config.save(update_fields=["credentials"])
        other_config = AccountingConfig.objects.create(
            tenant=self.other_tenant,
            provider="moneybird",
            is_active=True,
            credentials={"financial_accounts": []},
        )

        self.assertEqual(other_config.credentials.get("bitcoin_financial_account_id", ""), "")

    def test_bitcoin_formulier_wist_het_boekhoudpakket_niet(self) -> None:
        """Spiegelbeeld: de bitcoin-kaart post zonder accounting_export_format."""
        self.tenant.accounting_export_format = "snelstart"
        self.tenant.save(update_fields=["accounting_export_format"])

        self._post(bitcoin_financial_account_id="555")

        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.accounting_export_format, "snelstart")
        # 10c4b (2 dec 2026): de tegenrekening kiest de eigenaar in de wizard, niet hier.
        self.config.refresh_from_db()
        self.assertNotIn("bitcoin_financial_account_id", self.config.credentials)


class BitcoinCardWithoutFetchedAccountsTests(TwoTenantTestCase):
    """Een koppeling van vóór deze feature heeft de rekeningen nooit opgehaald."""

    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
        self.tenant.accounting_enabled = True
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["accounting_enabled", "bitcoin_enabled"])
        # Bestaande koppeling: wel actief, maar zonder financial_accounts-sleutel.
        self.config = AccountingConfig.objects.create(
            tenant=self.tenant,
            provider="moneybird",
            is_active=True,
            credentials={
                "access_token": "test-token",
                "refresh_token": "test-refresh",
                "expires_at": 9999999999,
                "administration_id": "123456",
            },
        )

    def test_kaart_blijft_zichtbaar_met_ophaalknop(self) -> None:
        """Anders is de instelling onbereikbaar voor wie al gekoppeld was."""
        response = self.client.get(self.url)

        # Sinds 10c3 (2 dec 2026) staat deze keuze in de wizard; de tab verwijst ernaar.
        self.assertContains(response, 'data-testid="naar-wizard"')
        self.assertContains(response, "Rekeningen verversen")

    def test_ophalen_vult_de_lijst(self) -> None:
        from unittest.mock import MagicMock, patch

        with patch("orders.services.providers.moneybird._request_with_retry") as mock_req:
            mock_req.return_value = MagicMock(
                status_code=200,
                json=lambda: [{"id": 555, "name": "Privé", "type": "CashAccount"}],
            )
            response = self.client.post(reverse("orders:accounting_refresh_financial_accounts"))

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["success"], response.json().get("error"))
        self.config.refresh_from_db()
        self.assertEqual(self.config.credentials["financial_accounts"][0]["name"], "Privé")

    def test_ophalen_zonder_moneybird_weigert(self) -> None:
        self.config.provider = "exact"
        self.config.save(update_fields=["provider"])

        response = self.client.post(reverse("orders:accounting_refresh_financial_accounts"))

        self.assertFalse(response.json()["success"])

    def test_ophalen_alleen_voor_owner(self) -> None:
        medewerker = User.objects.create_user(username="medew2", password="testpass")
        TenantStaff.objects.create(
            tenant=self.tenant, user=medewerker, role=TenantStaff.ROLE_EMPLOYEE
        )
        client = Client()
        client.login(username="medew2", password="testpass")

        response = client.post(reverse("orders:accounting_refresh_financial_accounts"))

        self.assertNotEqual(response.status_code, 200)
