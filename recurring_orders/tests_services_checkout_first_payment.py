"""Checkoutbetaling als eerste incassobetaling (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_08).

Geldpad. De machtiging hangt aan de betaling vóór de Mollie-call, zodat een snelle
webhook hem altijd vindt; een gast krijgt ``awaiting_activation``, een ingelogde
klant zonder lopende machtiging ``pending``. Een klant met een eigen machtiging
betaalt gewoon. Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from mollie.api.error import RequestError

from accounts.models import CustomerAccount
from orders.models import Order
from orders.services.webshop_checkout import replay_webshop_order
from orders.tests_services_webshop_checkout_guest import GuestCheckoutFixture
from payments.models import DirectDebitMandate, Payment
from recurring_orders.models import RecurringCheckoutIntent
from recurring_orders.services.checkout_first_payment import (
    checkout_needs_first_payment,
    start_checkout_first_payment,
)


def _first_payment_order_id(mandate: DirectDebitMandate) -> int | None:
    payment = mandate.first_payment
    assert payment is not None, "machtiging zonder eerste betaling"
    return payment.order_id


_ENSURE = "recurring_orders.services.checkout_first_payment.ensure_mollie_customer"


class CheckoutFirstPaymentTests(GuestCheckoutFixture):
    """Wie een first payment krijgt, en in welke volgorde alles ontstaat."""

    def setUp(self) -> None:
        super().setUp()
        patcher = patch(_ENSURE, return_value="cst_checkout")
        self.ensure = patcher.start()
        self.addCleanup(patcher.stop)
        self.service = self._payment_service()
        self.koppeling_bij_call: list[bool] = []

        def fake_create_payment(**kwargs: Any) -> tuple[Any, str]:
            payment = kwargs.get("payment")
            if payment is not None:
                # Race-bewijs: staat de koppeling al in de database op het moment van de call?
                self.koppeling_bij_call.append(
                    DirectDebitMandate.objects.filter(first_payment_id=payment.pk).exists()
                )
            else:
                payment = Payment.objects.create(
                    order=kwargs["order"], amount=kwargs["order"].total, status="pending"
                )
            payment.mollie_payment_id = "tr_checkout"
            payment.save(update_fields=["mollie_payment_id", "updated_at"])
            return payment, "https://mollie.test/checkout"

        self.service.create_payment.side_effect = fake_create_payment

    def _payment_service(self) -> Any:
        import orders.services.webshop_checkout as module

        # PaymentService is in de fixture gepatcht; dit is de gemockte instantie.
        return getattr(module, "PaymentService").return_value  # noqa: B009

    def _account(self, email: str = "klant@example.com") -> CustomerAccount:
        self.existing_customer.email = email
        self.existing_customer.save(update_fields=["email"])
        user = User.objects.create(username=f"first-{uuid4().hex[:8]}")
        return CustomerAccount.objects.create(
            user=user, customer=self.existing_customer, tenant=self.tenant, allows_on_account=False
        )

    def test_gast_krijgt_wachtende_machtiging_gekoppeld_voor_de_call(self) -> None:
        result = self._place(self._data())

        mandate = DirectDebitMandate.objects.get(customer=result.order.customer)
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_AWAITING_ACTIVATION)
        self.assertEqual(_first_payment_order_id(mandate), result.order.pk)
        self.assertEqual(self.koppeling_bij_call, [True])
        kwargs = self.service.create_payment.call_args.kwargs
        self.assertEqual(kwargs["sequence_type"], "first")
        self.assertEqual(kwargs["mollie_customer_id"], "cst_checkout")
        self.assertEqual(kwargs["method"], "ideal")
        self.assertEqual(kwargs["payment"], mandate.first_payment)
        self.assertEqual(result.checkout_url, "https://mollie.test/checkout")
        self.assertEqual(Payment.objects.filter(order=result.order).count(), 1)

    def test_toestemmingsbewijs_gaat_mee_naar_de_machtiging(self) -> None:
        data = self._data()
        from orders.services.webshop_checkout import place_webshop_order

        result = place_webshop_order(
            tenant=self.tenant,
            data=data,
            account=None,
            idempotency_key=None,
            session_key=None,
            build_absolute_uri=lambda path: f"https://shop.example.com{path}",
            client_ip="203.0.113.7",
        )

        mandate = DirectDebitMandate.objects.get(customer=result.order.customer)
        intent = RecurringCheckoutIntent.objects.get(source_order=result.order)
        self.assertEqual(mandate.confirmed_ip, "203.0.113.7")
        self.assertEqual(mandate.confirmation_snapshot, intent.consent_snapshot)
        self.assertEqual(mandate.confirmation_snapshot["versie"], intent.consent_snapshot["versie"])

    def test_ingelogd_zonder_machtiging_krijgt_pending(self) -> None:
        result = self._place(self._data(), account=self._account())

        mandate = DirectDebitMandate.objects.get(customer=self.existing_customer)
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)
        self.assertEqual(self.koppeling_bij_call, [True])
        self.assertEqual(_first_payment_order_id(mandate), result.order.pk)

    def test_ingelogd_met_eigen_geldige_machtiging_betaalt_gewoon(self) -> None:
        """Misbruik: nooit een tweede machtiging naast een eigen geldige."""
        account = self._account()
        eigen = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.existing_customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_eigen",
        )

        self._place(self._data(), account=account)

        self.assertEqual(list(DirectDebitMandate.objects.all()), [eigen])
        self.assertNotIn("sequence_type", self.service.create_payment.call_args.kwargs)
        self.ensure.assert_not_called()

    def test_ingelogd_met_wachtende_bakkersaanvraag_betaalt_gewoon(self) -> None:
        account = self._account()
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.existing_customer,
            status=DirectDebitMandate.STATUS_PENDING,
        )

        self._place(self._data(), account=account)

        self.assertEqual(DirectDebitMandate.objects.count(), 1)
        self.assertNotIn("sequence_type", self.service.create_payment.call_args.kwargs)

    def test_gast_met_adres_van_klant_met_machtiging_krijgt_eigen_wachtende(self) -> None:
        """Misbruik: nooit hergebruik; de echte machtiging blijft precies zoals hij was."""
        echte = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.existing_customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_echt",
        )

        result = self._place(self._data(email=self.existing_customer.email))

        gast = DirectDebitMandate.objects.exclude(pk=echte.pk).get()
        echte.refresh_from_db()
        self.assertEqual(gast.status, DirectDebitMandate.STATUS_AWAITING_ACTIVATION)
        self.assertEqual(_first_payment_order_id(gast), result.order.pk)
        self.assertEqual(echte.status, DirectDebitMandate.STATUS_VALID)
        self.assertIsNone(echte.first_payment_id)
        self.assertEqual(self.service.create_payment.call_args.kwargs["sequence_type"], "first")

    def test_mollie_fout_zet_machtiging_op_mislukt_en_volgt_het_foutpad(self) -> None:
        self.service.create_payment.side_effect = RequestError("Mollie plat")

        result = self._place(self._data())

        mandate = DirectDebitMandate.objects.get(customer=result.order.customer)
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_FAILED)
        self.assertIsNotNone(mandate.last_failure_at)
        self.assertIsNone(result.checkout_url)
        self.assertTrue(result.payment_error)
        self.assertEqual(Order.objects.get(pk=result.order.pk).status, "pending")

    def test_mollie_klant_mislukt_laat_geen_machtiging_achter(self) -> None:
        self.ensure.side_effect = RequestError("Mollie plat")

        result = self._place(self._data())

        self.assertFalse(DirectDebitMandate.objects.exists())
        self.assertTrue(result.payment_error)

    def test_replay_maakt_geen_tweede_machtiging_of_betaling(self) -> None:
        key = str(uuid4())
        data = self._data()
        first = self._place(data, key=key)
        self.service.get_pending_checkout_url.return_value = "https://mollie.test/checkout"

        replay = replay_webshop_order(
            self.tenant, key, recurring_intent=data["recurring_intent"], account=None
        )

        assert replay is not None
        self.assertEqual(replay.order.pk, first.order.pk)
        self.assertEqual(replay.checkout_url, "https://mollie.test/checkout")
        self.assertEqual(DirectDebitMandate.objects.count(), 1)
        self.assertEqual(Payment.objects.filter(order=first.order).count(), 1)
        self.assertEqual(self.service.create_payment.call_count, 1)

    def test_contract_van_de_beslisser(self) -> None:
        result = self._place(self._data())
        intent = RecurringCheckoutIntent.objects.get(source_order=result.order)

        self.assertFalse(checkout_needs_first_payment(None))
        RecurringCheckoutIntent.objects.filter(pk=intent.pk).update(payment_method="")
        intent.refresh_from_db()
        self.assertFalse(checkout_needs_first_payment(intent))

    def test_start_geeft_none_bij_gelijktijdige_lopende_machtiging(self) -> None:
        """Race: tussen beslissen en aanmaken ontstond een lopende machtiging; niets aanmaken."""
        account = self._account()
        geldig = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.existing_customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_eigen",
        )
        result = self._place(self._data(), account=account)
        intent = RecurringCheckoutIntent.objects.get(source_order=result.order)
        geldig.status = DirectDebitMandate.STATUS_PENDING
        geldig.save(update_fields=["status"])
        betalingen = Payment.objects.count()

        started = start_checkout_first_payment(
            service=self.service,
            order=result.order,
            intent=intent,
            redirect_url="https://shop.example.com/terug/",
            webhook_url="https://shop.example.com/api/payments/webhook/",
        )

        self.assertIsNone(started)
        self.assertEqual(DirectDebitMandate.objects.count(), 1)
        self.assertEqual(Payment.objects.count(), betalingen)
