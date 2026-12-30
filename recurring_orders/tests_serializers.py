"""Dedicated form/serializer-tests voor recurring_orders (CLAUDE.md verplicht).

Test elk validate_* method en validate(attrs) met minimum 1 valid + 1 invalid case.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.test import RequestFactory
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer
from orders.models import Order
from products.models import VatCategory
from recurring_orders.models import OrderSchedule
from recurring_orders.serializers import (
    OrderSchedulePauseSerializer,
    OrderScheduleSerializer,
)


def _make_template_order(tenant: Tenant, customer: Customer) -> Order:
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="processing",
        payment_method="on_account",
        order_date=timezone.now(),
        total=Decimal("10.00"),
        fulfilment_type="pickup",
        pickup_date=date(2026, 6, 1),
    )


class OrderScheduleSerializerHappyTests(MadeFlowTestCase):
    """Valid input -> is_valid True, validated_data klopt."""

    def setUp(self) -> None:
        super().setUp()
        self.template = _make_template_order(self.tenant, self.customer)
        self.factory = RequestFactory()
        self.request = self.factory.post("/api/order-schedules/")
        self.request.user = self.user
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def _data(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "customer": self.customer.id,
            "template_order": self.template.id,
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
        }
        base.update(overrides)
        return base

    def test_valid_weekly(self) -> None:
        serializer = OrderScheduleSerializer(data=self._data(), context={"request": self.request})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["frequency"], "weekly")

    def test_valid_specific_weekdays_with_mask(self) -> None:
        serializer = OrderScheduleSerializer(
            data=self._data(frequency="specific_weekdays", weekday_mask=[0, 3]),
            context={"request": self.request},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["weekday_mask"], [0, 3])

    def test_valid_custom_interval_with_days(self) -> None:
        serializer = OrderScheduleSerializer(
            data=self._data(frequency="custom_interval", interval_days=10),
            context={"request": self.request},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["interval_days"], 10)

    def test_start_date_after_source_pickup_is_valid(self) -> None:
        pickup_date = timezone.localdate() + timedelta(days=7)
        self.template.pickup_date = pickup_date
        self.template.save(update_fields=["pickup_date"])
        serializer = OrderScheduleSerializer(
            data=self._data(start_date=(pickup_date + timedelta(days=1)).isoformat()),
            context={"request": self.request},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_legacy_update_without_source_order_keeps_existing_behavior(self) -> None:
        start_date = timezone.localdate() + timedelta(days=1)
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=None,
            frequency="weekly",
            start_date=start_date,
            next_run_date=start_date,
            created_by_tenant=True,
        )
        serializer = OrderScheduleSerializer(
            schedule,
            data={"start_date": (start_date + timedelta(days=1)).isoformat()},
            partial=True,
            context={"request": self.request},
        )

        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.save().start_date, start_date + timedelta(days=1))


class OrderScheduleSerializerInvalidTests(MadeFlowTestCase):
    """Per validate_* methode minstens een invalid case."""

    def setUp(self) -> None:
        super().setUp()
        self.template = _make_template_order(self.tenant, self.customer)
        self.factory = RequestFactory()
        self.request = self.factory.post("/api/order-schedules/")
        self.request.user = self.user
        self.request.tenant = self.tenant  # type: ignore[attr-defined]

    def _data(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "customer": self.customer.id,
            "template_order": self.template.id,
            "frequency": "weekly",
            "weekday_mask": [],
            "interval_days": None,
            "start_date": (timezone.localdate() + timedelta(days=1)).isoformat(),
        }
        base.update(overrides)
        return base

    def test_invalid_frequency(self) -> None:
        serializer = OrderScheduleSerializer(
            data=self._data(frequency="quarterly"), context={"request": self.request}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("frequency", serializer.errors)

    def test_weekday_mask_out_of_range(self) -> None:
        serializer = OrderScheduleSerializer(
            data=self._data(weekday_mask=[7]), context={"request": self.request}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("weekday_mask", serializer.errors)

    def test_weekday_mask_duplicate(self) -> None:
        serializer = OrderScheduleSerializer(
            data=self._data(weekday_mask=[0, 0]), context={"request": self.request}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("weekday_mask", serializer.errors)

    def test_interval_days_too_large(self) -> None:
        serializer = OrderScheduleSerializer(
            data=self._data(frequency="custom_interval", interval_days=500),
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("interval_days", serializer.errors)

    def test_start_date_in_past(self) -> None:
        serializer = OrderScheduleSerializer(
            data=self._data(start_date=(timezone.localdate() - timedelta(days=1)).isoformat()),
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("start_date", serializer.errors)

    def test_start_date_equal_to_or_before_source_pickup_is_rejected(self) -> None:
        pickup_date = timezone.localdate() + timedelta(days=7)
        self.template.pickup_date = pickup_date
        self.template.save(update_fields=["pickup_date"])
        for start_date in (pickup_date, pickup_date - timedelta(days=1)):
            with self.subTest(start_date=start_date):
                serializer = OrderScheduleSerializer(
                    data=self._data(start_date=start_date.isoformat()),
                    context={"request": self.request},
                )
                self.assertFalse(serializer.is_valid())
                self.assertEqual(
                    serializer.errors["start_date"][0],
                    "start_date moet na de afhaal- of bezorgdatum van de bronbestelling liggen.",
                )

    def test_update_cannot_move_start_date_onto_source_pickup(self) -> None:
        pickup_date = timezone.localdate() + timedelta(days=7)
        self.template.pickup_date = pickup_date
        self.template.save(update_fields=["pickup_date"])
        schedule = OrderSchedule.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            template_order=self.template,
            frequency="weekly",
            start_date=pickup_date + timedelta(days=7),
            next_run_date=pickup_date + timedelta(days=7),
            created_by_tenant=True,
        )
        serializer = OrderScheduleSerializer(
            schedule,
            data={"start_date": pickup_date.isoformat()},
            partial=True,
            context={"request": self.request},
        )

        self.assertFalse(serializer.is_valid())
        self.assertIn("start_date", serializer.errors)

    def test_specific_weekdays_without_mask(self) -> None:
        serializer = OrderScheduleSerializer(
            data=self._data(frequency="specific_weekdays", weekday_mask=[]),
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("weekday_mask", serializer.errors)

    def test_custom_interval_without_days(self) -> None:
        serializer = OrderScheduleSerializer(
            data=self._data(frequency="custom_interval", interval_days=None),
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("interval_days", serializer.errors)

    def test_template_order_other_tenant_raises(self) -> None:
        from products.models import PriceCategory

        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij", slug="other-x", domain="other-x.nl", domain_verified=True
        )
        PriceCategory.objects.create(
            tenant=other_tenant, slug="retail", name="Retail", display_incl_vat=True
        )
        VatCategory.objects.create(
            tenant=other_tenant, slug="laag", name="BTW Laag", rate=Decimal("0.09")
        )
        other_customer = Customer.objects.create(
            tenant=other_tenant, name="Andere", email="other@example.com"
        )
        other_template = _make_template_order(other_tenant, other_customer)
        serializer = OrderScheduleSerializer(
            data=self._data(template_order=other_template.id),
            context={"request": self.request},
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("template_order", serializer.errors)


class OrderSchedulePauseSerializerTests(MadeFlowTestCase):
    def test_valid_until_date_in_future(self) -> None:
        serializer = OrderSchedulePauseSerializer(
            data={"until_date": (timezone.localdate() + timedelta(days=7)).isoformat()}
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_until_date_today_invalid(self) -> None:
        serializer = OrderSchedulePauseSerializer(
            data={"until_date": timezone.localdate().isoformat()}
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("until_date", serializer.errors)

    def test_until_date_missing(self) -> None:
        serializer = OrderSchedulePauseSerializer(data={})
        self.assertFalse(serializer.is_valid())
        self.assertIn("until_date", serializer.errors)
