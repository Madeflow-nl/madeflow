"""Attributie-bewijs: na een pincode-switch staat de VOLGENDE kassahandeling op
de nieuwe medewerker (de kern van "wie deed wat" op een gedeelde tablet).

PLAN_KASSA_PINCODE_LOGIN COMMIT_9. Mechaniek ligt in COMMIT_4 (`login()` re-bind);
deze test bewijst het end-to-end via een echte actor-loggende actie (retour, die
een `AuditLog` met `actor_user` schrijft).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import AuditLog, TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, enroll_device
from kassa.services.pin_auth import set_pin
from orders.models import Order


def _counter_order(tenant: Any, customer: Any) -> Order:
    return Order.objects.create(
        tenant=tenant,
        customer=customer,
        status="completed",
        fulfilment_type="counter",
        created_via="kassa",
        order_date=timezone.now(),
        total=Decimal("10.00"),
    )


@override_settings(ALLOWED_HOSTS=["*"])
class AttributieNaPinSwitchTests(MadeFlowTestCase):
    """Twee medewerkers, één gedeelde tablet: ieder z'n eigen attributie."""

    TOKEN = "tok_attributie_tablet"

    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.user_a = User.objects.create_user(username="anouk", password="pw")  # noqa: S106
        self.staff_a = TenantStaff.objects.create(
            user=self.user_a, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.user_b = User.objects.create_user(username="bram", password="pw")  # noqa: S106
        self.staff_b = TenantStaff.objects.create(
            user=self.user_b, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        set_pin(self.staff_a, "111111")
        set_pin(self.staff_b, "222222")
        enroll_device(self.tenant, self.user_a, self.TOKEN, label="Balie-tablet")

        self.order_a = _counter_order(self.tenant, self.customer)
        self.order_b = _counter_order(self.tenant, self.customer)

        self.client = Client()
        self.client.cookies[DEVICE_TOKEN_COOKIE] = self.TOKEN

    def _unlock(self, pin: str) -> Any:
        return self.client.post("/pin/unlock/", {"pin": pin}, HTTP_HOST=self.kassa_host)

    def _retour(self, order: Order) -> Any:
        return self.client.post(
            "/api/retour/",
            data=json.dumps(
                {"order_id": order.pk, "reden": "Verkeerd aangeslagen", "refund_methode": "contant"}
            ),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    def test_volgende_handeling_staat_op_de_nieuwe_medewerker(self) -> None:
        # Medewerker A ontgrendelt en doet een retour.
        self.assertEqual(self._unlock("111111").status_code, 302)
        self.assertEqual(self.client.session.get("_auth_user_id"), str(self.user_a.pk))
        self.assertEqual(self._retour(self.order_a).status_code, 200)

        # Medewerker B ontgrendelt op DEZELFDE tablet en doet een retour.
        self.assertEqual(self._unlock("222222").status_code, 302)
        self.assertEqual(self.client.session.get("_auth_user_id"), str(self.user_b.pk))
        self.assertEqual(self._retour(self.order_b).status_code, 200)

        # Attributie: elke retour staat op de juiste medewerker, niet op de vorige.
        log_a = AuditLog.objects.get(action="kassa_retour", target_id=self.order_a.pk)
        log_b = AuditLog.objects.get(action="kassa_retour", target_id=self.order_b.pk)
        self.assertEqual(log_a.actor_user, self.user_a)
        self.assertEqual(log_b.actor_user, self.user_b)
        self.assertNotEqual(log_b.actor_user, self.user_a)
