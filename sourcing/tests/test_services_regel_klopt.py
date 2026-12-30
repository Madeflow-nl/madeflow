"""Tests voor de 'Regel klopt'-combinatie-actie (pakbon-intake hardening C6)."""

from __future__ import annotations

from decimal import Decimal

from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import Levering, Leveringsregel, Supplier, SupplierIngredientAlias
from sourcing.services.leveringsregel_edit import regel_klopt
from sourcing.services.match import match_regel


class RegelKloptTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.supplier = Supplier.objects.create(tenant=self.tenant, name="Eierboer C6")
        self.ingredient = Ingredient.objects.create(tenant=self.tenant, name="C6 eieren")

    def _regel(
        self, eenheid: str = "stuks", hoeveelheid: Decimal = Decimal("30")
    ) -> Leveringsregel:
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.supplier)
        return Leveringsregel.objects.create(
            levering=levering, ruwe_naam="Eieren", hoeveelheid=hoeveelheid, eenheid=eenheid
        )

    def test_zet_ingredient_bio_en_inhoud(self) -> None:
        regel = self._regel()

        regel_klopt(
            regel,
            ingredient=self.ingredient,
            is_organic=True,
            inhoud_per_stuk=Decimal("60"),
            inhoud_eenheid="g",
        )

        regel.refresh_from_db()
        self.assertEqual(regel.ingredient, self.ingredient)
        self.assertTrue(regel.is_organic)
        self.assertEqual(regel.netto_gewicht_g, Decimal("1800"))

    def test_leert_ingredient_inhoud_en_bio_samen(self) -> None:
        regel = self._regel()

        regel_klopt(
            regel,
            ingredient=self.ingredient,
            is_organic=True,
            inhoud_per_stuk=Decimal("60"),
            inhoud_eenheid="g",
        )

        alias = SupplierIngredientAlias.objects.get(supplier=self.supplier)
        self.assertEqual(alias.ingredient, self.ingredient)
        self.assertEqual(alias.inhoud_per_stuk, Decimal("60"))
        self.assertTrue(alias.is_organic)
        # Volgende levering van dezelfde leverancier matcht automatisch.
        self.assertEqual(match_regel(self._regel()), self.ingredient)

    def test_massa_eenheid_negeert_stuks_inhoud(self) -> None:
        regel = self._regel(eenheid="kg", hoeveelheid=Decimal("25"))

        regel_klopt(
            regel,
            ingredient=self.ingredient,
            is_organic=False,
            inhoud_per_stuk=Decimal("60"),
            inhoud_eenheid="g",
        )

        regel.refresh_from_db()
        self.assertIsNone(regel.inhoud_per_stuk)
