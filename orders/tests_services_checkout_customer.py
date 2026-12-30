"""Klantidentiteit wordt ook bij directe service-aanroepen begrensd."""

from __future__ import annotations

from accounts.models import CustomerAccount
from core.test_base import TwoTenantTestCase
from orders.services.checkout_customer import REKENINGKLANT_MELDING, rekeningklant_fout


class RekeningklantIdentiteitTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.account = CustomerAccount.objects.create(
            tenant=self.tenant, user=self.user, customer=self.customer, allows_on_account=True
        )

    def test_eigen_email_is_hoofdletterongevoelig(self) -> None:
        self.assertIsNone(
            rekeningklant_fout(
                tenant=self.tenant, account=self.account, customer_email=self.customer.email.upper()
            )
        )

    def test_andere_klant_wordt_geweigerd(self) -> None:
        self.assertEqual(
            rekeningklant_fout(
                tenant=self.tenant, account=self.account, customer_email=self.other_customer.email
            ),
            REKENINGKLANT_MELDING,
        )

    def test_account_van_andere_tenant_wordt_geweigerd(self) -> None:
        self.assertEqual(
            rekeningklant_fout(
                tenant=self.other_tenant, account=self.account, customer_email=self.customer.email
            ),
            REKENINGKLANT_MELDING,
        )

    def test_inconsistente_account_klantkoppeling_wordt_geweigerd(self) -> None:
        self.account.customer = self.other_customer
        self.assertEqual(
            rekeningklant_fout(
                tenant=self.tenant, account=self.account, customer_email=self.other_customer.email
            ),
            REKENINGKLANT_MELDING,
        )

    def test_zonder_account_blijft_bestaande_betaalcontrole_verantwoordelijk(self) -> None:
        self.assertIsNone(
            rekeningklant_fout(tenant=self.tenant, account=None, customer_email=self.customer.email)
        )
