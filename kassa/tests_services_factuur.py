"""Tests voor "Factuur sturen" in de kassa-Geschiedenis: service-laag."""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from customers.models import Customer
from kassa.services.factuur import factuur_gegevens, stuur_factuur
from orders.models import Order, OrderLine
from payments.models import Payment
from products.models import Product

SEND = "orders.services.invoice_email.send_invoice_email"
LINK = "orders.services.invoice_email.create_invoice_payment_link"


class KassaFactuurBase(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save()
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="KF1",
            is_active=True,
            vat_category=self.vat_laag,
        )

    def _order(self, *, betaald: bool = True, **kwargs: Any) -> Order:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "fulfilment_type": "pickup",
            "order_date": timezone.now(),
            "total": Decimal("10.90"),
            "payment_method": "mollie",
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("5.00"),
            total_price=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            tax_rate=Decimal("0.0900"),
        )
        if betaald:
            Payment.objects.create(
                order=order,
                amount=Decimal("10.90"),
                status="paid",
                method="ideal",
                paid_at=timezone.now(),
            )
        return order

    def _stuur(self, order: Order, **kwargs: Any) -> Any:
        data: dict[str, Any] = {
            "tenant": self.tenant,
            "order_id": order.pk,
            "email": "stichting@example.com",
            "naam": "Stichting Test",
            "adres": "Dorpsstraat 1",
            "postcode": "1234 AB",
            "plaats": "Korendorp",
        }
        data.update(kwargs)
        return stuur_factuur(**data)


@patch(LINK)
@patch(SEND, return_value=True)
class StuurFactuurServiceTests(KassaFactuurBase):
    def test_betaalde_order_krijgt_betaalde_factuur_met_ingevulde_gegevens(
        self, mock_send: MagicMock, mock_link: MagicMock
    ) -> None:
        order = self._order()
        with self.captureOnCommitCallbacks(execute=True):
            res = self._stuur(order)

        invoice = res.invoice
        invoice.refresh_from_db()
        self.assertTrue(res.nieuw)
        self.assertTrue(res.verstuurd)
        self.assertTrue(invoice.is_paid)
        mock_link.assert_not_called()
        mock_send.assert_called_once()
        snap = invoice.recipient_snapshot
        self.assertEqual(snap["company"], "Stichting Test")
        self.assertEqual(snap["email"], "stichting@example.com")
        self.assertIn("Dorpsstraat 1", " ".join(snap["address_lines"]))

    def test_tweede_keer_verstuurt_bestaande_factuur_zonder_nieuwe(
        self, mock_send: MagicMock, mock_link: MagicMock
    ) -> None:
        order = self._order()
        eerste = self._stuur(order).invoice
        tweede = self._stuur(order, naam="Andere naam")
        self.assertFalse(tweede.nieuw)
        self.assertEqual(tweede.invoice.pk, eerste.pk)
        self.assertEqual(tweede.invoice.recipient_snapshot["company"], "Stichting Test")
        self.assertEqual(mock_send.call_count, 2)

    def test_ongeldig_email_maakt_geen_factuur(
        self, mock_send: MagicMock, mock_link: MagicMock
    ) -> None:
        order = self._order()
        with self.assertRaisesMessage(ValueError, "Geen geldig e-mailadres."):
            self._stuur(order, email="geen-mail")
        order.refresh_from_db()
        self.assertIsNone(order.invoice_id)

    def test_niet_afgeronde_order_geweigerd(
        self, mock_send: MagicMock, mock_link: MagicMock
    ) -> None:
        order = self._order(status="ready_pickup")
        with self.assertRaises(ValueError):
            self._stuur(order)

    def test_order_van_andere_tenant_niet_gevonden(
        self, mock_send: MagicMock, mock_link: MagicMock
    ) -> None:
        vreemd = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="completed",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        with self.assertRaisesMessage(ValueError, "Bestelling niet gevonden."):
            self._stuur(vreemd)

    def test_balieklant_krijgt_ingevulde_naam_niet_de_systeemnaam(
        self, mock_send: MagicMock, mock_link: MagicMock
    ) -> None:
        balie = Customer.objects.create(tenant=self.tenant, name="Toonbank", is_system=True)
        order = self._order(customer=balie, fulfilment_type="counter", created_via="kassa")
        snap = self._stuur(order).invoice.recipient_snapshot
        self.assertEqual(snap["company"], "Stichting Test")
        self.assertEqual(snap["person"], "")


class FactuurGegevensTests(KassaFactuurBase):
    def test_voorinvulling_uit_de_klant(self) -> None:
        order = self._order()
        info = factuur_gegevens(tenant=self.tenant, order_id=order.pk)
        self.assertEqual(info["email"], self.customer.email)
        self.assertEqual(info["naam"], self.customer.name)
        self.assertEqual(info["invoice_number"], "")
        self.assertTrue(info["is_betaald"])

    def test_balieklant_geeft_lege_voorinvulling_ook_met_billing_defaults(self) -> None:
        # Zoals create_order het in productie doet: _apply_billing_defaults zet de
        # gegevens van de systeemklant op de order.
        balie = Customer.objects.create(
            tenant=self.tenant, name="Toonbankverkoop", email="balie@example.com", is_system=True
        )
        order = self._order(
            customer=balie,
            fulfilment_type="counter",
            billing_name="Toonbankverkoop",
            billing_email="balie@example.com",
        )
        info = factuur_gegevens(tenant=self.tenant, order_id=order.pk)
        self.assertEqual(info["naam"], "")
        self.assertEqual(info["email"], "")

    def test_onbetaalde_order_is_niet_al_betaald(self) -> None:
        order = self._order(betaald=False)
        info = factuur_gegevens(tenant=self.tenant, order_id=order.pk)
        self.assertFalse(info["is_betaald"])


@patch(LINK)
@patch(SEND, return_value=True)
class KoudeBlikRegressieTests(KassaFactuurBase):
    def test_split_kind_betaald_via_moeder_wordt_geweigerd(
        self, mock_send: MagicMock, mock_link: MagicMock
    ) -> None:
        order = self._order(betaald=False, paid_via_split_parent=True)
        with self.assertRaisesMessage(ValueError, "via de hoofdbestelling betaald"):
            self._stuur(order)
        mock_send.assert_not_called()

    def test_opnieuw_sturen_zet_open_factuur_van_betaalde_order_eerst_op_betaald(
        self, mock_send: MagicMock, mock_link: MagicMock
    ) -> None:
        from orders.services.invoice_service import create_invoice_for_order

        order = self._order(betaald=False)
        invoice = create_invoice_for_order(order, self.tenant)
        self.assertFalse(invoice.is_paid)
        Payment.objects.create(
            order=order,
            amount=Decimal("10.90"),
            status="paid",
            method="ideal",
            paid_at=timezone.now(),
        )

        res = self._stuur(order)

        res.invoice.refresh_from_db()
        self.assertFalse(res.nieuw)
        self.assertTrue(res.invoice.is_paid)


@patch(LINK)
@patch(SEND, return_value=True)
class StrengeEmailTests(KassaFactuurBase):
    def test_idn_domein_wordt_geweigerd(self, mock_send: MagicMock, mock_link: MagicMock) -> None:
        order = self._order()
        with self.assertRaisesMessage(ValueError, "Geen geldig e-mailadres."):
            self._stuur(order, email="info@xn--bcker-gra.example")
        mock_send.assert_not_called()
