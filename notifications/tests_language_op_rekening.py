"""Bevestigingsmail op rekening in de mailtaal (tekstbatch 77T004)."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal

from django.utils import timezone, translation

from core.test_base import MadeFlowTestCase
from notifications.context import build_order_on_account_context
from notifications.email_queue._renderers import render_order_confirmation_on_account
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order, PickupLocation


def platte_tekst(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


class OpRekeningLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Anna de Vries"
        self.customer.save()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            pickup_date=date(2026, 6, 8),
            pickup_location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
            payment_method="on_account",
            payment_term_days=14,
        )
        # Vervaldatum = aanmaakdatum + termijn (property op Order).
        Order.objects.filter(pk=self.order.pk).update(
            created_at=datetime(2026, 6, 8, 12, tzinfo=UTC)
        )

    def render(self, taal: str) -> tuple[str, str]:
        with presentatietaal(taal):
            subject, html, _plain, _from = render_order_confirmation_on_account(
                self.tenant.pk, {"order_id": self.order.pk}
            )
        return str(subject), platte_tekst(str(html))

    def test_nl_woordelijk_gelijk(self) -> None:
        subject, tekst = self.render("nl")
        self.assertEqual(subject, "Je bestelling is gelukt, Anna!")
        for zin in (
            f"Bestelling {self.order.order_number} - betaling op rekening",
            "Je bestelling is gelukt!",
            "Hoi Anna,",
            f"Bedankt voor je bestelling bij {self.tenant.name}! De betaling verloopt op rekening.",
            "Betaling op rekening",
            "Betaaltermijn: 14 dagen · Vervaldatum: 22-06-2026",
        ):
            self.assertIn(zin, tekst)

    def test_duits_frans_engels(self) -> None:
        subject, tekst = self.render("de")
        self.assertEqual(subject, "Deine Bestellung ist eingegangen, Anna!")
        self.assertIn("Die Zahlung erfolgt auf Rechnung.", tekst)
        self.assertIn("Zahlungsfrist: 14 Tage · Fälligkeitsdatum: 22.06.2026", tekst)
        self.assertNotIn("Betaaltermijn", tekst)
        _s, tekst = self.render("fr")
        self.assertIn("Délai de paiement : 14 jours · Échéance : 22/06/2026", tekst)
        Order.objects.filter(pk=self.order.pk).update(payment_term_days=1)
        _s, tekst = self.render("en")
        self.assertIn("Payment term: 1 day · Due date: 09/06/2026", tekst)
        self.assertIn("Payment is on account.", tekst)

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("en"):
            context = build_order_on_account_context(self.order)
        self.assertEqual(context["subject"], "Je bestelling is gelukt, Anna!")
        self.assertEqual(
            context["preheader"], f"Bestelling {self.order.order_number} - betaling op rekening"
        )
