"""Aanvullende HTTP-ketens: dezelfde sleutel veroorzaakt geen tweede bijwerking."""

from datetime import timedelta
from decimal import Decimal
from typing import Any, cast
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.test import override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Order, PickupLocation, ReceptMail
from payments.models import DirectDebitMandate, Payment, TenantPaymentSettings
from products.models import Product, ProductPrice
from recurring_orders.models import OrderSchedule, RecurringCheckoutIntent


@override_settings(RATELIMIT_ENABLE=False)
class CheckoutChainContractTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.logout()
        self.tenant.mollie_api_key = "test_chain_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.price_category.allowed_payment_methods = ["mollie", "cod", "bitcoin"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Ketenbrood", is_active=True, vat_category=self.vat_laag
        )
        self.price = ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("5.00")
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.confirm = self.mock(
            "orders.services._order_confirmation_email.enqueue_order_confirmation", True
        )
        self.mock("orders.services._order_status_email.enqueue_new_order_notification", True)
        self.queue = self.mock("notifications.email_queue.enqueue.enqueue", True)
        self.mock("api.views.webshop_order.verify_turnstile", True)
        self.mock("orders.services.webshop_checkout.is_pickup_date_available", True)
        self.provider = self.mock("orders.services.webshop_checkout.PaymentService").return_value
        self.provider.get_pending_checkout_url.return_value = None
        guard = patch(
            "requests.sessions.Session.request", side_effect=AssertionError("Geen extern HTTP")
        )
        guard.start()
        self.addCleanup(guard.stop)

    def mock(self, target: str, value: Any = None) -> MagicMock:
        patcher = patch(target)
        result = cast(MagicMock, patcher.start())
        if value is not None:
            result.return_value = value
        self.addCleanup(patcher.stop)
        return result

    def payload(self, **overrides: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "customer_name": "Testkoper",
            "customer_email": "koper@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 1}],
            "fulfilment_type": "pickup",
            "payment_method": "mollie",
            "pickup_date": (timezone.localdate() + timedelta(days=7)).isoformat(),
            "pickup_location_id": self.location.pk,
            "idempotency_key": str(uuid4()),
        }
        data.update(overrides)
        return data

    def submit_and_replay(
        self, data: dict[str, Any]
    ) -> tuple[Order, dict[str, Any], dict[str, Any]]:
        with self.captureOnCommitCallbacks(execute=True):
            first = self.client.post(
                "/api/orders/", data, content_type="application/json", HTTP_HOST=self.TENANT_DOMAIN
            )
        with self.captureOnCommitCallbacks(execute=True):
            replay = self.client.post(
                "/api/orders/", data, content_type="application/json", HTTP_HOST=self.TENANT_DOMAIN
            )
        self.assertEqual(
            (first.status_code, replay.status_code), (201, 200), (first.content, replay.content)
        )
        a, b = first.json(), replay.json()
        for key in ("order_id", "order_number", "tracking_token", "total", "total_tax"):
            self.assertEqual(a[key], b[key], key)
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), 1)
        return Order.objects.get(pk=a["order_id"]), a, b

    def test_bitcoin_replay_has_one_invoice_and_no_confirmation(self) -> None:
        self.tenant.bitcoin_enabled = True
        self.tenant.save(update_fields=["bitcoin_enabled"])
        settings, _ = TenantPaymentSettings.objects.get_or_create(tenant=self.tenant)
        settings.btcpay_server_url = "https://btcpay.example.com"
        settings.btcpay_store_id = "chainstore123"
        settings.btcpay_api_key = "test_chain_token"
        settings.btcpay_webhook_secret = "test_chain_secret"
        settings.save()
        self.mock("payments.services_btcpay.BtcpayService.health_ok", True)
        invoice = self.mock("payments.services_btcpay.BtcpayService.create_invoice")

        def create(order: Order, redirect_url: str) -> tuple[Payment, str]:
            payment = Payment.objects.create(
                order=order,
                amount=order.total,
                status="pending",
                method="bitcoin",
                btcpay_invoice_id="chain-invoice",
            )
            return payment, "https://btcpay.example.com/i/chain-invoice"

        invoice.side_effect = create
        order, first, replay = self.submit_and_replay(self.payload(payment_method="bitcoin"))
        invoice.assert_called_once()
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)
        self.assertEqual(order.status, "pending")
        self.assertEqual(first["checkout_url"], "https://btcpay.example.com/i/chain-invoice")
        # Bestaand contract: alleen de Mollie-replay haalt een betaal-URL op.
        self.assertNotIn("checkout_url", replay)
        self.confirm.assert_not_called()
        self.provider.create_payment.assert_not_called()

    def test_zero_amount_replay_confirms_once_without_provider_start(self) -> None:
        self.price.price = Decimal("0")
        self.price.save(update_fields=["price"])
        order, _, _ = self.submit_and_replay(self.payload())
        self.assertEqual((order.total, order.status), (Decimal("0"), "processing"))
        self.assertIsNotNone(order.confirmation_email_sent_at)
        self.confirm.assert_called_once()
        self.assertFalse(Payment.objects.filter(order=order).exists())
        self.provider.create_payment.assert_not_called()

    def test_digital_replay_queues_one_recipe_without_payment(self) -> None:
        # Alleen de bestandsreferentie is nodig: de mailqueue wordt volledig afgevangen.
        self.product.is_digitaal = True
        self.product.download_bestand = "test-recept.pdf"
        self.product.save(update_fields=["is_digitaal", "download_bestand"])
        data = self.payload(fulfilment_type="digital")
        data.pop("pickup_date")
        data.pop("pickup_location_id")
        order, _, _ = self.submit_and_replay(data)
        self.assertEqual(
            (order.total, order.status, order.payment_method), (Decimal("0"), "completed", "")
        )
        self.assertEqual(
            ReceptMail.objects.filter(tenant=self.tenant, order_line__order=order).count(), 1
        )
        recipe_calls = [
            c for c in self.queue.call_args_list if c.kwargs.get("mail_type") == "recept_download"
        ]
        self.assertEqual(len(recipe_calls), 1)
        self.assertEqual(
            recipe_calls[0].kwargs["context_ids"], {"order_line_id": order.lines.get().pk}
        )
        self.assertFalse(Payment.objects.filter(order=order).exists())
        self.provider.create_payment.assert_not_called()
        self.confirm.assert_not_called()

    def test_guest_direct_debit_replay_preserves_first_payment_and_consent(self) -> None:
        self.tenant.direct_debit_enabled = True
        self.tenant.save(update_fields=["direct_debit_enabled"])
        self.mock("recurring_orders.services.mandate.verify_direct_debit_ready", True)
        self.mock(
            "recurring_orders.services.checkout_first_payment.ensure_mollie_customer", "cst_chain"
        )
        url = "https://mollie.example.com/chain"
        self.provider.get_pending_checkout_url.return_value = url

        def create(**kwargs: Any) -> tuple[Payment, str]:
            payment = kwargs["payment"]
            self.assertTrue(DirectDebitMandate.objects.filter(first_payment=payment).exists())
            payment.mollie_payment_id = "tr_chain"
            payment.save(update_fields=["mollie_payment_id"])
            return payment, url

        self.provider.create_payment.side_effect = create
        data = self.payload(
            recurring_intent={
                "frequency": "weekly",
                "weekday_mask": [],
                "interval_days": None,
                "start_date": (timezone.localdate() + timedelta(days=14)).isoformat(),
                "payment_method": "direct_debit",
                "direct_debit_consent": True,
            }
        )
        order, first, replay = self.submit_and_replay(data)
        self.assertEqual((first["checkout_url"], replay["checkout_url"]), (url, url))
        intent = RecurringCheckoutIntent.objects.get(tenant=self.tenant, source_order=order)
        mandate = DirectDebitMandate.objects.get(tenant=self.tenant, customer=order.customer)
        self.assertEqual(mandate.status, "awaiting_activation")
        self.assertEqual(mandate.confirmation_snapshot, intent.consent_snapshot)
        self.assertTrue(intent.consent_snapshot)
        self.assertTrue(intent.requires_activation)
        assert mandate.first_payment is not None
        self.assertEqual(mandate.first_payment.order_id, order.pk)
        self.assertEqual(Payment.objects.filter(order=order).count(), 1)
        self.assertFalse(OrderSchedule.objects.filter(tenant=self.tenant).exists())
        self.provider.create_payment.assert_called_once()
        kwargs = self.provider.create_payment.call_args.kwargs
        self.assertEqual(
            (kwargs["sequence_type"], kwargs["method"], kwargs["mollie_customer_id"]),
            ("first", "ideal", "cst_chain"),
        )
        self.confirm.assert_not_called()
