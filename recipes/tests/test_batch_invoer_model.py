"""
Tests voor de batch_invoer-vlag op Recipe (batch-opbrengst, COMMIT_1).

Invarianten: default False (bestaande recepten gedragen zich byte-identiek);
de vlag is zetbaar; tenant-scoping blijft intact. Gedrag (afleiding) komt in
COMMIT_2/3 en wordt daar getest.
"""

from __future__ import annotations

from core.test_base import TwoTenantTestCase
from recipes.models import Recipe


class RecipeBatchInvoerDefaultTests(TwoTenantTestCase):
    """Batch-invoer is opt-in: een vers recept staat op per-stuk."""

    def test_nieuw_recept_staat_niet_op_batch_invoer(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Boterkoek")
        self.assertFalse(recept.batch_invoer)

    def test_vlag_is_zetbaar_en_persistent(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Kokosmakronen", batch_invoer=True)
        recept.refresh_from_db()
        self.assertTrue(recept.batch_invoer)

    def test_vlag_verandert_bestaande_velden_niet(self) -> None:
        """De vlag alleen raakt final_weight/default_quantity niet (nog geen gedrag)."""
        recept = Recipe.objects.create(tenant=self.tenant, name="Amandelspijs", batch_invoer=True)
        self.assertIsNone(recept.final_weight)
        self.assertEqual(recept.default_quantity, 1)


class RecipeBatchInvoerTenantScopingTests(TwoTenantTestCase):
    """De vlag verandert niets aan de tenant-isolatie."""

    def test_tenant_ziet_batch_recept_van_andere_tenant_niet(self) -> None:
        Recipe.objects.create(
            tenant=self.other_tenant,
            name="Geheim batch-recept",
            batch_invoer=True,
        )
        zichtbaar = Recipe.objects.for_tenant(self.tenant).filter(name="Geheim batch-recept")
        self.assertEqual(zichtbaar.count(), 0)
