"""Inkoop-leesservice: allowlist, max 50, filters, tenant-isolatie en querybudget."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from api.services.agent_inkoop_lezen import (
    MAX_RESULTATEN,
    lees_levering,
    zoek_ingredienten,
    zoek_leveringen,
)
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, LeveringStatus, Supplier


class InkoopLezenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.molen = Supplier.objects.create(tenant=self.tenant, name="Testmolen")
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="Testbloem")
        self.levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=self.molen,
            leveringsdatum=date(2026, 11, 20),
            foto="pakbonnen/geheim-pad.pdf",
        )
        Leveringsregel.objects.create(
            levering=self.levering,
            ruwe_naam="Tarwebloem 25 kg",
            ingredient=self.bloem,
            hoeveelheid=Decimal("10"),
            eenheid="zak",
            inkoopprijs=Decimal("21.50"),
            netto_gewicht_g=Decimal("250000"),
        )
        self.ander = Tenant.objects.create(name="Andere bakkerij", slug="andere-inkoop-lezen")

    def test_lezen_geeft_regels_zonder_bestand_of_prijs(self) -> None:
        with self.assertNumQueries(2):
            data = lees_levering(self.tenant, self.levering.pk)

        assert data is not None
        self.assertTrue(data["heeft_bestand"])
        self.assertNotIn("geheim-pad", str(data))
        regel = data["regels"][0]
        self.assertEqual(regel["netto_gewicht_g"], "250000.000")
        self.assertEqual(regel["ingredient"], "Testbloem")
        self.assertNotIn("inkoopprijs", regel)

    def test_levering_van_andere_tenant_is_none(self) -> None:
        vreemd = Levering.objects.create(tenant=self.ander)

        self.assertIsNone(lees_levering(self.tenant, vreemd.pk))

    def test_zoeken_filtert_en_telt_regels_in_een_query(self) -> None:
        Levering.objects.create(tenant=self.tenant, status=LeveringStatus.BEVESTIGD)
        Levering.objects.create(tenant=self.ander, supplier=None)

        with self.assertNumQueries(1):
            gevonden = zoek_leveringen(self.tenant, leverancier="molen", status="concept")

        self.assertEqual([lev["id"] for lev in gevonden], [self.levering.pk])
        self.assertEqual(gevonden[0]["aantal_regels"], 1)
        self.assertEqual(zoek_leveringen(self.tenant, tot=date(2026, 11, 19)), [])

    def test_zoeken_geeft_hooguit_50(self) -> None:
        Levering.objects.bulk_create(
            [Levering(tenant=self.tenant) for _ in range(MAX_RESULTATEN + 5)]
        )

        self.assertEqual(len(zoek_leveringen(self.tenant)), MAX_RESULTATEN)

    def test_ingredienten_alleen_actief_en_eigen_tenant(self) -> None:
        Ingredient.objects.create(tenant=self.tenant, name="Testbloem oud", is_active=False)
        Ingredient.objects.create(tenant=self.ander, name="Testbloem vreemd")

        with self.assertNumQueries(1):
            gevonden = zoek_ingredienten(self.tenant, "testbloem")

        self.assertEqual([i["naam"] for i in gevonden], ["Testbloem"])
