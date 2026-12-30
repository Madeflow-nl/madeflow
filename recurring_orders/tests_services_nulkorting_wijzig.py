"""Klant wijzigt een vaste bestelling met kenmerk zonder_betaalweg_bedoeld (vondst 1).

Gratis is gratis: bij 100% korting kost afhalen niets, ook met opties of tekst. Wordt een
afspraak met kenmerk door de wijziging tóch niet-nul, dan weigert de service de
wijziging met een reden (vangnet), in plaats van accepteren en daarna stil overslaan.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from products.models import ProductOption
from recurring_orders.services.template_edit import InvalidProductForTemplateError
from recurring_orders.services.vaste_bestelling_wijzig import (
    REASON_WIJZIGING_KOST_IETS,
    wijzig_vaste_bestelling,
)
from recurring_orders.tests_services_nulkorting import _NulklantBron

_BEDRAG = "recurring_orders.services.vaste_bestelling_wijzig._bedrag_per_keer"


class WijzigNulAfspraakTests(_NulklantBron):
    def _regels(self, **extra: object) -> list[dict[str, object]]:
        return [{"product_id": self.product.pk, "quantity": 3, **extra}]

    def test_optie_toevoegen_blijft_gratis_en_mag(self) -> None:
        schedule = self._maak()
        optie = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.50")
        )

        wijzig_vaste_bestelling(
            schedule, regels=self._regels(selected_option_ids=[optie.pk]), actor_user=None
        )

        assert schedule.template is not None
        self.assertEqual(schedule.template.lines.get().quantity, 3)

    def test_wijziging_die_de_nul_afspraak_iets_laat_kosten_wordt_geweigerd(self) -> None:
        schedule = self._maak()
        with patch(_BEDRAG, side_effect=[Decimal("0.00"), Decimal("1.10")]):
            with self.assertRaisesMessage(
                InvalidProductForTemplateError, REASON_WIJZIGING_KOST_IETS
            ):
                wijzig_vaste_bestelling(schedule, regels=self._regels(), actor_user=None)

        assert schedule.template is not None
        self.assertEqual(schedule.template.lines.get().quantity, 2)

    def test_afspraak_zonder_kenmerk_wordt_niet_bewaakt(self) -> None:
        schedule = self._maak()
        schedule.zonder_betaalweg_bedoeld = False
        schedule.save(update_fields=["zonder_betaalweg_bedoeld"])
        with patch(_BEDRAG) as bedrag:
            wijzig_vaste_bestelling(schedule, regels=self._regels(), actor_user=None)
        bedrag.assert_not_called()
