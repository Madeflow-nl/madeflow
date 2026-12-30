"""Endpoints voor creditfacturen: aanmaken, route vooraf, terugbetalen, verversen."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from orders.models import Invoice
from payments.models import Payment, Refund

MAIL = "orders.services.invoice_email.send_credit_note_email"


def _mollie_client() -> MagicMock:
    client = MagicMock()
    mollie_payment = MagicMock()
    mollie_payment.refunds.list.return_value = []
    mollie_refund = MagicMock(spec=["id", "status"])
    mollie_refund.id = "re_api"
    mollie_refund.status = "pending"
    mollie_payment.refunds.create.return_value = mollie_refund
    client.payments.get.return_value = mollie_payment
    return client


class CreditNoteApiTest(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.mollie_api_key = "test_api_key"
        self.tenant.save(update_fields=["is_demo", "mollie_api_key"])
        self.original = self._invoice(self.tenant, "KRS-2026-0105")

    def _invoice(self, tenant: Any, number: str, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": tenant,
            "invoice_date": date(2026, 10, 1),
            "due_date": date(2026, 10, 15),
            "total_excl_vat": Decimal("25.00"),
            "total_vat": Decimal("2.25"),
            "total_incl_vat": Decimal("27.25"),
            "line_items": [
                {
                    "product_name": "Brood",
                    "quantity": 5,
                    "unit_price": "5.00",
                    "tax_rate": "0.0900",
                    "line_total": "25.00",
                    "line_tax": "2.25",
                    "is_shipping": False,
                }
            ],
            "recipient_snapshot": {"person": "Boerderij De Wilg", "email": "sil@example.com"},
            "sent_at": timezone.now(),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _post(self, name: str, invoice: Invoice, data: Any, client: Client | None = None) -> Any:
        return (client or self.client).post(
            reverse(f"orders:{name}", args=[invoice.pk]),
            data=json.dumps(data),
            content_type="application/json",
        )

    def _create(self, **data: Any) -> Any:
        payload: dict[str, Any] = {"corrections": [{"line_index": 0, "new_quantity": 3}]}
        payload.update(data)
        return self._post("invoice_create_credit_note", self.original, payload)

    def _credit(self) -> Invoice:
        return Invoice.objects.get(tenant=self.tenant, is_credit_note=True)

    # --- Aanmaken -------------------------------------------------------

    def test_aanmaken_met_mail(self) -> None:
        with patch(MAIL, return_value=True) as mail:
            response = self._create(reason="Twee te veel")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertTrue(data["mail_sent"])
        self.assertEqual(data["status"], "refund_open")
        self.assertEqual(data["status_label"], "Terug te betalen")
        self.assertFalse(data["route"]["is_mollie"])
        self.assertEqual(data["route"]["amount_display"], "10,90")
        mail.assert_called_once()
        self.assertTrue(
            ActivityLog.objects.filter(
                target_id=data["credit_note_id"], action="invoice_sent"
            ).exists()
        )

    def test_dubbel_ingediend_een_creditfactuur_een_mail(self) -> None:
        with patch(MAIL, return_value=True) as mail:
            first = self._create().json()
            second = self._create().json()
        self.assertEqual(first["credit_note_id"], second["credit_note_id"])
        self.assertFalse(second["mail_sent"])
        mail.assert_called_once()
        self.assertEqual(Invoice.objects.filter(is_credit_note=True).count(), 1)

    def test_aanmaken_zonder_mail(self) -> None:
        with patch(MAIL) as mail:
            response = self._create(send_mail=False)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["mail_sent"])
        mail.assert_not_called()

    def test_klant_zonder_email_geen_mail(self) -> None:
        self.original.recipient_snapshot = {"person": "Boerderij De Wilg"}
        self.original.save(update_fields=["recipient_snapshot"])
        with patch(MAIL) as mail:
            response = self._create(send_mail=True)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["mail_sent"])
        mail.assert_not_called()

    def test_betaalde_factuur_mollie_route(self) -> None:
        self.original.is_paid = True
        self.original.save(update_fields=["is_paid"])
        Payment.objects.create(
            invoice=self.original,
            amount=Decimal("27.25"),
            status="paid",
            mollie_payment_id="tr_api",
            paid_at=timezone.now(),
        )
        with (
            patch(MAIL, return_value=True),
            patch("payments.refund_service.MollieClient", return_value=_mollie_client()),
        ):
            data = self._create().json()
        self.assertTrue(data["route"]["is_mollie"])
        self.assertEqual(data["status"], "refund_running")

    def test_ongeldige_invoer_400(self) -> None:
        payloads: list[dict[str, Any]] = [{"corrections": []}, {"corrections": "x"}, {}]
        for payload in payloads:
            with self.subTest(payload=payload):
                response = self._post("invoice_create_credit_note", self.original, payload)
                self.assertEqual(response.status_code, 400)
        response = self.client.post(
            reverse("orders:invoice_create_credit_note", args=[self.original.pk]),
            data="geen json",
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Invoice.objects.filter(is_credit_note=True).exists())

    def test_service_weigering_400(self) -> None:
        response = self._create(corrections=[{"line_index": 0, "new_quantity": 9}])
        self.assertEqual(response.status_code, 400)

    # --- Route vooraf ---------------------------------------------------

    def test_route_preview(self) -> None:
        response = self._post(
            "credit_note_route_preview",
            self.original,
            {"corrections": [{"line_index": 0, "new_quantity": 3}]},
        )
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertFalse(data["is_mollie"])
        self.assertEqual(data["amount_display"], "10,90")
        self.assertTrue(data["has_email"])
        self.assertTrue(data["reason"])

    def test_route_preview_toont_eerder_teruggestort_bedrag(self) -> None:
        self.original.is_paid = True
        self.original.save(update_fields=["is_paid"])
        payment = Payment.objects.create(
            invoice=self.original,
            amount=Decimal("27.25"),
            status="paid",
            mollie_payment_id="tr_eerder",
            paid_at=timezone.now(),
        )
        Refund.objects.create(payment=payment, amount=Decimal("5.45"), status="refunded")
        data = self._post(
            "credit_note_route_preview",
            self.original,
            {"corrections": [{"line_index": 0, "new_quantity": 4}]},
        ).json()
        self.assertTrue(data["is_mollie"])
        self.assertEqual(data["earlier_refunded_display"], "5,45")

    def test_route_preview_ongeldige_correctie(self) -> None:
        payloads: list[dict[str, Any]] = [
            {"corrections": []},
            {"corrections": [{"line_index": 0, "new_quantity": 9}]},
        ]
        for payload in payloads:
            with self.subTest(payload=payload):
                response = self._post("credit_note_route_preview", self.original, payload)
                self.assertEqual(response.status_code, 400)
        self.assertFalse(Invoice.objects.filter(is_credit_note=True).exists())

    def test_route_preview_bedrag_is_exact_het_creditbedrag(self) -> None:
        """Webshop incl. btw: browserrekensom week centen af; de server rekent zoals aanmaken."""
        with patch(MAIL):
            preview = self._post(
                "credit_note_route_preview",
                self.original,
                {"corrections": [{"line_index": 0, "new_quantity": 2}]},
            ).json()
            created = self._create(
                corrections=[{"line_index": 0, "new_quantity": 2}], send_mail=False
            ).json()
        self.assertEqual(preview["amount_display"], created["route"]["amount_display"])

    def test_terugbetaald(self) -> None:
        with patch(MAIL):
            self._create(send_mail=False)
        credit = self._credit()
        response = self._post("credit_refund_action", credit, {"action": "terugbetaald"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "refunded")
        self.assertIsNotNone(response.json()["refunded_at"])

    def test_opnieuw_zonder_mislukking_400(self) -> None:
        with patch(MAIL):
            self._create(send_mail=False)
        response = self._post("credit_refund_action", self._credit(), {"action": "opnieuw"})
        self.assertEqual(response.status_code, 400)

    def test_onbekende_actie_400(self) -> None:
        with patch(MAIL):
            self._create(send_mail=False)
        response = self._post("credit_refund_action", self._credit(), {"action": "betaald"})
        self.assertEqual(response.status_code, 400)

    def test_actie_op_gewone_factuur_404(self) -> None:
        response = self._post("credit_refund_action", self.original, {"action": "terugbetaald"})
        self.assertEqual(response.status_code, 404)

    def test_verversen(self) -> None:
        with patch(MAIL):
            self._create(send_mail=False)
        credit = self._credit()
        Refund.objects.create(
            payment=Payment.objects.create(
                invoice=self.original,
                amount=Decimal("27.25"),
                status="paid",
                mollie_payment_id="tr_refresh",
                paid_at=timezone.now(),
            ),
            amount=Decimal("10.90"),
            credit_note=credit,
            status=Refund.STATUS_PENDING,
            mollie_refund_id="re_refresh",
        )
        client = MagicMock()
        mollie_refund = MagicMock(spec=["id", "status"])
        mollie_refund.id = "re_refresh"
        mollie_refund.status = "refunded"
        client.payments.get.return_value.refunds.list.return_value = [mollie_refund]
        with patch("payments.refund_service.MollieClient", return_value=client):
            response = self._post("credit_refund_refresh", credit, {})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "refunded")

    # --- Misbruik -------------------------------------------------------

    def test_andere_tenant_krijgt_404(self) -> None:
        with patch(MAIL):
            self._create(send_mail=False)
        credit = self._credit()
        other = self.other_client
        for name, invoice, data in (
            (
                "invoice_create_credit_note",
                self.original,
                {"corrections": [{"line_index": 0, "new_quantity": 3}]},
            ),
            ("credit_refund_action", credit, {"action": "terugbetaald"}),
            ("credit_refund_refresh", credit, {}),
        ):
            with self.subTest(name=name):
                response = self._post(name, invoice, data, client=other)
                self.assertIn(response.status_code, (403, 404))
        response = self._post(
            "credit_note_route_preview",
            self.original,
            {"corrections": [{"line_index": 0, "new_quantity": 3}]},
            client=other,
        )
        self.assertIn(response.status_code, (403, 404))
        credit.refresh_from_db()
        self.assertIsNone(credit.refunded_at)
        self.assertEqual(Invoice.objects.filter(is_credit_note=True).count(), 1)

    def test_csrf_vereist(self) -> None:
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        response = self._post(
            "invoice_create_credit_note",
            self.original,
            {"corrections": [{"line_index": 0, "new_quantity": 3}]},
            client=csrf_client,
        )
        self.assertEqual(response.status_code, 403)
