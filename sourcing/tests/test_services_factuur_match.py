"""Tests voor het koppelen van factuurregels aan de eigen leveringen."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    Inkoopfactuur,
    InkoopfactuurRegel,
    Levering,
    Leveringsregel,
    LeveringStatus,
    Supplier,
    SupplierIngredientAlias,
)
from sourcing.services.factuur_match import (
    VENSTER_DAGEN,
    kandidaat_regels,
    koppel_factuurregels,
)
from sourcing.services.match import alias_voor_supplier


class KoppelFactuurregelsTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vandaag = self.FIXED_NOW.date()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.speltbloem = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")
        self.rogge = Ingredient.objects.get(tenant=self.tenant, name="Roggemeel")
        # Het geheugen van de inlezer: zo noemt Landgoud onze Speltbloem.
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm="consumptiespeltbloem",
            ingredient=self.speltbloem,
        )
        self.factuur = Inkoopfactuur.objects.create(
            tenant=self.tenant, supplier=self.supplier, factuurdatum=self.vandaag
        )

    def _levering(
        self, *, dagen_terug: int = 6, status: str = LeveringStatus.BEVESTIGD
    ) -> Levering:
        return Levering.objects.create(
            tenant=self.tenant,
            supplier=self.supplier,
            leveringsdatum=self.vandaag - timedelta(days=dagen_terug),
            status=status,
        )

    def _leveringsregel(
        self, levering: Levering, ingredient: Ingredient, aantal: str
    ) -> Leveringsregel:
        return Leveringsregel.objects.create(
            levering=levering,
            ingredient=ingredient,
            ruwe_naam=ingredient.name,
            hoeveelheid=Decimal(aantal),
            eenheid="zak",
        )

    def _factuurregel(self, naam: str, aantal: str | None = "4") -> InkoopfactuurRegel:
        return InkoopfactuurRegel.objects.create(
            factuur=self.factuur,
            ruwe_naam=naam,
            hoeveelheid=Decimal(aantal) if aantal is not None else None,
            prijs=Decimal("38.50"),
        )

    def test_alias_koppelt_de_factuurregel_aan_de_levering(self) -> None:
        levering = self._levering()
        regel = self._leveringsregel(levering, self.speltbloem, "4")
        self._factuurregel("Consumptiespeltbloem")

        afstemming = koppel_factuurregels(self.factuur)

        self.assertEqual(afstemming[0].leveringsregel, regel)
        self.assertEqual(afstemming[0].aantal_verschil, Decimal("0"))

    def test_onbekende_naam_blijft_ongekoppeld(self) -> None:
        """Zonder geleerde alias koppelt er niets: liever een zichtbaar gat dan een gok."""
        levering = self._levering()
        self._leveringsregel(levering, self.speltbloem, "4")
        self._factuurregel("Sesamzaad bio")

        afstemming = koppel_factuurregels(self.factuur)

        self.assertIsNone(afstemming[0].leveringsregel)

    def test_verschil_in_aantal_wordt_gemeld_niet_verzwegen(self) -> None:
        levering = self._levering()
        self._leveringsregel(levering, self.speltbloem, "2")
        self._factuurregel("Consumptiespeltbloem", "3")

        afstemming = koppel_factuurregels(self.factuur)

        self.assertEqual(afstemming[0].aantal_verschil, Decimal("1"))

    def test_regel_met_hetzelfde_aantal_wint(self) -> None:
        """Twee leveringen van hetzelfde spul: die met het passende aantal hoort erbij."""
        oude = self._levering(dagen_terug=20)
        nieuwe = self._levering(dagen_terug=3)
        self._leveringsregel(oude, self.speltbloem, "4")
        afwijkend = self._leveringsregel(nieuwe, self.speltbloem, "9")

        self._factuurregel("Consumptiespeltbloem", "9")
        afstemming = koppel_factuurregels(self.factuur)

        self.assertEqual(afstemming[0].leveringsregel, afwijkend)

    def test_een_leveringsregel_wordt_nooit_twee_keer_gekoppeld(self) -> None:
        """Anders lijkt dezelfde levering twee keer betaald."""
        levering = self._levering()
        self._leveringsregel(levering, self.speltbloem, "4")
        self._factuurregel("Consumptiespeltbloem")
        self._factuurregel("Consumptiespeltbloem")

        afstemming = koppel_factuurregels(self.factuur)

        gekoppeld = [a for a in afstemming if a.leveringsregel is not None]
        self.assertEqual(len(gekoppeld), 1)

    def test_levering_buiten_het_venster_telt_niet(self) -> None:
        levering = self._levering(dagen_terug=VENSTER_DAGEN + 5)
        self._leveringsregel(levering, self.speltbloem, "4")
        self._factuurregel("Consumptiespeltbloem")

        afstemming = koppel_factuurregels(self.factuur)

        self.assertIsNone(afstemming[0].leveringsregel)

    def test_concept_levering_telt_niet(self) -> None:
        """Een nog ongecontroleerde levering hoort niet stil aan een factuur te hangen."""
        levering = self._levering(status=LeveringStatus.CONCEPT)
        self._leveringsregel(levering, self.speltbloem, "4")
        self._factuurregel("Consumptiespeltbloem")

        afstemming = koppel_factuurregels(self.factuur)

        self.assertIsNone(afstemming[0].leveringsregel)

    def test_opnieuw_koppelen_verandert_niets(self) -> None:
        """Idempotent: het afstemscherm mag zonder gevolgen herladen worden."""
        levering = self._levering()
        regel = self._leveringsregel(levering, self.speltbloem, "4")
        self._factuurregel("Consumptiespeltbloem")

        koppel_factuurregels(self.factuur)
        afstemming = koppel_factuurregels(self.factuur)

        self.assertEqual(afstemming[0].leveringsregel, regel)

    def test_wat_niet_op_de_factuur_staat_blijft_zichtbaar(self) -> None:
        """Na koppelen blijven de ongedekte leveringsregels over: mogelijk te veel geteld."""
        levering = self._levering()
        self._leveringsregel(levering, self.speltbloem, "4")
        extra = self._leveringsregel(levering, self.rogge, "2")
        self._factuurregel("Consumptiespeltbloem")

        koppel_factuurregels(self.factuur)

        self.assertEqual(kandidaat_regels(self.factuur), [extra])

    def test_factuur_zonder_leverancier_koppelt_niets(self) -> None:
        losse_factuur = Inkoopfactuur.objects.create(tenant=self.tenant)
        InkoopfactuurRegel.objects.create(factuur=losse_factuur, ruwe_naam="Speltbloem")

        afstemming = koppel_factuurregels(losse_factuur)

        self.assertIsNone(afstemming[0].leveringsregel)

    def test_levering_van_een_andere_leverancier_telt_niet(self) -> None:
        andere = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders")
        levering = Levering.objects.create(
            tenant=self.tenant,
            supplier=andere,
            leveringsdatum=self.vandaag,
            status=LeveringStatus.BEVESTIGD,
        )
        self._leveringsregel(levering, self.speltbloem, "4")
        self._factuurregel("Consumptiespeltbloem")

        afstemming = koppel_factuurregels(self.factuur)

        self.assertIsNone(afstemming[0].leveringsregel)


class AliasVoorSupplierTests(MadeFlowTestCase):
    """De alias-lookup los, want de factuur-afstemming leest hetzelfde geheugen."""

    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Landgoud")
        self.speltbloem = Ingredient.objects.get(tenant=self.tenant, name="Speltbloem")
        SupplierIngredientAlias.objects.create(
            supplier=self.supplier,
            ruwe_naam_norm="consumptiespeltbloem",
            ingredient=self.speltbloem,
        )

    def test_geleerde_naam_vindt_het_ingredient(self) -> None:
        alias = alias_voor_supplier(self.supplier.pk, "Consumptiespeltbloem")

        self.assertIsNotNone(alias)
        assert alias is not None
        self.assertEqual(alias.ingredient, self.speltbloem)

    def test_onbekende_naam_geeft_niets(self) -> None:
        self.assertIsNone(alias_voor_supplier(self.supplier.pk, "Sesamzaad"))

    def test_zonder_leverancier_geeft_niets(self) -> None:
        self.assertIsNone(alias_voor_supplier(None, "Consumptiespeltbloem"))
