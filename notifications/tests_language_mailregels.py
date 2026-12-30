"""Betaal-, contact- en gegevensregels van klantmails in de presentatietaal (tekstbatch 73T002)."""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone, translation

from branding.models import BrandKit
from core.test_base import MadeFlowTestCase
from notifications.context._helpers import (
    _build_contact_rows,
    _get_customer_details,
    _get_payment_display,
)
from notifications.email_queue.render_language import presentatietaal
from orders.models import Order
from payments.models import Payment


class MailregelsLanguageTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.phone = "0612345678"
        self.customer.save()
        self.tenant.company_phone = "038 123 45 67"
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save()

    def order(self, **kwargs: object) -> Order:
        velden: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "payment_method": "cod",
            "order_date": timezone.now(),
            "total": Decimal("4.50"),
            "notes": "Graag gesneden",
        }
        velden.update(kwargs)
        return Order.objects.create(**velden)

    def test_nl_blijft_woordelijk_gelijk(self) -> None:
        order = self.order()
        self.assertEqual(
            _get_payment_display(order),
            {"label": "Betaling", "value": "Te voldoen bij afhaal", "paid": False},
        )
        labels = [r["label"] for r in _get_customer_details(order)]
        self.assertEqual(labels, ["Naam", "E-mail", "Telefoon", "Opmerking"])
        rows = _build_contact_rows(self.tenant, BrandKit.load(self.tenant))
        self.assertEqual([r["label"] for r in rows], ["Bel", "E-mail"])

    def test_presentatietaal_vertaalt_de_regels(self) -> None:
        order = self.order()
        betaald = self.order(payment_method="mollie")
        Payment.objects.create(
            order=betaald,
            amount=Decimal("4.50"),
            status="paid",
            method="creditcard",
            paid_at=timezone.now(),
        )
        with presentatietaal("de"):
            self.assertEqual(_get_payment_display(order)["value"], "Zahlung bei Abholung")
            self.assertEqual(_get_payment_display(betaald)["value"], "Bezahlt per Kreditkarte")
            self.assertEqual(_get_payment_display(betaald)["label"], "Zahlung")
        with presentatietaal("fr"):
            labels = [r["label"] for r in _get_customer_details(order)]
            self.assertEqual(labels, ["Nom", "E-mail", "Téléphone", "Remarque"])
            rows = _build_contact_rows(self.tenant, BrandKit.load(self.tenant))
            self.assertEqual([r["label"] for r in rows], ["Appeler", "E-mail"])
        with presentatietaal("en"):
            self.assertEqual(
                _get_payment_display(self.order(payment_method="on_account"))["value"], "On account"
            )

    def test_taal_van_request_lekt_niet(self) -> None:
        with translation.override("en"):
            self.assertEqual(_get_payment_display(self.order())["value"], "Te voldoen bij afhaal")
            self.assertEqual(_get_customer_details(self.order())[0]["label"], "Naam")
