"""Read-side: een aanpassing in een klaarstaande bestelling telt overal mee (COMMIT_18).

Een extra of Wijzig in de klaarstaande bestelling wordt een gewone orderregel. Pakbon,
productielijst, capaciteit en maandfactuur lezen orderregels; deze test bewijst het via
de productietelling (`get_ordered_quantity`), die capaciteit en productie voedt.
"""

from __future__ import annotations

from datetime import date
from unittest.mock import patch

from products.services.capacity_counting import get_ordered_quantity
from recurring_orders.services.extra_in_order import haal_extra_weg_uit_bestelling
from recurring_orders.services.template_edit import update_template_lines
from recurring_orders.tests_services_extra_in_order import _ExtraInOrderBase

_ENQUEUE_EXTRA = "notifications.email_queue.enqueue.enqueue"


class ReadSideTests(_ExtraInOrderBase):
    def test_extra_telt_mee_in_de_productie_van_die_dag(self) -> None:
        with patch(_ENQUEUE_EXTRA):
            extra = self._voeg_toe(self.croissant, 2)
        self.assertEqual(get_ordered_quantity(self.croissant, date(2026, 5, 8), self.tenant), 2)
        haal_extra_weg_uit_bestelling(extra, actor_user=self.user, actor_type="customer")
        self.assertEqual(get_ordered_quantity(self.croissant, date(2026, 5, 8), self.tenant), 0)

    def test_wijzig_telt_mee_in_de_productie_van_die_dag(self) -> None:
        update_template_lines(
            schedule=self.schedule,
            new_lines=[{"product_id": self.brood.pk, "quantity": 5}],
            actor_user=self.user,
        )
        self.assertEqual(get_ordered_quantity(self.brood, date(2026, 5, 8), self.tenant), 5)
