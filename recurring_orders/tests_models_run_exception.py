"""ScheduleRunException: opslag van "op die datum anders of overgeslagen" (COMMIT_09).

Nog geen lezer; dit borgt het model: uniek per (vaste bestelling, datum), tenant-isolatie
en de regels-validatie in `clean`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from core.models.audit_log import ActorType
from core.test_base import TwoTenantTestCase
from orders.models import Order
from products.models import Product
from recurring_orders.models import (
    SOORT_AFWIJKEND,
    SOORT_OVERSLAAN,
    OrderSchedule,
    ScheduleRunException,
)


class RunExceptionTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.schedule = self._schedule(self.tenant, self.customer)
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desem", vat_category=self.vat_laag, is_active=True
        )
        self.vreemd_product = Product.objects.create(
            tenant=self.other_tenant,
            name="Vreemd",
            vat_category=self.other_vat_laag,
            is_active=True,
        )

    def _schedule(self, tenant: Any, customer: Any) -> OrderSchedule:
        order = Order.objects.create(
            tenant=tenant,
            customer=customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("5.00"),
            fulfilment_type="pickup",
            pickup_date=date(2026, 5, 2),
        )
        return OrderSchedule.objects.create(
            tenant=tenant,
            customer=customer,
            template_order=order,
            frequency="weekly",
            start_date=date(2026, 5, 9),
            next_run_date=date(2026, 5, 9),
            created_by_tenant=True,
        )

    def _uitzondering(self, **velden: Any) -> ScheduleRunException:
        waarden: dict[str, Any] = {
            "tenant": self.tenant,
            "schedule": self.schedule,
            "run_date": date(2026, 5, 16),
            "soort": SOORT_OVERSLAAN,
            "created_by_actor": ActorType.CUSTOMER,
        }
        waarden.update(velden)
        return ScheduleRunException(**waarden)

    def _regel(self, **velden: Any) -> dict[str, Any]:
        regel: dict[str, Any] = {
            "product_id": self.product.id,
            "quantity": 2,
            "selected_options": [],
            "custom_text": None,
        }
        regel.update(velden)
        return regel

    def test_overslaan_en_afwijkend_zijn_geldig(self) -> None:
        overslaan = self._uitzondering()
        overslaan.full_clean()
        overslaan.save()
        afwijkend = self._uitzondering(
            run_date=date(2026, 5, 23), soort=SOORT_AFWIJKEND, regels=[self._regel()]
        )
        afwijkend.full_clean()
        afwijkend.save()
        self.assertEqual(
            list(
                ScheduleRunException.objects.for_tenant(self.tenant).values_list("soort", flat=True)
            ),
            [SOORT_OVERSLAAN, SOORT_AFWIJKEND],
        )

    def test_tweede_uitzondering_op_dezelfde_datum_weigert(self) -> None:
        self._uitzondering().save()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._uitzondering(soort=SOORT_AFWIJKEND, regels=[self._regel()]).save()

    def test_schedule_van_andere_tenant_weigert(self) -> None:
        vreemd = self._schedule(self.other_tenant, self.other_customer)
        with self.assertRaises(ValidationError):
            self._uitzondering(schedule=vreemd).save()
        self.assertFalse(ScheduleRunException.objects.exists())

    def test_tenant_scoping(self) -> None:
        self._uitzondering().save()
        vreemd = self._schedule(self.other_tenant, self.other_customer)
        self._uitzondering(tenant=self.other_tenant, schedule=vreemd).save()
        self.assertEqual(ScheduleRunException.objects.for_tenant(self.tenant).count(), 1)
        self.assertEqual(ScheduleRunException.objects.for_tenant(self.other_tenant).count(), 1)

    def test_overslaan_met_regels_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            self._uitzondering(regels=[self._regel()]).full_clean()

    def test_afwijkend_zonder_regels_weigert(self) -> None:
        with self.assertRaises(ValidationError):
            self._uitzondering(soort=SOORT_AFWIJKEND, regels=[]).full_clean()

    def test_ongeldige_regels_weigeren(self) -> None:
        gevallen = [
            ["geen object"],
            [self._regel(product_id="5")],
            [self._regel(product_id=True)],
            [self._regel(quantity=0)],
            [self._regel(quantity=1000)],
            [self._regel(selected_options="glutenvrij")],
            [self._regel(custom_text="x" * 501)],
            [self._regel(product_id=self.vreemd_product.id)],
        ]
        for regels in gevallen:
            with self.subTest(regels=regels), self.assertRaises(ValidationError):
                self._uitzondering(soort=SOORT_AFWIJKEND, regels=regels).full_clean()

    def test_verdwijnt_met_de_vaste_bestelling(self) -> None:
        self._uitzondering().save()
        self.schedule.delete()
        self.assertFalse(ScheduleRunException.objects.exists())
