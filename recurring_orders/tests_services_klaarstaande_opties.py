"""Klaarstaande bestelling krijgt opties en tekst mee bij Wijzig (keuze 3 okt, 3b).

Vondst 2 okt: "2x Brood gesneden" naar 3 gaf in de klaarstaande bestelling "+1 Brood"
zonder optie, want de klaarstaande werd per product bijgewerkt. Nu per regel:
product, opties en tekst. Fixtures uit `tests_services_extra_in_order`: klaarstaande
bestelling voor vrijdag 8 mei (2x Brood, nog te wijzigen).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from orders.models.order_line import OrderLine
from orders.services.order_edit import OrderEditService
from products.models import ProductOption
from recurring_orders.models import ScheduleTemplateLine
from recurring_orders.services.vaste_bestelling_wijzig import wijzig_vaste_bestelling
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase


class KlaarstaandeOptiesTests(_ExtraInOrderBase):
    def setUp(self) -> None:
        super().setUp()
        self.brood.allows_custom_text = True
        self.brood.save(update_fields=["allows_custom_text"])
        self.gesneden = ProductOption.objects.create(
            product=self.brood, name="Gesneden", price_adjustment=Decimal("0.25")
        )
        snapshot = [{"id": str(self.gesneden.pk), "name": "Gesneden", "price": "0.25"}]
        template = self.schedule.template
        assert template is not None
        template.lines.update(selected_options=snapshot, custom_text="Voor Els")
        # De klaarstaande regel zoals de generator hem maakt: zelfde prijspad, opties en tekst.
        self.klaar.lines.all().delete()
        OrderEditService().add_order_line(
            self.klaar,
            self.brood.pk,
            2,
            selected_option_ids=[self.gesneden.pk],
            custom_text="Voor Els",
        )

    def _wijzig(self, regels: list[dict[str, Any]]) -> None:
        wijzig_vaste_bestelling(self.schedule, regels=regels, actor_user=self.user)

    def _regels(self) -> list[tuple[int, list[str], str]]:
        return [
            (r.quantity, [o["name"] for o in r.selected_options], r.custom_text or "")
            for r in OrderLine.objects.filter(order=self.klaar).order_by("id")
        ]

    def test_meer_gaat_naar_de_regel_met_optie_en_tekst(self) -> None:
        self._wijzig([{"product_id": self.brood.pk, "quantity": 3}])

        self.assertEqual(self._regels(), [(3, ["Gesneden"], "Voor Els")])

    def test_minder_haalt_af_van_de_regel_met_optie(self) -> None:
        self._wijzig([{"product_id": self.brood.pk, "quantity": 1}])

        self.assertEqual(self._regels(), [(1, ["Gesneden"], "Voor Els")])

    def test_nieuwe_regel_zonder_optie_blijft_apart(self) -> None:
        self._wijzig(
            [
                {"product_id": self.brood.pk, "quantity": 2},
                {"product_id": self.brood.pk, "quantity": 1, "selected_option_ids": []},
            ]
        )

        self.assertEqual(self._regels(), [(2, ["Gesneden"], "Voor Els"), (1, [], "")])
        template = self.schedule.template
        assert template is not None
        self.assertEqual(
            list(template.lines.order_by("id").values_list("quantity", flat=True)), [2, 1]
        )

    def test_tekst_van_de_regel_in_de_klaarstaande_bestelling(self) -> None:
        """Een nieuwe vaste regel met tekst komt met die tekst (en de toeslag) in de order."""
        self.brood.custom_text_fee = Decimal("1.00")
        self.brood.save(update_fields=["custom_text_fee"])
        self._wijzig(
            [
                {"product_id": self.brood.pk, "quantity": 2},
                {
                    "product_id": self.brood.pk,
                    "quantity": 1,
                    "selected_option_ids": [],
                    "custom_text": "Voor Piet",
                },
            ]
        )

        nieuw = OrderLine.objects.filter(order=self.klaar, custom_text="Voor Piet").get()
        self.assertEqual(nieuw.quantity, 1)
        self.assertEqual(nieuw.custom_text_fee, Decimal("1.00"))
        self.assertEqual(ScheduleTemplateLine.objects.filter(custom_text="Voor Piet").count(), 1)
