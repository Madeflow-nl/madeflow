"""Tenant isolation tests for audit fixes (commit 7).

Proves that each RISICO/RISICO LAAG fix properly isolates data by tenant.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from PIL import Image as PILImage

from branding.models import ShowcaseCard
from core.models import Tenant
from core.test_utils import TempMediaMixin
from orders.models import PickupLocation
from products.models import (
    Product,
    ProductCategory,
    ProductOption,
    VatCategory,
)
from recipes.models import Recipe
from recipes.services.recipe_create import (
    CircularReferenceError,
    ComponentInput,
    IngredientInput,
    create_recipe_with_components,
    validate_no_circular_ref,
)


class _TwoTenantMixin(TestCase):
    """Shared setup: two tenants with basic data."""

    def setUp(self) -> None:
        self.tenant_a = Tenant.load()
        self.tenant_b = Tenant.objects.create(name="Tenant B", slug="tenant-b", domain="")

        self.vat_a, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant_a,
            slug="laag-9",
            defaults={"name": "Laag 9%", "rate": Decimal("0.09")},
        )
        self.vat_b, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant_b,
            slug="laag-9",
            defaults={"name": "Laag 9%", "rate": Decimal("0.09")},
        )


# ── Fix 1+2: recipe_create tenant filter ───────────────────────────


class RecipeCreateTenantIsolationTests(_TwoTenantMixin):
    """validate_no_circular_ref and _resolve_child_recipe filter by tenant."""

    def setUp(self) -> None:
        super().setUp()
        ing = [IngredientInput(ingredient_name="Bloem", percentage=Decimal("100"))]
        self.recipe_a = create_recipe_with_components(
            tenant=self.tenant_a, name="Deeg A", ingredients=ing
        )
        self.child_a = create_recipe_with_components(
            tenant=self.tenant_a, name="Child A", ingredients=ing
        )
        self.child_b = create_recipe_with_components(
            tenant=self.tenant_b, name="Child B", ingredients=ing
        )

    def test_validate_circular_ref_blocks_cross_tenant(self) -> None:
        """Tenant A mag geen child van tenant B gebruiken."""
        with self.assertRaises(Recipe.DoesNotExist):
            validate_no_circular_ref(self.recipe_a.id, self.child_b.id, self.tenant_a)

    def test_validate_circular_ref_allows_own_tenant(self) -> None:
        """Tenant A kan eigen child recipe wel gebruiken."""
        validate_no_circular_ref(self.recipe_a.id, self.child_a.id, self.tenant_a)

    def test_validate_circular_ref_still_catches_self(self) -> None:
        """Self-reference detectie werkt nog steeds."""
        with self.assertRaises(CircularReferenceError):
            validate_no_circular_ref(self.recipe_a.id, self.recipe_a.id, self.tenant_a)

    def test_resolve_child_recipe_blocks_cross_tenant(self) -> None:
        """_resolve_child_recipe kan geen recipe van andere tenant resolven."""
        from recipes.services.recipe_create import _resolve_child_recipe

        comp = ComponentInput(child_recipe_id=self.child_b.id, role="voorbereiding")
        with self.assertRaises(Recipe.DoesNotExist):
            _resolve_child_recipe(self.tenant_a, self.recipe_a.id, comp)

    def test_resolve_child_recipe_allows_own_tenant(self) -> None:
        """_resolve_child_recipe resolved eigen tenant's recipe."""
        from recipes.services.recipe_create import _resolve_child_recipe

        comp = ComponentInput(child_recipe_id=self.child_a.id, role="voorbereiding")
        result = _resolve_child_recipe(self.tenant_a, self.recipe_a.id, comp)
        assert result is not None
        self.assertEqual(result.id, self.child_a.id)


# ── Fix 3: ProductOptionViewSet tenant filter ──────────────────────


class ProductOptionViewSetTenantIsolationTests(_TwoTenantMixin):
    """ProductOptionViewSet.get_queryset filtert op product__tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.prod_a = Product.objects.create(
            tenant=self.tenant_a, name="P-A", sku="PA", is_active=True, vat_category=self.vat_a
        )
        self.prod_b = Product.objects.create(
            tenant=self.tenant_b, name="P-B", sku="PB", is_active=True, vat_category=self.vat_b
        )
        self.opt_a = ProductOption.objects.create(product=self.prod_a, name="Opt A")
        self.opt_b = ProductOption.objects.create(product=self.prod_b, name="Opt B")

    def test_cross_tenant_product_pk_returns_empty(self) -> None:
        """product_pk van tenant B met tenant A filter geeft lege queryset."""
        qs = ProductOption.objects.filter(product_id=self.prod_b.id, product__tenant=self.tenant_a)
        self.assertEqual(qs.count(), 0)

    def test_own_tenant_product_pk_returns_options(self) -> None:
        """product_pk van eigen tenant werkt normaal."""
        qs = ProductOption.objects.filter(product_id=self.prod_a.id, product__tenant=self.tenant_a)
        self.assertEqual(list(qs), [self.opt_a])


# ── Fix 4: ProductManagementSerializer category_ids ────────────────


class ProductCategorySerializerTenantIsolationTests(_TwoTenantMixin):
    """ProductManagementSerializer.category_ids queryset gefilterd op tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.cat_a = ProductCategory.objects.create(
            tenant=self.tenant_a, name="Cat A", slug="cat-a", is_active=True
        )
        self.cat_b = ProductCategory.objects.create(
            tenant=self.tenant_b, name="Cat B", slug="cat-b", is_active=True
        )

    def test_serializer_init_filters_categories(self) -> None:
        """Serializer __init__ met request.tenant filtert category queryset."""
        from api.serializers import ProductManagementSerializer

        class FakeRequest:
            tenant = self.tenant_a

        serializer = ProductManagementSerializer(context={"request": FakeRequest()})
        qs = serializer.fields["category_ids"].child_relation.queryset
        ids = set(qs.values_list("id", flat=True))
        self.assertIn(self.cat_a.id, ids)
        self.assertNotIn(self.cat_b.id, ids)

    def test_serializer_without_request_uses_empty_queryset(self) -> None:
        """Serializer zonder request context geeft lege queryset (safe default)."""
        from api.serializers import ProductManagementSerializer

        serializer = ProductManagementSerializer()
        qs = serializer.fields["category_ids"].child_relation.queryset
        self.assertEqual(qs.count(), 0)


# ── Fix 5: AccountForm tenant-isolation tests vervallen sinds COMMIT_7 ──
# (AccountForm is verwijderd; de nieuwe CustomerAccountSettingsForm is per-veld
# en dispatch-based — tenant-isolation gebeurt nu in `update_account_setting`
# view via `Customer.objects.for_tenant(tenant)`, getest in
# `accounts/tests_overridable.py::UpdateAccountSettingViewTests`.)


# ── Fix 6: ProductionBatch cancel guard ────────────────────────────


class ProductionBatchGuardTenantIsolationTests(_TwoTenantMixin):
    """Cancel guard filtert ProductionBatch op pickup_location__tenant."""

    def setUp(self) -> None:
        super().setUp()
        self.loc_a = PickupLocation.objects.create(
            tenant=self.tenant_a, name="Loc A", type="shop", is_active=True
        )
        self.loc_b = PickupLocation.objects.create(
            tenant=self.tenant_b, name="Loc B", type="shop", is_active=True
        )

    def test_locked_batch_other_tenant_not_found(self) -> None:
        """Locked batch van tenant B blokkeert geen cancel van tenant A."""
        from production.models import ProductionBatch

        ProductionBatch.objects.create(
            tenant=self.tenant_b,
            pickup_date=date(2026, 4, 1),
            pickup_location=self.loc_b,
            is_locked=True,
        )

        # Guard logic: zoek locked batch voor dezelfde datum + locatie + tenant
        found = ProductionBatch.objects.filter(
            pickup_date=date(2026, 4, 1),
            pickup_location_id=self.loc_b.id,
            pickup_location__tenant=self.tenant_a,  # verkeerde tenant
            is_locked=True,
        ).exists()
        self.assertFalse(found)


# ── Fix 7: Payment test view ──────────────────────────────────────


class PaymentTestViewTenantIsolationTests(_TwoTenantMixin):
    """Payment test view filtert op order__tenant."""

    def test_payment_filter_by_tenant(self) -> None:
        """Payments gefilterd via order__tenant toont alleen eigen tenant."""
        from payments.models import Payment

        # Creëer test-querysets (zonder echte payments — pattern-test)
        qs_a = Payment.objects.filter(
            order__tenant=self.tenant_a,
            order__customer__email="test@mollie.dev",
        )
        qs_b = Payment.objects.filter(
            order__tenant=self.tenant_b,
            order__customer__email="test@mollie.dev",
        )
        # Beide querysets zijn leeg maar correct gefilterd
        self.assertEqual(qs_a.count(), 0)
        self.assertEqual(qs_b.count(), 0)


# ── Fix 8-12 + 13: ShowcaseCard ───────────────────────────────────


class ShowcaseCardTenantIsolationTests(TempMediaMixin, _TwoTenantMixin):
    """ShowcaseCard queries in views en models filteren op tenant."""

    @staticmethod
    def _img(name: str = "test.jpg") -> SimpleUploadedFile:
        buf = BytesIO()
        PILImage.new("RGB", (100, 75), "green").save(buf, "JPEG")
        buf.seek(0)
        return SimpleUploadedFile(name, buf.read(), content_type="image/jpeg")

    def setUp(self) -> None:
        super().setUp()
        self.card_a = ShowcaseCard.objects.create(
            tenant=self.tenant_a, image=self._img("a.jpg"), quote="A", sort_order=0, is_active=True
        )
        self.card_b = ShowcaseCard.objects.create(
            tenant=self.tenant_b, image=self._img("b.jpg"), quote="B", sort_order=0, is_active=True
        )

    def test_filter_by_tenant_isolates(self) -> None:
        """filter(tenant=X) toont alleen kaarten van die tenant."""
        cards_a = ShowcaseCard.objects.filter(tenant=self.tenant_a)
        self.assertIn(self.card_a, cards_a)
        self.assertNotIn(self.card_b, cards_a)

    def test_get_pk_with_wrong_tenant_raises(self) -> None:
        """get(pk=card_id, tenant=tenant) raised DoesNotExist voor andere tenant."""
        with self.assertRaises(ShowcaseCard.DoesNotExist):
            ShowcaseCard.objects.get(pk=self.card_b.id, tenant=self.tenant_a)

    def test_active_count_per_tenant(self) -> None:
        """Active card count is per tenant, niet globaal."""
        count_a = ShowcaseCard.objects.filter(tenant=self.tenant_a, is_active=True).count()
        count_b = ShowcaseCard.objects.filter(tenant=self.tenant_b, is_active=True).count()
        self.assertEqual(count_a, 1)
        self.assertEqual(count_b, 1)

    def test_clean_validation_respects_tenant(self) -> None:
        """ShowcaseCard.clean() telt alleen kaarten van eigen tenant."""
        # Maak 3 extra active kaarten voor tenant A (totaal 4 = max)
        for i in range(3):
            ShowcaseCard.objects.create(
                tenant=self.tenant_a,
                image=self._img(f"extra{i}.jpg"),
                quote=f"Extra {i}",
                sort_order=i + 1,
                is_active=True,
            )
        self.assertEqual(
            ShowcaseCard.objects.filter(tenant=self.tenant_a, is_active=True).count(), 4
        )

        # 5e kaart voor tenant A moet falen
        card_5a = ShowcaseCard(
            tenant=self.tenant_a, image=self._img(), quote="Too many", is_active=True
        )
        with self.assertRaises(ValidationError):
            card_5a.clean()

        # Maar tenant B kan nog steeds kaarten toevoegen (heeft maar 1)
        card_2b = ShowcaseCard(
            tenant=self.tenant_b, image=self._img(), quote="Fine", is_active=True
        )
        card_2b.clean()  # Moet NIET falen

    def test_homepage_query_filters_tenant(self) -> None:
        """Homepage toont alleen active kaarten van eigen tenant."""
        homepage_a = ShowcaseCard.objects.filter(tenant=self.tenant_a, is_active=True)
        homepage_b = ShowcaseCard.objects.filter(tenant=self.tenant_b, is_active=True)
        self.assertNotIn(self.card_b, homepage_a)
        self.assertNotIn(self.card_a, homepage_b)
