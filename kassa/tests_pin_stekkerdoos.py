"""Dispatchbewijs: de kassa bedient een pinterminal via de stekkerdoos (ADR-0020).

Een neppe aanbieder hangt aan de terminal en de echte views draaien: start, statuscheck,
annuleren en tafel afbreken. De nep ziet elke stap en Mollie wordt nooit aangesproken. Zo
is bewezen dat een volgende aanbieder (CCV, Adyen) alleen een stekker hoeft te leveren.
"""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from kassa.services.tafel_betalen import cancel_pin_for_table
from kassa.tests_services_pin_sale import _CLIENT, _PinFixtureMixin
from kassa.tests_services_tafel_betalen import _TafelBetalenBase
from orders.models import Order
from payments.models import Payment, PinAttemptEvent
from payments.pin_attempt import Verdict
from payments.terminal_providers import PROVIDERS, Reading, Submission


class _NepAanbieder:
    """Stekker zonder buitenwereld; schrijft op wat de kassa hem vraagt."""

    key = "nep"
    # Deelt in deze test de kolom met Mollie. Een echte tweede aanbieder krijgt het
    # neutrale paar ``pos_provider`` + ``pos_reference`` (ADR-0020, regel 6).
    reference_field = "mollie_payment_id"
    idempotency_window = timedelta(hours=24)
    order_payment_method = "mollie"
    orphan_may_close_locally = True

    def __init__(self) -> None:
        self.gevraagd: list[str] = []
        self.uitspraak = Verdict.OPEN

    def open_session(self, tenant: Any) -> str:
        self.gevraagd.append("open_session")
        return "sessie"

    def terminal_occupied(self, session: Any, **kwargs: Any) -> bool:
        self.gevraagd.append("terminal_occupied")
        return False

    def submit(self, session: Any, **kwargs: Any) -> Submission:
        self.gevraagd.append("submit")
        return Submission(provider_id="nep_1", verdict=Verdict.OPEN, provider_status="open")

    def read(self, tenant: Any, payment: Payment) -> Reading:
        self.gevraagd.append("read")
        return Reading(verdict=self.uitspraak, raw=None)

    def cancel(self, tenant: Any, payment: Payment, reading: Reading) -> bool:
        self.gevraagd.append("cancel")
        return False

    def refresh(self, tenant: Any, payment: Payment) -> None:
        self.gevraagd.append("refresh")


def _alleen_de_nep(test: Any) -> _NepAanbieder:
    """Hang de neppe aanbieder vóór Mollie in de registry en bewaak dat Mollie stil blijft.

    ``clear=True`` zet de nep vooraan: de registry vult Mollie daarna zelf weer aan. Omdat
    beide in deze test dezelfde kolom gebruiken, wint de eerste.
    """
    nep = _NepAanbieder()
    for patcher in (patch.dict(PROVIDERS, {"nep": nep}, clear=True), patch(_CLIENT)):
        mock = patcher.start()
        test.addCleanup(patcher.stop)
    test.addCleanup(lambda: mock.assert_not_called())
    return nep


@override_settings(ALLOWED_HOSTS=["*"])
class KassaViaDeStekkerdoosTests(_PinFixtureMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.terminal.provider = "nep"
        self.terminal.save(update_fields=["provider"])
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        raw_token = "device-token-abc"  # noqa: S105
        KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=cashier,
            device_token_hash=hash_device_token(raw_token),
            selected_terminal=self.terminal,
            label="Balie",
        )
        self.client = Client()
        self.client.login(username="kassa1", password="pw")  # noqa: S106
        self.client.cookies[DEVICE_TOKEN_COOKIE] = raw_token
        self.nep = _alleen_de_nep(self)

    def _post(self, path: str, body: dict[str, object]) -> Any:
        return self.client.post(
            path, data=json.dumps(body), content_type="application/json", HTTP_HOST=self.kassa_host
        )

    def _start(self) -> int:
        resp = self._post(
            "/api/pin/start/",
            {
                "lines": [{"product_id": self.product.pk, "quantity": 1}],
                "idempotency_key": str(uuid4()),
            },
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        return int(resp.json()["order_id"])

    def test_start_status_en_annuleren_lopen_door_de_stekker(self) -> None:
        order_id = self._start()
        self.assertEqual(self.nep.gevraagd, ["open_session", "terminal_occupied", "submit"])

        status = self.client.get(
            "/api/pin/status/", {"order_id": order_id}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(status.json()["state"], "waiting")
        self.assertEqual(self.nep.gevraagd[-1], "refresh")

        annuleren = self._post("/api/pin/cancel/", {"order_id": order_id})
        self.assertEqual(annuleren.status_code, 200, annuleren.content)
        self.assertEqual(self.nep.gevraagd[-2:], ["read", "cancel"])

        payment = Payment.objects.get(order_id=order_id, method="pointofsale")
        self.assertEqual(payment.mollie_payment_id, "nep_1")
        self.assertEqual(payment.status, "pending")  # intrekken geweigerd: opzij, niet dood
        self.assertIsNotNone(payment.pos_set_aside_at)
        self.assertEqual(Order.objects.get(pk=order_id).status, "cancelled")

    def test_logboek_noemt_de_aanbieder_en_volgt_de_ronde(self) -> None:
        order_id = self._start()
        self._post("/api/pin/cancel/", {"order_id": order_id})

        payment = Payment.objects.get(order_id=order_id, method="pointofsale")
        regels = list(PinAttemptEvent.objects.filter(payment_id=payment.pk))
        self.assertEqual(
            [(r.kind, r.to_state, r.source) for r in regels],
            [
                ("transition", "reserved", "start"),
                ("transition", "on_terminal", "start"),
                ("stop_refused", "", "stop"),
                ("set_aside", "", "cashier"),
            ],
        )
        self.assertEqual({r.provider for r in regels[1:]}, {"nep"})
        self.assertFalse(any(r.unexpected for r in regels))

    def test_al_betaald_bij_de_aanbieder_weigert_het_annuleren(self) -> None:
        order_id = self._start()
        self.nep.uitspraak = Verdict.PAID

        resp = self._post("/api/pin/cancel/", {"order_id": order_id})

        self.assertEqual(resp.status_code, 409)
        self.assertEqual(self.nep.gevraagd[-1], "read")  # geen poging tot intrekken
        self.assertNotEqual(Order.objects.get(pk=order_id).status, "cancelled")

    def test_onbekende_aanbieder_op_de_terminal_start_niets(self) -> None:
        self.terminal.provider = "bestaat_niet"
        self.terminal.save(update_fields=["provider"])

        resp = self._post(
            "/api/pin/start/",
            {
                "lines": [{"product_id": self.product.pk, "quantity": 1}],
                "idempotency_key": str(uuid4()),
            },
        )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(self.nep.gevraagd, [])
        self.assertFalse(Payment.objects.filter(method="pointofsale").exists())


class TafelAfbrekenViaDeStekkerdoosTests(_TafelBetalenBase):
    def setUp(self) -> None:
        super().setUp()
        self.nep = _alleen_de_nep(self)
        self.order = self._open()
        self.betaling = Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            method="pointofsale",
            mollie_payment_id="nep_tafel",
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=str(uuid4()),
        )

    def test_tafel_afbreken_leest_bij_de_stekker_en_zet_opzij(self) -> None:
        cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        self.assertEqual(self.nep.gevraagd, ["read", "cancel"])
        soorten = [r.kind for r in PinAttemptEvent.objects.filter(payment_id=self.betaling.pk)]
        self.assertEqual(soorten, ["stop_refused", "set_aside"])
        self.betaling.refresh_from_db()
        self.assertEqual(self.betaling.status, "pending")
        self.assertIsNotNone(self.betaling.pos_set_aside_at)

    def test_onbereikbare_aanbieder_staat_als_niet_gelezen_in_het_logboek(self) -> None:
        with patch.object(self.nep, "read", side_effect=OSError("aanbieder onbereikbaar")):
            cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

        regels = list(PinAttemptEvent.objects.filter(payment_id=self.betaling.pk))
        self.assertEqual([r.kind for r in regels], ["stop_refused", "set_aside"])
        self.assertEqual(regels[0].detail, {"reason": "provider_unreachable"})
        self.assertEqual(regels[0].verdict, "")
        self.betaling.refresh_from_db()
        self.assertIsNotNone(self.betaling.pos_set_aside_at)
