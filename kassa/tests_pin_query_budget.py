"""IJkpunt: hoeveel queries de pinflow kost (ADR-0020, NAAD_1b).

Gemeten op de code van vóór de stekkerdoos. De getallen bewaken het budget "geen extra query
op het hot pad": de stekkerdoos zelf mag niets toevoegen. Ze veranderen precies één keer, in
NAAD_3, en dan met het aantal overgangen dat het logboek per scenario vastlegt; elke verhoging
staat verantwoord in de commit-message van die commit.

Elk scenario warmt eerst op met een gelijke aanroep (tenant-routing, sessie) en leegt de
content-type-cache vlak voor de meting, zodat het getal niet afhangt van de volgorde waarin
tests draaien.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from kassa.services.pin_sale import cancel_pin_sale, start_pin_sale
from kassa.tests_services_pin_sale import _CLIENT, _MOLLIE_ID, _WEBHOOK, _PinFixtureMixin

# Gemeten op 21 nov 2026 (main 00f4dc9c7 + NAAD_1a); gelijk op de snelle testdatabase en op Postgres.
# NAAD_3b (logboek): elke logboekregel kost drie statements (savepoint, insert, release), zodat een
# mislukte insert de betaling niet meeneemt. Een poll zonder verandering schrijft niets en blijft gelijk.
QUERIES_PINSTART = (
    50  # 43 + 2 logboekregels + 1 medewerker en toestel op de bestelling (dagrapport)
)
QUERIES_POLL_ZONDER_VERANDERING = 22
QUERIES_POLL_NAAR_MISLUKT = 28  # 25 + 1 logboekregel
# 34 + 1 logboekregel + 1 bonprinter-check (ADR-0024) + 2 voor het slot op een deelbetaling
# (order op slot, betalingen lezen; alleen in de ene poll waarin het geld binnenkomt)
QUERIES_POLL_NAAR_BETAALD = 40
QUERIES_STOPPEN_OPZIJ = 20  # 14 + 2 logboekregels (intrekken geweigerd, opzij gezet)


def _mollie(status: str = "open", **extra: Any) -> SimpleNamespace:
    velden: dict[str, Any] = {
        "id": _MOLLIE_ID,
        "status": status,
        "expires_at": None,
        "method": "pointofsale",
        "paid_at": None,
        "is_cancelable": False,
    }
    velden.update(extra)
    return SimpleNamespace(**velden)


@override_settings(ALLOWED_HOSTS=["*"])
class PinQueryBudgetTests(_PinFixtureMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        raw_token = "device-token-abc"  # noqa: S105
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=cashier,
            device_token_hash=hash_device_token(raw_token),
            selected_terminal=self.terminal,
            label="Balie",
        )
        self.client = Client()
        self.client.login(username="kassa1", password="pw")  # noqa: S106
        self.client.cookies[DEVICE_TOKEN_COOKIE] = raw_token
        self.mollie = MagicMock()
        # Elke start krijgt een eigen Mollie-id (uniek in de database).
        self.mollie.payments.create.side_effect = lambda *a, **k: _mollie(
            id=f"tr_{uuid4().hex[:10]}"
        )
        self.mollie.payments.get.return_value = _mollie("open")
        patcher = patch(_CLIENT, return_value=self.mollie)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _start(self) -> Any:
        return start_pin_sale(
            tenant=self.tenant,
            device=self.device,
            lines=self._lines(1),
            idempotency_key=uuid4(),
            webhook_url=_WEBHOOK,
        )

    def _poll(self, order_id: int) -> str:
        resp = self.client.get(
            "/api/pin/status/", {"order_id": order_id}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 200)
        return str(resp.json()["state"])

    def _tel(self, verwacht: int, actie: Any) -> None:
        # Content types zitten in een procesbrede cache die andere tests al gevuld kunnen
        # hebben; leeg meten maakt het getal onafhankelijk van de testvolgorde.
        ContentType.objects.clear_cache()
        with CaptureQueriesContext(connection) as ctx:
            actie()
        self.assertEqual(
            len(ctx.captured_queries),
            verwacht,
            "\n".join(q["sql"][:160] for q in ctx.captured_queries),
        )

    def test_pinstart(self) -> None:
        eerste = self._start()
        cancel_pin_sale(tenant=self.tenant, order_id=eerste.order.pk)  # opzij: terminal weer vrij
        self._tel(QUERIES_PINSTART, self._start)

    def test_poll_zonder_verandering(self) -> None:
        order_id = self._start().order.pk
        self._poll(order_id)
        self._tel(QUERIES_POLL_ZONDER_VERANDERING, lambda: self._poll(order_id))

    def test_poll_naar_mislukt(self) -> None:
        order_id = self._start().order.pk
        self._poll(order_id)
        self.mollie.payments.get.return_value = _mollie("failed")
        self._tel(QUERIES_POLL_NAAR_MISLUKT, lambda: self._poll(order_id))

    def test_poll_naar_betaald(self) -> None:
        order_id = self._start().order.pk
        self._poll(order_id)
        self.mollie.payments.get.return_value = _mollie("paid")
        self._tel(QUERIES_POLL_NAAR_BETAALD, lambda: self._poll(order_id))

    def test_stoppen_opzij(self) -> None:
        order_id = self._start().order.pk
        self._poll(order_id)
        self._tel(
            QUERIES_STOPPEN_OPZIJ,
            lambda: cancel_pin_sale(tenant=self.tenant, order_id=order_id),
        )
