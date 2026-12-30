"""Tests voor het Product.save() allergeen-vangnet (fail-closed).

Bewijst het twee-lagen-principe: save() normaliseert (vangnet voor callers
die de buitendeur overslaan), terwijl de serializer ongeldige codes nog
steeds luid met een 400 afkeurt.
"""

from __future__ import annotations

from types import SimpleNamespace

from api.serializers.product_mgmt import ProductManagementSerializer
from core.test_base import MadeFlowTestCase
from products.models import Product


class ProductSaveAllergenNetTests(MadeFlowTestCase):
    """Product.save() mapt/dropt allergenen via de gedeelde helper."""

    def test_dutch_term_and_non_allergen_normalized(self) -> None:
        p = Product.objects.create(
            tenant=self.tenant,
            name="Springrol",
            allergens=["tarwe", "kaneel"],
        )
        p.refresh_from_db()
        self.assertEqual(p.allergens, ["gluten"])

    def test_valid_codes_unchanged(self) -> None:
        p = Product.objects.create(
            tenant=self.tenant,
            name="Volkoren",
            allergens=["gluten", "milk"],
        )
        p.refresh_from_db()
        self.assertEqual(p.allergens, ["gluten", "milk"])

    def test_idempotent_on_resave(self) -> None:
        p = Product.objects.create(
            tenant=self.tenant,
            name="Springrol",
            allergens=["tarwe"],
        )
        p.save()
        p.refresh_from_db()
        self.assertEqual(p.allergens, ["gluten"])

    def test_empty_allergens_stays_empty(self) -> None:
        p = Product.objects.create(tenant=self.tenant, name="Water", allergens=[])
        p.refresh_from_db()
        self.assertEqual(p.allergens, [])

    def test_saved_product_is_serializer_valid(self) -> None:
        # Simuleert het import-pad (dat obj.save() aanroept): een product
        # dat met een foute term binnenkomt, is na opslag schoon EN weer
        # bewerkbaar via de backoffice-serializer.
        p = Product.objects.create(
            tenant=self.tenant,
            name="Springrol",
            vat_category=self.vat_laag,
            allergens=["tarwe"],
        )
        p.refresh_from_db()
        self.assertEqual(p.allergens, ["gluten"])
        serializer = ProductManagementSerializer(
            instance=p,
            data={"name": p.name, "vat_category": self.vat_laag.pk, "allergens": p.allergens},
            partial=True,
            context={"request": SimpleNamespace(tenant=self.tenant)},
        )
        self.assertTrue(serializer.is_valid(), serializer.errors)

    def test_serializer_still_rejects_invalid_codes(self) -> None:
        # Buitendeur blijft luid: de save-vangnet poetst de API-fout NIET weg.
        p = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            vat_category=self.vat_laag,
        )
        serializer = ProductManagementSerializer(
            instance=p,
            data={"name": "Brood", "vat_category": self.vat_laag.pk, "allergens": ["tarwe"]},
            partial=True,
        )
        self.assertFalse(serializer.is_valid())
        self.assertIn("allergens", serializer.errors)
