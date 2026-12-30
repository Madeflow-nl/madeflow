"""Tests voor short_description in ProductManagementSerializer (COMMIT_4).

Backoffice product-mgmt serializer accepteert short_description, met
strip-validators op beide beschrijving-velden voor consistente leading/
trailing whitespace.
"""

from __future__ import annotations

from types import SimpleNamespace

from api.serializers.product_mgmt import ProductManagementSerializer
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from products.models import Product, VatCategory
from recipes.models import Recipe


class ProductManagementSerializerDescriptionTests(MadeFlowTestCase):
    """short_description + description strip-validators op backoffice serializer."""

    def setUp(self) -> None:
        super().setUp()
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood",
            sku="BR001",
            is_active=True,
            tenant=self.tenant,
            vat_category=self.vat_laag,
        )

    def _serializer(self, data: dict[str, object]) -> ProductManagementSerializer:
        payload = {
            "name": data.get("name", "Brood"),
            "vat_category": self.vat_laag.pk,
        }
        payload.update(data)
        return ProductManagementSerializer(
            instance=self.product,
            data=payload,
            partial=True,
            context={"request": SimpleNamespace(tenant=self.tenant)},
        )

    def test_valid_short_description(self) -> None:
        serializer = self._serializer({"short_description": "Een korte tekst"})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["short_description"], "Een korte tekst")

    def test_blank_short_description(self) -> None:
        serializer = self._serializer({"short_description": ""})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["short_description"], "")

    def test_short_description_strips_whitespace(self) -> None:
        serializer = self._serializer({"short_description": "  voorruimte achterruimte  "})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["short_description"], "voorruimte achterruimte")

    def test_description_strips_whitespace(self) -> None:
        serializer = self._serializer({"description": "  lang met spaties  "})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["description"], "lang met spaties")

    def test_short_description_over_limit_rejected(self) -> None:
        serializer = self._serializer({"short_description": "x" * 161})
        self.assertFalse(serializer.is_valid())
        self.assertIn("short_description", serializer.errors)


class ProductManagementSerializerKassaOnlyTests(MadeFlowTestCase):
    """hide_from_webshop op de backoffice product-serializer (COMMIT_4)."""

    def setUp(self) -> None:
        super().setUp()
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Brood",
            sku="BR001",
            is_active=True,
            tenant=self.tenant,
            vat_category=self.vat_laag,
        )

    def _serializer(self, data: dict[str, object]) -> ProductManagementSerializer:
        payload: dict[str, object] = {"name": "Brood", "vat_category": self.vat_laag.pk}
        payload.update(data)
        return ProductManagementSerializer(
            instance=self.product,
            data=payload,
            partial=True,
            context={"request": SimpleNamespace(tenant=self.tenant)},
        )

    def test_valid_true(self) -> None:
        serializer = self._serializer({"hide_from_webshop": True})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertTrue(serializer.validated_data["hide_from_webshop"])

    def test_valid_false(self) -> None:
        serializer = self._serializer({"hide_from_webshop": False})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertFalse(serializer.validated_data["hide_from_webshop"])

    def test_invalid_type_rejected(self) -> None:
        serializer = self._serializer({"hide_from_webshop": "banaan"})
        self.assertFalse(serializer.is_valid())
        self.assertIn("hide_from_webshop", serializer.errors)

    def test_kassa_only_computed_own_flag(self) -> None:
        """kassa_only (read-only, voor de status-stip) volgt de eigen vlag."""
        self.product.hide_from_webshop = True
        self.product.save(update_fields=["hide_from_webshop"])
        data = ProductManagementSerializer(instance=self.product).data
        self.assertTrue(data["kassa_only"])

    def test_kassa_only_computed_via_category(self) -> None:
        """kassa_only is ook waar via een categorie-vlag (OR-regel)."""
        from products.models import ProductCategory

        cat = ProductCategory.objects.create(
            tenant=self.tenant, name="Balie", hide_products_from_webshop=True
        )
        self.product.categories.add(cat)
        data = ProductManagementSerializer(instance=self.product).data
        self.assertTrue(data["kassa_only"])

    def test_kassa_only_false_without_flags(self) -> None:
        data = ProductManagementSerializer(instance=self.product).data
        self.assertFalse(data["kassa_only"])


class ProductManagementSerializerCutoffTests(MadeFlowTestCase):
    """min_order_cutoff_days op de backoffice product-serializer (COMMIT_5)."""

    def setUp(self) -> None:
        super().setUp()
        self.vat_laag = VatCategory.objects.get(slug="laag", tenant=self.tenant)
        self.product = Product.objects.create(
            name="Bruidstaart",
            sku="BT001",
            is_active=True,
            tenant=self.tenant,
            vat_category=self.vat_laag,
        )

    def _serializer(self, value: object) -> ProductManagementSerializer:
        return ProductManagementSerializer(
            instance=self.product,
            data={
                "name": "Bruidstaart",
                "vat_category": self.vat_laag.pk,
                "min_order_cutoff_days": value,
            },
            partial=True,
            context={"request": SimpleNamespace(tenant=self.tenant)},
        )

    def test_valid_min_order_cutoff_days(self) -> None:
        serializer = self._serializer("14")
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["min_order_cutoff_days"], 14)

    def test_above_cap_rejected(self) -> None:
        serializer = self._serializer("31")
        self.assertFalse(serializer.is_valid())
        self.assertIn("min_order_cutoff_days", serializer.errors)

    def test_none_is_allowed(self) -> None:
        serializer = self._serializer(None)
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertIsNone(serializer.validated_data["min_order_cutoff_days"])


class ProductManagementSerializerTenantFkTests(TwoTenantTestCase):
    """Tenant-guard op de schrijfbare FK-velden recipe en vat_category.

    Een tenant mag via de backoffice product-serializer geen recept of
    btw-categorie van een andere tenant aan zijn eigen product koppelen
    (cross-tenant data-lek). Fail-closed zonder tenant-context.
    """

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Brood",
            sku="BR001",
            is_active=True,
            tenant=self.tenant,
            vat_category=self.vat_laag,
        )
        self.own_recipe = Recipe.objects.create(tenant=self.tenant, name="Eigen recept")
        self.other_recipe = Recipe.objects.create(tenant=self.other_tenant, name="Vreemd recept")

    def _serializer(self, data: dict[str, object]) -> ProductManagementSerializer:
        return ProductManagementSerializer(
            instance=self.product,
            data=data,
            partial=True,
            context={"request": SimpleNamespace(tenant=self.tenant)},
        )

    def test_eigen_recept_is_geldig(self) -> None:
        # Met gewicht: een recept per stuk vraagt het gewicht bij koppelen (productowner 9 dec, 1a).
        serializer = self._serializer({"recipe": self.own_recipe.pk, "weight_grams": 800})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["recipe"], self.own_recipe)

    def test_recept_van_andere_tenant_wordt_geweigerd(self) -> None:
        serializer = self._serializer({"recipe": self.other_recipe.pk})
        self.assertFalse(serializer.is_valid())
        self.assertIn("recipe", serializer.errors)

    def test_eigen_vat_category_is_geldig(self) -> None:
        serializer = self._serializer({"vat_category": self.vat_laag.pk})
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["vat_category"], self.vat_laag)

    def test_vat_category_van_andere_tenant_wordt_geweigerd(self) -> None:
        serializer = self._serializer({"vat_category": self.other_vat_laag.pk})
        self.assertFalse(serializer.is_valid())
        self.assertIn("vat_category", serializer.errors)

    def test_recept_zonder_tenant_context_faalt_closed(self) -> None:
        serializer = ProductManagementSerializer(
            instance=self.product,
            data={"recipe": self.own_recipe.pk},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("recipe", serializer.errors)

    def test_vat_category_zonder_tenant_context_faalt_closed(self) -> None:
        serializer = ProductManagementSerializer(
            instance=self.product,
            data={"vat_category": self.vat_laag.pk},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("vat_category", serializer.errors)
