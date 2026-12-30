"""Parallelle en ambigue POS-providercreatie."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from django.contrib.auth.models import User
from django.test import TransactionTestCase
from django.utils import timezone
from mollie.api.error import BadRequestError, RequestError

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from kassa.models import KassaTrustedDevice
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment
from payments.payment_intent import PaymentIntentReservation
from payments.services_terminal import PosPaymentError, create_pos_payment
from payments.services_terminal_intent import (
    POS_OPEN_WINDOW,
    PosIntentConflict,
    PosTerminalBusy,
    reserve_pos_intent,
    store_pos_submission,
)
from products.models import PriceCategory

_CLIENT = "payments.services.MollieClient"
_KEY = "test_pos_idempotency_key"
_WEBHOOK = "https://kassa.pos-idempotent.test/api/payments/webhook/"


class PosIdempotencyFixture(TransactionTestCase):
    """Tenant, terminal, toestel en order voor tests die door ``create_pos_payment`` lopen."""

    reset_sequences = True

    def setUp(self) -> None:
        self.tenant = self._tenant("pos-idempotent", "pos-idempotent.test")
        self.user = User.objects.create_user("pos-idempotent-user")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="POS klant", email="pos@example.com"
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_idempotent",
        )
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="pos-idempotent-hash",
            selected_terminal=self.terminal,
        )
        self.order = self._order(self.tenant, self.customer, self.location, "POS-IDEM-1")

    def _tenant(self, slug: str, domain: str) -> Tenant:
        tenant = Tenant.objects.create(
            name=slug,
            slug=slug,
            domain=domain,
            mollie_api_key=_KEY,
        )
        PriceCategory.objects.create(
            tenant=tenant,
            name="Retail",
            slug="retail",
            display_incl_vat=True,
            is_default=True,
        )
        return tenant

    def _order(
        self, tenant: Tenant, customer: Customer, location: PickupLocation, number: str
    ) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=customer,
            pickup_location=location,
            pickup_date="2026-09-10",
            order_number=number,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )

    def _call(self, key: UUID, *, order: Order | None = None) -> Payment:
        return create_pos_payment(
            order=order or self.order,
            device=self.device,
            webhook_url=_WEBHOOK,
            idempotency_key=key,
        )


class PosPaymentIdempotencyTests(PosIdempotencyFixture):
    @patch(_CLIENT)
    def test_timeout_retry_gebruikt_dezelfde_payment_en_providerkey(
        self, mock_client_cls: MagicMock
    ) -> None:
        key = uuid4()
        client = MagicMock()
        client.payments.create.side_effect = [
            RequestError("response kwijt"),
            MagicMock(id="tr_pos_hersteld"),
        ]
        mock_client_cls.return_value = client

        with self.assertRaises(PosPaymentError):
            self._call(key)
        first_key = client.payments.create.call_args.kwargs["idempotency_key"]
        payment = self._call(key)
        second_key = client.payments.create.call_args.kwargs["idempotency_key"]

        self.assertEqual(first_key, second_key)
        self.assertEqual(str(key), payment.idempotency_key)
        self.assertEqual(payment.provider_creation_status, "submitted")
        self.assertEqual(payment.mollie_payment_id, "tr_pos_hersteld")
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)

    @patch(_CLIENT)
    def test_nieuwe_key_mag_pas_na_definitieve_afwijzing(self, mock_client_cls: MagicMock) -> None:
        client = MagicMock()
        client.payments.create.side_effect = BadRequestError(  # type: ignore[no-untyped-call]
            {"detail": "terminal unavailable", "status": 400}
        )
        mock_client_cls.return_value = client
        with self.assertRaises(PosPaymentError):
            self._call(uuid4())

        rejected = Payment.objects.get(order=self.order)
        self.assertEqual(rejected.provider_creation_status, "rejected")
        self.assertEqual(rejected.status, "failed")

        client.payments.create.side_effect = None
        client.payments.create.return_value = MagicMock(id="tr_pos_nieuw")
        nieuw = self._call(uuid4())
        self.assertNotEqual(nieuw.pk, rejected.pk)

    @patch(_CLIENT)
    def test_andere_key_replayt_ambigue_poging_en_blijft_ambigu_als_dat_weer_faalt(
        self, mock_client_cls: MagicMock
    ) -> None:
        """BTR-2026-0006: een tweede poging met een nieuwe sleutel start geen tweede
        betaling maar herhaalt de oude call met de OUDE sleutel (Mollie-replay). Faalt
        die opnieuw op transport, dan blijft de intentie ambigu en krijgt de kassier
        dezelfde nette fout; er ontstaat geen tweede Payment."""
        client = MagicMock()
        client.payments.create.side_effect = RequestError("response kwijt")
        mock_client_cls.return_value = client
        oude_key = uuid4()
        with self.assertRaises(PosPaymentError):
            self._call(oude_key)
        with self.assertRaises(PosPaymentError):
            self._call(uuid4())

        self.assertEqual(client.payments.create.call_count, 2)
        gebruikte_keys = {
            c.kwargs["idempotency_key"] for c in client.payments.create.call_args_list
        }
        self.assertEqual(gebruikte_keys, {str(oude_key)})
        intentie = Payment.objects.get(order=self.order)
        self.assertEqual(intentie.provider_creation_status, "ambiguous")
        self.assertIsNone(intentie.mollie_payment_id)
        self.assertIsNone(intentie.pos_set_aside_at)

    @patch(_CLIENT)
    def test_dezelfde_key_bij_andere_tenant_is_een_eigen_intentie(
        self, mock_client_cls: MagicMock
    ) -> None:
        key = uuid4()
        client = MagicMock()
        client.payments.create.side_effect = [
            MagicMock(id="tr_eigen"),
            MagicMock(id="tr_andere"),
        ]
        mock_client_cls.return_value = client
        eigen = self._call(key)

        other = self._tenant("andere-pos", "andere-pos.test")
        other_user = User.objects.create_user("andere-pos-user")
        other_customer = Customer.objects.create(tenant=other, name="Andere", email="a@example.com")
        other_location = PickupLocation.objects.create(tenant=other, name="Andere winkel")
        other_terminal = MollieTerminal.objects.create(
            tenant=other, location=other_location, mollie_terminal_id="term_other"
        )
        other_device = KassaTrustedDevice.objects.create(
            tenant=other,
            user=other_user,
            device_token_hash="other-pos-hash",
            selected_terminal=other_terminal,
        )
        other_order = self._order(other, other_customer, other_location, "POS-IDEM-2")
        ander = create_pos_payment(
            order=other_order,
            device=other_device,
            webhook_url=_WEBHOOK,
            idempotency_key=key,
        )

        self.assertNotEqual(eigen.pk, ander.pk)
        self.assertEqual(eigen.intent_tenant_id, self.tenant.pk)
        self.assertEqual(ander.intent_tenant_id, other.pk)


class PosIntentLiveExceptionTests(FrozenTimeMixin, MadeFlowTestCase):
    """De intentielaag kent dezelfde uitzonderingen als de oude grendel in ``create_pos_payment``.

    Alle gevallen lopen via ``reserve_pos_intent`` met een gevulde
    ``provider_creation_status`` (het echte pad), niet via ``Payment.objects.create``.
    """

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_live"
        )
        self.order_a = self._order("POS-LIVE-A")
        self.order_b = self._order("POS-LIVE-B")

    def _order(self, number: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-05-13",
            order_number=number,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )

    def _reserve(self, order: Order, key: str) -> PaymentIntentReservation:
        return reserve_pos_intent(
            tenant=self.tenant,
            order=order,
            terminal=self.terminal,
            amount=Decimal("12.50"),
            idempotency_key=key,
        )

    def _submitted(self, order: Order, key: str, provider_id: str) -> Payment:
        return store_pos_submission(self._reserve(order, key).payment, provider_id)

    def test_opzijgezette_intentie_op_zelfde_order_blokkeert_nieuwe_poging_niet(self) -> None:
        eerste = self._submitted(self.order_a, "key-a-1", "tr_a_1")
        Payment.objects.filter(pk=eerste.pk).update(pos_set_aside_at=timezone.now())

        tweede = self._reserve(self.order_a, "key-a-2")

        self.assertTrue(tweede.created)
        self.assertNotEqual(tweede.payment.pk, eerste.pk)
        self.assertEqual(tweede.payment.provider_creation_status, "reserved")
        self.assertEqual(Payment.objects.filter(order=self.order_a, status="pending").count(), 2)

    def test_opzijgezette_intentie_op_terminal_blokkeert_andere_order_niet(self) -> None:
        eerste = self._submitted(self.order_a, "key-a-1", "tr_a_1")
        Payment.objects.filter(pk=eerste.pk).update(pos_set_aside_at=timezone.now())

        tweede = self._reserve(self.order_b, "key-b-1")

        self.assertTrue(tweede.created)
        self.assertEqual(tweede.payment.metadata, {"terminal_id": "term_live"})

    def test_intentie_voorbij_pos_venster_blokkeert_terminal_niet(self) -> None:
        eerste = self._submitted(self.order_a, "key-a-1", "tr_a_1")
        Payment.objects.filter(pk=eerste.pk).update(
            created_at=timezone.now() - POS_OPEN_WINDOW - timedelta(seconds=1)
        )

        tweede = self._reserve(self.order_b, "key-b-1")

        self.assertTrue(tweede.created)
        self.assertEqual(tweede.payment.metadata, {"terminal_id": "term_live"})

    def test_verse_intentie_blokkeert_terminal_nog_steeds(self) -> None:
        self._submitted(self.order_a, "key-a-1", "tr_a_1")

        with self.assertRaises(PosTerminalBusy):
            self._reserve(self.order_b, "key-b-1")

        # De geweigerde reservering rolt terug met de transactie: er blijft geen
        # intentie achter die een latere poging op order B zou kunnen blokkeren.
        self.assertFalse(Payment.objects.filter(order=self.order_b).exists())
        self.assertEqual(Payment.objects.filter(order=self.order_a, status="pending").count(), 1)

    def test_verse_intentie_op_zelfde_order_botst_met_andere_sleutel(self) -> None:
        self._submitted(self.order_a, "key-a-1", "tr_a_1")

        with self.assertRaises(PosIntentConflict):
            self._reserve(self.order_a, "key-a-2")

        self.assertEqual(Payment.objects.filter(order=self.order_a).count(), 1)
