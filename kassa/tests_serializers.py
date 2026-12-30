"""Tests voor de kassa-serializers (CounterPaymentSerializer, tafelplan)."""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal
from uuid import uuid4

from django.core.cache import cache
from django.test import RequestFactory, override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from kassa.serializers import (
    CheckoutSerializer,
    CounterPaymentSerializer,
    PickupEditLinesSerializer,
    PickupPinStartSerializer,
    PickupQrStartSerializer,
    PickupRefundSerializer,
    PickupSettleSerializer,
    PlaceOrderSerializer,
    UpsellLinesSerializer,
    _PickupLineEditSerializer,
)
from orders.models import Order, OrderLine, PickupLocation, PickupSlot
from payments.models import Payment
from products.models import Product


@override_settings(ALLOWED_HOSTS=["*"])
class CounterPaymentSerializerTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        from django.utils import timezone

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            payment_method="not_paid",
        )
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def _serializer(self, **data: object) -> CounterPaymentSerializer:
        return CounterPaymentSerializer(data=data, context={"request": self.request})

    def test_valid(self) -> None:
        s = self._serializer(order=self.order.pk, method="contant", amount="12.50")
        self.assertTrue(s.is_valid(), s.errors)
        # validate_order vervangt de pk door de Order-instance
        self.assertEqual(s.validated_data["order"].pk, self.order.pk)
        self.assertEqual(s.validated_data["method"], "contant")
        self.assertEqual(s.validated_data["amount"], Decimal("12.50"))

    def test_amount_mismatch_invalid(self) -> None:
        s = self._serializer(order=self.order.pk, method="pin", amount="10.00")
        self.assertFalse(s.is_valid())
        self.assertIn("amount", s.errors)

    def test_invalid_method(self) -> None:
        s = self._serializer(order=self.order.pk, method="bitcoin", amount="12.50")
        self.assertFalse(s.is_valid())
        self.assertIn("method", s.errors)


class PickupSettleSerializerTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        from django.utils import timezone

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            total=Decimal("6.00"),
        )

    def _serializer(self, **data: object) -> PickupSettleSerializer:
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return PickupSettleSerializer(data=data, context={"request": request})

    def test_valid_mark_picked_up(self) -> None:
        s = self._serializer(order_id=self.order.pk, action="mark_picked_up")
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["order_id"], self.order.pk)
        self.assertEqual(s.validated_data["action"], "mark_picked_up")

    def test_valid_settle_and_pickup_with_method(self) -> None:
        s = self._serializer(order_id=self.order.pk, action="settle_and_pickup", method="pin")
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["method"], "pin")

    def test_unknown_order_id_invalid(self) -> None:
        s = self._serializer(order_id=999999, action="mark_picked_up")
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)

    def test_expected_total_valid(self) -> None:
        s = self._serializer(
            order_id=self.order.pk, action="settle_and_pickup", method="pin", expected_total="6.00"
        )
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["expected_total"], Decimal("6.00"))

    def test_expected_total_invalid(self) -> None:
        s = self._serializer(
            order_id=self.order.pk, action="settle_and_pickup", method="pin", expected_total="abc"
        )
        self.assertFalse(s.is_valid())
        self.assertIn("expected_total", s.errors)

    def test_settle_without_method_invalid(self) -> None:
        s = self._serializer(order_id=self.order.pk, action="settle_and_pickup")
        self.assertFalse(s.is_valid())
        self.assertIn("method", s.errors)

    def test_unknown_action_invalid(self) -> None:
        s = self._serializer(order_id=self.order.pk, action="teleport")
        self.assertFalse(s.is_valid())
        self.assertIn("action", s.errors)

    def test_invalid_method_choice(self) -> None:
        s = self._serializer(order_id=self.order.pk, action="settle_and_pickup", method="bitcoin")
        self.assertFalse(s.is_valid())
        self.assertIn("method", s.errors)


class PickupQrStartSerializerTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        from django.utils import timezone

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            total=Decimal("6.00"),
        )

    def _serializer(self, **data: object) -> PickupQrStartSerializer:
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return PickupQrStartSerializer(data=data, context={"request": request})

    def test_valid(self) -> None:
        s = self._serializer(order_id=self.order.pk, receipt_email="k@example.com")
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["order_id"], self.order.pk)
        self.assertEqual(s.validated_data["receipt_email"], "k@example.com")

    def test_missing_order_id_invalid(self) -> None:
        s = self._serializer(receipt_email="k@example.com")
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)

    def test_other_tenant_order_invalid(self) -> None:
        s = self._serializer(order_id=999999)
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)


class PickupPinStartSerializerTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        from django.utils import timezone

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            total=Decimal("6.00"),
        )

    def _serializer(self, **data: object) -> PickupPinStartSerializer:
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return PickupPinStartSerializer(data=data, context={"request": request})

    def test_valid(self) -> None:
        from uuid import uuid4

        s = self._serializer(order_id=self.order.pk, idempotency_key=str(uuid4()))
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["order_id"], self.order.pk)

    def test_missing_idempotency_key_invalid(self) -> None:
        s = self._serializer(order_id=self.order.pk)
        self.assertFalse(s.is_valid())
        self.assertIn("idempotency_key", s.errors)

    def test_other_tenant_order_invalid(self) -> None:
        from uuid import uuid4

        s = self._serializer(order_id=999999, idempotency_key=str(uuid4()))
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)


@override_settings(ALLOWED_HOSTS=["*"])
class CounterPaymentSerializerTenantTests(TwoTenantTestCase):
    def test_other_tenant_order_rejected(self) -> None:
        """Een order-pk van een andere tenant resolved niet -> validatiefout."""
        from django.utils import timezone

        other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            payment_method="not_paid",
        )
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        s = CounterPaymentSerializer(
            data={"order": other_order.pk, "method": "contant", "amount": "12.50"},
            context={"request": request},
        )
        self.assertFalse(s.is_valid())
        self.assertIn("order", s.errors)


@override_settings(ALLOWED_HOSTS=["*"])
class PlaceOrderSerializerNotesTests(MadeFlowTestCase):
    """COMMIT_2a: het opmerkingen-veld (``notes``) op het bestelformulier."""

    def setUp(self) -> None:
        super().setUp()
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def _payload(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "customer_type": "anonymous",
            "fulfilment_type": "pickup",
            "pickup_date": "2026-12-31",
            "pickup_location": 1,
            "lines": [{"product_id": 1, "quantity": 2}],
            "payment": "later",
            "idempotency_key": str(uuid4()),
        }
        data.update(overrides)
        return data

    def _serializer(self, **overrides: object) -> PlaceOrderSerializer:
        return PlaceOrderSerializer(
            data=self._payload(**overrides), context={"request": self.request}
        )

    def test_valid_with_notes(self) -> None:
        s = self._serializer(notes="Graag dun gesneden")
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["notes"], "Graag dun gesneden")

    def test_valid_blank_notes_defaults_empty(self) -> None:
        s = self._serializer()
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["notes"], "")

    def test_notes_too_long_invalid(self) -> None:
        s = self._serializer(notes="x" * 1001)
        self.assertFalse(s.is_valid())
        self.assertIn("notes", s.errors)


@override_settings(ALLOWED_HOSTS=["*"])
class PlaceOrderSerializerSlotTests(MadeFlowTestCase):
    """COMMIT_2b: bij tijdsblokken-aan is een geldig tijdslot verplicht (buitendeur)."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.time_slots_enabled = True
        self.tenant.default_slot_capacity = 5
        self.tenant.save(update_fields=["time_slots_enabled", "default_slot_capacity"])
        self.pickup_date = timezone.localdate() + timedelta(days=7)
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
            time_slots_enabled=True,
        )
        PickupSlot.objects.create(
            tenant=self.tenant,
            location=self.location,
            weekday=self.pickup_date.isoweekday(),
            start_time=time(10, 0),
            end_time=time(11, 0),
        )
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def _serializer(self, **overrides: object) -> PlaceOrderSerializer:
        data: dict[str, object] = {
            "customer_type": "anonymous",
            "fulfilment_type": "pickup",
            "pickup_date": self.pickup_date.isoformat(),
            "pickup_location": self.location.pk,
            "lines": [{"product_id": 1, "quantity": 1}],
            "payment": "later",
            "idempotency_key": str(uuid4()),
        }
        data.update(overrides)
        return PlaceOrderSerializer(data=data, context={"request": self.request})

    def test_valid_slot_ok(self) -> None:
        s = self._serializer(pickup_time_start="10:00")
        self.assertTrue(s.is_valid(), s.errors)

    def test_invalid_slot_rejected(self) -> None:
        s = self._serializer(pickup_time_start="13:00")
        self.assertFalse(s.is_valid())
        self.assertIn("pickup_time_start", s.errors)

    def test_empty_slot_when_enabled_rejected(self) -> None:
        s = self._serializer(pickup_time_start="")
        self.assertFalse(s.is_valid())
        self.assertIn("pickup_time_start", s.errors)

    def test_slots_disabled_time_not_required(self) -> None:
        self.location.time_slots_enabled = False
        self.location.save(update_fields=["time_slots_enabled"])
        s = self._serializer(pickup_time_start="")
        self.assertTrue(s.is_valid(), s.errors)


class UpsellLinesSerializerTests(MadeFlowTestCase):
    """Buitendeur-validatie voor kassa-upsell (ADR-0002 laag 1)."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            total=Decimal("6.00"),
        )

    def _serializer(self, **overrides: object) -> UpsellLinesSerializer:
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        data: dict[str, object] = {
            "order_id": self.order.pk,
            "idempotency_key": str(uuid4()),
            "lines": [{"product_id": 1, "quantity": 2}],
        }
        data.update(overrides)
        return UpsellLinesSerializer(data=data, context={"request": request})

    def test_valid_with_coercion(self) -> None:
        """Strings worden gecoerced: order_id "14"-stijl, UUID-string, quantity."""
        s = self._serializer(order_id=str(self.order.pk))
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["order_id"], self.order.pk)
        self.assertEqual(s.validated_data["lines"][0]["quantity"], 2)
        self.assertEqual(s.validated_data["lines"][0]["selected_option_ids"], [])

    def test_missing_order_id_invalid(self) -> None:
        s = self._serializer()
        s.initial_data.pop("order_id")
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)

    def test_quantity_zero_invalid(self) -> None:
        s = self._serializer(lines=[{"product_id": 1, "quantity": 0}])
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_invalid_idempotency_key_format(self) -> None:
        s = self._serializer(idempotency_key="geen-uuid")
        self.assertFalse(s.is_valid())
        self.assertIn("idempotency_key", s.errors)

    def test_more_than_20_lines_invalid(self) -> None:
        s = self._serializer(lines=[{"product_id": 1, "quantity": 1}] * 21)
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_completed_order_invalid(self) -> None:
        self.order.status = "completed"
        self.order.save(update_fields=["status"])
        s = self._serializer()
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)

    def test_counter_order_invalid(self) -> None:
        self.order.fulfilment_type = "counter"
        self.order.save(update_fields=["fulfilment_type"])
        s = self._serializer()
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)

    def test_split_parent_invalid(self) -> None:
        self.order.is_split_parent = True
        self.order.save(update_fields=["is_split_parent"])
        s = self._serializer()
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)


class UpsellLinesSerializerTenantTests(TwoTenantTestCase):
    """Order van een andere tenant is onzichtbaar voor de serializer."""

    def test_other_tenant_order_invalid(self) -> None:
        other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            total=Decimal("6.00"),
        )
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        s = UpsellLinesSerializer(
            data={
                "order_id": other_order.pk,
                "idempotency_key": str(uuid4()),
                "lines": [{"product_id": 1, "quantity": 1}],
            },
            context={"request": request},
        )
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)


class PickupEditLinesSerializerTests(MadeFlowTestCase):
    """Buitendeur-validatie voor de cashier-regel-wijziging (ADR-0002 laag 1)."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            total=Decimal("6.00"),
        )
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", vat_category=self.vat_laag
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=2,
            unit_price=Decimal("3.00"),
            unit_price_incl=Decimal("3.00"),
            total_price=Decimal("6.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.09"),
        )

    def _serializer(self, **overrides: object) -> PickupEditLinesSerializer:
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        data: dict[str, object] = {
            "order_id": self.order.pk,
            "lines": [{"line_id": self.line.pk, "quantity": 1}],
        }
        data.update(overrides)
        return PickupEditLinesSerializer(data=data, context={"request": request})

    def test_valid(self) -> None:
        s = self._serializer()
        self.assertTrue(s.is_valid(), s.errors)
        self.assertEqual(s.validated_data["lines"][0]["line_id"], self.line.pk)

    def test_line_child_requires_positive_quantity(self) -> None:
        # De child-serializer (_PickupLineEditSerializer) eist line_id + quantity>=1.
        valid = _PickupLineEditSerializer(data={"line_id": self.line.pk, "quantity": 2})
        self.assertTrue(valid.is_valid(), valid.errors)
        invalid = _PickupLineEditSerializer(data={"line_id": self.line.pk, "quantity": 0})
        self.assertFalse(invalid.is_valid())
        self.assertIn("quantity", invalid.errors)

    def test_empty_lines_invalid(self) -> None:
        # Lege-order-blok aan de buitendeur (allow_empty=False).
        s = self._serializer(lines=[])
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_quantity_zero_invalid(self) -> None:
        s = self._serializer(lines=[{"line_id": self.line.pk, "quantity": 0}])
        self.assertFalse(s.is_valid())
        self.assertIn("lines", s.errors)

    def test_cancelled_order_invalid(self) -> None:
        self.order.status = "cancelled"
        self.order.save(update_fields=["status"])
        s = self._serializer()
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)

    def test_counter_order_invalid(self) -> None:
        self.order.fulfilment_type = "counter"
        self.order.save(update_fields=["fulfilment_type"])
        s = self._serializer()
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)


class PickupEditLinesSerializerTenantTests(TwoTenantTestCase):
    """Order van een andere tenant is onzichtbaar voor de serializer."""

    def test_other_tenant_order_invalid(self) -> None:
        other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            total=Decimal("6.00"),
        )
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        s = PickupEditLinesSerializer(
            data={"order_id": other_order.pk, "lines": [{"line_id": 1, "quantity": 1}]},
            context={"request": request},
        )
        self.assertFalse(s.is_valid())
        self.assertIn("order_id", s.errors)


class PickupRefundSerializerTests(MadeFlowTestCase):
    """COMMIT_4: buitendeur voor contant-terug; cross-field tegen server refund_due."""

    def setUp(self) -> None:
        super().setUp()
        # Online € 10 vooruitbetaald, verlaagd naar € 6 -> server refund_due = € 4.
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method="mollie",
            total=Decimal("6.00"),
        )
        Payment.objects.create(
            order=self.order,
            method="mollie",
            amount=Decimal("10.00"),
            status="paid",
            paid_at=timezone.now(),
        )

    def _serializer(self, **overrides: object) -> PickupRefundSerializer:
        request = RequestFactory().post("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        data: dict[str, object] = {
            "order_id": self.order.pk,
            "expected_refund": "4.00",
            "idempotency_key": str(uuid4()),
        }
        data.update(overrides)
        return PickupRefundSerializer(data=data, context={"request": request})

    def test_valid_when_matches_server(self) -> None:
        s = self._serializer()
        self.assertTrue(s.is_valid(), s.errors)

    def test_mismatch_rejected(self) -> None:
        # Client-bedrag lager dan server-saldo -> fail-closed.
        s = self._serializer(expected_refund="3.00")
        self.assertFalse(s.is_valid())
        self.assertIn("expected_refund", s.errors)


class CheckoutSerializerFreeLineTests(MadeFlowTestCase):
    """COMMIT_6: de checkout-buitendeur accepteert een vrije regel met XOR-validatie."""

    def _payload(self, line: dict[str, object]) -> dict[str, object]:
        return {"lines": [line], "method": "contant", "idempotency_key": str(uuid4())}

    def test_free_line_with_preset_is_valid(self) -> None:
        s = CheckoutSerializer(
            data=self._payload({"free_amount": "2.50", "preset_id": 1, "description": "Statiegeld"})
        )
        self.assertTrue(s.is_valid(), s.errors)

    def test_product_line_is_valid(self) -> None:
        s = CheckoutSerializer(data=self._payload({"product_id": 1, "quantity": 2}))
        self.assertTrue(s.is_valid(), s.errors)

    def test_line_with_both_product_and_free_amount_is_invalid(self) -> None:
        s = CheckoutSerializer(
            data=self._payload(
                {"product_id": 1, "quantity": 1, "free_amount": "2.50", "preset_id": 1}
            )
        )
        self.assertFalse(s.is_valid())

    def test_free_line_without_rate_source_is_invalid(self) -> None:
        s = CheckoutSerializer(data=self._payload({"free_amount": "2.50"}))
        self.assertFalse(s.is_valid())

    def test_empty_line_is_invalid(self) -> None:
        s = CheckoutSerializer(data=self._payload({"quantity": 1}))
        self.assertFalse(s.is_valid())


@override_settings(ALLOWED_HOSTS=["*"])
class PlaceOrderSerializerDuplicateEmailTests(MadeFlowTestCase):
    """COMMIT_3: nieuwe klant met een bestaand e-mailadres weigert aan de voordeur."""

    def setUp(self) -> None:
        super().setUp()
        self.request = RequestFactory().post("/")
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def _payload(self, **overrides: object) -> dict[str, object]:
        data: dict[str, object] = {
            "customer_type": "new",
            "new_customer_name": "Nieuwe Klant",
            "new_customer_email": "nieuw@example.com",
            "fulfilment_type": "pickup",
            "pickup_date": "2026-12-31",
            "pickup_location": 1,
            "lines": [{"product_id": 1, "quantity": 2}],
            "payment": "later",
            "idempotency_key": str(uuid4()),
        }
        data.update(overrides)
        return data

    def _serializer(self, **overrides: object) -> PlaceOrderSerializer:
        return PlaceOrderSerializer(
            data=self._payload(**overrides), context={"request": self.request}
        )

    def test_bestaand_emailadres_weigert_met_veldfout(self) -> None:
        Customer.objects.create(tenant=self.tenant, name="Bestaand", email="bestaat@example.com")
        s = self._serializer(new_customer_email="bestaat@example.com")
        self.assertFalse(s.is_valid())
        self.assertIn("new_customer_email", s.errors)

    def test_bestaand_emailadres_is_hoofdletterongevoelig(self) -> None:
        Customer.objects.create(tenant=self.tenant, name="Bestaand", email="bestaat@example.com")
        s = self._serializer(new_customer_email="BESTAAT@EXAMPLE.COM")
        self.assertFalse(s.is_valid())
        self.assertIn("new_customer_email", s.errors)

    def test_nieuw_emailadres_passeert(self) -> None:
        s = self._serializer(new_customer_email="echtnieuw@example.com")
        self.assertTrue(s.is_valid(), s.errors)

    def test_lege_email_weigert_niet_op_bestaat_al(self) -> None:
        """Lege e-mail valt op de bestaande 'naam+e-mail verplicht'-regel, niet op de dup-check."""
        s = self._serializer(new_customer_email="")
        self.assertFalse(s.is_valid())
        self.assertIn("new_customer_name", s.errors)
        self.assertNotIn("new_customer_email", s.errors)
