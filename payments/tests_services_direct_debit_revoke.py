"""Gast-machtiging intrekken bij Mollie (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_11).

Geldpad. Eerst Mollie, dan pas lokaal: mislukt Mollie, dan blijft de machtiging op
``awaiting_activation`` (schrijft nergens af) en telt de poging. Nooit een
machtiging intrekken die niet bij een gast-intentie hoort. Zie
``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone
from mollie.api.error import NotFoundError, RequestError

from core.models import ActivityLog, Tenant
from customers.models import Customer
from payments.models import DirectDebitMandate, Payment
from payments.services_direct_debit import handle_first_payment_paid
from payments.services_direct_debit_revoke import (
    MAX_REVOKE_ATTEMPTS,
    REVOKE_ALREADY,
    REVOKE_LOCAL_ONLY,
    REVOKE_REFUSED,
    REVOKE_RETRY,
    REVOKE_REVOKED,
    close_guest_activation,
    mandate_for_intent,
    revoke_activation_mandate,
)
from payments.tests_services_direct_debit_checkout_webhook import (
    CheckoutFirstPaymentWebhookFixture,
)
from products.models import PriceCategory
from recurring_orders.models import (
    INTENT_STATUS_AWAITING_ACTIVATION,
    INTENT_STATUS_EXPIRED,
    OrderSchedule,
    RecurringCheckoutIntent,
)
from recurring_orders.services.checkout_intent import mark_awaiting_activation

_SERVICE = "payments.services.PaymentService"
_SENTRY = "payments.services_direct_debit_revoke.sentry_sdk.capture_message"
_REASON = "Niet bevestigd binnen 72 uur."


class RevokeFixture(CheckoutFirstPaymentWebhookFixture):
    """Gast-machtiging met Mollie-id op een klant met Mollie-klant-id."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.mollie_customer_id = "cst_gast"
        self.customer.save(update_fields=["mollie_customer_id"])
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(mollie_mandate_id="mdt_gast")
        self.mandate.refresh_from_db()

    def _mollie(self, delete_error: Exception | None = None) -> Any:
        patcher = patch(_SERVICE)
        service_cls = patcher.start()
        self.addCleanup(patcher.stop)
        mollie_customer = MagicMock()
        if delete_error is not None:
            mollie_customer.mandates.delete.side_effect = delete_error
        service_cls.return_value.client.customers.get.return_value = mollie_customer
        return service_cls.return_value.client, mollie_customer


class RevokeActivationMandateTests(RevokeFixture):
    """Eerst Mollie, dan lokaal; elke uitkomst expliciet."""

    def test_trekt_in_met_het_juiste_id(self) -> None:
        client, mollie_customer = self._mollie()

        uitkomst = revoke_activation_mandate(self.mandate, reason=_REASON)

        self.mandate.refresh_from_db()
        self.assertEqual(uitkomst, REVOKE_REVOKED)
        client.customers.get.assert_called_once_with("cst_gast")
        mollie_customer.mandates.delete.assert_called_once_with("mdt_gast")
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)
        self.assertTrue(
            ActivityLog.objects.filter(
                action="recurring_mandate_activation_revoked", target_id=self.mandate.pk
            ).exists()
        )

    def test_404_geldt_als_al_ingetrokken(self) -> None:
        niet_gevonden = NotFoundError({"status": 404, "detail": "weg"})  # type: ignore[no-untyped-call]
        self._mollie(delete_error=niet_gevonden)

        uitkomst = revoke_activation_mandate(self.mandate, reason=_REASON)

        self.mandate.refresh_from_db()
        self.assertEqual(uitkomst, REVOKE_REVOKED)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)

    def test_mollie_fout_laat_de_status_staan_en_telt_de_poging(self) -> None:
        """Fail-closed: wachtend schrijft nergens af, dus liever blijven staan dan lokaal liegen."""
        self._mollie(delete_error=RequestError("Mollie plat"))

        with patch(_SENTRY) as sentry:
            uitkomsten = [
                revoke_activation_mandate(self.mandate, reason=_REASON)
                for _ in range(MAX_REVOKE_ATTEMPTS)
            ]

        self.mandate.refresh_from_db()
        self.assertEqual(uitkomsten, [REVOKE_RETRY] * MAX_REVOKE_ATTEMPTS)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_AWAITING_ACTIVATION)
        self.assertEqual(self.mandate.revoke_attempts, MAX_REVOKE_ATTEMPTS)
        sentry.assert_called_once()

    def test_zonder_mandaat_id_alleen_lokaal_en_late_webhook_trekt_meteen_in(self) -> None:
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(mollie_mandate_id="")
        self.mandate.refresh_from_db()
        _client, mollie_customer = self._mollie()

        uitkomst = revoke_activation_mandate(self.mandate, reason=_REASON)
        self.assertEqual(uitkomst, REVOKE_LOCAL_ONLY)
        mollie_customer.mandates.delete.assert_not_called()

        payment = Payment.objects.get(pk=self.payment.pk)
        handle_first_payment_paid(payment, MagicMock(mandate_id="mdt_laat"))

        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)
        self.assertEqual(self.mandate.mollie_mandate_id, "mdt_laat")
        mollie_customer.mandates.delete.assert_called_once_with("mdt_laat")

    def test_tweede_keer_is_al_ingetrokken(self) -> None:
        self._mollie()
        revoke_activation_mandate(self.mandate, reason=_REASON)

        self.assertEqual(revoke_activation_mandate(self.mandate, reason=_REASON), REVOKE_ALREADY)

    def test_weigert_elke_machtiging_die_geen_gast_machtiging_is(self) -> None:
        """Misbruik: een geldige, wachtende of niet-checkout machtiging blijft onaangeroerd."""
        client, _mollie_customer = self._mollie()
        gevallen = {
            "geldig": {"status": DirectDebitMandate.STATUS_VALID},
            "bakkersaanvraag": {"status": DirectDebitMandate.STATUS_PENDING},
        }
        for naam, velden in gevallen.items():
            with self.subTest(naam):
                DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(**velden)
                self.assertEqual(
                    revoke_activation_mandate(self.mandate, reason=_REASON), REVOKE_REFUSED
                )
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).update(
            status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION
        )
        RecurringCheckoutIntent.objects.filter(source_order=self.order).delete()
        self.assertEqual(revoke_activation_mandate(self.mandate, reason=_REASON), REVOKE_REFUSED)
        client.customers.get.assert_not_called()


class CloseGuestActivationTests(RevokeFixture):
    """Machtiging in, wens vervallen; alleen als intrekken lukte."""

    def setUp(self) -> None:
        super().setUp()
        self.intent = RecurringCheckoutIntent.objects.get(source_order=self.order)
        self.schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.order,
            frequency="weekly",
            start_date=self.intent.start_date,
            next_run_date=self.intent.start_date,
            is_active=False,
            created_by_tenant=False,
        )
        self.intent = mark_awaiting_activation(
            self.intent, self.schedule, expires_at=timezone.now() + timedelta(hours=72)
        )

    def test_vervalt_na_intrekken_en_herhaling_blijft_uit(self) -> None:
        self._mollie()

        uitkomst = close_guest_activation(self.intent, reason=_REASON)

        self.intent.refresh_from_db()
        self.mandate.refresh_from_db()
        self.schedule.refresh_from_db()
        self.assertEqual(uitkomst, REVOKE_REVOKED)
        self.assertEqual(self.intent.status, INTENT_STATUS_EXPIRED)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)
        self.assertFalse(self.schedule.is_active)

    def test_mislukt_intrekken_laat_de_wens_wachten(self) -> None:
        self._mollie(delete_error=RequestError("Mollie plat"))

        uitkomst = close_guest_activation(self.intent, reason=_REASON)

        self.intent.refresh_from_db()
        self.assertEqual(uitkomst, REVOKE_RETRY)
        self.assertEqual(self.intent.status, INTENT_STATUS_AWAITING_ACTIVATION)

    def test_machtiging_van_een_andere_bakkerij_wordt_nooit_gevonden(self) -> None:
        andere = Tenant.objects.create(name="Andere", slug="andere-intrek")
        PriceCategory.objects.get_or_create(
            tenant=andere, slug="retail", defaults={"name": "Retail", "is_default": True}
        )
        vreemde_klant = Customer.objects.create(tenant=andere, name="Elders", email="e@x.nl")
        tweede = Payment.objects.create(order=self.order, amount=Decimal("9.00"), status="paid")
        DirectDebitMandate.objects.filter(pk=self.mandate.pk).delete()
        DirectDebitMandate.objects.create(
            tenant=andere,
            customer=vreemde_klant,
            status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION,
            first_payment=tweede,
        )

        self.assertIsNone(mandate_for_intent(self.intent))
