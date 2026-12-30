"""Neutraal landen geeft dezelfde eindstand als het Mollie-pad (ADR-0020 regel 7, CCV_3b).

Voor toonbank, afhaal en tafel, en voor elke einduitspraak, worden twee gelijke pins
gestart via de echte kassadiensten: de ene bij Mollie (landt via ``process_webhook``), de
andere bij een aanbieder op het neutrale kenmerk (landt via ``land_pos_verdict``). Daarna
moet de eindstand gelijk zijn. Bewuste verschillen staan in ``BEWUST_ANDERS``.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from kassa.models import KassaTrustedDevice, Table
from kassa.services.pickup import start_pin_for_pickup
from kassa.services.pin_sale import start_pin_sale
from kassa.services.tafelplan import open_table, save_floor_plan, start_pin_for_table
from kassa.tests_pin_betaalwijze import _NepCcv
from kassa.tests_services_tafelplan import _TafelFixtureMixin
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment, PinAttemptEvent
from payments.payment_landing import land_pos_verdict
from payments.pin_attempt import Verdict
from payments.pin_attempt_log import SOURCE_WEBHOOK
from payments.services import PaymentService
from payments.terminal_providers import PROVIDERS

_CLIENT = "payments.services.MollieClient"
_WEBHOOK = "https://kassa.gelijk.example/api/payments/webhook/"

# Uitspraak -> het statuswoord waarmee Mollie hetzelfde zegt.
UITSPRAKEN = {
    Verdict.PAID: "paid",
    Verdict.FAILED: "failed",
    Verdict.CANCELLED: "canceled",
    Verdict.EXPIRED: "expired",
}
SOORTEN = ("toonbank", "afhaal", "tafel")

# Velden die bewust mogen verschillen, met de reden. ``None`` = bij elke uitspraak.
BEWUST_ANDERS: set[tuple[str, str, Verdict | None]] = {
    # De toonbankverkoop krijgt de betaalwijze van de aanbieder (CCV_1c).
    ("toonbank", "betaalwijze", None),
    # Een betaalde tafel krijgt de betaalwijze van de aanbieder (CCV_6b); onbetaald blijft
    # hij bij beide "not_paid".
    ("tafel", "betaalwijze", Verdict.PAID),
}


class NepNeutraal(_NepCcv):
    """Geeft elke pin een eigen kenmerk, zodat er meerdere naast elkaar kunnen bestaan."""

    def submit(self, session: Any, **kwargs: Any) -> Any:
        antwoord = super().submit(session, **kwargs)
        return type(antwoord)(
            provider_id=f"nep_{uuid4().hex[:12]}",
            verdict=antwoord.verdict,
            provider_status=antwoord.provider_status,
        )


class LandenGelijkAanMollieTests(FrozenTimeMixin, _TafelFixtureMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"  # noqa: S105
        self.tenant.save(update_fields=["mollie_api_key"])
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.devices = {
            aanbieder: KassaTrustedDevice.objects.create(
                tenant=self.tenant,
                user=self.user,
                device_token_hash=f"hash-{aanbieder}",
                selected_terminal=MollieTerminal.objects.create(
                    tenant=self.tenant,
                    location=self.location,
                    mollie_terminal_id=f"term_{aanbieder}_{uuid4().hex[:6]}",
                    provider=aanbieder,
                ),
            )
            for aanbieder in ("mollie", "ccv")
        }
        self.mollie = MagicMock()
        for patcher in (
            patch(_CLIENT, return_value=self.mollie),
            patch.dict(PROVIDERS, {"ccv": NepNeutraal()}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self._tafelnummer = 0

    # --- een pin starten via de echte dienst -------------------------------------------
    def start(self, soort: str, aanbieder: str) -> tuple[Order, Payment, Table | None]:
        device = self.devices[aanbieder]
        mollie_id = f"tr_{uuid4().hex[:12]}"
        self.mollie.payments.create.return_value = SimpleNamespace(
            id=mollie_id, status="open", expires_at=None
        )
        self.mollie.payments.list.return_value = []
        tafel: Table | None = None
        gemeenschappelijk: dict[str, Any] = {
            "tenant": self.tenant,
            "device": device,
            "webhook_url": _WEBHOOK,
            "idempotency_key": uuid4(),
        }
        if soort == "toonbank":
            order = start_pin_sale(lines=self._lines(2), **gemeenschappelijk).order
        elif soort == "afhaal":
            order = Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="ready_pickup",
                order_date=timezone.now(),
                pickup_date=timezone.localdate(),
                fulfilment_type="pickup",
                payment_method="cod",
                total=Decimal("6.00"),
            )
            start_pin_for_pickup(order_id=order.pk, **gemeenschappelijk)
        else:
            self._tafelnummer += 1
            bestaand = [
                {"id": t.pk, **plan}
                for t, plan in zip(
                    Table.objects.filter(tenant=self.tenant).order_by("pk"),
                    self._plan(*[f"T{i}" for i in range(1, self._tafelnummer)]),
                    strict=True,
                )
            ]
            nieuw = self._plan(*[f"T{i}" for i in range(1, self._tafelnummer + 1)])[-1]
            tafels = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=[*bestaand, nieuw])
            tafel = tafels[-1]
            order = open_table(
                tenant=self.tenant, actor=self.user, table_id=tafel.pk, lines=self._lines(2)
            )
            start_pin_for_table(table_id=tafel.pk, **gemeenschappelijk)
        payment = Payment.objects.get(order=order, method="pointofsale", status="pending")
        return order, payment, tafel

    def land(self, aanbieder: str, payment: Payment, verdict: Verdict) -> None:
        if aanbieder == "mollie":
            self.mollie.payments.get.return_value = SimpleNamespace(
                id=payment.mollie_payment_id,
                status=UITSPRAKEN[verdict],
                method="pointofsale",
                paid_at=None,
                expires_at=None,
                is_cancelable=False,
                metadata={},
            )
            PaymentService(tenant=self.tenant).process_webhook(
                str(payment.mollie_payment_id), pin_source=SOURCE_WEBHOOK
            )
        else:
            self.assertIs(land_pos_verdict(payment, verdict, source=SOURCE_WEBHOOK), True)

    def eindstand(self, order: Order, payment: Payment, tafel: Table | None) -> dict[str, Any]:
        order.refresh_from_db()
        payment.refresh_from_db()
        if tafel is not None:
            tafel.refresh_from_db()
        return {
            "bestelling": order.status,
            "betaalwijze": order.payment_method,
            "mislukt_gemeld": order.payment_failed_at is not None,
            "betaling": payment.status,
            "methode": payment.method,
            "betaald_op": payment.paid_at is not None,
            "opzij": payment.pos_set_aside_at is not None,
            "tafel_vrij": None if tafel is None else tafel.current_order_id is None,
            "logboek": [
                (r.kind, r.from_state, r.to_state, r.source, r.verdict, r.unexpected)
                for r in PinAttemptEvent.objects.filter(payment_id=payment.pk).order_by("pk")
            ],
        }

    def test_elke_soort_en_elke_uitspraak_eindigt_gelijk(self) -> None:
        for soort in SOORTEN:
            for verdict in UITSPRAKEN:
                with self.subTest(soort=soort, uitspraak=str(verdict)):
                    standen = {}
                    for aanbieder in ("mollie", "ccv"):
                        order, payment, tafel = self.start(soort, aanbieder)
                        self.land(aanbieder, payment, verdict)
                        standen[aanbieder] = self.eindstand(order, payment, tafel)

                    for veld, waarde in standen["mollie"].items():
                        if {(soort, veld, None), (soort, veld, verdict)} & BEWUST_ANDERS:
                            self.assertNotEqual(standen["ccv"][veld], waarde, (soort, veld))
                            continue
                        self.assertEqual(standen["ccv"][veld], waarde, (soort, veld))

    def test_de_eindstand_is_niet_leeg(self) -> None:
        """Bewaakt dat de vergelijking iets vergelijkt: betaald rondt echt af."""
        order, payment, tafel = self.start("tafel", "ccv")
        self.land("ccv", payment, Verdict.PAID)

        stand = self.eindstand(order, payment, tafel)

        self.assertEqual((stand["betaling"], stand["betaald_op"]), ("paid", True))
        self.assertIs(stand["tafel_vrij"], True)
        self.assertTrue(stand["logboek"])
