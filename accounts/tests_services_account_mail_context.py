"""Vaste mailcontext voor directe accountmails (COMMIT_77)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import override_settings

from accounts.models import CustomerAccount
from accounts.services import account_mail_context
from core.test_base import MadeFlowTestCase
from customers.models import Customer


class AccountMailContextTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        user = User.objects.create_user(username="k@x.nl", email="k@x.nl", password="x-geheim-1")
        klant = Customer.objects.create(
            tenant=self.tenant, name="K", email="k@x.nl", language_preference="de"
        )
        self.account = CustomerAccount.objects.create(
            user=user, customer=klant, tenant=self.tenant, is_active=True
        )

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_each_request_is_its_own_event_in_customer_language(self) -> None:
        eerste = account_mail_context(self.account, "magic-link", "k@x.nl")
        tweede = account_mail_context(self.account, "magic-link", "k@x.nl")
        self.assertIsNotNone(eerste)
        self.assertIsNotNone(tweede)
        assert eerste is not None and tweede is not None
        self.assertEqual((eerste.language, tweede.language), ("de", "de"))
        self.assertNotEqual(eerste.event_key, tweede.event_key)
        self.assertEqual(eerste.context_ids, {"customer_id": self.account.customer_id})

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_rollout_off_gives_no_context_for_other_language(self) -> None:
        self.assertIsNone(account_mail_context(self.account, "magic-link", "k@x.nl"))
