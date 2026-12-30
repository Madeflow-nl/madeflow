"""Tests voor het cross-klant niet-verzonden-mail-overzicht (COMMIT_5b).

De regel die de tests uitspreken: de lijst toont alleen de eigen, onopgeloste
dead-letters (tenant-isolatie), schaalt niet in queries met het aantal rijen
(batch-fetch, geen N+1), is geruststellend leeg, en het bel-alarm linkt hierheen.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from alerts.services import AlertService
from core.models import Tenant, TenantStaff
from core.test_base import MadeFlowTestCase
from notifications.models import FailedOutboundEmail
from orders.models import Order
from orders.models.location import PickupLocation

_RESOLVED_AT = datetime(2026, 6, 13, 9, 0, tzinfo=UTC)


class DeadLetterListViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )

    def _url(self) -> str:
        return reverse("dead_letter_list")

    def _make_order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=date(2026, 6, 14),
            pickup_location=self.location,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )

    def _make_dead_letter(self, **over: Any) -> FailedOutboundEmail:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "mail_type": "ready_for_pickup",
            "recipient": "klant@example.nl",
            "context_ids": {},
            "idempotency_key": "k",
            "failure_reason": "MailgunPermanent: 400",
        }
        defaults.update(over)
        return FailedOutboundEmail.objects.create(**defaults)

    def test_lijst_toont_alleen_eigen_onopgeloste(self) -> None:
        self._make_dead_letter(recipient="eigen@example.nl", idempotency_key="eigen")
        self._make_dead_letter(
            recipient="opgelost@example.nl", idempotency_key="opg", resolved_at=_RESOLVED_AT
        )
        other = Tenant.objects.create(name="Ander", slug="ander-list", domain="ander.example.com")
        FailedOutboundEmail.objects.create(
            tenant=other,
            mail_type="ready_for_pickup",
            recipient="ander@example.nl",
            context_ids={},
            idempotency_key="ander",
            failure_reason="x",
        )

        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "eigen@example.nl")
        self.assertNotContains(resp, "opgelost@example.nl")
        self.assertNotContains(resp, "ander@example.nl")

    def test_lege_state_is_geruststellend(self) -> None:
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Alle mail is verstuurd.")

    def test_geen_n_plus_1_bij_meer_rijen(self) -> None:
        order_a = self._make_order()
        self._make_dead_letter(idempotency_key="a", context_ids={"order_id": order_a.pk})
        self.client.get(self._url())  # warmup: sessie/auth-caches buiten de meting
        with CaptureQueriesContext(connection) as ctx_one:
            self.client.get(self._url())

        order_b = self._make_order()
        order_c = self._make_order()
        self._make_dead_letter(idempotency_key="b", context_ids={"order_id": order_b.pk})
        self._make_dead_letter(idempotency_key="c", context_ids={"order_id": order_c.pk})
        with CaptureQueriesContext(connection) as ctx_three:
            self.client.get(self._url())

        # Batch-fetch: meer order-gebonden rijen mag GEEN extra queries kosten.
        self.assertEqual(len(ctx_three), len(ctx_one))

    def test_lage_rol_geen_toegang(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_CASHIER
        )
        resp = self.client.get(self._url())
        self.assertNotEqual(resp.status_code, 200)

    def test_bel_alarm_link_wijst_naar_lijst(self) -> None:
        AlertService.create_or_update_mail_dead_letter_alert(self.tenant, count=2)
        alert = Alert.objects.get(tenant=self.tenant, alert_type="mail_dead_letter")
        self.assertEqual(alert.link, self._url())
