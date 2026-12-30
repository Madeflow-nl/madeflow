"""Factuurritme in mails (PLAN_HERHAALBESTELLING_BEGRIJPELIJK COMMIT_07)."""

from __future__ import annotations

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from notifications.context.factuurritme import factuurritme


class FactuurritmeTests(MadeFlowTestCase):
    def _account(self, frequentie: str) -> None:
        CustomerAccount.objects.create(
            user=User.objects.create_user(username="ritme@example.nl"),
            customer=self.customer,
            tenant=self.tenant,
            invoice_frequency=frequentie,
        )

    def test_ritme_van_het_account(self) -> None:
        gevallen = {
            "weekly": "1x per week",
            "biweekly": "1x per twee weken",
            "monthly": "1x per maand",
        }
        for frequentie, verwacht in gevallen.items():
            with self.subTest(frequentie=frequentie):
                CustomerAccount.objects.filter(customer=self.customer).delete()
                User.objects.filter(username="ritme@example.nl").delete()
                self._account(frequentie)
                self.assertEqual(factuurritme(self.customer, incasso=False), verwacht)
                # Incasso zet het account op maandelijks, wat het nu ook is.
                self.assertEqual(factuurritme(self.customer, incasso=True), "1x per maand")

    def test_handmatig_geen_verzonnen_ritme(self) -> None:
        self._account("manual")
        self.assertEqual(factuurritme(self.customer, incasso=False), "")

    def test_gast_zonder_account(self) -> None:
        # Op rekening zonder account: niets beloven. Incasso zet het account altijd
        # op maandelijks (mandate.ensure_customer_account_for_mandate).
        self.assertEqual(factuurritme(self.customer, incasso=False), "")
        self.assertEqual(factuurritme(self.customer, incasso=True), "1x per maand")

    def test_zonder_klant(self) -> None:
        self.assertEqual(factuurritme(None, incasso=False), "")
