"""Weergave van uitzonderingen op het klantprofiel: nul en nee blijven zichtbaar."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from customers.services.customer_detail import _build_override_rows, _plain


class OverrideRijenTests(MadeFlowTestCase):
    def test_plain_toont_nul_en_nee(self) -> None:
        self.assertEqual(
            [
                _plain(None),
                _plain(""),
                _plain(0),
                _plain(Decimal("0.00")),
                _plain(False),
                _plain(True),
                _plain(3),
            ],
            ["", "", "0", "0.00", "Nee", "Ja", "3"],
        )

    def test_uitzondering_nul_is_zichtbaar(self) -> None:
        user = get_user_model().objects.create_user(username="klant-nul", password="x-123456-y")
        account = CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            order_cutoff_days_override=0,
            minimum_order_amount_override=Decimal("0.00"),
        )

        rijen = {r["field_name"]: r for r in _build_override_rows(account, self.price_category)}

        self.assertTrue(rijen["order_cutoff_days"]["is_override"])
        self.assertEqual(rijen["order_cutoff_days"]["current_label"], "0")
        self.assertEqual(rijen["minimum_order_amount"]["current_label"], "0.00")
