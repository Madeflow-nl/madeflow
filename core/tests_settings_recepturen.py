"""Tests for the recepturen settings tab."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff


class SettingsRecepturenTests(TestCase):
    """Tests for the recepturen settings tab (loss percentages + input mode)."""

    def setUp(self) -> None:
        UserModel = get_user_model()
        self.staff_user = UserModel.objects.create_user(
            username="receptuser",
            email="recept@example.com",
            password="testpass123",
            is_staff=True,
        )
        self.tenant = Tenant.objects.get(pk=1)
        TenantStaff.objects.create(
            user=self.staff_user,
            tenant=self.tenant,
            role=TenantStaff.ROLE_OWNER,
        )
        self.client.force_login(self.staff_user)
        self.url = reverse("core:settings_tab", kwargs={"tab": "recepturen"})

    def test_get_recepturen_tab(self) -> None:
        """GET renders the recepturen tab with current tenant values."""
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "default_production_loss")
        self.assertContains(response, "default_bake_loss")
        self.assertContains(response, "default_input_mode")

    def test_post_updates_production_loss(self) -> None:
        """POST updates the default_production_loss on tenant."""
        self.client.post(
            self.url,
            {
                "default_production_loss": "3.5",
                "default_bake_loss": "10.0",
                "default_input_mode": "gram",
            },
        )
        tenant = Tenant.load()
        self.assertEqual(tenant.default_production_loss, Decimal("3.5"))

    def test_post_updates_bake_loss(self) -> None:
        """POST updates the default_bake_loss on tenant."""
        self.client.post(
            self.url,
            {
                "default_production_loss": "5.0",
                "default_bake_loss": "8.5",
                "default_input_mode": "gram",
            },
        )
        tenant = Tenant.load()
        self.assertEqual(tenant.default_bake_loss, Decimal("8.5"))

    def test_post_updates_input_mode(self) -> None:
        """POST updates the default_input_mode on tenant."""
        self.client.post(
            self.url,
            {
                "default_production_loss": "5.0",
                "default_bake_loss": "10.0",
                "default_input_mode": "pct",
            },
        )
        tenant = Tenant.load()
        self.assertEqual(tenant.default_input_mode, "pct")

    def test_post_rejects_invalid_production_loss(self) -> None:
        """POST with invalid production_loss shows error, does not change tenant."""
        original = Tenant.load().default_production_loss
        self.client.post(
            self.url,
            {
                "default_production_loss": "abc",
                "default_bake_loss": "10.0",
                "default_input_mode": "gram",
            },
        )
        tenant = Tenant.load()
        self.assertEqual(tenant.default_production_loss, original)

    def test_post_rejects_out_of_range_production_loss(self) -> None:
        """POST with production_loss > 100 shows error, does not change tenant."""
        original = Tenant.load().default_production_loss
        self.client.post(
            self.url,
            {
                "default_production_loss": "150",
                "default_bake_loss": "10.0",
                "default_input_mode": "gram",
            },
        )
        tenant = Tenant.load()
        self.assertEqual(tenant.default_production_loss, original)

    def test_voorraad_actief_default_uit(self) -> None:
        """Een verse tenant houdt geen voorraad bij (opt-in)."""
        self.assertFalse(Tenant.load().voorraad_actief)

    def test_post_zet_voorraad_actief_aan(self) -> None:
        """POST met het vinkje zet de bakkerij-brede voorraad-schatting aan."""
        self.client.post(
            self.url,
            {
                "default_production_loss": "5.0",
                "default_bake_loss": "10.0",
                "default_input_mode": "gram",
                "voorraad_actief": "on",
            },
        )
        self.assertTrue(Tenant.load().voorraad_actief)

    def test_post_zonder_vinkje_zet_voorraad_actief_uit(self) -> None:
        """POST zonder het vinkje zet 'm weer uit (checkbox-absent = fail-closed uit)."""
        tenant = Tenant.load()
        tenant.voorraad_actief = True
        tenant.save(update_fields=["voorraad_actief"])
        self.client.post(
            self.url,
            {
                "default_production_loss": "5.0",
                "default_bake_loss": "10.0",
                "default_input_mode": "gram",
            },
        )
        self.assertFalse(Tenant.load().voorraad_actief)

    def test_nieuwe_standaard_rekent_stuksgewicht_van_batchrecept_opnieuw(self) -> None:
        """PLAN_RECEPT_VERSIES A2: 1000 g, 10 stuks, standaard 15% -> 0% geeft 86,96 -> 100 g."""
        from recipes.models import Ingredient, Recipe, RecipeIngredient

        bloem = Ingredient.objects.create(tenant=self.tenant, name="Std-bloem", category="meel")
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Std-koek",
            batch_invoer=True,
            default_quantity=10,
            final_weight=Decimal("86.96"),
        )
        RecipeIngredient.objects.create(
            recipe=recept, ingredient=bloem, amount_grams=Decimal("1000")
        )

        self.client.post(
            self.url,
            {
                "default_production_loss": "0",
                "default_bake_loss": "0",
                "default_input_mode": "gram",
            },
        )

        recept.refresh_from_db()
        self.assertEqual(recept.final_weight, Decimal("100.00"))
