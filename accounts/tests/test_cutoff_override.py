"""Modelveld-test voor CustomerAccount.order_cutoff_days_override (COMMIT_2).

Dekt alleen het veld + de cap. Resolutie via de cascade komt in COMMIT_3.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase


class CustomerAccountCutoffOverrideTest(MadeFlowTestCase):
    def _account(self) -> CustomerAccount:
        return CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
        )

    def test_default_is_none(self) -> None:
        account = self._account()
        self.assertIsNone(account.order_cutoff_days_override)

    def test_valid_value_cleans(self) -> None:
        account = self._account()
        account.order_cutoff_days_override = 7
        account.full_clean()  # mag niet raisen

    def test_above_cap_rejected(self) -> None:
        account = self._account()
        account.order_cutoff_days_override = 8
        with self.assertRaises(ValidationError):
            account.full_clean()

    def test_negative_rejected(self) -> None:
        account = self._account()
        account.order_cutoff_days_override = -1
        with self.assertRaises(ValidationError):
            account.full_clean()
