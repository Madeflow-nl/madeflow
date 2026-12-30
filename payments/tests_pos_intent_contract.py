"""Contract: de orderconstraint en ``terminal_busy`` delen één definitie van "levend".

BTR-2026-0009: de oude grendel in ``create_pos_payment`` zonderde een opzijgezette
pinpoging uit, de intentielaag niet. Deze test bewaakt dat beide lagen dezelfde
Q-constante gebruiken, zodat een uitzondering nooit in de ene laag wel en in de
andere niet geldt.
"""

from __future__ import annotations

import inspect

from django.db import models
from django.test import SimpleTestCase

from payments import services_terminal_intent
from payments.models import LIVE_PAYMENT_INTENT_Q, Payment


class LivePaymentIntentContractTests(SimpleTestCase):
    def test_orderconstraint_gebruikt_de_gedeelde_definitie(self) -> None:
        constraint = next(
            c for c in Payment._meta.constraints if c.name == "unique_live_payment_intent_per_order"
        )
        assert isinstance(constraint, models.UniqueConstraint)
        self.assertEqual(
            constraint.condition, models.Q(order__isnull=False) & LIVE_PAYMENT_INTENT_Q
        )

    def test_gedeelde_definitie_kent_de_uitzonderingen_van_de_oude_grendel(self) -> None:
        self.assertEqual(
            LIVE_PAYMENT_INTENT_Q,
            models.Q(status="pending", pos_set_aside_at__isnull=True)
            & ~models.Q(provider_creation_status=""),
        )

    def test_terminal_busy_filtert_op_dezelfde_definitie_plus_het_pos_venster(self) -> None:
        source = inspect.getsource(services_terminal_intent.reserve_pos_intent)
        self.assertIn("LIVE_PAYMENT_INTENT_Q", source)
        self.assertIn("POS_OPEN_WINDOW", source)
        self.assertNotIn("provider_creation_status__in", source)
