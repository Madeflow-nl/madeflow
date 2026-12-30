"""Backoffice API: lezen/schrijven van optieprijzen per prijscategorie (COMMIT_5).

Endpoint: products/manage/<product_pk>/options/<option_pk>/category-prices/.
GET levert de matrix (excl/incl + beschikbaarheid + B1-terugval-markering),
PUT slaat ProductOptionPrice-rijen op (excl als bron, incl nooit gepersisteerd).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import TestCase
from rest_framework.test import APIClient

from core.models import Tenant, TenantStaff
from products.models import (
    PriceCategory,
    Product,
    ProductOption,
    ProductOptionPrice,
    VatCategory,
)


class OptionCategoryPriceAPITest(TestCase):
    """Read-matrix + write via het geneste category-prices endpoint."""

    def setUp(self) -> None:
        self.api = APIClient()
        self.tenant = Tenant.objects.get(pk=1)
        self.user = User.objects.create_user(username="baker", password="pw")
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.api.force_authenticate(user=self.user)
        self.vat_low, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, slug="laag", defaults={"name": "Laag", "rate": Decimal("0.09")}
        )
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        self.zakelijk = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="zakelijk",
            name="Zakelijk",
            display_incl_vat=False,
            is_active=True,
        )
        self.product = Product.objects.create(
            name="Desembrood", sku="DB-1", tenant=self.tenant, vat_category=self.vat_low
        )
        self.option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0.25")
        )

    def _url(self, option_pk: int | None = None, product_pk: int | None = None) -> str:
        return (
            f"/api/products/manage/{product_pk or self.product.pk}"
            f"/options/{option_pk or self.option.pk}/category-prices/"
        )

    # ── Read ────────────────────────────────────────────────────────────
    def test_get_matrix_row_and_b1_fallback(self) -> None:
        """Categorie met rij toont rij-bedrag; categorie zonder rij toont B1-terugval."""
        ProductOptionPrice.objects.create(
            option=self.option, category=self.zakelijk, price_adjustment=Decimal("0.40")
        )
        resp = self.api.get(self._url())
        self.assertEqual(resp.status_code, 200)
        by_slug = {row["category_slug"]: row for row in resp.json()["categories"]}

        # Zakelijk: eigen rij 0.40 (excl), display excl.
        self.assertEqual(by_slug["zakelijk"]["price_excl"], "0.40")
        self.assertFalse(by_slug["zakelijk"]["is_derived"])
        self.assertFalse(by_slug["zakelijk"]["display_incl_vat"])

        # Retail: geen rij -> B1-terugval op option.price_adjustment (0.25), gemarkeerd.
        self.assertEqual(by_slug["retail"]["price_excl"], "0.25")
        self.assertTrue(by_slug["retail"]["is_derived"])
        # incl correct afgeleid: 0.25 * 1.09 = 0.2725 -> 0.27.
        self.assertEqual(by_slug["retail"]["price_incl"], "0.27")

    # ── Write ───────────────────────────────────────────────────────────
    def test_put_valid_saves_excl_rows(self) -> None:
        """PUT slaat ProductOptionPrice-rijen op (excl bron), incl niet gepersisteerd."""
        payload = {
            "rows": [
                {"category": self.zakelijk.pk, "price_excl": "0.40", "is_available": True},
                {"category": self.retail.pk, "price_excl": "0.00", "is_available": True},
            ]
        }
        resp = self.api.put(self._url(), payload, format="json")
        self.assertEqual(resp.status_code, 200)
        zakelijk_row = ProductOptionPrice.objects.get(option=self.option, category=self.zakelijk)
        self.assertEqual(zakelijk_row.price_adjustment, Decimal("0.40"))
        self.assertTrue(zakelijk_row.is_available)
        # Geen incl-kolom op het model: opslag is uitsluitend excl.
        self.assertEqual(ProductOptionPrice.objects.filter(option=self.option).count(), 2)

    def test_put_is_idempotent_updates_existing_row(self) -> None:
        """Tweede PUT werkt de bestaande rij bij i.p.v. te dupliceren."""
        ProductOptionPrice.objects.create(
            option=self.option, category=self.zakelijk, price_adjustment=Decimal("0.40")
        )
        payload = {"rows": [{"category": self.zakelijk.pk, "price_excl": "0.55"}]}
        resp = self.api.put(self._url(), payload, format="json")
        self.assertEqual(resp.status_code, 200)
        rows = ProductOptionPrice.objects.filter(option=self.option, category=self.zakelijk)
        self.assertEqual(rows.count(), 1)
        row = rows.first()
        assert row is not None
        self.assertEqual(row.price_adjustment, Decimal("0.55"))

    def test_put_invalid_decimal_rejected(self) -> None:
        """price_excl='abc' -> 400 met veldnaam, niets opgeslagen."""
        payload = {"rows": [{"category": self.zakelijk.pk, "price_excl": "abc"}]}
        resp = self.api.put(self._url(), payload, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("price_excl", str(resp.json()))
        self.assertEqual(ProductOptionPrice.objects.filter(option=self.option).count(), 0)

    def test_put_foreign_tenant_category_rejected(self) -> None:
        """Categorie van een andere tenant -> 400, niets opgeslagen."""
        other_tenant = Tenant.objects.create(name="Other", slug="other-t")
        other_cat = PriceCategory.objects.create(tenant=other_tenant, slug="retail", name="Retail")
        payload = {"rows": [{"category": other_cat.pk, "price_excl": "0.40"}]}
        resp = self.api.put(self._url(), payload, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(ProductOptionPrice.objects.filter(option=self.option).count(), 0)

    # ── Tenant-isolatie + auth ──────────────────────────────────────────
    def test_other_tenant_option_not_reachable(self) -> None:
        """Optie van een andere tenant is niet bereikbaar (404)."""
        other_tenant = Tenant.objects.create(name="Other", slug="other-t2")
        other_product = Product.objects.create(
            name="Vreemd", sku="VR-1", tenant=other_tenant, vat_category=self.vat_low
        )
        other_option = ProductOption.objects.create(
            product=other_product, name="X", price_adjustment=Decimal("0")
        )
        resp = self.api.get(self._url(option_pk=other_option.pk, product_pk=other_product.pk))
        self.assertEqual(resp.status_code, 404)

    def test_unauthenticated_rejected(self) -> None:
        """Zonder login -> 401/403."""
        anon = APIClient()
        resp = anon.get(self._url())
        self.assertIn(resp.status_code, (401, 403))


class OptionCategoryPriceWriteSerializerTest(TestCase):
    """Dedicated serializer-construct tests (CLAUDE.md: valid + invalid)."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(pk=1)
        self.retail, _ = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        self.product = Product.objects.create(name="Brood", sku="BR-1", tenant=self.tenant)
        self.option = ProductOption.objects.create(
            product=self.product, name="Gesneden", price_adjustment=Decimal("0")
        )

    def _ctx(self) -> dict[str, Any]:
        class _Req:
            tenant = self.tenant

        return {"request": _Req(), "option": self.option}

    def test_valid_coerces_category_and_decimal(self) -> None:
        """Geldige data: is_valid True, category -> object, price_excl -> Decimal."""
        from api.serializers.product_option_price import OptionCategoryPriceWriteSerializer

        serializer = OptionCategoryPriceWriteSerializer(
            data={"rows": [{"category": self.retail.pk, "price_excl": "0.40"}]},
            context=self._ctx(),
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)
        row = serializer.validated_data["rows"][0]
        self.assertEqual(row["category"], self.retail)
        self.assertEqual(row["price_excl"], Decimal("0.40"))
        self.assertTrue(row["is_available"])  # default

    def test_invalid_unknown_category(self) -> None:
        """Onbestaande categorie-pk: is_valid False."""
        from api.serializers.product_option_price import OptionCategoryPriceWriteSerializer

        serializer = OptionCategoryPriceWriteSerializer(
            data={"rows": [{"category": 999999, "price_excl": "0.40"}]},
            context=self._ctx(),
        )
        self.assertFalse(serializer.is_valid())
