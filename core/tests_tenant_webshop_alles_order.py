"""Schema-tests voor het ``webshop_alles_order`` veld op Tenant.

Behoort bij PLAN_ALLES_TAB_POSITIE COMMIT_1. Het veld bewaart per bakkerij de
positie van de "Alles"-tab tussen de categorie-tabs in de webshop. Default 0 =
Alles eerst = het huidige gedrag; de read-side die het veld leest komt pas in
COMMIT_4. Deze commit is puur additief (nieuw veld + migratie).
"""

from __future__ import annotations

from core.test_base import MadeFlowTestCase


class TenantWebshopAllesOrderTests(MadeFlowTestCase):
    """Default- en setter-tests voor webshop_alles_order."""

    def test_default_is_zero(self) -> None:
        self.assertEqual(self.tenant.webshop_alles_order, 0)

    def test_setter_persists(self) -> None:
        self.tenant.webshop_alles_order = 3
        self.tenant.save(update_fields=["webshop_alles_order"])
        self.tenant.refresh_from_db()
        self.assertEqual(self.tenant.webshop_alles_order, 3)
