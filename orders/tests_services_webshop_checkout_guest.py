"""Herhaalwens van een gast in de checkout (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_07).

Een gast mag alleen met incasso, toestemming, iDEAL en een bedrag boven nul. De
wens komt op het klantrecord uit de gewone lookup, maar hergebruikt nooit een
bestaande machtiging en start nooit een herhaling: dat gebeurt pas na de klik in
de mail. De respons verraadt niet of het e-mailadres al bekend is. Zie
``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from api.tests._base import OrderCreateEndpointTestBase
from core.models import Tenant
from customers.models import Customer
from orders.models import Order
from orders.services.webshop_checkout import (
    CheckoutValidationError,
    place_webshop_order,
    replay_webshop_order,
)
from orders.services.webshop_checkout_guest import (
    GUEST_NEEDS_DIRECT_DEBIT,
    GUEST_NEEDS_IDEAL,
    GUEST_NOT_AVAILABLE,
    RECURRING_NO_COD_OR_BITCOIN,
    ZERO_TOTAL,
    guest_recurring_refusal,
    recurring_payment_refusal,
    recurring_total_refusal,
)
from payments.models import DirectDebitMandate, Payment
from products.models import PriceCategory, ProductPrice
from recurring_orders.models import OrderSchedule, RecurringCheckoutIntent
from recurring_orders.services.checkout_activation import handle_checkout_intent_outcome
from recurring_orders.services.consent import DIRECT_DEBIT_CONSENT_REQUIRED

_READY = "recurring_orders.services.mandate.verify_direct_debit_ready"
_PAYMENT_SERVICE = "orders.services.webshop_checkout.PaymentService"
_ENSURE_CUSTOMER = "recurring_orders.services.checkout_first_payment.ensure_mollie_customer"


class GuestCheckoutFixture(OrderCreateEndpointTestBase):
    """Bakkerij met incasso aan en een gemockte Mollie."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.direct_debit_enabled = True
        self.tenant.save(update_fields=["direct_debit_enabled"])
        for target in (_READY, _PAYMENT_SERVICE, _ENSURE_CUSTOMER):
            patcher = patch(target)
            mock = patcher.start()
            self.addCleanup(patcher.stop)
            if target == _READY:
                mock.return_value = True
            elif target == _ENSURE_CUSTOMER:
                mock.return_value = "cst_gast"
            else:
                mock.return_value.create_payment.return_value = (
                    MagicMock(),
                    "https://mollie.test/checkout",
                )

    def _data(self, *, email: str = "nieuw@example.com", **overrides: Any) -> dict[str, Any]:
        data = self._pickup_order_data()
        pickup_date = date.fromisoformat(data["pickup_date"])
        data.update(
            pickup_date=pickup_date,
            payment_method="mollie",
            customer_email=email,
            recurring_intent={
                "frequency": "weekly",
                "weekday_mask": [],
                "interval_days": None,
                "start_date": pickup_date + timedelta(days=7),
                "payment_method": "direct_debit",
                "direct_debit_consent": True,
            },
        )
        data.update(overrides)
        return data

    def _place(self, data: dict[str, Any], *, account: Any = None, key: str | None = None) -> Any:
        return place_webshop_order(
            tenant=self.tenant,
            data=data,
            account=account,
            idempotency_key=key,
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
        )


class GuestCheckoutRefusalTests(GuestCheckoutFixture):
    """Elke andere combinatie geeft een nette 400 en laat niets achter."""

    def _intent(self, **overrides: Any) -> dict[str, Any]:
        intent: dict[str, Any] = dict(self._data()["recurring_intent"])
        intent.update(overrides)
        return intent

    def test_weigeringen_met_vaste_tekst(self) -> None:
        gevallen: list[tuple[dict[str, Any], str]] = [
            (
                {"recurring_intent": self._intent(payment_method="on_account")},
                GUEST_NEEDS_DIRECT_DEBIT,
            ),
            ({"recurring_intent": self._intent(payment_method="")}, GUEST_NEEDS_DIRECT_DEBIT),
            (
                {"recurring_intent": self._intent(direct_debit_consent=False)},
                DIRECT_DEBIT_CONSENT_REQUIRED,
            ),
            ({"payment_method": "cod"}, GUEST_NEEDS_IDEAL),
            ({"payment_method": "on_account"}, GUEST_NEEDS_IDEAL),
            ({"payment_method": "bitcoin"}, GUEST_NEEDS_IDEAL),
        ]
        for overrides, tekst in gevallen:
            with self.subTest(overrides=overrides):
                with self.assertRaisesMessage(CheckoutValidationError, tekst) as ctx:
                    self._place(self._data(**overrides))
                self.assertEqual(ctx.exception.status, 400)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(RecurringCheckoutIntent.objects.exists())

    def test_dichte_bakkerijpoort(self) -> None:
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])

        with self.assertRaisesMessage(CheckoutValidationError, GUEST_NOT_AVAILABLE):
            self._place(self._data())
        self.assertFalse(Order.objects.exists())

    def test_nul_euro_rolt_de_order_terug(self) -> None:
        ProductPrice.objects.filter(product=self.product, category=self.retail).update(
            price=Decimal("0.00")
        )

        with self.assertRaisesMessage(CheckoutValidationError, ZERO_TOTAL):
            self._place(self._data())
        self.assertFalse(Order.objects.exists())
        self.assertFalse(RecurringCheckoutIntent.objects.exists())

    def test_pure_regels(self) -> None:
        intent = self._intent()
        self.assertIsNone(
            guest_recurring_refusal(
                tenant=self.tenant, recurring_intent=intent, order_payment_method="mollie"
            )
        )
        self.assertEqual(
            guest_recurring_refusal(
                tenant=self.tenant,
                recurring_intent={**intent, "direct_debit_consent": "true"},
                order_payment_method="mollie",
            ),
            DIRECT_DEBIT_CONSENT_REQUIRED,
        )
        self.assertEqual(recurring_total_refusal(Decimal("0.00")), ZERO_TOTAL)
        self.assertEqual(recurring_total_refusal(None), ZERO_TOTAL)
        self.assertIsNone(recurring_total_refusal(Decimal("0.01")))


class GuestCheckoutIntentTests(GuestCheckoutFixture):
    """Wat er wel ontstaat: een order met een wens die op activatie wacht."""

    def test_gast_krijgt_wens_met_activatieplicht(self) -> None:
        result = self._place(self._data())

        intent = RecurringCheckoutIntent.objects.get(source_order=result.order)
        self.assertTrue(intent.requires_activation)
        self.assertEqual(intent.status, "pending")
        self.assertEqual(intent.customer_id, result.order.customer_id)
        self.assertTrue(intent.consent_snapshot)
        self.assertEqual(result.checkout_url, "https://mollie.test/checkout")
        self.assertFalse(OrderSchedule.objects.exists())

    def test_adres_van_klant_met_geldige_machtiging_hergebruikt_niets(self) -> None:
        """Misbruik: een vreemde met het adres van een vaste klant zet diens machtiging niet aan het werk."""
        self.existing_customer.mollie_customer_id = "cst_echt"
        self.existing_customer.save(update_fields=["mollie_customer_id"])
        echte = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.existing_customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_echt",
        )

        result = self._place(self._data(email=self.existing_customer.email))
        intent = RecurringCheckoutIntent.objects.get(source_order=result.order)
        self.assertEqual(intent.customer_id, self.existing_customer.pk)
        self.assertTrue(intent.requires_activation)

        # Ook als de betaling binnenkomt: geen herhaling, machtiging onaangeroerd.
        Order.objects.filter(pk=result.order.pk).update(status="processing")
        Payment.objects.create(order=result.order, amount=result.order.total, status="paid")
        handle_checkout_intent_outcome(result.order.pk, "paid")

        intent.refresh_from_db()
        echte.refresh_from_db()
        self.assertNotEqual(intent.status, "activated")
        self.assertFalse(OrderSchedule.objects.filter(is_active=True).exists())
        self.assertEqual(echte.status, DirectDebitMandate.STATUS_VALID)
        self.assertIsNone(echte.schedule_id)

    def test_respons_gelijk_voor_bekend_en_onbekend_adres(self) -> None:
        turnstile = patch("api.views.webshop_order.verify_turnstile", return_value=True)
        turnstile.start()
        self.addCleanup(turnstile.stop)

        antwoorden = []
        for email in (self.existing_customer.email, "onbekend@example.com"):
            data = self._data(email=email)
            data["pickup_date"] = data["pickup_date"].isoformat()
            data["recurring_intent"]["start_date"] = data["recurring_intent"][
                "start_date"
            ].isoformat()
            data["idempotency_key"] = str(uuid4())
            antwoorden.append(self.client.post("/api/orders/", data, format="json"))

        bekend, onbekend = antwoorden
        self.assertEqual((bekend.status_code, onbekend.status_code), (201, 201))
        self.assertEqual(set(bekend.json()), set(onbekend.json()))
        self.assertNotIn(self.existing_customer.email, bekend.content.decode())

    def test_klant_van_andere_bakkerij_wordt_nooit_gekoppeld(self) -> None:
        andere = Tenant.objects.create(name="Andere bakker", slug="andere-gast")
        PriceCategory.objects.get_or_create(
            tenant=andere, slug="retail", defaults={"name": "Retail", "is_default": True}
        )
        vreemd = Customer.objects.create(tenant=andere, name="Elders", email="elders@example.com")

        result = self._place(self._data(email="elders@example.com"))

        self.assertNotEqual(result.order.customer_id, vreemd.pk)
        self.assertEqual(result.order.customer.tenant_id, self.tenant.pk)

    def test_replay_is_idempotent(self) -> None:
        key = str(uuid4())
        data = self._data()
        first = self._place(data, key=key)

        replay = replay_webshop_order(
            self.tenant, key, recurring_intent=data["recurring_intent"], account=None
        )

        assert replay is not None
        self.assertEqual(replay.order.pk, first.order.pk)
        self.assertEqual(RecurringCheckoutIntent.objects.count(), 1)

    def test_ingelogde_klant_zonder_machtiging_heeft_geen_activatieplicht(self) -> None:
        user = User.objects.create(username="ingelogd-gast-test")
        account = CustomerAccount.objects.create(
            user=user, customer=self.existing_customer, tenant=self.tenant, allows_on_account=False
        )
        self.existing_customer.email = "ingelogd@example.com"
        self.existing_customer.save(update_fields=["email"])

        result = self._place(self._data(), account=account)

        intent = RecurringCheckoutIntent.objects.get(source_order=result.order)
        self.assertFalse(intent.requires_activation)
        self.assertEqual(intent.customer_id, self.existing_customer.pk)


class RecurringPaymentRefusalTests(GuestCheckoutFixture):
    """13 sep 2026: incasso nooit met afhalen of bitcoin, ook ingelogd; op rekening mag het."""

    def _account(self) -> CustomerAccount:
        user = User.objects.create(username="ingelogd-betaalwijze")
        self.existing_customer.email = "betaalwijze@example.com"
        self.existing_customer.save(update_fields=["email"])
        return CustomerAccount.objects.create(
            user=user, customer=self.existing_customer, tenant=self.tenant, allows_on_account=True
        )

    def test_regel(self) -> None:
        for order, herhaling, verwacht in (
            ("cod", "direct_debit", RECURRING_NO_COD_OR_BITCOIN),
            ("bitcoin", "direct_debit", RECURRING_NO_COD_OR_BITCOIN),
            ("mollie", "direct_debit", None),
            ("cod", "on_account", None),
            ("bitcoin", "", None),
        ):
            with self.subTest(order=order, herhaling=herhaling):
                self.assertEqual(recurring_payment_refusal(order, herhaling), verwacht)

    def test_ingelogd_met_afhalen_of_bitcoin_geweigerd_zonder_order(self) -> None:
        account = self._account()

        for methode in ("cod", "bitcoin"):
            with self.subTest(methode=methode):
                with self.assertRaisesMessage(
                    CheckoutValidationError, RECURRING_NO_COD_OR_BITCOIN
                ) as ctx:
                    self._place(self._data(payment_method=methode), account=account)
                self.assertEqual(ctx.exception.status, 400)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(RecurringCheckoutIntent.objects.exists())

    def test_buitendeur_ingelogd_met_afhalen(self) -> None:
        account = self._account()
        turnstile = patch("api.views.webshop_order.verify_turnstile", return_value=True)
        turnstile.start()
        self.addCleanup(turnstile.stop)
        self.client.force_login(account.user)
        data = self._data(payment_method="cod")
        data["pickup_date"] = data["pickup_date"].isoformat()
        data["recurring_intent"]["start_date"] = data["recurring_intent"]["start_date"].isoformat()

        response = self.client.post("/api/orders/", data, format="json")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["recurring_intent"], [RECURRING_NO_COD_OR_BITCOIN])
        self.assertFalse(Order.objects.exists())


class GuestCheckoutSerializerDoorTests(GuestCheckoutFixture):
    """De buitendeur geeft dezelfde tekst als het vangnet, vóór er een order is."""

    def setUp(self) -> None:
        super().setUp()
        turnstile = patch("api.views.webshop_order.verify_turnstile", return_value=True)
        turnstile.start()
        self.addCleanup(turnstile.stop)

    def _post(self, **overrides: Any) -> Any:
        data = self._data(**overrides)
        data["pickup_date"] = data["pickup_date"].isoformat()
        intent = data["recurring_intent"]
        intent["start_date"] = intent["start_date"].isoformat()
        return self.client.post("/api/orders/", data, format="json")

    def test_gast_met_cod_krijgt_ideal_tekst(self) -> None:
        response = self._post(payment_method="cod")

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["recurring_intent"], [GUEST_NEEDS_IDEAL])
        self.assertFalse(Order.objects.exists())

    def test_gast_per_keer_krijgt_incasso_tekst(self) -> None:
        intent = dict(self._data()["recurring_intent"], payment_method="")

        response = self._post(recurring_intent=intent)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["recurring_intent"], [GUEST_NEEDS_DIRECT_DEBIT])
        self.assertFalse(Order.objects.exists())
