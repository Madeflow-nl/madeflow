"""Golden example tests for invoice PDF."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone

from branding.models import BrandKit
from branding.services import derive_palette
from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import InvoiceCounter, Order, OrderLine
from payments.models import Payment
from products.models import Product, VatCategory

# Het factuurtotaal van de fixture (regels plus verzendkosten). Een betaling van minder is
# deels betaald, en dan staat de factuur open met betaalinstructie (factuur_saldo).
GOLDEN_FACTUURTOTAAL = Decimal("125.47")


class InvoiceGoldenFixtureMixin:
    """Shared fixture setup for golden tests."""

    def _setup_golden_fixtures(self) -> None:
        """Maak golden sample fixtures aan."""
        cache.clear()

        self.user = User.objects.create_user(username="golden", password="test", is_staff=True)

        # Tenant
        self.tenant = Tenant.load()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.tenant.name = "Koekenhuis"
        self.tenant.slug = "koekenhuis"
        self.tenant.company_address = "Bakkerstraat 12"
        self.tenant.company_postcode = "8423 AB"
        self.tenant.company_city = "Voorbeelddorp"
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL001234567B01"
        self.tenant.iban = "NL00 INGB 0001 2345 67"
        self.tenant.invoice_prefix = "F"
        self.tenant.save()

        self.brandkit = BrandKit.load(self.tenant)
        self.brandkit.invoice_payment_terms_days = 14
        self.brandkit.save()

        # Counter seed -> 42
        InvoiceCounter.objects.all().delete()
        InvoiceCounter.objects.create(tenant=self.tenant, year=2026, last_number=41)

        # BTW
        self.vat9, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, name="Voedsel", defaults={"rate": Decimal("0.09")}
        )
        self.vat21, _ = VatCategory.objects.get_or_create(
            tenant=self.tenant, name="Overig", defaults={"rate": Decimal("0.21")}
        )

        # PriceCategory (nodig voor Customer.save)
        from products.models import PriceCategory

        PriceCategory.objects.get_or_create(
            tenant=self.tenant, slug="retail", defaults={"name": "Retail"}
        )

        # Klant + order (betaald)
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan de Bakker", email="jan@koekjesfabriek.example"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("113.30"),
            billing_name="Jan de Bakker",
            billing_company="De Koekjesfabriek B.V.",
            billing_email="jan@koekjesfabriek.example",
            billing_address_1="Industrieweg 45",
            billing_postcode="8401 BK",
            billing_city="Gorredijk",
            payment_method="mollie",
        )

        # 7 producten + verzendkosten
        self._create_order_lines(self.order)

        # Payment
        Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_Abc123XyZ",
            amount=GOLDEN_FACTUURTOTAAL,
            status="paid",
            method="ideal",
            paid_at="2026-02-09T14:30:00Z",
        )

    def _download(self, order: Order) -> Any:
        """Maak de factuur aan als die er nog niet is en download de pdf.

        De downloadview leest alleen; aanmaken is een aparte, bewuste stap.
        """
        from orders.services.invoice_service import create_invoice_for_order

        order.refresh_from_db()
        if order.invoice is None:
            create_invoice_for_order(order, tenant=self.tenant)
        return self.client.get(f"/orders/{order.id}/invoice/")  # type: ignore[attr-defined]

    def _setup_unpaid_order(self) -> None:
        """Maak een onbetaalde order aan (op rekening, geen Payment)."""
        self.order_unpaid = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("113.30"),
            billing_name="Jan de Bakker",
            billing_company="De Koekjesfabriek B.V.",
            billing_email="jan@koekjesfabriek.example",
            billing_address_1="Industrieweg 45",
            billing_postcode="8401 BK",
            billing_city="Gorredijk",
            payment_method="on_account",
        )
        self._create_order_lines(self.order_unpaid)

    def _create_order_lines(self, order: Order) -> None:
        """Maak 7 productregels + verzendkosten aan."""
        lines = [
            ("Speltbrood met zaden (heel)", 3, "6.50", self.vat9),
            ("Croissant classique", 6, "2.75", self.vat9),
            ("Boerenrogge (half)", 2, "4.25", self.vat9),
            ("Kaneel-rozijnenbrood", 1, "5.95", self.vat9),
            ("Sourdough crackers (zak 200g)", 4, "3.50", self.vat9),
            ("Ambachtelijke granola (pot 500g)", 2, "8.95", self.vat9),
            ("Cadeaubon Koekenhuis", 1, "25.00", self.vat21),
        ]
        for name, qty, price_str, vat_cat in lines:
            product, _ = Product.objects.get_or_create(
                tenant=self.tenant,
                name=name,
                defaults={"is_active": True, "vat_category": vat_cat},
            )
            unit_price = Decimal(price_str)
            total = unit_price * qty
            tax = total - (total / (1 + vat_cat.rate))
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=qty,
                unit_price=unit_price,
                total_price=total,
                total_tax=tax.quantize(Decimal("0.01")),
                tax_rate=vat_cat.rate,
            )

        # Verzendkosten
        shipping_product, _ = Product.objects.get_or_create(
            tenant=self.tenant,
            name="Verzendkosten",
            defaults={
                "is_active": True,
                "vat_category": self.vat21,
                "is_shipping_fee": True,
            },
        )
        shipping_total = Decimal("5.95")
        shipping_tax = shipping_total - (shipping_total / Decimal("1.21"))
        OrderLine.objects.create(
            order=order,
            product=shipping_product,
            quantity=1,
            unit_price=shipping_total,
            total_price=shipping_total,
            total_tax=shipping_tax.quantize(Decimal("0.01")),
            tax_rate=Decimal("0.21"),
        )


class InvoiceGoldenTests(InvoiceGoldenFixtureMixin, TestCase):
    """Golden example tests: bewijst dat factuur-PDF correct rendert."""

    def setUp(self) -> None:
        self._setup_golden_fixtures()
        self.client.force_login(self.user)

    def test_pdf_generates(self) -> None:
        """PDF is >1KB en begint met %PDF."""
        resp = self._download(self.order)
        self.assertEqual(resp.status_code, 200)
        self.assertGreater(len(resp.content), 1000)
        self.assertTrue(resp.content[:5] == b"%PDF-")

    def test_invoice_number_is_f_2026_0042(self) -> None:
        """Factuurnummer matcht golden sample."""
        resp = self._download(self.order)
        self.assertIn("F-2026-0042", resp["Content-Disposition"])

    def test_content_disposition_inline(self) -> None:
        resp = self._download(self.order)
        self.assertIn("inline", resp["Content-Disposition"])
        self.assertIn("factuur-F-2026-0042.pdf", resp["Content-Disposition"])

    def test_reuses_invoice_on_second_call(self) -> None:
        """Tweede download maakt geen nieuwe invoice."""
        self._download(self.order)
        self.order.refresh_from_db()
        first_id = self.order.invoice_id

        self._download(self.order)
        self.order.refresh_from_db()
        self.assertEqual(self.order.invoice_id, first_id)


class InvoiceGoldenUnpaidTests(InvoiceGoldenFixtureMixin, TestCase):
    """Golden tests voor onbetaalde facturen (op rekening)."""

    def setUp(self) -> None:
        self._setup_golden_fixtures()
        self._setup_unpaid_order()
        self.client.force_login(self.user)

    def test_unpaid_pdf_generates(self) -> None:
        """Onbetaalde factuur-PDF is >1KB en begint met %PDF."""
        resp = self._download(self.order_unpaid)
        self.assertEqual(resp.status_code, 200)
        self.assertGreater(len(resp.content), 1000)
        self.assertTrue(resp.content[:5] == b"%PDF-")

    def test_unpaid_invoice_context_has_payment_instruction_fields(self) -> None:
        """Onbetaalde factuur context bevat betaalinstructie velden."""
        from orders.invoice_context import build_invoice_context
        from orders.services.invoice_service import create_invoice_for_order

        invoice = create_invoice_for_order(self.order_unpaid, tenant=self.tenant)
        context = build_invoice_context(invoice)

        self.assertEqual(context["payment_terms_days"], 14)
        self.assertEqual(context["bank_account_display"], "Koekenhuis")
        self.assertNotEqual(context["payment_status_display"], "Betaald")

    def test_unpaid_with_bank_account_name(self) -> None:
        """bank_account_name overschrijft company_name in display."""
        self.tenant.bank_account_name = "Bakkerij Koekenhuis B.V."
        self.tenant.save()

        from orders.invoice_context import build_invoice_context
        from orders.services.invoice_service import create_invoice_for_order

        invoice = create_invoice_for_order(self.order_unpaid, tenant=self.tenant)
        context = build_invoice_context(invoice)

        self.assertEqual(context["bank_account_display"], "Bakkerij Koekenhuis B.V.")

    def test_unpaid_pdf_larger_than_paid(self) -> None:
        """Onbetaalde factuur bevat extra betaalinstructie, dus meer bytes."""
        resp_paid = self._download(self.order)
        resp_unpaid = self._download(self.order_unpaid)
        # Onbetaalde PDF heeft betaalinstructie tekst, dus groter
        self.assertGreater(len(resp_unpaid.content), len(resp_paid.content))


class InvoiceUnpaidGoldenTests(InvoiceGoldenFixtureMixin, TestCase):
    """Golden tests: onbetaalde factuur (op rekening, open, geen Mollie)."""

    def setUp(self) -> None:
        self._setup_golden_fixtures()
        # Overschrijf payment naar open/on_account
        Payment.objects.all().delete()
        self.order.payment_method = "on_account"
        self.order.save(update_fields=["payment_method"])
        self.client.force_login(self.user)

    def test_pdf_generates(self) -> None:
        """Onbetaalde PDF is >1KB en begint met %PDF."""
        resp = self._download(self.order)
        self.assertEqual(resp.status_code, 200)
        self.assertGreater(len(resp.content), 1000)
        self.assertTrue(resp.content[:5] == b"%PDF-")

    def test_payment_instruction_present(self) -> None:
        """Onbetaalde PDF is groter dan betaalde variant door instructietekst."""
        # Genereer onbetaalde PDF
        resp_unpaid = self._download(self.order)

        # Maak betaalde variant: voeg Payment toe, zet method terug
        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        Payment.objects.create(
            order=self.order,
            mollie_payment_id="tr_Abc123XyZ",
            amount=GOLDEN_FACTUURTOTAAL,
            status="paid",
            method="ideal",
            paid_at="2026-02-09T14:30:00Z",
        )
        # Nieuwe order nodig want invoice is al aangemaakt voor self.order
        order_paid = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("113.30"),
            billing_name="Jan de Bakker",
            billing_company="De Koekjesfabriek B.V.",
            billing_email="jan@koekjesfabriek.example",
            billing_address_1="Industrieweg 45",
            billing_postcode="8401 BK",
            billing_city="Gorredijk",
            payment_method="mollie",
        )
        self._create_order_lines(order_paid)
        Payment.objects.create(
            order=order_paid,
            mollie_payment_id="tr_PaidCompare",
            amount=GOLDEN_FACTUURTOTAAL,
            status="paid",
            method="ideal",
            paid_at="2026-02-09T14:30:00Z",
        )
        resp_paid = self._download(order_paid)

        self.assertGreater(len(resp_unpaid.content), len(resp_paid.content))

    def test_no_paid_at_in_filename(self) -> None:
        """Content-Disposition bevat factuurnummer maar niet 'betaald'."""
        resp = self._download(self.order)
        disposition = resp["Content-Disposition"]
        self.assertIn("factuur-F-2026-", disposition)
        self.assertNotIn("betaald", disposition.lower())


class InvoicePaletteTests(InvoiceGoldenFixtureMixin, TestCase):
    """Test dat factuur-PDF rendert met verschillende BrandKit paletten."""

    def setUp(self) -> None:
        self._setup_golden_fixtures()
        self.client.force_login(self.user)

    def _set_palette(self, accent_hex: str) -> None:
        """Stel BrandKit in met afgeleid palet."""
        palette = derive_palette(accent_hex)
        bk = BrandKit.load(self.tenant)
        bk.color_accent = accent_hex
        for key, val in palette.items():
            field = f"color_{key}"
            if hasattr(bk, field):
                setattr(bk, field, val)
        bk.save()

    def test_warm_palette(self) -> None:
        """Warm palet (goud/amber) genereert zonder errors."""
        self._set_palette("#c9a961")
        resp = self._download(self.order)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content[:5] == b"%PDF-")

    def test_neutral_palette(self) -> None:
        """Neutraal palet (grijs/taupe) genereert zonder errors."""
        self._set_palette("#8a8a8a")
        resp = self._download(self.order)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content[:5] == b"%PDF-")

    def test_cool_palette(self) -> None:
        """Koel palet (blauw) genereert zonder errors."""
        self._set_palette("#4a90d9")
        resp = self._download(self.order)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.content[:5] == b"%PDF-")
