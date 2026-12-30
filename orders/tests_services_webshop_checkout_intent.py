from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import override_settings

from accounts.models import CustomerAccount
from api.tests._base import OrderCreateEndpointTestBase
from core.models import Tenant
from orders.models import Order
from orders.services.checkout_payment_validation import block_cod_bij_bezorgen
from orders.services.webshop_checkout import (
    CheckoutValidationError,
    place_webshop_order,
    replay_webshop_order,
)
from products.models import ProductPrice
from recurring_orders.models import (
    INTENT_STATUS_ACTIVATED,
    INTENT_STATUS_PENDING,
    OrderSchedule,
    RecurringCheckoutIntent,
)
from recurring_orders.services.checkout_intent import CheckoutIntentValidationError
from recurring_orders.services.create import create_schedule

ACCOUNT_ERROR = "Herhaalintentie hoort niet bij dit klantaccount."
PICKUP_ERROR = "Alleen een afhaalbestelling kan worden herhaald."


class CheckoutIntentServiceTests(OrderCreateEndpointTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.user = User.objects.create(username="checkout-service")
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.existing_customer,
            tenant=self.tenant,
            allows_on_account=True,
        )
        self.existing_customer.price_category = self.retail
        self.existing_customer.save(update_fields=["price_category"])

    def _data(self, **overrides: Any) -> dict[str, Any]:
        data = self._pickup_order_data()
        pickup_date = date.fromisoformat(data["pickup_date"])
        data["pickup_date"] = pickup_date
        data["recurring_intent"] = {
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": pickup_date + timedelta(days=7),
            "payment_method": "",
        }
        data.update(overrides)
        return data

    def _place(self, *, tenant: Any = None, account: Any = None, data: Any = None) -> Any:
        return place_webshop_order(
            tenant=tenant or self.tenant,
            data=data or self._data(),
            account=self.account if account is None else account,
            idempotency_key=None,
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
        )

    def test_vreemde_tenant_faalt_voor_ordercreatie(self) -> None:
        other_tenant = Tenant.objects.create(name="Andere bakker", slug="andere-bakker")
        with self.assertRaisesMessage(CheckoutValidationError, ACCOUNT_ERROR):
            self._place(tenant=other_tenant)
        self.assertFalse(Order.objects.for_tenant(other_tenant).exists())

    def testblock_cod_bij_bezorgen(self) -> None:
        with self.assertRaisesMessage(CheckoutValidationError, "niet beschikbaar"):
            block_cod_bij_bezorgen({"payment_method": "cod", "fulfilment_type": "delivery"})
        for betaalwijze, soort in (("cod", "pickup"), ("mollie", "delivery"), ("", "delivery")):
            block_cod_bij_bezorgen({"payment_method": betaalwijze, "fulfilment_type": soort})

    def test_delivery_faalt_ook_bij_serializeromzeiling(self) -> None:
        data = self._data(fulfilment_type="delivery", pickup_date=None, payment_method="mollie")
        with self.assertRaisesMessage(CheckoutValidationError, PICKUP_ERROR):
            self._place(data=data)
        self.assertFalse(Order.objects.filter(customer=self.existing_customer).exists())

    def test_intentiefout_rolt_nieuwe_order_atomair_terug(self) -> None:
        failure = patch(
            "orders.services.webshop_checkout.save_checkout_intent",
            side_effect=CheckoutIntentValidationError("ongeldig"),
        )
        with failure, self.assertRaises(CheckoutValidationError):
            self._place()
        self.assertFalse(Order.objects.exists())

    def test_cod_activeert_na_succesvolle_orderacceptatie(self) -> None:
        result = self._place()

        intent = result.order.recurring_checkout_intent
        self.assertEqual(intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(OrderSchedule.objects.filter(template_order=result.order).count(), 1)

    def test_on_account_activeert_na_succesvolle_orderacceptatie(self) -> None:
        result = self._place(
            data=self._data(
                payment_method="on_account", customer_email=self.existing_customer.email
            )
        )

        intent = result.order.recurring_checkout_intent
        self.assertEqual(intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(OrderSchedule.objects.filter(template_order=result.order).count(), 1)
        self.assertEqual(result.order.customer, self.existing_customer)

    @patch("orders.services.webshop_checkout.PaymentService")
    def test_eur_nul_activeert_zonder_providercall(self, mock_payment: Any) -> None:
        ProductPrice.objects.filter(product=self.product, category=self.retail).update(price="0.00")
        self.tenant.mollie_api_key = "test_key"
        self.tenant.save(update_fields=["mollie_api_key"])

        result = self._place(data=self._data(payment_method="mollie"))

        intent = result.order.recurring_checkout_intent
        self.assertEqual(result.order.status, "processing")
        self.assertEqual(intent.status, INTENT_STATUS_ACTIVATED)
        mock_payment.return_value.create_payment.assert_not_called()

    @patch(
        "recurring_orders.services.checkout_activation.create_schedule",
        side_effect=RuntimeError("schedule stuk"),
    )
    def test_activatiefout_laat_cod_order_geaccepteerd(self, _mock_create: Any) -> None:
        result = self._place()

        intent = result.order.recurring_checkout_intent
        self.assertTrue(Order.objects.filter(pk=result.order.pk, status="processing").exists())
        self.assertEqual(intent.status, INTENT_STATUS_PENDING)
        self.assertFalse(OrderSchedule.objects.filter(template_order=result.order).exists())

    def test_cod_activatiefout_herstelt_via_idempotency_replay(self) -> None:
        key = "250954c8-307e-4ddd-a8ec-486696d5eca7"
        with patch(
            "recurring_orders.services.checkout_activation.create_schedule",
            side_effect=RuntimeError("schedule tijdelijk stuk"),
        ):
            result = place_webshop_order(
                tenant=self.tenant,
                data=self._data(),
                account=self.account,
                idempotency_key=key,
                session_key=None,
                build_absolute_uri=lambda path: f"https://shop.example.com{path}",
            )

        intent = RecurringCheckoutIntent.objects.get(source_order=result.order)
        self.assertEqual(intent.status, INTENT_STATUS_PENDING)

        replay = replay_webshop_order(
            self.tenant,
            key,
            recurring_intent=self._data()["recurring_intent"],
            account=self.account,
        )

        self.assertIsNotNone(replay)
        intent.refresh_from_db()
        self.assertEqual(intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(OrderSchedule.objects.filter(template_order=result.order).count(), 1)

    @override_settings(ALLOWED_HOSTS=["*"])
    def test_cod_activatiefout_herstelt_op_normale_bevestigingspagina(self) -> None:
        attempts = 0

        def flaky_create_schedule(**kwargs: Any) -> Any:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("schedule tijdelijk stuk")
            return create_schedule(**kwargs)

        with patch(
            "recurring_orders.services.checkout_activation.create_schedule",
            side_effect=flaky_create_schedule,
        ):
            result = self._place()
            intent = RecurringCheckoutIntent.objects.get(source_order=result.order)
            self.assertEqual(intent.status, INTENT_STATUS_PENDING)
            self.tenant.domain = "checkout-intent.test"
            self.tenant.domain_verified = True
            self.tenant.save(update_fields=["domain", "domain_verified"])

            response = self.client.get(
                f"/bevestiging/{result.plain_token}/",
                HTTP_HOST=self.tenant.domain,
            )

        self.assertEqual(response.status_code, 200, response.content.decode())
        intent.refresh_from_db()
        self.assertEqual(intent.status, INTENT_STATUS_ACTIVATED)
        self.assertEqual(OrderSchedule.objects.filter(template_order=result.order).count(), 1)
