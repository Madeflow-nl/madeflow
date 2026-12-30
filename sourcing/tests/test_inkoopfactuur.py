"""Tests voor Inkoopfactuur + InkoopfactuurRegel (het model achter de prijzen)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    FactuurStatus,
    Inkoopfactuur,
    InkoopfactuurRegel,
    Levering,
    Leveringsregel,
    PrijsSoort,
    Supplier,
)


class InkoopfactuurModelTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")

    def test_factuurdatum_defaults_to_today(self) -> None:
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant, supplier=self.supplier)

        self.assertEqual(factuur.factuurdatum, self.FIXED_NOW.date())

    def test_default_status_is_te_controleren(self) -> None:
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

        self.assertEqual(factuur.status, FactuurStatus.CONCEPT)

    def test_factuur_is_tenant_scoped(self) -> None:
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

        self.assertIn(factuur, Inkoopfactuur.objects.for_tenant(self.tenant))

    def test_zonder_bestand_en_zonder_totaal_is_geldig(self) -> None:
        """Een handmatig aangemaakte factuur hoeft nog geen bestand of totaal te hebben."""
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant)

        self.assertFalse(factuur.bestand)
        self.assertIsNone(factuur.totaal)


class InkoopfactuurRegelTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.factuur = Inkoopfactuur.objects.create(tenant=self.tenant, supplier=self.supplier)
        self.levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        self.regel = Leveringsregel.objects.create(
            levering=self.levering,
            ingredient=Ingredient.objects.get(tenant=self.tenant, name="Speltbloem"),
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            eenheid="zak",
        )

    def test_regel_zonder_koppeling_is_geldig(self) -> None:
        """Een factuurregel zonder levering is het gat dat het afstemscherm laat zien."""
        regel = InkoopfactuurRegel.objects.create(
            factuur=self.factuur, ruwe_naam="Sesamzaad", hoeveelheid=Decimal("2")
        )

        self.assertIsNone(regel.leveringsregel)

    def test_koppeling_aan_een_leveringsregel(self) -> None:
        regel = InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            leveringsregel=self.regel,
            ruwe_naam="Speltbloem",
            hoeveelheid=Decimal("4"),
            prijs=Decimal("38.50"),
            prijs_soort=PrijsSoort.PER_STUK,
        )

        self.regel.refresh_from_db()
        self.assertEqual(self.regel.factuurregel, regel)

    def test_leveringsregel_weg_laat_de_factuurregel_staan(self) -> None:
        """De factuur blijft het bewijsstuk, ook als de levering wordt opgeschoond."""
        regel = InkoopfactuurRegel.objects.create(
            factuur=self.factuur, leveringsregel=self.regel, ruwe_naam="Speltbloem"
        )

        self.regel.delete()

        regel.refresh_from_db()
        self.assertIsNone(regel.leveringsregel)

    def test_regels_houden_hun_volgorde(self) -> None:
        InkoopfactuurRegel.objects.create(factuur=self.factuur, ruwe_naam="Tweede", display_order=1)
        InkoopfactuurRegel.objects.create(factuur=self.factuur, ruwe_naam="Eerste", display_order=0)

        namen = list(self.factuur.regels.values_list("ruwe_naam", flat=True))
        self.assertEqual(namen, ["Eerste", "Tweede"])
