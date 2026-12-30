"""Spec 47: van aanmelding tot na het ophalen precies de afgesproken klantmails.

De hele levensloop op een vaste klok, met de echte cron-commands en de echte queue
(eager, lokale capture). Een gewone controle-order van een andere klant loopt mee:
die krijgt bakherinnering, klaar-melding en reviewverzoek wel, zodat "geen mail"
voor de cadeauorder geen lege uitkomst van de testopzet is.

Huidig contract (``gifts/services/mail_policy.py``): cadeaumail, bestelbevestiging,
de klaar-mail (besluit 26 sep 2026) en de doorgeefmail twee dagen na het
ophalen. Geen bak- of reviewmail.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any

from django.utils import timezone

from customers.models import Customer
from gifts.tests_campaign_journey import CONFIRM_SUBJECT, GiftJourneyBase, at
from orders.models import Order

GIFT_MAIL = "Een broodje als cadeautje, voor jou!"
CONFIRMATION = "Je cadeaubroodje is besteld"
FORWARD = "Een klein gebaar kan verder rijzen"
READY = "Je bestelling ligt klaar! 🥖🔥😊"
AGREED = [GIFT_MAIL, CONFIRMATION, READY, FORWARD]


class GiftLifecycleMailTests(GiftJourneyBase):
    def setUp(self) -> None:
        super().setUp()
        # Zonder Google-plaats slaat de reviewcron een nieuwe klant over; dan zou
        # "geen reviewmail" niets bewijzen.
        self.tenant.google_place_id = "local-test-place"
        self.tenant.save(update_fields=["google_place_id"])
        control_customer = Customer.objects.create(
            tenant=self.tenant,
            name="Controle",
            email="controle@example.com",
            baking_reminder_enabled=True,
            review_request_enabled=True,
        )
        self.control = Order.objects.create(
            tenant=self.tenant,
            customer=control_customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=self.pickup_date,
            pickup_location=self.location,
            total=Decimal("2.50"),
            # Een bestelling zonder betaalwijze kan niet afgerond worden zonder afrekenkeuze.
            payment_method="cod",
        )

    def order_with_gift(self, email: str, **fields: Any) -> Order:
        self.signup(email)
        token = self.order_tokens(self.gift_mails_to(email)[0])[0]
        response = self.place_order(email, gift_token=token, **fields)
        self.assertEqual(response.status_code, 201, response.content)
        order = Order.objects.select_related("customer").get(pk=response.json()["order_id"])
        # De klant staat open voor routinemails: alleen het cadeaubeleid houdt ze tegen.
        Customer.objects.filter(pk=order.customer_id).update(
            baking_reminder_enabled=True, review_request_enabled=True
        )
        return order

    def live_through_the_week(self, *orders: Order) -> None:
        """Do 18:00 bakherinnering, vr ophalen, za en zo 10:00/10:05 review en doorgeven."""
        with at(datetime(2026, 5, 7, 18, 0)):
            self.run_crons("send_baking_reminders")
        with at(datetime(2026, 5, 8, 9, 0)):
            for order in (*orders, self.control):
                self.pick_up(order.pk)
        for day in (9, 10, 11):
            with at(datetime(2026, 5, day, 10, 0)):
                self.run_crons("send_review_requests")
            with at(datetime(2026, 5, day, 10, 5)):
                self.run_crons("send_gift_forward_mails")

    def agreed(self) -> list[str]:
        """Sinds sep 2026 gaat de bevestigmail vóór de cadeaumail."""
        return [f"{CONFIRM_SUBJECT}{self.tenant.name}", *AGREED]

    def subjects_to(self, address: str) -> list[str]:
        return [str(message.subject) for message in self.mails_to(address)]

    def test_zero_gift_order_gets_exactly_the_agreed_mails(self, *_mocks: Any) -> None:
        order = self.order_with_gift("sam@example.com")
        self.live_through_the_week(order)

        self.assertEqual(self.subjects_to("sam@example.com"), self.agreed())
        # De controle-order bewijst dat bak-, klaar- en reviewroute in deze opzet werken.
        self.assertEqual(len(self.mails_to("controle@example.com")), 3)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertIsNone(order.baking_reminder_sent_at)
        self.assertIsNone(order.review_request_sent_at)
        confirmation = self.mails_to("sam@example.com")[2]
        self.assertIn("Niets te betalen", str(confirmation.body))
        for body in (str(message.body) for message in self.mails_to("sam@example.com")):
            for wrong in ("Betaal nu", "Nog te voldoen", "Maak een account aan"):
                self.assertNotIn(wrong, body)

    def test_paid_extras_keep_the_same_mails_with_a_normal_payment_text(self, *_mocks: Any) -> None:
        order = self.order_with_gift(
            "anne@example.com",
            lines=[{"product_id": self.extra.pk, "quantity": 2}],
            payment_method="cod",
        )
        self.assertEqual(order.total, Decimal("2.18"))
        self.live_through_the_week(order)

        self.assertEqual(self.subjects_to("anne@example.com"), self.agreed())
        confirmation = str(self.mails_to("anne@example.com")[2].body)
        self.assertIn("2,18", confirmation)
        self.assertNotIn("Niets te betalen", confirmation)

    def test_forward_mail_leaves_once_and_never_after_forwarding(self, *_mocks: Any) -> None:
        order = self.order_with_gift("sam@example.com")
        self.live_through_the_week(order)
        share = self.share_token(self.mails_to("sam@example.com")[-1])
        with at(datetime(2026, 5, 12, 12, 0)):
            self.assertEqual(self.share(share, "noor@example.com", "Noor", "Sam").status_code, 200)
        with at(datetime(2026, 5, 13, 10, 5)):
            self.run_crons("send_gift_forward_mails", "send_review_requests")

        self.assertEqual(self.subjects_to("sam@example.com"), self.agreed())
        self.assertEqual(
            self.subjects_to("noor@example.com"), ["Sam geeft je een broodje als cadeautje"]
        )
