"""Migratie 0053: gram op 0,0001 g en percentage op 7 decimalen (VOOR_PO 15, besluit 1a).

Een verbreding verandert geen bestaande waarde: vooruit en terug gedraaid (MigrationExecutor)
staan de getallen er hetzelfde. Wat naar buiten gaat: ``test_services_getal_tonen``.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

VOOR = [("recipes", "0052_eenheden_op_regel_id")]
NA = [("recipes", "0053_gram_en_procent_fijner")]
D = Decimal


class GramFijnerMigratieTests(TransactionTestCase):
    def _migreer(self, doel: list[tuple[str, str]]) -> object:
        executor = MigrationExecutor(connection)
        executor.loader.build_graph()
        if doel == [("recipes", "laatste")]:
            # Alle leaf-nodes, niet alleen die van deze app: anders blijven migraties van andere apps
            # die van deze app afhangen (zoals products 0098 op recipes 0056) af, en faalt een latere test.
            doel = executor.loader.graph.leaf_nodes()
        executor.migrate(doel)
        return executor.loader.project_state(doel).apps

    def tearDown(self) -> None:
        self._migreer([("recipes", "laatste")])
        # Niets mag af blijven staan voor de tests hierna (TransactionTestCase deelt de database).
        executor = MigrationExecutor(connection)
        self.assertEqual(executor.migration_plan(executor.loader.graph.leaf_nodes()), [])
        super().tearDown()

    def _rijen(self, apps: object) -> list[tuple[Decimal | None, Decimal | None]]:
        regel = apps.get_model("recipes", "RecipeIngredient")  # type: ignore[attr-defined]
        koppel = apps.get_model("recipes", "RecipeComposition")  # type: ignore[attr-defined]
        return [(r.percentage, r.amount_grams) for r in regel.objects.order_by("pk")] + [
            (k.percentage, k.amount_grams) for k in koppel.objects.order_by("pk")
        ]

    def test_bestaande_waarden_blijven_vooruit_en_terug(self) -> None:
        oud = self._migreer(VOOR)
        tenant = oud.get_model("core", "Tenant").objects.create(  # type: ignore[attr-defined]
            name="Zaak", slug="zaak"
        )
        recept_m = oud.get_model("recipes", "Recipe")  # type: ignore[attr-defined]
        ouder = recept_m.objects.create(tenant=tenant, name="Brood")
        kind = recept_m.objects.create(tenant=tenant, name="Desem")
        ingredient = oud.get_model("recipes", "Ingredient").objects.create(  # type: ignore[attr-defined]
            tenant=tenant, name="Zout"
        )
        regel = oud.get_model("recipes", "RecipeIngredient")  # type: ignore[attr-defined]
        regel.objects.create(recipe=ouder, ingredient=ingredient, amount_grams=D("10.90"))
        regel.objects.create(recipe=ouder, ingredient=ingredient, percentage=D("2.1234"))
        regel.objects.create(
            recipe=ouder, ingredient=ingredient, percentage=D("99999.9999"), amount_grams=D("0.29")
        )
        oud.get_model("recipes", "RecipeComposition").objects.create(  # type: ignore[attr-defined]
            parent_recipe=ouder,
            child_recipe=kind,
            amount_grams=D("99999999.99"),
            percentage=D("12.5"),
        )
        voor = self._rijen(oud)

        self.assertEqual(self._rijen(self._migreer(NA)), voor)
        self.assertEqual(self._rijen(self._migreer(VOOR)), voor)
