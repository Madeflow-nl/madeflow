"""Generate deterministic golden invoice PDFs from test fixtures."""

from __future__ import annotations

import hashlib
from argparse import ArgumentParser
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.contrib.auth.models import User
from django.core.management.base import BaseCommand
from django.test import Client
from django.utils import timezone

from branding.models import BrandKit
from core.models import Tenant
from customers.models import Customer
from orders.models import InvoiceCounter, Order, OrderLine
from payments.models import Payment
from products.models import Product, VatCategory


class Command(BaseCommand):
    help = (
        "Generate deterministic golden invoice PDFs (betaald + onbetaald) for visual verification."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument(
            "--out",
            default="/tmp/factuur_golden",  # noqa: S108
            help="Output directory prefix (default: /tmp/factuur_golden)",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        prefix = options["out"]

        self._setup_golden_fixtures()

        client = Client(SERVER_NAME="localhost")
        client.force_login(self.user)

        # --- 1. Betaalde factuur (iDEAL, paid) ---
        self._generate_pdf(client, self.order, f"{prefix}_betaald.pdf")

        # --- 2. Onbetaalde factuur (op rekening, open) ---
        self._setup_unpaid_order()
        self._generate_pdf(client, self.order_unpaid, f"{prefix}_onbetaald.pdf")

    def _generate_pdf(self, client: Client, order: Order, out: str) -> None:
        """Generate a single PDF via the invoice download view."""
        out_path = Path(out)

        resp = client.get(f"/orders/{order.id}/invoice/")
        if resp.status_code != 200:
            raise SystemExit(f"Expected 200 for order {order.id}, got {resp.status_code}")

        pdf_bytes = resp.content
        if len(pdf_bytes) < 1024:
            raise SystemExit(f"PDF too small ({len(pdf_bytes)} bytes)")

        out_path.write_bytes(pdf_bytes)
        sha = hashlib.sha256(pdf_bytes).hexdigest()

        sha_path = out_path.with_suffix(".sha256")
        sha_path.write_text(sha)

        self.stdout.write(str(out_path))
        self.stdout.write(f"bytes={len(pdf_bytes)}")
        self.stdout.write(f"sha256={sha}")
        self.stdout.write(f"Hash written to {sha_path}")

    def _setup_golden_fixtures(self) -> None:
        """Maak golden sample fixtures aan (idempotent, veilig voor echte DB)."""
        self.user, _ = User.objects.get_or_create(
            username="golden",
            defaults={"is_staff": True},
        )
        if not self.user.has_usable_password():
            self.user.set_password("test")
            self.user.save()

        # Tenant (singleton)
        self.tenant, _ = Tenant.objects.get_or_create(
            slug="koekenhuis",
            defaults={
                "name": "Koekenhuis",
                "company_address": "Bakkerstraat 12",
                "company_postcode": "8423 AB",
                "company_city": "Korendorp",
                "kvk_number": "12345678",
                "btw_number": "NL001234567B01",
                "iban": "NL00 INGB 0001 2345 67",
                "invoice_prefix": "F",
            },
        )

        # BrandKit (per tenant)
        self.brandkit = BrandKit.load(self.tenant)
        if self.brandkit.invoice_payment_terms_days != 14:
            self.brandkit.invoice_payment_terms_days = 14
            self.brandkit.save()

        # Logo (idempotent: alleen aanmaken als er nog geen is)
        if not self.brandkit.logo.name:
            self._create_golden_logo()

        # Counter seed -> 42
        self.counter, _ = InvoiceCounter.objects.get_or_create(
            tenant=self.tenant,
            year=2026,
            defaults={"last_number": 41},
        )

        # BTW
        self.vat9, _ = VatCategory.objects.get_or_create(
            name="Voedsel", defaults={"rate": Decimal("0.09")}
        )
        self.vat21, _ = VatCategory.objects.get_or_create(
            name="Overig", defaults={"rate": Decimal("0.21")}
        )

        # Klant
        self.customer, _ = Customer.objects.get_or_create(
            name="Jan de Bakker",
            defaults={"email": "jan@koekjesfabriek.example"},
        )

        # Order (betaald)
        self.order, created = Order.objects.get_or_create(
            customer=self.customer,
            billing_company="De Koekjesfabriek B.V.",
            payment_method="mollie",
            defaults={
                "status": "processing",
                "order_date": timezone.now(),
                "total": Decimal("113.30"),
                "billing_name": "Jan de Bakker",
                "billing_email": "jan@koekjesfabriek.example",
                "billing_address_1": "Industrieweg 45",
                "billing_postcode": "8401 BK",
                "billing_city": "Gorredijk",
            },
        )

        # Orderlines alleen aanmaken als order nieuw is
        if created:
            self._create_order_lines(self.order)

        # Payment
        Payment.objects.get_or_create(
            mollie_payment_id="tr_Abc123XyZ",
            defaults={
                "order": self.order,
                "amount": Decimal("113.30"),
                "status": "paid",
                "method": "ideal",
                "paid_at": "2026-02-09T14:30:00Z",
            },
        )

    def _setup_unpaid_order(self) -> None:
        """Maak een onbetaalde order aan (op rekening, geen Payment)."""
        self.order_unpaid, created = Order.objects.get_or_create(
            customer=self.customer,
            billing_company="De Koekjesfabriek B.V.",
            payment_method="on_account",
            defaults={
                "status": "processing",
                "order_date": timezone.now(),
                "total": Decimal("113.30"),
                "billing_name": "Jan de Bakker",
                "billing_email": "jan@koekjesfabriek.example",
                "billing_address_1": "Industrieweg 45",
                "billing_postcode": "8401 BK",
                "billing_city": "Gorredijk",
            },
        )

        if created:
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

    def _create_golden_logo(self) -> None:
        """Genereer een simpel test-logo PNG en sla op via BrandKit.logo."""
        from io import BytesIO

        from django.core.files.base import ContentFile
        from PIL import Image, ImageDraw, ImageFont

        w, h = 200, 80
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        # Goudkleurig brood-icoon (cirkel)
        draw.ellipse([4, 4, 72, 72], fill="#D4A853")
        draw.text((22, 20), "K", fill="#FFFFFF", font=ImageFont.load_default(size=32))

        # Bedrijfsnaam
        draw.text((80, 12), "Koekenhuis", fill="#3D2B1F", font=ImageFont.load_default(size=24))
        draw.text((80, 48), "Bakkerij", fill="#8B7355", font=ImageFont.load_default(size=14))

        buf = BytesIO()
        img.save(buf, format="PNG")
        self.brandkit.logo.save(
            "golden_logo.png",
            ContentFile(buf.getvalue()),
            save=True,
        )
