"""Echte afzonderlijke PostgreSQL-transacties: twee mensen bevestigen op hetzelfde moment."""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection, connections
from django.test import TransactionTestCase

from core.models import ActivityLog, Tenant
from core.test_base import FrozenTimeMixin
from recipes.models import Ingredient, IngredientChangeLog
from sourcing.models import (
    BonControleStatus,
    Levering,
    Leveringsregel,
    LeveringStatus,
    Supplier,
    SupplierIngredientAlias,
)
from sourcing.services.levering_bevestigen import bevestig_levering, vragen_bij_levering
from sourcing.services.pakbon_normalize import canonieke_sleutel

DAG = date(2026, 5, 6)


@skipUnless(connection.vendor == "postgresql", "Echte rijlocks vereisen PostgreSQL")
class BevestigConcurrencyTests(FrozenTimeMixin, TransactionTestCase):
    # Bewust schone DB: fixtures moeten gecommit zichtbaar zijn voor andere connecties.
    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(
            name="Race", slug="bevestigrace", domain="bevestigrace.test"
        )
        self.molen = Supplier.objects.create(tenant=self.tenant, name="Molen")
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Bloem")
        self.zout = Ingredient.objects.create(tenant=self.tenant, name="Zout")

    def _levering(self, ingredienten: Sequence[Ingredient], prijs: str = "2.00") -> Levering:
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.molen,
            leveringsdatum=DAG,
            controle_status=BonControleStatus.ROND,
        )
        for ingredient in ingredienten:
            Leveringsregel.objects.create(
                levering=levering,
                ruwe_naam=ingredient.name,
                ingredient=ingredient,
                hoeveelheid=Decimal("100"),
                eenheid="kg",
                inkoopprijs=Decimal(prijs),
                prijs_soort="per_kg",
            )
        return levering

    def _bevestig_tegelijk(self, *pks: int) -> None:
        """Iedere levering in een eigen verbinding; allemaal voorbij de controle vóór het schrijven."""
        barrier = Barrier(len(pks))

        def vragen_en_wachten(levering: Levering, regels: list[Leveringsregel]) -> list[object]:
            uit = vragen_bij_levering(levering, regels)
            barrier.wait(timeout=10)
            return list(uit)

        def bevestig(pk: int) -> None:
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '5s'")
                bevestig_levering(Levering.objects.get(pk=pk), actor=None)
            finally:
                connections.close_all()

        doel = "sourcing.services.levering_bevestigen.vragen_bij_levering"
        with (
            patch(doel, side_effect=vragen_en_wachten),
            ThreadPoolExecutor(max_workers=len(pks)) as pool,
        ):
            for future in [pool.submit(bevestig, pk) for pk in pks]:
                future.result(timeout=20)

    def test_zelfde_levering_twee_keer_geeft_een_bevestiging(self) -> None:
        levering = self._levering([self.bloem])
        self._bevestig_tegelijk(levering.pk, levering.pk)

        levering.refresh_from_db()
        self.bloem.refresh_from_db()
        self.assertEqual(levering.status, LeveringStatus.BEVESTIGD)
        self.assertEqual(self.bloem.cost_per_kg, Decimal("2.00"))
        self.assertEqual(ActivityLog.objects.filter(action="levering_bevestigd").count(), 1)
        self.assertEqual(IngredientChangeLog.objects.filter(ingredient=self.bloem).count(), 1)

    def test_twee_leveringen_in_omgekeerde_volgorde_zetten_elkaar_niet_vast(self) -> None:
        for ingredient in (self.bloem, self.zout):
            SupplierIngredientAlias.objects.create(
                supplier=self.molen,
                ruwe_naam_norm=canonieke_sleutel(ingredient.name),
                ingredient=ingredient,
            )
        for ronde in range(10):
            with self.subTest(ronde=ronde):
                een = self._levering([self.bloem, self.zout])
                twee = self._levering([self.zout, self.bloem])
                self._bevestig_tegelijk(een.pk, twee.pk)
                for levering in (een, twee):
                    levering.refresh_from_db()
                    self.assertEqual(levering.status, LeveringStatus.BEVESTIGD)
        self.bloem.refresh_from_db()
        self.zout.refresh_from_db()
        self.assertEqual((self.bloem.cost_per_kg, self.zout.cost_per_kg), (Decimal("2.00"),) * 2)
