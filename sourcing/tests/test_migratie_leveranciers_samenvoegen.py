"""Tests voor de leverancier-samenvoeging: de intake-helper en de data-migratie.

De migratie-functie wordt direct aangeroepen met de echte app-registry; dat toetst het
gedrag zonder de migratie-machinerie na te bouwen.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from importlib import import_module

from django.apps import apps
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from recipes.models import Ingredient
from sourcing.models import (
    Inkoopfactuur,
    Levering,
    Supplier,
    SupplierIngredientAlias,
)
from sourcing.services.levering_handmatig import supplier_op_naam

# Een migratie-module heet niet als een Python-identifier ("0017_..."), dus importlib.
voeg_dubbele_leveranciers_samen = import_module(
    "sourcing.migrations.0017_voeg_dubbele_leveranciers_samen"
).voeg_dubbele_leveranciers_samen


class SupplierOpNaamTests(MadeFlowTestCase):
    def test_hoofdletters_maken_geen_tweede_leverancier(self) -> None:
        bestaand = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal")

        gevonden = supplier_op_naam(self.tenant, "BD-TOTAAL")

        self.assertEqual(gevonden.pk, bestaand.pk)
        self.assertEqual(Supplier.objects.filter(tenant=self.tenant).count(), 1)

    def test_een_echt_andere_naam_wordt_wel_een_nieuwe_leverancier(self) -> None:
        # Geen fuzzy gok: "Landgoud" en "Landgoud mts. Landbouwbedrijf Havenga" zijn voor de
        # code twee namen. Samenvoegen is een keuze van de bakker, niet van een algoritme.
        Supplier.objects.create(tenant=self.tenant, name="Landgoud mts. Landbouwbedrijf Havenga")

        gevonden = supplier_op_naam(self.tenant, "Landgoud")

        self.assertEqual(gevonden.name, "Landgoud")
        self.assertEqual(Supplier.objects.filter(tenant=self.tenant).count(), 2)

    def test_de_actieve_rij_wint_van_de_gedeactiveerde_dubbel(self) -> None:
        # Na de samenvoeging mag een nieuwe bon de dubbel niet opnieuw kiezen.
        blijver = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal")
        Supplier.objects.create(tenant=self.tenant, name="BD-TOTAAL", is_active=False)

        gevonden = supplier_op_naam(self.tenant, "bd-totaal")

        self.assertEqual(gevonden.pk, blijver.pk)

    def test_een_gedeactiveerde_leverancier_wordt_hergebruikt_niet_gedupliceerd(self) -> None:
        # De unique-constraint verbiedt een kopie met dezelfde spelling; hergebruiken houdt
        # ook het geleerde alias-geheugen heel. Activeren blijft aan de bakker.
        gestopt = Supplier.objects.create(tenant=self.tenant, name="Oude Molen", is_active=False)

        gevonden = supplier_op_naam(self.tenant, "Oude Molen")

        self.assertEqual(gevonden.pk, gestopt.pk)
        self.assertFalse(gevonden.is_active)
        self.assertEqual(Supplier.objects.filter(tenant=self.tenant).count(), 1)

    def test_dezelfde_naam_in_een_andere_tenant_blijft_apart(self) -> None:
        andere = Tenant.objects.create(
            name="Andere bakker leverancier",
            slug="andere-leverancier",
            domain="andere-leverancier.test",
            domain_verified=True,
        )
        Supplier.objects.create(tenant=andere, name="BD-Totaal")

        gevonden = supplier_op_naam(self.tenant, "BD-TOTAAL")

        self.assertEqual(gevonden.tenant_id, self.tenant.pk)
        self.assertEqual(Supplier.objects.count(), 2)


class MigratieSamenvoegenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.oud = Supplier.objects.create(tenant=self.tenant, name="BD-Totaal")
        self.nieuw = Supplier.objects.create(tenant=self.tenant, name="BD-TOTAAL")
        # created_at is auto_now_add; zet hem expliciet zodat "de oudste blijft" toetsbaar is.
        Supplier.objects.filter(pk=self.oud.pk).update(
            created_at=timezone.now() - timedelta(days=30)
        )
        self.oud.refresh_from_db()

    def _voeg_samen(self) -> list[str]:
        regels: list[str] = voeg_dubbele_leveranciers_samen(apps)
        return regels

    def test_de_oudste_blijft_actief_en_de_dubbel_wordt_gedeactiveerd(self) -> None:
        self._voeg_samen()

        self.oud.refresh_from_db()
        self.nieuw.refresh_from_db()
        self.assertTrue(self.oud.is_active)
        self.assertFalse(self.nieuw.is_active)

    def test_niets_wordt_verwijderd(self) -> None:
        self._voeg_samen()

        self.assertEqual(Supplier.objects.filter(tenant=self.tenant).count(), 2)

    def test_leveringen_hangen_om_naar_de_blijver(self) -> None:
        levering = Levering.objects.create(tenant=self.tenant, supplier=self.nieuw)

        self._voeg_samen()

        levering.refresh_from_db()
        self.assertEqual(levering.supplier_id, self.oud.pk)

    def test_facturen_hangen_om_naar_de_blijver(self) -> None:
        factuur = Inkoopfactuur.objects.create(tenant=self.tenant, supplier=self.nieuw)

        self._voeg_samen()

        factuur.refresh_from_db()
        self.assertEqual(factuur.supplier_id, self.oud.pk)

    def test_aliassen_hangen_om_naar_de_blijver(self) -> None:
        ingredient = Ingredient.objects.create(tenant=self.tenant, name="Rietsuiker samenvoeg")
        alias = SupplierIngredientAlias.objects.create(
            supplier=self.nieuw, ruwe_naam_norm="rietsuiker", ingredient=ingredient
        )

        self._voeg_samen()

        alias.refresh_from_db()
        self.assertEqual(alias.supplier_id, self.oud.pk)

    def test_bij_een_alias_botsing_wint_de_meest_recente(self) -> None:
        oud_ingredient = Ingredient.objects.create(tenant=self.tenant, name="Suiker oud")
        nieuw_ingredient = Ingredient.objects.create(tenant=self.tenant, name="Suiker nieuw")
        oude_alias = SupplierIngredientAlias.objects.create(
            supplier=self.oud, ruwe_naam_norm="rietsuiker", ingredient=oud_ingredient
        )
        SupplierIngredientAlias.objects.filter(pk=oude_alias.pk).update(
            updated_at=timezone.now() - timedelta(days=10)
        )
        SupplierIngredientAlias.objects.create(
            supplier=self.nieuw,
            ruwe_naam_norm="rietsuiker",
            ingredient=nieuw_ingredient,
            inhoud_per_stuk=Decimal("25"),
            inhoud_eenheid="kg",
        )

        self._voeg_samen()

        aliassen = SupplierIngredientAlias.objects.filter(ruwe_naam_norm="rietsuiker")
        self.assertEqual(aliassen.count(), 1)
        alias = aliassen.get()
        self.assertEqual(alias.supplier_id, self.oud.pk)
        self.assertEqual(alias.ingredient_id, nieuw_ingredient.pk)
        self.assertEqual(alias.inhoud_per_stuk, Decimal("25"))

    def test_een_andere_tenant_blijft_onaangeraakt(self) -> None:
        andere = Tenant.objects.create(
            name="Andere bakker migratie",
            slug="andere-migratie",
            domain="andere-migratie.test",
            domain_verified=True,
        )
        vreemd = Supplier.objects.create(tenant=andere, name="BD-TOTAAL")

        self._voeg_samen()

        vreemd.refresh_from_db()
        self.assertTrue(vreemd.is_active)

    def test_de_logregel_vertelt_wat_er_gebeurde(self) -> None:
        Levering.objects.create(tenant=self.tenant, supplier=self.nieuw)

        regels = self._voeg_samen()

        self.assertEqual(len(regels), 1)
        self.assertIn("BD-TOTAAL", regels[0])
        self.assertIn("BD-Totaal", regels[0])
        self.assertIn("1 leveringen", regels[0])

    def test_tweede_keer_draaien_verandert_niets_meer(self) -> None:
        self._voeg_samen()

        self.assertEqual(self._voeg_samen(), [])

    def test_een_enkele_leverancier_wordt_niet_aangeraakt(self) -> None:
        self.nieuw.delete()

        self.assertEqual(self._voeg_samen(), [])
        self.oud.refresh_from_db()
        self.assertTrue(self.oud.is_active)
