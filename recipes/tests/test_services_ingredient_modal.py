"""Nieuw ingrediënt in het receptscherm: voorstel, bevestigen en het vlaggetje onbevestigd.

Besluiten de productowner 6 dec 2026 (docs/plans/PLAN_NIEUW_INGREDIENT_MODAL.md): bedoel-je alleen bij vrijwel
gelijke naam, NEVO alleen exact, allergenen eenmaal bevestigen, bestaande ingrediënten ongemoeid.
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from core.test_base import TwoTenantTestCase
from recipes.models import Ingredient
from recipes.services.ingredient_crud import (
    create_ingredient,
    get_or_create_ingredient,
    mark_ingredients_allergen_free,
    update_ingredient,
)

CREATE = "/recipes/api/ingredients/create/"


class CreateBevestigingTests(TwoTenantTestCase):
    def _post(self, body: dict[str, object]) -> tuple[int, dict[str, Any]]:
        resp = self.client.post(CREATE, data=json.dumps(body), content_type="application/json")
        return resp.status_code, resp.json()

    def test_stille_aanmaak_is_onbevestigd(self) -> None:
        ing, _ = get_or_create_ingredient(self.tenant, "Tonkabonen")
        self.assertTrue(ing.allergenen_onbevestigd)

    def test_modal_met_bevestiging_is_bevestigd(self) -> None:
        status, data = self._post(
            {"name": "Notenmix Jan", "allergens": ["nuts"], "allergens_bevestigd": True}
        )
        self.assertEqual(status, 201)
        self.assertFalse(data["allergenen_onbevestigd"])

    def test_bevat_geen_allergenen_is_bevestigd_en_gokt_niets_bij(self) -> None:
        status, data = self._post({"name": "Tonkabonen", "allergen_free": True})
        self.assertEqual(status, 201)
        ing = Ingredient.objects.get(pk=data["id"])
        self.assertTrue(ing.allergen_free)
        self.assertEqual(ing.allergens, [])
        self.assertFalse(ing.allergenen_onbevestigd)

    def test_toevoegen_met_allergenen_nog_open_blijft_onbevestigd(self) -> None:
        status, data = self._post(
            {"name": "Notenmix Jan", "allergens": ["nuts"], "allergens_bevestigd": False}
        )
        self.assertEqual(status, 201)
        self.assertTrue(data["allergenen_onbevestigd"])
        self.assertEqual(data["allergens"], ["nuts"])

    def test_bevat_geen_allergenen_met_open_vraag_blijft_onbevestigd(self) -> None:
        """Koude blik 8 dec 2026, punt 3: de modal zegt "Toevoegen, allergenen nog open"."""
        status, data = self._post(
            {"name": "Couverture puur", "allergen_free": True, "allergens_bevestigd": False}
        )
        self.assertEqual(status, 201)
        self.assertTrue(data["allergenen_onbevestigd"])
        self.assertTrue(Ingredient.objects.get(pk=data["id"]).allergen_free)

    def test_ingrediëntenpagina_met_eigen_allergenen_telt_als_bevestigd(self) -> None:
        status, data = self._post({"name": "Kokosrasp", "allergens": ["nuts"]})
        self.assertEqual(status, 201)
        self.assertFalse(data["allergenen_onbevestigd"])

    def test_bakker_wist_herkend_allergeen_zonder_bijgokken(self) -> None:
        status, data = self._post(
            {"name": "Hazelnootpasta", "allergens": [], "auto_allergenen": False}
        )
        self.assertEqual(status, 201)
        self.assertEqual(data["allergens"], [])
        self.assertTrue(data["allergenen_onbevestigd"])

    def test_zonder_auto_allergenen_gokt_de_naam_gewoon_bij(self) -> None:
        status, data = self._post({"name": "Hazelnootpasta"})
        self.assertEqual(status, 201)
        self.assertIn("nuts", data["allergens"])

    def test_gekozen_overig_blijft_overig(self) -> None:
        status, data = self._post(
            {"name": "Emmerbloem", "category": "overig", "categorie_gekozen": True}
        )
        self.assertEqual(status, 201)
        self.assertEqual(data["category"], "overig")

    def test_voeding_later_vult_niets_in(self) -> None:
        status, data = self._post({"name": "Tarwebloem extra", "auto_voeding": False})
        self.assertEqual(status, 201)
        self.assertFalse(data["auto_nutrition"])
        self.assertIsNone(data["energy_kj"])

    def test_prijs_per_kg_optioneel_in_de_modal(self) -> None:
        status, data = self._post({"name": "Tonkabonen", "cost_per_kg": "120.50"})
        self.assertEqual(status, 201)
        self.assertEqual(data["cost_per_kg"], "120.50")
        status, data = self._post({"name": "Vanillestokjes"})
        self.assertIsNone(data["cost_per_kg"])

    def test_aanmaken_vraagt_bakkerrol(self) -> None:
        self.client.logout()
        resp = self.client.post(
            CREATE, data=json.dumps({"name": "X-test"}), content_type="application/json"
        )
        self.assertIn(resp.status_code, (302, 401, 403))

    def test_service_gebruikt_vlaggetje_direct(self) -> None:
        ing, extras = create_ingredient(
            self.tenant, "Pecannoten", allergens=["nuts"], allergens_confirmed=True
        )
        self.assertFalse(ing.allergenen_onbevestigd)
        self.assertFalse(extras["existing"])


class UpdateBevestigingTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.ing, _ = get_or_create_ingredient(self.tenant, "Hazelnootpasta")

    def _update(self, **body: object) -> tuple[int, dict[str, Any]]:
        resp = self.client.post(
            f"/recipes/api/ingredients/{self.ing.pk}/update/",
            data=json.dumps(body),
            content_type="application/json",
        )
        return resp.status_code, resp.json()

    def test_allergenen_kloppen_bevestigt(self) -> None:
        self.assertTrue(self.ing.allergens)  # noten uit de naam
        status, data = self._update(allergens_bevestigd=True)
        self.assertEqual(status, 200)
        self.assertFalse(data["allergenen_onbevestigd"])
        self.ing.refresh_from_db()
        self.assertFalse(self.ing.allergenen_onbevestigd)

    def test_bevestigen_zonder_allergenen_en_zonder_geen_wordt_geweigerd(self) -> None:
        zonder, _ = get_or_create_ingredient(self.tenant, "Tonkabonen")
        resp = self.client.post(
            f"/recipes/api/ingredients/{zonder.pk}/update/",
            data=json.dumps({"allergens_bevestigd": True}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 400)
        zonder.refresh_from_db()
        self.assertTrue(zonder.allergenen_onbevestigd)

    def test_dezelfde_lijst_opnieuw_meesturen_bevestigt_niet(self) -> None:
        """Koude blik ecee1cee7 M1: QuickView stuurt bij elke opslag allergenen mee; alleen een
        prijs invullen mag de geraden allergenen niet als bevestigd tellen."""
        self.assertTrue(self.ing.allergenen_onbevestigd)
        status, data = self._update(
            allergens=list(self.ing.allergens),
            allergen_free=bool(self.ing.allergen_free),
            cost_per_kg="12.50",
        )
        self.assertEqual(status, 200)
        self.assertTrue(data["allergenen_onbevestigd"])
        self.ing.refresh_from_db()
        self.assertTrue(self.ing.allergenen_onbevestigd)

    def test_allergenen_wijzigen_bevestigt(self) -> None:
        status, data = self._update(allergens=["nuts", "peanuts"])
        self.assertEqual(status, 200)
        self.assertFalse(data["allergenen_onbevestigd"])

    def test_bevat_geen_allergenen_bevestigt(self) -> None:
        zonder, _ = get_or_create_ingredient(self.tenant, "Tonkabonen")
        update_ingredient(zonder, self.tenant, allergen_free=True)
        zonder.refresh_from_db()
        self.assertFalse(zonder.allergenen_onbevestigd)

    def test_bevat_geen_allergenen_met_open_vraag_bevestigt_niet(self) -> None:
        """Aanvullen met een open vraag (allergens_bevestigd false): blijft op Aandacht nodig."""
        zonder, _ = get_or_create_ingredient(self.tenant, "Couverture puur")
        resp = self.client.post(
            f"/recipes/api/ingredients/{zonder.pk}/update/",
            data=json.dumps({"allergen_free": True, "allergens_bevestigd": False}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        zonder.refresh_from_db()
        self.assertTrue(zonder.allergen_free)
        self.assertTrue(zonder.allergenen_onbevestigd)

    def test_bestaande_bevestiging_blijft_bij_false(self) -> None:
        update_ingredient(self.ing, self.tenant, allergens_bevestigd=True)
        update_ingredient(self.ing, self.tenant, allergens_bevestigd=False)
        self.ing.refresh_from_db()
        self.assertFalse(self.ing.allergenen_onbevestigd)

    def test_allergenen_leegmaken_bevestigt_niets(self) -> None:
        update_ingredient(self.ing, self.tenant, allergens=[])
        self.ing.refresh_from_db()
        self.assertTrue(self.ing.allergenen_onbevestigd)

    def test_bulk_allergeenvrij_markeren_bevestigt(self) -> None:
        zonder, _ = get_or_create_ingredient(self.tenant, "Tonkabonen")
        self.assertEqual(mark_ingredients_allergen_free(self.tenant, [zonder.pk]), 1)
        zonder.refresh_from_db()
        self.assertFalse(zonder.allergenen_onbevestigd)

    def test_bestaande_ingredienten_blijven_ongemoeid(self) -> None:
        oud = Ingredient.objects.create(tenant=self.tenant, name="Oud ingrediënt")
        self.assertFalse(oud.allergenen_onbevestigd)

    def test_wijziging_staat_in_het_spoor(self) -> None:
        update_ingredient(self.ing, self.tenant, allergens_bevestigd=True)
        log = self.ing.changelog.filter(action="updated").latest("pk")
        self.assertIn("allergenen_onbevestigd", log.changes)


class NotenmixNooitAllergeenvrijTests(TwoTenantTestCase):
    """Koude blik d89dfcc32 M1: een notenmix (``STERKE_AANVULLING``) bevat zeker noten. Aanvullen,
    "bevat geen allergenen" en de bulk "allergeenvrij" mogen hem nooit zonder noten bevestigen."""

    def setUp(self) -> None:
        super().setUp()
        # Zoals een pakbon of recept hem aanmaakte vóór deze fix: geen allergenen, onbevestigd.
        self.ing = Ingredient.objects.create(
            tenant=self.tenant, name="Notenmix", allergenen_onbevestigd=True
        )

    def _update(self, **body: object) -> int:
        resp = self.client.post(
            f"/recipes/api/ingredients/{self.ing.pk}/update/",
            data=json.dumps(body),
            content_type="application/json",
        )
        return resp.status_code

    def test_bevat_geen_allergenen_wordt_geweigerd(self) -> None:
        status = self._update(allergen_free=True, allergens=[], allergens_bevestigd=True)
        self.assertEqual(status, 400)
        self.ing.refresh_from_db()
        self.assertTrue(self.ing.allergenen_onbevestigd)
        self.assertFalse(self.ing.allergen_free)

    def test_alleen_pinda_nee_bevestigt_niet_zonder_noten(self) -> None:
        with self.assertRaises(ValueError):
            update_ingredient(self.ing, self.tenant, allergens=["milk"], allergens_bevestigd=True)

    def test_met_noten_bevestigt_wel(self) -> None:
        self.assertEqual(self._update(allergens=["nuts"], allergens_bevestigd=True), 200)
        self.ing.refresh_from_db()
        self.assertFalse(self.ing.allergenen_onbevestigd)

    def test_ook_met_een_open_vraag_geen_allergeenvrij(self) -> None:
        """Sinds de bakkersproef van 9 dec (R1) weigert elke weg "bevat geen allergenen" bij een
        notenmix, ook "Opslaan, allergenen nog open"."""
        self.assertEqual(self._update(allergen_free=True, allergens_bevestigd=False), 400)
        self.ing.refresh_from_db()
        self.assertFalse(self.ing.allergen_free)
        self.assertTrue(self.ing.allergenen_onbevestigd)

    def test_bulk_allergeenvrij_slaat_notenmix_over(self) -> None:
        self.assertEqual(mark_ingredients_allergen_free(self.tenant, [self.ing.pk]), 0)
        self.ing.refresh_from_db()
        self.assertFalse(self.ing.allergen_free)
        self.assertTrue(self.ing.allergenen_onbevestigd)

    def test_aanmaken_vult_noten_aan(self) -> None:
        ing, extras = get_or_create_ingredient(self.tenant, "Studentenhaver")
        self.assertIn("nuts", ing.allergens)
        self.assertTrue(ing.allergenen_onbevestigd)

    def test_aanmaken_bevat_geen_allergenen_blijft_onbevestigd(self) -> None:
        ing, _ = create_ingredient(
            self.tenant, "Notenmengsel", allergen_free=True, allergens_confirmed=True
        )
        self.assertTrue(ing.allergenen_onbevestigd)


class ZekerAllergeenElkeWegTests(TwoTenantTestCase):
    """Bakkersproef 9 dec 2026, R1: via QuickView -> Bewerken ging Noten uit een notenmix en de
    server bewaarde "geen allergenen, bevestigd"."""

    def setUp(self) -> None:
        super().setUp()
        self.ing = Ingredient.objects.create(
            tenant=self.tenant,
            name="BP9 Notenmix",
            allergens=["nuts"],
            allergenen_onbevestigd=False,
        )

    def _post(self, **body: object) -> int:
        resp = self.client.post(
            f"/recipes/api/ingredients/{self.ing.pk}/update/",
            data=json.dumps(body),
            content_type="application/json",
        )
        return resp.status_code

    def test_bewerken_zonder_noten_wordt_geweigerd(self) -> None:
        # Zoals de QuickView: allergenen en allergeenvrij mee, geen bevestig-vlag.
        self.assertEqual(self._post(allergens=[], allergen_free=False, cost_per_kg="9.50"), 400)
        self.ing.refresh_from_db()
        self.assertEqual(self.ing.allergens, ["nuts"])

    def test_bevat_geen_allergenen_wordt_geweigerd(self) -> None:
        self.assertEqual(self._post(allergens=[], allergen_free=True), 400)
        self.ing.refresh_from_db()
        self.assertFalse(self.ing.allergen_free)

    def test_hernoemen_naar_een_notenmix_zonder_noten_wordt_geweigerd(self) -> None:
        los = Ingredient.objects.create(tenant=self.tenant, name="Mengsel", allergens=[])
        with self.assertRaises(ValueError):
            update_ingredient(los, self.tenant, name="Studentenhaver")

    def test_een_prijs_wijzigen_blijft_kunnen(self) -> None:
        self.assertEqual(
            self._post(allergens=["nuts"], allergen_free=False, cost_per_kg="9.50"), 200
        )
        oud = Ingredient.objects.create(tenant=self.tenant, name="Notenmengsel oud", allergens=[])
        update_ingredient(oud, self.tenant, allergens=[], cost_per_kg=Decimal("3.00"))
        oud.refresh_from_db()
        self.assertEqual(oud.cost_per_kg, Decimal("3.00"))

    def test_aanmaken_met_eigen_allergeen_houdt_het_zekere(self) -> None:
        """Koude blik 9453906d4, middel 5: Notenmix aanmaken met zelf gekozen Pinda bewaarde
        [Pinda] zonder Noten."""
        ing, extras = create_ingredient(self.tenant, "Notenmix huis", allergens=["peanuts"])
        self.assertEqual(sorted(ing.allergens), ["nuts", "peanuts"])
        self.assertEqual(extras["auto_allergens"], ["nuts"])
