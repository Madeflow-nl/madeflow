"""Bevinding 5 van de koude blik (3 okt 2026): afwijkende opties in de klaarstaande bestelling.

Staat de klaarstaande regel zonder optie terwijl de vaste regel er een heeft (optie was
inactief bij het maken, of de balie paste hem aan), dan kreeg hij bij Wijzig het hele
aantal er nog eens bij. Fixtures uit `tests_services_extra_in_order`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from orders.models.order_line import OrderLine
from products.models import ProductOption
from recurring_orders.models import OrderSchedule
from recurring_orders.services.levering_wijzig import breng_regels_naar_stand
from recurring_orders.services.template_regels import regels_snapshot
from recurring_orders.services.vaste_bestelling_wijzig import wijzig_vaste_bestelling
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class _Base(_ExtraInOrderBase):
    def _wijzig(self, **kwargs: Any) -> None:
        kwargs.setdefault("actor_user", self.user)
        wijzig_vaste_bestelling(self.schedule, **kwargs)

    def _template(self) -> Any:
        template = OrderSchedule.objects.get(pk=self.schedule.pk).template
        assert template is not None
        return template

    def _klaar_aantal(self) -> int:
        return sum(r.quantity for r in OrderLine.objects.filter(order=self.klaar))


class AfwijkendeOptiesInDeBestellingTests(_Base):
    """Bevinding 5: klaarstaande regel zonder optie, vaste met optie: geen dubbel aantal."""

    def setUp(self) -> None:
        super().setUp()
        self.gesneden = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        self._template().lines.update(
            selected_options=[{"id": str(self.gesneden.pk), "name": "Gesneden", "price": "0.25"}]
        )

    def test_meer_telt_het_bestaande_deel_mee(self) -> None:
        self._wijzig(
            regels=[{"product_id": self.brood.pk, "quantity": 3}],
        )
        self.assertEqual(self._klaar_aantal(), 3)

    def test_minder_haalt_af_van_de_afwijkende_regel(self) -> None:
        self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 1}])
        self.assertEqual(self._klaar_aantal(), 1)

    def test_breng_regels_rechtstreeks(self) -> None:
        oud = regels_snapshot(self._template())
        nieuw = [{**oud[0], "quantity": 4}]
        verschil = breng_regels_naar_stand(
            self.klaar,
            self.schedule,
            oud,
            nieuw,
            date(2026, 5, 8),
            actor_user=self.user,
            actor_type="customer",
        )
        self.assertEqual(list(verschil.values()), [2])
        self.assertEqual(self._klaar_aantal(), 4)


class ExtraBijVasteRegelMetOptieTests(_Base):
    """Koude blik ronde 2, bevinding D: een eenmalige extra blijft staan."""

    def setUp(self) -> None:
        super().setUp()
        from core.models.audit_log import ActorType
        from recurring_orders.services.extra_in_order import voeg_extra_toe_aan_bestelling
        from recurring_orders.services.levering import eerstvolgende_levering

        self.gesneden = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        snapshot = [{"id": str(self.gesneden.pk), "name": "Gesneden", "price": "0.25"}]
        self._template().lines.update(selected_options=snapshot)
        self.klaar.lines.all().delete()
        from orders.services.order_edit import OrderEditService

        OrderEditService().add_order_line(
            self.klaar, self.brood.pk, 2, selected_option_ids=[self.gesneden.pk]
        )
        from unittest.mock import patch

        with patch("notifications.email_queue.enqueue.enqueue"):
            voeg_extra_toe_aan_bestelling(
                self.schedule,
                self.brood,
                1,
                actor_user=self.user,
                actor_type=ActorType.CUSTOMER,
                levering=eerstvolgende_levering(self.schedule),
            )

    def _stand(self) -> list[tuple[int, int]]:
        return sorted(
            (len(r.selected_options), r.quantity)
            for r in OrderLine.objects.filter(order=self.klaar)
        )

    def test_minder_laat_de_extra_staan(self) -> None:
        self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 1}])
        self.assertEqual(self._stand(), [(0, 1), (1, 1)])

    def test_meer_zet_er_een_gesneden_bij(self) -> None:
        self._wijzig(regels=[{"product_id": self.brood.pk, "quantity": 3}])
        self.assertEqual(self._stand(), [(0, 1), (1, 3)])
