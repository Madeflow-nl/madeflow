"""Migratie 0054: batch_g op 0,0001 g, zoals de regels sinds 0053 (water op 37x, de productowner 9 dec "1a").

Een verbreding verandert geen bestaande waarde: vooruit en terug gedraaid (MigrationExecutor)
staat batch_g er hetzelfde, ook het grootste getal dat het oude veld kon bewaren.
"""

from __future__ import annotations

from decimal import Decimal

from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TransactionTestCase

VOOR = [("recipes", "0053_gram_en_procent_fijner")]
NA = [("recipes", "0054_batch_g_fijner")]
D = Decimal


class BatchFijnerMigratieTests(TransactionTestCase):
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

    def _batches(self, apps: object) -> list[Decimal | None]:
        recept = apps.get_model("recipes", "Recipe")  # type: ignore[attr-defined]
        return [r.batch_g for r in recept.objects.order_by("pk")]

    def test_bestaande_batches_blijven_vooruit_en_terug(self) -> None:
        oud = self._migreer(VOOR)
        tenant = oud.get_model("core", "Tenant").objects.create(  # type: ignore[attr-defined]
            name="Zaak", slug="zaak"
        )
        recept = oud.get_model("recipes", "Recipe")  # type: ignore[attr-defined]
        for batch in (None, D("682.18"), D("1680.00"), D("99999999.99")):
            recept.objects.create(tenant=tenant, name=f"Brood {batch}", batch_g=batch)
        voor = self._batches(oud)

        self.assertEqual(self._batches(self._migreer(NA)), voor)
        self.assertEqual(self._batches(self._migreer(VOOR)), voor)
