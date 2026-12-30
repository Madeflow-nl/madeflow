"""Kleine punten uit de koude blik van 19 dec 2026 (LAAG 4, 5, 6). Verzonnen gegevens."""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from orders.invoice_context import build_invoice_context
from orders.services.aanvullende_factuur import (
    _naar_rato,
    maak_aanvullende_factuur,
    vrij_bedrag,
)
from orders.tests_services_aanvullende_factuur import AanvullendeFactuurBasis
from payments.models import Payment, Refund

LINK = "orders.services.invoice_email.create_invoice_payment_link"


@patch(LINK)
class LaagTest(AanvullendeFactuurBasis):
    def test_pdf_van_aanvulling_noemt_alleen_haar_eigen_betaling(self, _link: MagicMock) -> None:
        # LAAG 4: niet de betaling van het origineel op de PDF van de aanvulling.
        self._betaal_order("10.90", None)  # contant
        self._regel(self.order, self.stol, 1, "10.09", "0.91")
        self._bijbetaling("11.00", "tr_bij")
        aanvulling = maak_aanvullende_factuur(self.order)
        assert aanvulling is not None and aanvulling.is_paid
        context = build_invoice_context(aanvulling)
        self.assertEqual(context["mollie_payment_id"], "tr_bij")
        self.assertNotIn("ontant", str(context.get("payment_method_display", "")))

    def test_korting_naar_rato_van_de_extra_stuks(self, _link: MagicMock) -> None:
        # LAAG 5: 1 van 2 stuks krijgt de helft van het kortingsdeel.
        item = {
            "product_name": "Brood",
            "quantity": 2,
            "line_total": "9.00",
            "line_tax": "0.81",
            "promo_code": "ACTIE",
            "promo_discount": "2.00",
        }
        self.assertEqual(_naar_rato(item, 1)["promo_discount"], "1.00")

    def test_losse_terugstorting_telt_niet_als_dekking(self, _link: MagicMock) -> None:
        # LAAG 6: geld dat (zonder creditfactuur) terugging, dekt geen aanvulling.
        self._betaal_order("10.90", "tr_order")
        bij = Payment.objects.create(
            order=self.order,
            amount=Decimal("11.00"),
            status="paid",
            method="ideal",
            purpose=Payment.PURPOSE_MODIFICATION,
            mollie_payment_id="tr_bij",
            paid_at=timezone.now(),
        )
        self.assertEqual(vrij_bedrag(self.order, self.factuur), Decimal("11.00"))
        Refund.objects.create(payment=bij, amount=Decimal("11.00"), status="refunded")
        self.assertEqual(vrij_bedrag(self.order, self.factuur), Decimal("0.00"))
