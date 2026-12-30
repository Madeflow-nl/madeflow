"""Tests voor Levering + Leveringsregel (sourcing C2)."""

from __future__ import annotations

from decimal import Decimal

from django.db.models import ProtectedError

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    Levering,
    LeveringBron,
    Leveringsregel,
    LeveringStatus,
    PrijsSoort,
    Supplier,
    SupplierIngredientAlias,
)


class LeveringModelTests(FrozenTimeMixin, MadeFlowTestCase):
    def test_leveringsdatum_defaults_to_today(self) -> None:
        """Zonder opgave is de leveringsdatum vandaag (de bevroren datum)."""
        levering = Levering.objects.create(tenant=self.tenant)

        self.assertEqual(levering.leveringsdatum, self.FIXED_NOW.date())

    def test_levering_is_tenant_scoped(self) -> None:
        """Een Levering hoort bij een tenant en is via for_tenant vindbaar."""
        levering = Levering.objects.create(tenant=self.tenant)

        self.assertIn(levering, Levering.objects.for_tenant(self.tenant))

    def test_default_status_is_concept(self) -> None:
        """Een verse levering staat op 'concept' (nog te bevestigen)."""
        levering = Levering.objects.create(tenant=self.tenant)

        self.assertEqual(levering.status, LeveringStatus.CONCEPT)

    def test_default_bron_is_pakbon(self) -> None:
        """Zonder opgave komt een levering van een gescande pakbon (het bestaande pad)."""
        levering = Levering.objects.create(tenant=self.tenant)

        self.assertEqual(levering.bron, LeveringBron.PAKBON)

    def test_bron_hand_persisteert_zonder_foto(self) -> None:
        """Een met de hand ingevoerde levering heeft geen foto en houdt bron 'hand'."""
        levering = Levering.objects.create(tenant=self.tenant, bron=LeveringBron.HAND)

        levering.refresh_from_db()
        self.assertEqual(levering.bron, LeveringBron.HAND)
        self.assertFalse(levering.foto)

    def test_supplier_is_protected_against_delete(self) -> None:
        """Een leverancier met leveringen mag niet zomaar verdwijnen (PROTECT)."""
        supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba C2")
        Levering.objects.create(tenant=self.tenant, supplier=supplier)

        with self.assertRaises(ProtectedError):
            supplier.delete()


class LeveringsregelModelTests(MadeFlowTestCase):
    def test_regel_links_to_levering_without_ingredient_yet(self) -> None:
        """Een regel hangt aan een levering; ingredient is leeg tot de match."""
        levering = Levering.objects.create(tenant=self.tenant)
        regel = Leveringsregel.objects.create(
            levering=levering,
            ruwe_naam="Tarwebloem T65",
            hoeveelheid="25.000",
            eenheid="kg",
        )

        self.assertIsNone(regel.ingredient)
        self.assertIn(regel, levering.regels.all())

    def test_regel_can_link_ingredient(self) -> None:
        """Na de match wijst de regel naar een bestaand ingredient."""
        levering = Levering.objects.create(tenant=self.tenant)
        ingredient = Ingredient.objects.create(
            tenant=self.tenant, name="C2-bio-bloem", is_organic=True
        )
        regel = Leveringsregel.objects.create(
            levering=levering,
            ingredient=ingredient,
            ruwe_naam="Bloem",
            is_organic=True,
        )

        self.assertEqual(regel.ingredient, ingredient)

    def test_netto_en_prijs_velden_default_leeg(self) -> None:
        """Een verse regel heeft geen netto-gewicht en geen prijs (fail-closed)."""
        levering = Levering.objects.create(tenant=self.tenant)
        regel = Leveringsregel.objects.create(levering=levering, ruwe_naam="Tarwebloem")

        self.assertIsNone(regel.netto_gewicht_g)
        self.assertIsNone(regel.inkoopprijs)
        self.assertEqual(regel.prijs_soort, "")

    def test_regel_kan_netto_en_prijs_vastleggen(self) -> None:
        """Netto-gewicht (grammen) + inkoopprijs + prijs-soort persisteren round-trip."""
        levering = Levering.objects.create(tenant=self.tenant)
        regel = Leveringsregel.objects.create(
            levering=levering,
            ruwe_naam="Tarwebloem BIO 25kg",
            netto_gewicht_g=Decimal("300000.000"),
            inkoopprijs=Decimal("18.50"),
            prijs_soort=PrijsSoort.PER_KG,
        )

        regel.refresh_from_db()
        self.assertEqual(regel.netto_gewicht_g, Decimal("300000.000"))
        self.assertEqual(regel.inkoopprijs, Decimal("18.50"))
        self.assertEqual(regel.prijs_soort, PrijsSoort.PER_KG)


class SupplierIngredientAliasModelTests(MadeFlowTestCase):
    def test_inhoud_per_stuk_default_leeg(self) -> None:
        """Een verse alias heeft nog geen geleerde inhoud per stuk (fail-closed)."""
        supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders")
        ingredient = Ingredient.objects.create(tenant=self.tenant, name="bio-bloem")
        alias = SupplierIngredientAlias.objects.create(
            supplier=supplier,
            ruwe_naam_norm="tarwebloembio25kg",
            ingredient=ingredient,
        )

        self.assertIsNone(alias.inhoud_per_stuk)
        self.assertEqual(alias.inhoud_eenheid, "")

    def test_alias_kan_inhoud_per_stuk_onthouden(self) -> None:
        """De geleerde inhoud per stuk + eenheid persisteren round-trip."""
        supplier = Supplier.objects.create(tenant=self.tenant, name="Graanbroeders")
        ingredient = Ingredient.objects.create(tenant=self.tenant, name="bio-bloem")
        alias = SupplierIngredientAlias.objects.create(
            supplier=supplier,
            ruwe_naam_norm="tarwebloembio25kg",
            ingredient=ingredient,
            inhoud_per_stuk=Decimal("25.000"),
            inhoud_eenheid="kg",
        )

        alias.refresh_from_db()
        self.assertEqual(alias.inhoud_per_stuk, Decimal("25.000"))
        self.assertEqual(alias.inhoud_eenheid, "kg")
