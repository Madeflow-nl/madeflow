"""Serializer-tests voor order-mail acties (Laag 2 van mail-communicatiesysteem)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.models import EmailDeliveryLog
from orders.api.order_email_serializers import ResendOrderEmailSerializer
from orders.models import Order
from orders.models.location import PickupLocation
from orders.serializers import AddOrderLineSerializer


class AddOrderLineSerializerTests(MadeFlowTestCase):
    """AddOrderLineSerializer: XOR product/vrij + de tarief-bron-eis (buitendeur)."""

    def test_geldige_productregel(self) -> None:
        s = AddOrderLineSerializer(data={"product_id": 5, "quantity": 2})
        self.assertTrue(s.is_valid(), s.errors)

    def test_geldige_vrije_regel(self) -> None:
        s = AddOrderLineSerializer(data={"free_amount": "2.50", "preset_id": 1})
        self.assertTrue(s.is_valid(), s.errors)

    def test_product_en_vrij_samen_geweigerd(self) -> None:
        s = AddOrderLineSerializer(data={"product_id": 5, "free_amount": "2.50", "preset_id": 1})
        self.assertFalse(s.is_valid())

    def test_geen_van_beide_geweigerd(self) -> None:
        s = AddOrderLineSerializer(data={"quantity": 1})
        self.assertFalse(s.is_valid())

    def test_vrije_regel_zonder_tarief_bron_geweigerd(self) -> None:
        s = AddOrderLineSerializer(data={"free_amount": "2.50"})
        self.assertFalse(s.is_valid())


class ResendOrderEmailSerializerTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date.today(),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            order_id=self.order.id,
            email_type="order_confirmation",
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.example.com",
            mailgun_event_id="evt-ser-1",
        )

    def test_valid_when_prior_log_exists(self) -> None:
        s = ResendOrderEmailSerializer(
            data={"email_type": "order_confirmation"},
            context={"order": self.order},
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["email_type"], "order_confirmation")

    def test_invalid_for_non_resendable_type(self) -> None:
        """ChoiceField vangt types die niet in RESENDABLE_EMAIL_TYPES zitten."""
        s = ResendOrderEmailSerializer(
            data={"email_type": "bakery_new_order"},
            context={"order": self.order},
        )
        self.assertFalse(s.is_valid())
        self.assertIn("email_type", s.errors)

    def test_invalid_without_prior_log(self) -> None:
        """Resendable type maar geen eerdere log voor deze order -> 400."""
        s = ResendOrderEmailSerializer(
            data={"email_type": "ready_for_pickup"},
            context={"order": self.order},
        )
        self.assertFalse(s.is_valid())
        self.assertIn("email_type", s.errors)

    def test_missing_order_context_fails(self) -> None:
        """Zonder order in context kan de cross-field check niet draaien."""
        s = ResendOrderEmailSerializer(data={"email_type": "order_confirmation"})
        self.assertFalse(s.is_valid())
