"""De pdf van een digitaal product per taal (COMMIT_87)."""

from __future__ import annotations

from decimal import Decimal

from django.core.files.base import ContentFile
from django.utils import timezone

from api.tests.test_webshop_order_digitaal import PDF, _DigitaalBase
from core.models import Tenant
from customers.models import Customer
from notifications.email_queue._renderers_recept import render_recept_download
from orders.models import Order, OrderLine
from products.models import Product, ProductDownloadVariant
from products.services.download_language import kies_download, ontbrekende_downloads

PDF_FR = b"%PDF-1.4\n% recette\n%%EOF\n"


class DownloadLanguageTests(_DigitaalBase):
    def setUp(self) -> None:
        super().setUp()
        Product.objects.filter(pk=self.recept.pk).update(download_taal="nl")
        self.recept.refresh_from_db()
        self.variant = self.variant_voor(self.recept, "fr", PDF_FR)

    def variant_voor(self, product: Product, taal: str, inhoud: bytes) -> ProductDownloadVariant:
        variant = ProductDownloadVariant(tenant=product.tenant, product=product, language=taal)
        variant.bestand.save("v.pdf", ContentFile(inhoud), save=False)
        variant.save()
        return variant

    def regel(self, taal: str) -> OrderLine:
        klant = Customer.objects.create(
            tenant=self.tenant, name="Anne", email=f"a-{taal}@example.com"
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            status="completed",
            fulfilment_type="digital",
            order_date=timezone.now(),
            total=Decimal("0"),
            total_tax=Decimal("0"),
            language=taal,
        )
        return OrderLine.objects.create(
            order=order,
            product=self.recept,
            quantity=1,
            unit_price=Decimal("0"),
            total_price=Decimal("0"),
            total_tax=Decimal("0"),
            tax_rate=Decimal("0.09"),
        )

    def test_french_order_gets_the_french_pdf_with_its_real_language(self) -> None:
        regel = self.regel("fr")
        _o, html, _p, _v, bijlage = render_recept_download(
            self.tenant.pk, {"order_line_id": regel.pk}
        )
        self.assertEqual(bijlage[1], PDF_FR)
        self.assertIn(self.variant.bestand.url, html)
        self.assertIn('hreflang="fr"', html)

    def test_dutch_or_missing_variant_gets_the_main_pdf_and_its_language(self) -> None:
        for taal in ("nl", "de"):
            with self.subTest(taal=taal):
                _o, html, _p, _v, bijlage = render_recept_download(
                    self.tenant.pk, {"order_line_id": self.regel(taal).pk}
                )
                self.assertEqual(bijlage[1], PDF)
                self.assertIn('hreflang="nl"', html)
        Product.objects.filter(pk=self.recept.pk).update(download_taal="")
        self.recept.refresh_from_db()
        gekozen = kies_download(self.recept, "de")
        assert gekozen is not None
        self.assertEqual(gekozen.taal, "")  # oude upload: onbekend, niet geraden

    def test_other_tenant_variant_is_refused_and_never_chosen(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-download")
        with self.assertRaises(ValueError):
            ProductDownloadVariant(tenant=ander, product=self.recept, language="de").save()
        vreemd = self._recept("Vreemd recept", tenant=ander)
        self.variant_voor(vreemd, "de", PDF_FR)
        gekozen = kies_download(self.recept, "de")
        assert gekozen is not None
        self.assertEqual(gekozen.bestand.name, self.recept.download_bestand.name)
        with self.assertRaises(ValueError):
            kies_download(self.recept, "es")

    def test_missing_essential_variant_blocks_task_readiness(self) -> None:
        self.assertEqual(ontbrekende_downloads(self.tenant, "fr"), [])
        self.assertEqual(ontbrekende_downloads(self.tenant, "de"), [self.recept.pk])
        self.assertEqual(ontbrekende_downloads(self.tenant, "nl"), [])
        Product.objects.filter(pk=self.recept.pk).update(download_taal="")
        # Een hoofd-pdf van onbekende taal telt nooit als bewijs.
        self.assertEqual(ontbrekende_downloads(self.tenant, "nl"), [self.recept.pk])
        self.assertEqual(ontbrekende_downloads(self.tenant, "fr"), [])
