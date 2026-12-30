"""Blok vaste bestelling bij een bestaande herhaling in de taal van de bezoeker (61T024).

Wachten op de machtiging en "Deze bestelling komt ... terug" als hele zin per ritme.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import Client, SimpleTestCase, override_settings
from django.utils import timezone, translation

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation
from recurring_orders.models import OrderSchedule
from shop.services.confirmation_recurring import _return_sentence

TEMPLATE = "webshop/_confirmation_recurring_offer.html"


def _blok(taal: str, **staat: object) -> str:
    context = {"confirmation_recurring_show": True, "confirmation_recurring_already_active": True}
    with translation.override(taal):
        html = render_to_string(TEMPLATE, {**context, **staat})
    return " ".join(html.split())


def _zin(taal: str, frequency: str, interval_days: int | None = None) -> str:
    with translation.override(taal):
        return _return_sentence(OrderSchedule(frequency=frequency, interval_days=interval_days))


class AanbodblokActiefTaalTests(SimpleTestCase):
    def test_wachten_op_machtiging_in_drie_talen(self) -> None:
        de = _blok("de", confirmation_recurring_awaiting_confirmation=True)
        self.assertIn("Deine wiederkehrende Bestellung wartet auf Bestätigung.", de)
        self.assertIn("Öffne die Bestätigungsmail, um die Lastschrift abzuschließen.", de)
        en = _blok("en", confirmation_recurring_awaiting_confirmation=True)
        self.assertIn("Until then, nothing will be repeated.", en)
        fr = _blok("fr", confirmation_recurring_active_return_text="Cette commande revient.")
        self.assertIn("Vous pouvez consulter ou arrêter la commande récurrente", fr)

    def test_ritmezin_per_ritme_en_taal(self) -> None:
        self.assertEqual(_zin("en", "weekly"), "This order repeats every week.")
        self.assertEqual(_zin("de", "biweekly"), "Diese Bestellung kommt alle zwei Wochen wieder.")
        self.assertEqual(_zin("fr", "monthly"), "Cette commande revient chaque mois.")
        self.assertEqual(
            _zin("en", "specific_weekdays"), "This order repeats on the chosen weekdays."
        )
        self.assertEqual(
            _zin("de", "custom_interval", 3), "Diese Bestellung kommt alle 3 Tage wieder."
        )
        self.assertEqual(_zin("fr", "custom_interval", 1), "Cette commande revient chaque jour.")
        self.assertEqual(_zin("en", "onbekend"), "This order repeats at the chosen frequency.")

    def test_nl_woordelijk(self) -> None:
        self.assertEqual(_zin("nl", "biweekly"), "Deze bestelling komt om de week terug.")
        self.assertEqual(
            _zin("nl", "custom_interval", 3), "Deze bestelling komt om de 3 dagen terug."
        )
        self.assertEqual(
            _zin("nl", "onbekend"), "Deze bestelling komt volgens het gekozen ritme terug."
        )
        nl = _blok("nl", confirmation_recurring_awaiting_confirmation=True)
        self.assertIn(
            "Je vaste bestelling wacht op bevestiging.</p> "
            '<p class="confirmation-recurring-copy"> Open de bevestigingsmail om de automatische '
            "incasso af te ronden. Tot die tijd wordt er niets herhaald. </p>",
            nl,
        )


@override_settings(ALLOWED_HOSTS=["*"])
class AanbodblokActiefPaginaTests(MadeFlowTestCase):
    """Op de echte bevestigingspagina volgt de ritmezin de taalkeuze van de klant."""

    def test_bestaande_herhaling_in_het_engels(self) -> None:
        self.tenant.domain = "test.localhost"
        self.tenant.domain_verified = True
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "domain_verified", "language_pack"])
        location = PickupLocation.objects.create(tenant=self.tenant, name="Bakkerij")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            payment_method="cod",
            order_date=timezone.now(),
            total=Decimal("9.00"),
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=7),
            pickup_location=location,
        )
        OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=order,
            frequency="biweekly",
            start_date=timezone.localdate(),
            next_run_date=timezone.localdate(),
            created_by_tenant=False,
        )
        # Ingelogd wint de profieltaal van de klant (COMMIT_21).
        self.customer.language_preference = "en"
        self.customer.save(update_fields=["language_preference"])
        user = User.objects.create_user(username="klant-taal", password="pw")
        CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        client = Client()
        client.login(username="klant-taal", password="pw")
        response = client.get(f"/bevestiging/{order.tracking_token}/", HTTP_HOST="test.localhost")
        self.assertContains(response, "This order repeats every other week.")
        self.assertContains(response, "You can view or stop the recurring order under My orders")
