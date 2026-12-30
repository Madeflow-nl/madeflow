"""
Tests for recipe usage API endpoint.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import Client, TestCase
from django.urls import reverse

from core.models import Tenant, TenantStaff
from recipes.models import Recipe, RecipeComposition
from recipes.services.recipe_create import (
    ComponentInput,
    IngredientInput,
    create_composed_recipe,
    create_recipe,
)


class RecipeUsageApiTests(TestCase):
    """Tests for the recipe usage API endpoint."""

    def setUp(self) -> None:
        """Set up test data."""
        self.tenant = Tenant.load()
        self.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )
        self.client = Client()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="testuser", password="testpass")

    def test_usage_count_zero(self) -> None:
        """Test that a recipe not used anywhere returns count 0."""
        # Create a standalone recipe not used in any composition
        recipe = create_recipe(
            tenant=self.tenant,
            name="Unused Recipe",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[recipe.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data["count"], 0)
        self.assertEqual(data["recipes"], [])

    def test_usage_count_multiple(self) -> None:
        """Test that a recipe used in 3 parent recipes returns count 3."""
        # Create a child recipe
        child = create_recipe(
            tenant=self.tenant,
            name="Shared Component",
            ingredients=[
                IngredientInput(
                    ingredient_name="Roggemeel",
                    percentage=Decimal("100"),
                ),
                IngredientInput(
                    ingredient_name="Water / H2O",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Create 3 parent recipes using the child
        parent_names = ["Parent A", "Parent B", "Parent C"]
        for name in parent_names:
            create_composed_recipe(
                tenant=self.tenant,
                name=name,
                components=[
                    ComponentInput(
                        child_recipe_id=child.id,
                        role="voorbereiding",
                        display_order=0,
                    ),
                ],
            )

        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[child.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)
        self.assertEqual(data["count"], 3)

        # Verify all parent names are present
        recipe_names = [r["name"] for r in data["recipes"]]
        for name in parent_names:
            self.assertIn(name, recipe_names)

    def test_exclude_parent(self) -> None:
        """Test that exclude_parent parameter excludes the specified parent."""
        # Create a child recipe
        child = create_recipe(
            tenant=self.tenant,
            name="Exclude Test Child",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Create 2 parent recipes using the child
        parent1 = create_composed_recipe(
            tenant=self.tenant,
            name="Parent 1",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    display_order=0,
                ),
            ],
        )
        parent2 = create_composed_recipe(
            tenant=self.tenant,
            name="Parent 2",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    display_order=0,
                ),
            ],
        )

        # Request with exclude_parent
        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[child.id]),
            {"exclude_parent": parent1.id},
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Should only have Parent 2
        self.assertEqual(data["count"], 1)
        self.assertEqual(len(data["recipes"]), 1)
        self.assertEqual(data["recipes"][0]["name"], "Parent 2")
        self.assertEqual(data["recipes"][0]["id"], parent2.id)

    def test_exclude_parent_missing(self) -> None:
        """Test that without exclude_parent all parents are counted."""
        # Create a child recipe
        child = create_recipe(
            tenant=self.tenant,
            name="No Exclude Test Child",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Create 2 parent recipes using the child
        create_composed_recipe(
            tenant=self.tenant,
            name="Parent No Exclude 1",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    display_order=0,
                ),
            ],
        )
        create_composed_recipe(
            tenant=self.tenant,
            name="Parent No Exclude 2",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    display_order=0,
                ),
            ],
        )

        # Request without exclude_parent
        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[child.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Should have both parents
        self.assertEqual(data["count"], 2)
        recipe_names = [r["name"] for r in data["recipes"]]
        self.assertIn("Parent No Exclude 1", recipe_names)
        self.assertIn("Parent No Exclude 2", recipe_names)

    def test_tenant_isolation(self) -> None:
        """Test that recipes from other tenants are not included.

        Since Tenant is a singleton in this app, we test tenant isolation
        by creating a recipe directly in the database with a fake tenant_id
        and verifying that it's not included in the results.
        """

        # Create a child recipe for current tenant
        child = create_recipe(
            tenant=self.tenant,
            name="Tenant Isolation Child",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Create a parent recipe for current tenant
        create_composed_recipe(
            tenant=self.tenant,
            name="Tenant Isolation Parent",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    display_order=0,
                ),
            ],
        )

        # Create a recipe in a different tenant to simulate cross-tenant edge case
        other_tenant = Tenant.objects.create(name="Other Tenant", slug="other-tenant")
        other_parent = Recipe.objects.create(
            tenant=other_tenant,
            name="Other Tenant Parent",
            input_mode="gram",
        )
        RecipeComposition.objects.create(
            parent_recipe=other_parent,
            child_recipe=child,
            role="voorbereiding",
            display_order=0,
        )

        # Request usage - should only see the current tenant's parent
        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[child.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Should only include our tenant's parent
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["recipes"][0]["name"], "Tenant Isolation Parent")

    def test_usage_count_excludes_inactive_parents(self) -> None:
        """Inactive parent recipes worden niet meegeteld in usage count."""
        # Create a child recipe
        child = create_recipe(
            tenant=self.tenant,
            name="Inactive Parent Test Child",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        # Create 3 parent recipes using the child
        parent1 = create_composed_recipe(
            tenant=self.tenant,
            name="Active Parent 1",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    display_order=0,
                ),
            ],
        )
        parent2 = create_composed_recipe(
            tenant=self.tenant,
            name="Active Parent 2",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    display_order=0,
                ),
            ],
        )
        parent3 = create_composed_recipe(
            tenant=self.tenant,
            name="Inactive Parent 3",
            components=[
                ComponentInput(
                    child_recipe_id=child.id,
                    role="voorbereiding",
                    display_order=0,
                ),
            ],
        )

        # Mark one parent as inactive
        parent3.is_active = False
        parent3.save()

        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[child.id]),
        )

        self.assertEqual(response.status_code, 200)
        data = json.loads(response.content)

        # Should only count active parents (2, not 3)
        self.assertEqual(data["count"], 2)

        # Verify only active parents are in the list
        recipe_names = [r["name"] for r in data["recipes"]]
        self.assertIn("Active Parent 1", recipe_names)
        self.assertIn("Active Parent 2", recipe_names)
        self.assertNotIn("Inactive Parent 3", recipe_names)

    def test_unauthenticated(self) -> None:
        """Test that unauthenticated requests redirect to login."""
        self.client.logout()

        # Create a recipe to test with
        recipe = create_recipe(
            tenant=self.tenant,
            name="Unauth Test Recipe",
            ingredients=[
                IngredientInput(
                    ingredient_name="Tarwebloem",
                    percentage=Decimal("100"),
                ),
            ],
        )

        response = self.client.get(
            reverse("recipes:api_recipe_usage", args=[recipe.id]),
        )

        # Should redirect to login
        self.assertEqual(response.status_code, 302)
        self.assertIn("login", response["Location"])
