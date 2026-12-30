"""Tests voor de variant write-laag (COMMIT_4).

Dekt: serializer-validatie van de variant-velden (parent tenant-guard,
gewicht/volgorde via veld-niveau), de schrijf via de bestaande product-mgmt
API (gewicht + display_order + prijs-per-categorie met dual-payload), en de
fail-closed service-guard die de buitendeur omzeilt.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from api.serializers import ProductManagementSerializer
from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from products.models import PriceCategory, Product, ProductPrice
from products.services.pricing_write import set_product_price


class VariantSerializerValidationTests(ProductAPITestBase):
    """Dedicated serializer-tests voor de nieuwe variant-velden/validators."""

    def setUp(self) -> None:
        super().setUp()
        self.parent = Product.objects.create(
            name="Hoofdproduct", tenant=self.tenant, vat_category=self.vat_laag
        )

    def _ctx(self) -> dict[str, object]:
        return {"request": SimpleNamespace(tenant=self.tenant)}

    def test_valid_variant_fields(self) -> None:
        serializer = ProductManagementSerializer(
            data={
                "name": "Variant 400g",
                "parent": self.parent.pk,
                "variant_name": "400g",
                "weight_grams": 400,
                "display_order": 2,
            },
            context=self._ctx(),
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        self.assertEqual(serializer.validated_data["display_order"], 2)
        self.assertEqual(serializer.validated_data["weight_grams"], 400)
        self.assertEqual(serializer.validated_data["parent"], self.parent)

    def test_parent_other_tenant_rejected(self) -> None:
        """validate_parent: parent van een andere tenant -> invalid (tenant-guard)."""
        other = Tenant.objects.create(name="Andere", slug="x-variant", domain="x-variant.test")
        foreign = Product.objects.create(name="Vreemd", tenant=other, vat_category=self.vat_laag)
        serializer = ProductManagementSerializer(
            data={"name": "V", "parent": foreign.pk}, context=self._ctx()
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("parent", serializer.errors)

    def test_negative_weight_rejected(self) -> None:
        """weight_grams is PositiveIntegerField -> negatief geeft 400 op veld-niveau."""
        serializer = ProductManagementSerializer(
            data={"name": "V", "weight_grams": -5}, context=self._ctx()
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("weight_grams", serializer.errors)

    def test_non_numeric_weight_rejected(self) -> None:
        serializer = ProductManagementSerializer(
            data={"name": "V", "weight_grams": "abc"}, context=self._ctx()
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("weight_grams", serializer.errors)

    def test_negative_display_order_rejected(self) -> None:
        serializer = ProductManagementSerializer(
            data={"name": "V", "display_order": -1}, context=self._ctx()
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("display_order", serializer.errors)


class VariantWriteAPITests(ProductAPITestBase):
    """Schrijf van een variant via de bestaande product-mgmt API."""

    def setUp(self) -> None:
        super().setUp()
        self.parent = Product.objects.create(
            name="Hele taart", tenant=self.tenant, vat_category=self.vat_laag
        )
        self.derived = PriceCategory.objects.create(
            tenant=self.tenant,
            name="Horeca",
            slug="horeca",
            source_category=self.retail_cat,
            discount_percentage=Decimal("10.00"),
        )

    def test_create_variant_with_weight_and_order(self) -> None:
        resp = self.api.post(
            _url(),
            {
                "name": "Halve taart",
                "parent": self.parent.pk,
                "variant_name": "halve",
                "weight_grams": 250,
                "display_order": 3,
                "vat_category": self.vat_laag.pk,
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.content)
        variant = Product.objects.get(pk=resp.json()["id"])
        self.assertEqual(variant.parent_id, self.parent.pk)
        self.assertEqual(variant.weight_grams, 250)
        self.assertEqual(variant.display_order, 3)

    def test_create_variant_parent_other_tenant_rejected(self) -> None:
        other = Tenant.objects.create(name="Andere", slug="y-variant", domain="y-variant.test")
        foreign = Product.objects.create(name="Vreemd", tenant=other, vat_category=self.vat_laag)
        resp = self.api.post(
            _url(),
            {"name": "Halve", "parent": foreign.pk},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("parent", resp.json())

    def test_variant_price_dual_payload_incl_wins_and_cascades(self) -> None:
        """price_incl wint op B2C-categorie; de variant-basis cascadet naar horeca."""
        variant = Product.objects.create(
            name="Halve taart",
            tenant=self.tenant,
            vat_category=self.vat_laag,
            parent=self.parent,
        )
        resp = self.api.patch(
            _url(variant.pk),
            {"category": self.retail_cat.pk, "price": "9.99", "price_incl": "2.00"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        # retail is display_incl_vat=True -> price_incl wint: incl_to_excl(2.00, 0.09)
        retail_pp = ProductPrice.objects.get(product=variant, category=self.retail_cat)
        self.assertEqual(retail_pp.price, Decimal("1.834862"))
        # Cascade (COMMIT_2 write-deur): horeca = variant-basis * 0.9, op 6 decimalen
        # (derived_price, ADR-0006): 1,834862 * 0,90 = 1,6513758 -> 1,651376.
        horeca_pp = ProductPrice.objects.get(product=variant, category=self.derived)
        self.assertEqual(horeca_pp.price, Decimal("1.651376"))
        self.assertFalse(horeca_pp.is_manually_set)

    def test_variant_inherit_payload_removes_own_price(self) -> None:
        """prices-entry met inherit:true verwijdert de eigen variant-prijs (terug naar erven)."""
        variant = Product.objects.create(
            name="Halve taart",
            tenant=self.tenant,
            vat_category=self.vat_laag,
            parent=self.parent,
        )
        ProductPrice.objects.create(
            product=variant, category=self.retail_cat, price=Decimal("6.000000")
        )
        resp = self.api.patch(
            _url(variant.pk),
            {"prices": [{"category": self.retail_cat.pk, "inherit": True}]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(
            ProductPrice.objects.filter(product=variant, category=self.retail_cat).exists()
        )


class VariantServiceFailClosedTests(ProductAPITestBase):
    """Fail-closed service-guard: buitendeur omzeild, service weigert alsnog."""

    def test_set_product_price_without_price_raises(self) -> None:
        variant = Product.objects.create(
            name="Halve",
            tenant=self.tenant,
            vat_category=self.vat_laag,
            parent=Product.objects.create(
                name="Heel", tenant=self.tenant, vat_category=self.vat_laag
            ),
        )
        with self.assertRaises(ValueError):
            set_product_price(variant, self.retail_cat)
