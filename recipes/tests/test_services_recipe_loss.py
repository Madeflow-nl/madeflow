"""Tests voor de verlies-override detectie + bulk-reset (modal-backend, C3).

Dekt: detectie van afwijkende recepten (per veld), de fail-closed reset
(aangevinkt -> beide overrides None, cross-tenant genegeerd, niet-afwijkend
genegeerd, lege keuze), en de audit-log-registratie van de bulk-actie.
"""

from __future__ import annotations

from decimal import Decimal

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from recipes.models import Recipe
from recipes.services.recipe_loss import (
    find_deviating_recipes,
    reset_recipe_loss_to_default,
)


class FindDeviatingRecipesTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.default_production_loss = Decimal("5.0")
        self.tenant.default_bake_loss = Decimal("10.0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])

    def _recipe(self, name: str, prod: Decimal | None, bake: Decimal | None) -> Recipe:
        return Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            final_weight=Decimal("500"),
            production_loss=prod,
            bake_loss=bake,
        )

    def test_alleen_afwijkende_recepten(self) -> None:
        afwijkend = self._recipe("Afwijkend", Decimal("18.0"), None)
        self._recipe("Geen-override", None, None)
        # Override gelijk aan de standaard = redundant, telt niet als afwijkend.
        self._recipe("Gelijk-aan-default", Decimal("5.0"), Decimal("10.0"))

        result = find_deviating_recipes(self.tenant)

        ids = [r["id"] for r in result]
        self.assertEqual(ids, [afwijkend.id])

    def test_per_veld_afwijking_alleen_bak(self) -> None:
        recept = self._recipe("Alleen-bak-afwijkend", None, Decimal("3.0"))

        result = find_deviating_recipes(self.tenant)

        self.assertEqual([r["id"] for r in result], [recept.id])
        self.assertIsNone(result[0]["production_loss"])
        self.assertEqual(result[0]["bake_loss"], Decimal("3.0"))

    def test_inactief_recept_telt_niet_mee(self) -> None:
        recept = self._recipe("Inactief-afwijkend", Decimal("18.0"), None)
        recept.is_active = False
        recept.save(update_fields=["is_active"])

        self.assertEqual(find_deviating_recipes(self.tenant), [])

    def test_ander_tenant_recept_lekt_niet(self) -> None:
        Recipe.objects.create(
            tenant=self.other_tenant,
            name="Andermans-afwijkend",
            final_weight=Decimal("500"),
            production_loss=Decimal("18.0"),
        )

        self.assertEqual(find_deviating_recipes(self.tenant), [])


class ResetRecipeLossTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.default_production_loss = Decimal("5.0")
        self.tenant.default_bake_loss = Decimal("10.0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])

    def _recipe(self, name: str, prod: Decimal | None, bake: Decimal | None) -> Recipe:
        return Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            final_weight=Decimal("500"),
            production_loss=prod,
            bake_loss=bake,
        )

    def test_aangevinkt_recept_volgt_voortaan_de_standaard(self) -> None:
        recept = self._recipe("Reset-mij", Decimal("18.0"), Decimal("3.0"))

        namen = reset_recipe_loss_to_default(self.tenant, [recept.id], actor=self.user)

        recept.refresh_from_db()
        self.assertIsNone(recept.production_loss)
        self.assertIsNone(recept.bake_loss)
        self.assertEqual(namen, ["Reset-mij"])

    def test_niet_aangevinkt_recept_blijft_ongemoeid(self) -> None:
        gevinkt = self._recipe("Gevinkt", Decimal("18.0"), None)
        ongemoeid = self._recipe("Ongemoeid", Decimal("12.0"), None)

        reset_recipe_loss_to_default(self.tenant, [gevinkt.id], actor=self.user)

        ongemoeid.refresh_from_db()
        self.assertEqual(ongemoeid.production_loss, Decimal("12.0"))

    def test_cross_tenant_id_genegeerd(self) -> None:
        andermans = Recipe.objects.create(
            tenant=self.other_tenant,
            name="Andermans",
            final_weight=Decimal("500"),
            production_loss=Decimal("18.0"),
        )

        namen = reset_recipe_loss_to_default(self.tenant, [andermans.id], actor=self.user)

        andermans.refresh_from_db()
        self.assertEqual(andermans.production_loss, Decimal("18.0"))
        self.assertEqual(namen, [])

    def test_recept_zonder_override_genegeerd(self) -> None:
        # Geen eigen instelling -> niets te wissen (de echt-beschermde no-op).
        kaal = self._recipe("Kaal", None, None)

        namen = reset_recipe_loss_to_default(self.tenant, [kaal.id], actor=self.user)

        kaal.refresh_from_db()
        self.assertIsNone(kaal.production_loss)
        self.assertEqual(namen, [])

    def test_override_gelijk_aan_default_wordt_ook_gewist(self) -> None:
        # Koude-blik #1: het vinkje betekent "wis mijn eigen instelling", ook als
        # die nu toevallig de net-gewijzigde standaard evenaart. Anders blijft de
        # override stil staan en wijkt het recept bij een latere standaard opnieuw af.
        gelijk = self._recipe("Gelijk-aan-default", Decimal("5.0"), Decimal("10.0"))

        namen = reset_recipe_loss_to_default(self.tenant, [gelijk.id], actor=self.user)

        gelijk.refresh_from_db()
        self.assertIsNone(gelijk.production_loss)
        self.assertIsNone(gelijk.bake_loss)
        self.assertEqual(namen, ["Gelijk-aan-default"])

    def test_lege_keuze_muteert_niets(self) -> None:
        self.assertEqual(reset_recipe_loss_to_default(self.tenant, [], actor=self.user), [])

    def test_bulk_actie_wordt_geaudit(self) -> None:
        recept = self._recipe("Geaudit", Decimal("18.0"), None)

        reset_recipe_loss_to_default(self.tenant, [recept.id], actor=self.user)

        entry = ActivityLog.objects.get(tenant=self.tenant, action="recipe_loss_reset")
        self.assertEqual(entry.changes["recepten"], ["Geaudit"])

    def test_geen_audit_zonder_mutatie(self) -> None:
        # Recept zonder override -> niets gewist -> geen audit-regel.
        kaal = self._recipe("Kaal", None, None)

        reset_recipe_loss_to_default(self.tenant, [kaal.id], actor=self.user)

        self.assertFalse(
            ActivityLog.objects.filter(tenant=self.tenant, action="recipe_loss_reset").exists()
        )
