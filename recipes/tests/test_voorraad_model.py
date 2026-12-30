"""
Tests voor de voorraad-velden op Recipe (maak-artikel, Fase A1).

Invarianten: default alles uit/verkoop/stuks; verbruik impliceert gram
(via clean()); tenant-scoping blijft intact.
"""

from __future__ import annotations

from django.core.exceptions import ValidationError

from core.test_base import TwoTenantTestCase
from recipes.constants import Uitgang, VoorraadEenheid
from recipes.models import Recipe


class RecipeVoorraadDefaultsTests(TwoTenantTestCase):
    """De voorraad-laag is opt-in: een vers recept houdt niets bij."""

    def test_nieuw_recept_houdt_geen_voorraad_bij(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Kokosmakronen")
        self.assertFalse(recept.houd_voorraad)

    def test_nieuw_recept_default_uitgang_verkoop_eenheid_stuks(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Boterkoek")
        self.assertEqual(recept.uitgang, Uitgang.VERKOOP)
        self.assertEqual(recept.voorraad_eenheid, VoorraadEenheid.STUKS)


class RecipeVoorraadInvariantTests(TwoTenantTestCase):
    """Verbruik telt in gram; het model weigert een tegenstrijdige combinatie."""

    def test_verbruik_met_stuks_wordt_geweigerd(self) -> None:
        recept = Recipe(
            tenant=self.tenant,
            name="Amandelspijs",
            uitgang=Uitgang.VERBRUIK,
            voorraad_eenheid=VoorraadEenheid.STUKS,
        )
        with self.assertRaises(ValidationError) as ctx:
            recept.full_clean()
        self.assertIn("voorraad_eenheid", ctx.exception.message_dict)

    def test_verbruik_met_gram_is_geldig(self) -> None:
        recept = Recipe(
            tenant=self.tenant,
            name="Amandelspijs",
            uitgang=Uitgang.VERBRUIK,
            voorraad_eenheid=VoorraadEenheid.GRAM,
        )
        # Mag niet opgooien.
        recept.full_clean()

    def test_verkoop_met_stuks_is_geldig(self) -> None:
        recept = Recipe(
            tenant=self.tenant,
            name="Kokosmakronen",
            uitgang=Uitgang.VERKOOP,
            voorraad_eenheid=VoorraadEenheid.STUKS,
        )
        recept.full_clean()


class RecipeVoorraadTenantScopingTests(TwoTenantTestCase):
    """Voorraad-velden veranderen niets aan de tenant-isolatie."""

    def test_tenant_ziet_voorraad_recept_van_andere_tenant_niet(self) -> None:
        Recipe.objects.create(
            tenant=self.other_tenant,
            name="Geheim recept",
            houd_voorraad=True,
        )
        zichtbaar = Recipe.objects.for_tenant(self.tenant).filter(name="Geheim recept")
        self.assertEqual(zichtbaar.count(), 0)
