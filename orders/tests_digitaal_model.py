"""Modeltests voor digitale producten: vlag, pdf-pad en de recept-mail-tabel."""

from __future__ import annotations

import re
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, ReceptMail, ReceptMailSoort
from products.models import Product
from products.models.product import download_upload_path


class DigitaalProductModelTests(MadeFlowTestCase):
    def test_nieuw_product_is_niet_digitaal(self) -> None:
        product = Product.objects.create(name="Brood", tenant=self.tenant)
        self.assertFalse(product.is_digitaal)
        self.assertFalse(product.download_bestand)

    def test_pdf_pad_is_onraadbaar_en_onder_de_tenant(self) -> None:
        product = Product(name="Speltbrood, recept", tenant=self.tenant)
        pad = download_upload_path(product, "speltbrood recept.pdf")
        self.assertTrue(pad.startswith(f"tenants/{self.tenant.pk}/products/downloads/"))
        # De originele naam lekt niet; volle 32-hex UUID (zelfde norm als facturen).
        self.assertNotIn("speltbrood", pad)
        self.assertRegex(pad, r"/download-[0-9a-f]{32}\.pdf$")

    def test_twee_uploads_krijgen_een_ander_pad(self) -> None:
        product = Product(name="Recept", tenant=self.tenant)
        self.assertNotEqual(
            download_upload_path(product, "a.pdf"), download_upload_path(product, "a.pdf")
        )


class ReceptMailModelTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(name="Recept", tenant=self.tenant, is_digitaal=True)
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            fulfilment_type="digital",
            order_date=timezone.now(),
            total=Decimal("0.00"),
            total_tax=Decimal("0.00"),
        )
        self.line = OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("0.00"),
            total_price=Decimal("0.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.0900"),
        )

    def test_fulfilment_digital_is_een_geldige_keuze(self) -> None:
        self.order.full_clean(exclude=["customer"])
        self.assertIn("digital", dict(Order.FULFILMENT_CHOICES))

    def _mail(self, soort: str) -> ReceptMail:
        return ReceptMail.objects.create(
            tenant=self.tenant, order_line=self.line, email="klant@example.com", soort=soort
        )

    def test_bij_de_bestelling_maar_een_mail_per_regel(self) -> None:
        self._mail(ReceptMailSoort.BESTELLING)
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._mail(ReceptMailSoort.BESTELLING)

    def test_mail_opnieuw_mag_vaker(self) -> None:
        self._mail(ReceptMailSoort.BESTELLING)
        self._mail(ReceptMailSoort.OPNIEUW)
        self._mail(ReceptMailSoort.OPNIEUW)
        self.assertEqual(ReceptMail.objects.for_tenant(self.tenant).count(), 3)

    def test_str_noemt_geen_inhoud_van_de_pdf(self) -> None:
        tekst = str(self._mail(ReceptMailSoort.BESTELLING))
        self.assertTrue(re.match(r"Recept-mail bestelling regel \d+ naar ", tekst))
