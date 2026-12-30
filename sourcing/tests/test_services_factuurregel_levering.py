"""Tests voor "maak alsnog een levering van deze factuurregel" (de inhaalslag)."""

from __future__ import annotations

from decimal import Decimal

from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    Inkoopfactuur,
    InkoopfactuurRegel,
    Levering,
    LeveringBron,
    Leveringsregel,
    LeveringStatus,
    PrijsSoort,
    Supplier,
    SupplierIngredientAlias,
)
from sourcing.services.factuur_intake import (
    FactuurregelLeveringError,
    maak_levering_uit_factuurregel,
)


class MaakLeveringUitFactuurregelTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant, supplier=self.supplier, factuurdatum=self.FIXED_NOW.date()
        )
        self.sesam = Ingredient.objects.create(
            tenant=self.tenant, name="Sesamzaad", is_organic=True
        )
        self.regel = InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            ruwe_naam="Sesamzaad bio",
            hoeveelheid=Decimal("2"),
            eenheid="zak",
            prijs=Decimal("28.50"),
            prijs_soort=PrijsSoort.PER_STUK,
        )

    def test_er_ontstaat_een_bevestigde_levering_uit_de_factuur(self) -> None:
        leveringsregel = maak_levering_uit_factuurregel(self.regel, self.sesam)

        levering = leveringsregel.levering
        self.assertEqual(levering.bron, LeveringBron.FACTUUR)
        self.assertEqual(levering.status, LeveringStatus.BEVESTIGD)
        self.assertEqual(levering.leveringsdatum, self.factuur.factuurdatum)
        self.assertEqual(levering.supplier, self.supplier)

    def test_aantal_prijs_en_bio_komen_mee(self) -> None:
        leveringsregel = maak_levering_uit_factuurregel(self.regel, self.sesam)

        self.assertEqual(leveringsregel.hoeveelheid, Decimal("2.000"))
        self.assertEqual(leveringsregel.eenheid, "zak")
        self.assertEqual(leveringsregel.inkoopprijs, Decimal("28.50"))
        self.assertTrue(leveringsregel.is_organic)

    def test_de_factuurregel_hangt_daarna_aan_de_levering(self) -> None:
        leveringsregel = maak_levering_uit_factuurregel(self.regel, self.sesam)

        self.regel.refresh_from_db()
        self.assertEqual(self.regel.leveringsregel, leveringsregel)

    def test_de_naam_wordt_geleerd_voor_de_volgende_factuur(self) -> None:
        """Eén keer koppelen, daarna kent het systeem de naam van deze leverancier."""
        maak_levering_uit_factuurregel(self.regel, self.sesam)

        self.assertTrue(
            SupplierIngredientAlias.objects.filter(
                supplier=self.supplier, ingredient=self.sesam
            ).exists()
        )

    def test_regel_die_al_een_levering_heeft_wordt_geweigerd(self) -> None:
        maak_levering_uit_factuurregel(self.regel, self.sesam)

        with self.assertRaises(FactuurregelLeveringError):
            maak_levering_uit_factuurregel(self.regel, self.sesam)

    def test_zonder_aantal_geen_levering(self) -> None:
        regel = InkoopfactuurRegel.objects.create(
            factuur=self.factuur, ruwe_naam="Onbekend", hoeveelheid=None
        )

        with self.assertRaises(FactuurregelLeveringError):
            maak_levering_uit_factuurregel(regel, self.sesam)

        self.assertFalse(Levering.objects.exists())

    def test_factuur_zonder_leverancier_geeft_geen_levering(self) -> None:
        losse = Inkoopfactuur.objects.create(tenant=self.tenant)
        regel = InkoopfactuurRegel.objects.create(
            factuur=losse, ruwe_naam="Sesamzaad", hoeveelheid=Decimal("2")
        )

        with self.assertRaises(FactuurregelLeveringError):
            maak_levering_uit_factuurregel(regel, self.sesam)

        self.assertFalse(Levering.objects.exists())

    def test_ingredient_van_een_andere_tenant_wordt_geweigerd(self) -> None:
        andere = Tenant.objects.create(name="Andere bakker", slug="andere-inhaal")
        vreemd = Ingredient.objects.create(tenant=andere, name="Vreemd zaad")

        with self.assertRaises(FactuurregelLeveringError):
            maak_levering_uit_factuurregel(self.regel, vreemd)

        self.assertFalse(Levering.objects.exists())
        self.assertFalse(Leveringsregel.objects.exists())

    def test_een_eerder_geleerd_stuksgewicht_blijft_staan(self) -> None:
        """De koppeling leren mag nooit de geleerde inhoud-per-stuk wissen.

        Anders valt het ingredient stil uit de massabalans: zonder stuksgewicht laat een
        regel in zakken zich niet naar grammen brengen.
        """
        alias = SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm="sesamzaad",
            ingredient=self.sesam,
            inhoud_per_stuk=Decimal("25.000"),
            inhoud_eenheid="kg",
            is_organic=True,
        )

        maak_levering_uit_factuurregel(self.regel, self.sesam)

        alias.refresh_from_db()
        self.assertEqual(alias.inhoud_per_stuk, Decimal("25.000"))
        self.assertEqual(alias.inhoud_eenheid, "kg")
        self.assertTrue(alias.is_organic)
