"""Aanbod in de afhaalbevestiging voor een klant met 100% korting (besluit van de productowner 14 nov 2026, 3a).

Kost de bestelling hem echt niets, dan loopt zijn vaste bestelling zonder incasso;
de mail mag dan geen "betalen via automatische incasso" beloven maar zegt "Niets te
betalen". Zie ``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.template.loader import render_to_string

from accounts.models import CustomerAccount
from notifications.context import build_order_confirmation_context
from notifications.tests_order_confirmation import OrderConfirmationTemplateTestCase


class NulklantAanbodTests(OrderConfirmationTemplateTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order.pickup_date = date(2026, 3, 15)
        self.order.set_tracking_token()
        self.order.save(update_fields=["pickup_date", "tracking_token", "tracking_token_hash"])
        self.account = CustomerAccount.objects.create(
            user=User.objects.create_user(username="nul-mail@example.com", password="pw"),
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
            discount_percentage=Decimal("100.00"),
            discount_includes_options=True,
        )

    def test_afhaalmail_zegt_niets_te_betalen_en_geen_incasso(self) -> None:
        # Ook als de bakkerij incasso aanbiedt: voor deze bestelling is er niets te betalen.
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
        ):
            context = build_order_confirmation_context(self.order)
        html = render_to_string("emails/order_confirmed_pickup.html", context)

        self.assertTrue(context["recurring_offer_show"])
        self.assertTrue(context["recurring_offer_niets_te_betalen"])
        self.assertIn("Niets te betalen.", " ".join(html.split()))
        self.assertNotIn("automatische incasso", html)

    def test_zonder_incasso_bij_de_bakkerij_krijgt_hij_het_aanbod_toch(self) -> None:
        context = build_order_confirmation_context(self.order)
        self.assertTrue(context["recurring_offer_show"])

    def test_gewone_klant_zonder_rekening_houdt_de_incassotekst(self) -> None:
        """Regressie: zonder 100% korting blijft de belofte incasso."""
        self.account.discount_percentage = None
        self.account.save(update_fields=["discount_percentage"])
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason", return_value=None
        ):
            context = build_order_confirmation_context(self.order)
        html = render_to_string("emails/order_confirmed_pickup.html", context)

        self.assertFalse(context["recurring_offer_niets_te_betalen"])
        self.assertIn("automatische incasso", html)
