"""Tests voor de betaalde delen op een lopende tafel."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from kassa.services.betaalde_delen import betaalde_delen
from kassa.services.tafelplan import open_table, save_floor_plan, table_state
from kassa.tests_services_tafelplan import _TafelFixtureMixin
from payments.models import Payment


class BetaaldeDelenTests(_TafelFixtureMixin, MadeFlowTestCase):
    def test_alleen_betaald_telt_en_elke_weg_heeft_zijn_soort(self) -> None:
        [tafel] = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("T1"))
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=tafel.pk, lines=self._lines()
        )
        for methode in ("contant", "pin", "pointofsale", "ideal", "bitcoin"):
            Payment.objects.create(
                order=order, method=methode, amount=Decimal("0.10"), status="paid"
            )
        Payment.objects.create(order=order, method="pin", amount=Decimal("9"), status="pending")

        tafel.refresh_from_db()
        delen = table_state(tafel)["betalingen"]

        self.assertEqual([d["soort"] for d in delen], ["contant", "pin", "pin", "qr", "bitcoin"])
        self.assertEqual({d["bedrag"] for d in delen}, {"0.10"})

    def test_vrije_tafel_heeft_geen_delen(self) -> None:
        self.assertEqual(betaalde_delen(None), [])
