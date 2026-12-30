"""Vertalingen van gedeelde keuzes (PLAN_KEUZELIJSTEN COMMIT_12, ADR-0025)."""

from __future__ import annotations

from core.services.translation_import import TranslationImportError
from products.models import (
    Keuzelijst,
    Product,
    ProductKeuzelijst,
    ProductOption,
    ProductOptionTranslation,
)
from products.services.translated_content import product_texts
from products.tests_services_translation_import import ProductTranslationImportTests


class GedeeldeKeuzeVertalingTests(ProductTranslationImportTests):
    """Hergebruikt de importfixture; de keuze zit nu in een gedeelde lijst zonder product."""

    def setUp(self) -> None:
        super().setUp()
        lijst = Keuzelijst.objects.create(tenant=self.tenant, naam="Snijden")
        ProductKeuzelijst.objects.create(tenant=self.tenant, product=self.product, lijst=lijst)
        self.option = ProductOption.objects.create(lijst=lijst, name="Gesneden dun")

    def test_import_van_gedeelde_keuze(self) -> None:
        result = self.run_import([self.item(self.option, "option", "name", "Thin")])
        self.assertEqual(result.created, 1)
        vertaling = ProductOptionTranslation.objects.get()
        self.assertEqual((vertaling.tenant_id, vertaling.text), (self.tenant.pk, "Thin"))

    def test_keuze_van_andere_zaak_niet_te_importeren(self) -> None:
        vreemd = ProductOption.objects.create(
            lijst=Keuzelijst.objects.create(tenant=self.other_tenant, naam="X"), name="Y"
        )
        with self.assertRaisesMessage(TranslationImportError, "unknown_object"):
            self.run_import([self.item(vreemd, "option", "name", "Z")], dry_run=True)

    def test_teksten_van_gedeelde_keuze(self) -> None:
        self.run_import([self.item(self.option, "option", "name", "Thin")])
        teksten = product_texts(tenant=self.tenant, language="en", options=[self.option])
        self.assertEqual(teksten.options[(self.option.pk, "name")].text, "Thin")

    def test_niet_gekoppelde_product_telt_niet(self) -> None:
        Product.objects.create(tenant=self.tenant, name="Los")
        self.assertTrue(ProductOption.objects.filter(lijst__koppelingen__product=self.product))
