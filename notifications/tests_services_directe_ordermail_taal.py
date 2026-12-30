"""Directe ordermails in de taal van de bestelling, zoals de queue (74C001)."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal
from typing import Any, cast
from unittest.mock import patch

from django.core import mail
from django.test import override_settings
from django.utils import timezone, translation

from accounts.services import send_payment_received_on_account
from core.test_base import TwoTenantTestCase
from notifications import services
from notifications.communication_models import CommunicationContext
from notifications.email_queue.render_language import huidige_presentatietaal
from notifications.provider_metadata import CONTEXT_REF_FIELD
from notifications.services.communication_context import directe_ordermailcontext, in_contexttaal
from orders.models import Order

ADRES = "anna@example.com"


def tekst(html: Any) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class DirecteOrdermailTaalTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.email = ADRES
        self.customer.save()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 3, 15),
            status="cancelled",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            payment_method="on_account",
            language="de",
        )

    def html(self) -> str:
        return str(mail.outbox[-1].alternatives[0][0])  # type: ignore[union-attr]

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_annulering_direct_in_ordertaal_met_referentie(self) -> None:
        with translation.override("fr"):
            self.assertTrue(services.send_order_cancelled(self.order))
            self.assertEqual(translation.get_language(), "fr")
        bericht = mail.outbox[0]
        self.assertEqual(bericht.subject, "Deine Bestellung wurde storniert")
        self.assertIn("Bestellung storniert", tekst(self.html()))
        context = CommunicationContext.objects.get()
        self.assertEqual((context.language, context.recipient), ("de", ADRES))
        self.assertTrue(context.event_key.startswith(f"order_cancelled-direct:{self.order.pk}:"))
        self.assertNotIn(ADRES, context.event_key)
        self.assertEqual(cast(Any, bericht).metadata[CONTEXT_REF_FIELD], str(context.pk))

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_betaling_ontvangen_direct_in_ordertaal(self) -> None:
        self.assertTrue(send_payment_received_on_account(self.order))
        context = CommunicationContext.objects.get()
        self.assertEqual(context.language, "de")
        self.assertEqual(cast(Any, mail.outbox[0]).metadata[CONTEXT_REF_FIELD], str(context.pk))
        self.assertIn('lang="de"', self.html())
        # Betaaldatum in de korte notatie van de mailtaal (73T003): DE met punten.
        self.assertRegex(tekst(self.html()), r"\b\d{2}\.\d{2}\.\d{4}\b")

    @override_settings(MAIL_CONTEXT_EMISSION=False)
    def test_uitrol_uit_houdt_directe_mail_nl_zonder_referentie(self) -> None:
        with translation.override("de"):
            services.send_order_cancelled(self.order)
            send_payment_received_on_account(self.order)
        self.assertEqual(mail.outbox[0].subject, "Je bestelling is geannuleerd")
        for bericht in mail.outbox:
            self.assertNotIn(CONTEXT_REF_FIELD, cast(Any, bericht).metadata)
        self.assertIn("Bestelling geannuleerd", tekst(mail.outbox[0].alternatives[0][0]))  # type: ignore[union-attr]

    def test_nl_order_blijft_nl_ook_in_engels_request(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(language="nl")
        self.order.refresh_from_db()
        with translation.override("en"):
            services.send_order_cancelled(self.order)
        self.assertEqual(mail.outbox[0].subject, "Je bestelling is geannuleerd")
        self.assertEqual(CommunicationContext.objects.get().language, "nl")

    def test_vreemde_klant_geeft_geen_context_en_dus_nl(self) -> None:
        vreemd = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            pickup_date=date(2026, 3, 15),
            status="cancelled",
            order_date=timezone.now(),
            total=Decimal("1.00"),
            language="de",
        )
        vreemd.customer = self.customer  # klant van een andere tenant
        self.assertIsNone(directe_ordermailcontext(vreemd, "order_cancelled", ADRES))
        self.assertFalse(CommunicationContext.objects.exists())

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_elke_directe_ordermail_draagt_de_ordertaal(self) -> None:
        routes: list[Callable[..., bool]] = [
            services.send_order_confirmation,
            services.send_payment_failed,
            services.send_checkout_reminder,
            services.send_payment_reminder,
            services.send_order_cancelled,
            services.send_pickup_date_changed,
            services.send_pickup_location_changed,
            services.send_order_modified,
            services.send_ready_for_pickup,
            services.send_order_shipped,
        ]
        talen: list[str] = []

        def vang(**kwargs: Any) -> bool:
            talen.append(str(kwargs["communication_context"].language))
            return True

        with patch("notifications.services.send_email", side_effect=vang):
            for route in routes:
                with self.subTest(route=route.__name__):
                    route(self.order)
        self.assertEqual(talen, ["de"] * len(routes))

    @override_settings(MAIL_CONTEXT_EMISSION=True)
    def test_contexttaal_alleen_binnen_het_blok(self) -> None:
        context = directe_ordermailcontext(self.order, "order_cancelled", ADRES)
        with translation.override("fr"):
            with in_contexttaal(context):
                self.assertEqual(
                    (huidige_presentatietaal(), translation.get_language()), ("de", "de")
                )
            with in_contexttaal(None):
                self.assertEqual(
                    (huidige_presentatietaal(), translation.get_language()), ("nl", "fr")
                )
            self.assertEqual(translation.get_language(), "fr")
        self.assertEqual(huidige_presentatietaal(), "nl")
