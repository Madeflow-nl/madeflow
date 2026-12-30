"""Aanbod voor een vaste bestelling in de gewone bestelbevestiging."""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.template.loader import render_to_string

from accounts.models import CustomerAccount
from notifications.context import build_order_confirmation_context
from notifications.email_queue._renderers import render_order_confirmation
from notifications.tests_order_confirmation import OrderConfirmationTemplateTestCase
from recurring_orders.models import OrderSchedule


class RecurringOfferInConfirmationTests(OrderConfirmationTemplateTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.order.pickup_date = date(2026, 3, 15)
        self.order.set_tracking_token()
        self.order.save(update_fields=["pickup_date", "tracking_token", "tracking_token_hash"])

    def _context(self) -> dict[str, object]:
        return build_order_confirmation_context(self.order)

    def _html(self) -> str:
        return render_to_string("emails/order_confirmed_pickup.html", self._context())

    def _create_account(self, *, allows_on_account: bool = False) -> CustomerAccount:
        user = User.objects.create_user(username="jan-recurring@example.com", password="pw")
        return CustomerAccount.objects.create(
            user=user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=allows_on_account,
        )

    def test_guest_gets_honest_account_step_in_offer(self) -> None:
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason",
            return_value=None,
        ):
            context = self._context()
            html = self._html()

        self.assertTrue(context["recurring_offer_show"])
        self.assertFalse(context["recurring_offer_has_account"])
        self.assertIn("Maak een account aan. Met één klik maak je een vaste bestelling aan.", html)
        self.assertIn(">Maak een account aan</a>", html)
        self.assertIn("1x per maand betalen via automatische incasso", html)
        self.assertIn("Je kan altijd aanpassen, toevoegen, pauzeren of stoppen.", html)
        self.assertNotIn("Ja, laat dit elke week terugkomen", html)
        self.assertNotIn("Maak account aan &amp; wijzig je bestelling", html)
        # Geen productregels of bedrag meer in het aanbod: dat staat op de bevestigingspagina.
        self.assertNotIn("Prijs op aanvraag", html)

    def test_customer_with_account_gets_offer_button(self) -> None:
        self._create_account(allows_on_account=True)

        context = self._context()
        html = self._html()

        self.assertTrue(context["recurring_offer_show"])
        self.assertTrue(context["recurring_offer_has_account"])
        self.assertIn("Ja, laat dit elke week terugkomen", html)
        self.assertIn("Met één klik maak je een vaste bestelling aan.", html)
        # De knop landt waar de klant het venster "Herhaal automatisch" open krijgt,
        # niet op de bevestigingspagina die alleen nog status toont.
        self.assertEqual(
            context["recurring_offer_url"],
            f"https://testbakkerij.nl/account/bestellingen/{self.order.pk}/wijzig/?herhalen=1",
        )
        self.assertNotIn("Maak een account aan", html)
        # Rekening-klant: die kiest zelf tussen rekening en incasso, dus geen incasso-belofte.
        self.assertTrue(context["recurring_offer_pays_on_account"])
        self.assertIn("1x per maand een factuur", html)
        self.assertNotIn("automatische incasso", html)

    def test_guest_gets_no_offer_when_account_cannot_start_recurring(self) -> None:
        context = self._context()

        self.assertFalse(context["recurring_offer_show"])

    def test_customer_gets_no_offer_when_account_cannot_start_recurring(self) -> None:
        self._create_account()

        context = self._context()

        self.assertFalse(context["recurring_offer_show"])

    def test_inactive_account_is_not_treated_as_guest_offer(self) -> None:
        account = self._create_account()
        account.is_active = False
        account.save(update_fields=["is_active"])

        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason",
            return_value=None,
        ):
            context = self._context()

        self.assertFalse(context["recurring_offer_show"])

    def test_existing_schedule_hides_offer(self) -> None:
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="weekly",
            start_date=date(2026, 3, 22),
            next_run_date=date(2026, 3, 22),
            is_active=False,
            awaiting_confirmation=True,
        )

        context = self._context()
        html = self._html()

        self.assertFalse(context["recurring_offer_show"])
        self.assertTrue(context["recurring_offer_has_schedule"])
        self.assertNotIn("Nooit meer vergeten te bestellen?", html)

    def test_delivery_order_gets_no_offer(self) -> None:
        self.order.fulfilment_type = "delivery"
        self.order.pickup_date = None
        self.order.pickup_location = None
        self.order.delivery_date = date(2026, 3, 20)
        self.order.save(
            update_fields=[
                "fulfilment_type",
                "pickup_date",
                "pickup_location",
                "delivery_date",
            ]
        )

        context = self._context()

        self.assertFalse(context["recurring_offer_show"])

    def test_button_uses_existing_confirmation_page(self) -> None:
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason",
            return_value=None,
        ):
            context = self._context()

        self.assertEqual(
            context["recurring_offer_url"],
            f"https://testbakkerij.nl/bevestiging/{self.order.tracking_token}/",
        )
        self.assertNotIn("?account=1", str(context["recurring_offer_url"]))

    def test_queue_renderer_includes_offer(self) -> None:
        with patch(
            "recurring_orders.services.mandate.direct_debit_refusal_reason",
            return_value=None,
        ):
            _subject, html, plain, _from_email = render_order_confirmation(
                self.tenant.id, {"order_id": self.order.id}
            )

        self.assertIn("Nooit meer vergeten te bestellen?", html)
        self.assertIn("Nooit meer vergeten te bestellen?", plain)
