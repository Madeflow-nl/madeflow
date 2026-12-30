"""De tafelbon zegt per regel of hij al naar keuken of bar is (PLAN_KASSA_ZOALS_DE_DEMO COMMIT_17)."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from kassa.services.tafelplan import open_table, save_floor_plan, table_receipt
from kassa.tests_services_tafelplan import _TafelFixtureMixin


class TafelBonKeukenTests(_TafelFixtureMixin, MadeFlowTestCase):
    def test_verzonden_per_regel(self) -> None:
        [tafel] = save_floor_plan(tenant=self.tenant, actor=self.user, tafels=self._plan("Tafel 5"))
        order = open_table(
            tenant=self.tenant, actor=self.user, table_id=tafel.pk, lines=self._lines(2)
        )
        regel = order.lines.get()

        bon = table_receipt(tenant=self.tenant, actor=self.user, table_id=tafel.pk)
        self.assertFalse(bon["regels"][0]["verzonden"])

        regel.productie_verstuurd_aantal = 2
        regel.save(update_fields=["productie_verstuurd_aantal"])
        bon = table_receipt(tenant=self.tenant, actor=self.user, table_id=tafel.pk)
        self.assertTrue(bon["regels"][0]["verzonden"])

        # Bijbesteld na het verzenden: de regel telt weer als nieuw.
        regel.quantity = 3
        regel.save(update_fields=["quantity"])
        bon = table_receipt(tenant=self.tenant, actor=self.user, table_id=tafel.pk)
        self.assertFalse(bon["regels"][0]["verzonden"])
