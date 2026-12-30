"""Incasso-toestemming in de checkout-service (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_04).

De serializer is de buitendeur; deze tests bewijzen het fail-closed vangnet in de
service en het bewijs dat op de intentie komt te staan. Zie
``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from api.tests._base import OrderCreateEndpointTestBase
from orders.models import Order
from orders.services.webshop_checkout import (
    CheckoutValidationError,
    place_webshop_order,
    replay_webshop_order,
)
from recurring_orders.models import RecurringCheckoutIntent
from recurring_orders.services.consent import (
    DIRECT_DEBIT_CONSENT_REQUIRED,
    DIRECT_DEBIT_CONSENT_VERSION,
    consent_text_for,
)

_REFUSAL = "orders.services.webshop_checkout.direct_debit_refusal_reason"
_OUTCOME = "recurring_orders.services.checkout_activation.handle_checkout_intent_outcome"
_PAYMENT_SERVICE = "orders.services.webshop_checkout.PaymentService"
_ENSURE_CUSTOMER = "recurring_orders.services.checkout_first_payment.ensure_mollie_customer"


class CheckoutConsentServiceTests(OrderCreateEndpointTestBase):
    """Ingelogde klant kiest incasso; zonder vinkje komt er niets."""

    def setUp(self) -> None:
        super().setUp()
        self.user = User.objects.create(username="toestemming")
        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.existing_customer,
            tenant=self.tenant,
            allows_on_account=False,
        )
        self.existing_customer.price_category = self.retail
        self.existing_customer.save(update_fields=["price_category"])
        for target, value in ((_REFUSAL, None), (_OUTCOME, None), (_ENSURE_CUSTOMER, "cst_klant")):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        # Incasso start met iDEAL: afhalen of bitcoin mag niet (13 sep 2026).
        service = patch(_PAYMENT_SERVICE)
        service_cls = service.start()
        self.addCleanup(service.stop)
        service_cls.return_value.create_payment.return_value = (
            MagicMock(),
            "https://mollie.test/checkout",
        )

    def _data(self, **intent: Any) -> dict[str, Any]:
        data = self._pickup_order_data()
        pickup_date = date.fromisoformat(data["pickup_date"])
        data["pickup_date"] = pickup_date
        data["payment_method"] = "mollie"
        data["recurring_intent"] = {
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": pickup_date + timedelta(days=7),
            "payment_method": "direct_debit",
            **intent,
        }
        return data

    def _place(self, data: dict[str, Any], **kwargs: Any) -> Any:
        return place_webshop_order(
            tenant=self.tenant,
            data=data,
            account=self.account,
            idempotency_key=kwargs.pop("idempotency_key", None),
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
            **kwargs,
        )

    def test_zonder_toestemming_geen_order(self) -> None:
        for consent in ({}, {"direct_debit_consent": False}, {"direct_debit_consent": "true"}):
            with self.subTest(consent=consent):
                with self.assertRaisesMessage(
                    CheckoutValidationError, DIRECT_DEBIT_CONSENT_REQUIRED
                ):
                    self._place(self._data(**consent))
        self.assertFalse(Order.objects.exists())
        self.assertFalse(RecurringCheckoutIntent.objects.exists())

    def test_met_toestemming_staat_het_bewijs_op_de_intentie(self) -> None:
        result = self._place(self._data(direct_debit_consent=True), client_ip="203.0.113.9")

        intent = RecurringCheckoutIntent.objects.get(source_order=result.order)
        snapshot = intent.consent_snapshot
        self.assertEqual(intent.consent_ip, "203.0.113.9")
        self.assertEqual(snapshot["versie"], DIRECT_DEBIT_CONSENT_VERSION)
        self.assertEqual(snapshot["tekst"], consent_text_for(self.tenant))
        self.assertIn(self.tenant.name, snapshot["tekst"])
        self.assertEqual(snapshot["bedrag"], str(result.order.total))
        # Sinds COMMIT_60 staat de vastgelegde getoonde tekst er ook bij (`getoond`).
        regel = snapshot["regels"][0]
        self.assertEqual((regel["aantal"], regel["naam"]), (2, self.product.name))
        self.assertEqual(regel["getoond"]["product"]["text"], self.product.name)
        self.assertEqual(len(snapshot["regels"]), 1)
        self.assertEqual(snapshot["ritme"]["frequentie"], "weekly")
        self.assertEqual(snapshot["ritme"]["startdatum"], str(intent.start_date))

    def test_op_rekening_vraagt_geen_toestemming_en_bewaart_geen_bewijs(self) -> None:
        self.account.allows_on_account = True
        self.account.save(update_fields=["allows_on_account"])

        result = self._place(self._data(payment_method="on_account"), client_ip="203.0.113.9")

        intent = RecurringCheckoutIntent.objects.get(source_order=result.order)
        self.assertEqual(intent.consent_snapshot, {})

    def test_replay_laat_het_eerste_bewijs_staan(self) -> None:
        key = str(uuid4())
        data = self._data(direct_debit_consent=True)
        first = self._place(data, idempotency_key=key, client_ip="203.0.113.9")

        replay_webshop_order(
            self.tenant,
            key,
            recurring_intent=data["recurring_intent"],
            account=self.account,
            client_ip="198.51.100.1",
        )

        intent = RecurringCheckoutIntent.objects.get(source_order=first.order)
        self.assertEqual(intent.consent_ip, "203.0.113.9")

    def test_replay_zonder_toestemming_wordt_geweigerd(self) -> None:
        key = str(uuid4())
        self._place(self._data(direct_debit_consent=True), idempotency_key=key)

        with self.assertRaisesMessage(CheckoutValidationError, DIRECT_DEBIT_CONSENT_REQUIRED):
            replay_webshop_order(
                self.tenant,
                key,
                recurring_intent=self._data()["recurring_intent"],
                account=self.account,
            )
