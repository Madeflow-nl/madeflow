"""Gedeelde bulk-leeskern voor vertaalde inhoud (COMMIT_41)."""

from __future__ import annotations

from core.models import Tenant
from core.services.translated_content import (
    ResolvedText,
    resolve_translations,
    toon_op_instantie,
)
from core.test_base import TwoTenantTestCase
from core.translation_content import object_source_hash
from products.models import Product, ProductTranslation


class ResolveTranslationsTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Desem", description="Desem."
        )
        self.other = Product.objects.create(
            tenant=self.other_tenant, name="Spelt", description="Spelt."
        )
        ProductTranslation.objects.create(
            tenant=self.tenant,
            product=self.product,
            field="description",
            language="de",
            text="Sauerteig",
            source_hash=object_source_hash(self.product, "product", "description"),
            translation_version=1,
        )
        ProductTranslation.objects.create(
            tenant=self.other_tenant,
            product=self.other,
            field="description",
            language="de",
            text="Dinkel",
            source_hash=object_source_hash(self.other, "product", "description"),
            translation_version=1,
        )

    def resolve(
        self, tenant: Tenant, sources: list[Product], language: str = "de"
    ) -> dict[tuple[int, str], ResolvedText]:
        return resolve_translations(
            tenant=tenant,
            language=language,
            kind="product",
            sources=sources,
            translation_model=ProductTranslation,
            relation="product",
        )

    def test_stale_translation_is_never_shown(self) -> None:
        self.assertEqual(
            self.resolve(self.tenant, [self.product])[(self.product.pk, "description")].text,
            "Sauerteig",
        )
        self.product.description = "Desem met noten"
        self.assertEqual(
            self.resolve(self.tenant, [self.product])[(self.product.pk, "description")],
            ResolvedText("Desem met noten", "nl", None, True),
        )

    def test_tenants_are_kept_apart(self) -> None:
        # Een bron van een andere tenant krijgt nooit diens vertaling via deze tenant.
        texts = self.resolve(self.tenant, [self.other])
        self.assertEqual(
            texts[(self.other.pk, "description")], ResolvedText("Spelt.", "nl", None, True)
        )
        self.assertEqual(
            self.resolve(self.other_tenant, [self.other])[(self.other.pk, "description")].text,
            "Dinkel",
        )

    def test_overlay_sets_valid_text_marks_fallback_and_refuses_save(self) -> None:
        texts = self.resolve(self.tenant, [self.product])
        toon_op_instantie(texts, "product", self.product)
        self.assertEqual(self.product.description, "Sauerteig")
        self.assertEqual(self.product.nl_terugval, frozenset())  # type: ignore[attr-defined]
        with self.assertRaises(ValueError):
            self.product.save()
        stale = Product.objects.get(pk=self.product.pk)
        stale.description = "Desem met noten."
        toon_op_instantie(self.resolve(self.tenant, [stale]), "product", stale)
        self.assertEqual(stale.description, "Desem met noten.")
        self.assertIn("description", stale.nl_terugval)  # type: ignore[attr-defined]
        skipped = Product.objects.get(pk=self.product.pk)
        toon_op_instantie(texts, "product", skipped, overslaan=("description",))
        self.assertEqual(skipped.description, "Desem.")
