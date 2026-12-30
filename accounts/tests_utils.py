"""Tests voor accounts/utils.py accessors."""

from __future__ import annotations

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from accounts.utils import account_for_customer
from core.test_base import MadeFlowTestCase


class AccountForCustomerTests(MadeFlowTestCase):
    """Veilige reverse-accessor: account of None, nooit DoesNotExist."""

    def test_returns_account_when_present(self) -> None:
        user = User.objects.create(username="acc-util@klant.nl", email="acc-util@klant.nl")
        account = CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant
        )
        self.assertEqual(account_for_customer(self.customer), account)

    def test_returns_none_when_absent(self) -> None:
        # self.customer heeft geen webshop-account: reverse OneToOne zou
        # DoesNotExist gooien, de accessor vangt dat af tot None.
        self.assertIsNone(account_for_customer(self.customer))
