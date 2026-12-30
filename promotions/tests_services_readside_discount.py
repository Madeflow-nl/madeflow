"""Read-side van een actiekorting: elke lezer rekent uit de gekorte regels, documenten tonen hem.

Order met drie regels (9% en 21%) en € 1,87 euro-korting. Factuur, creditnota, retour, dagomzet
en pakbon hebben geen eigen kortingslogica; factuur-pdf, bevestigingsmail en -pagina tonen de
korting als toelichting ("al verwerkt in de regels").
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.template.loader import render_to_string
from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.context.order_lifecycle import build_order_confirmation_context
from orders.models import Invoice, OrderLine, PickupLocation, Retour, RetourRegel, RetourStatus
from orders.pdf.invoice_reportlab import promo_note_text
from orders.services.credit_note_service import create_credit_note
from orders.services.daily_revenue import _aggregate_revenue
from orders.services.invoice_service import create_invoice_for_order
from orders.services.order_create import OrderLineInput, create_order
from orders.services.retour_terugbetalen import _hele_bestelling_terug
from pricing.utils import incl_to_excl
from products.models import Product, ProductPrice, VatCategory
from promotions.models import PromoCode, PromoRedemption
from promotions.services.readside import invoice_promo_fields, promo_discount_summary
from promotions.services.redemption import prepare_promo_redemption

RATE = "promotions.services.redemption_discount.eur_rate"


@override_settings(ALLOWED_HOSTS=["*"])
class DiscountReadSideOpzet(FrozenTimeMixin, MadeFlowTestCase):
    """Opzet zonder tests: drie regels, euro-korting € 1,87; ook voor de documenttests."""

    def setUp(self) -> None:
        super().setUp()
        t = self.tenant
        t.promo_codes_enabled = True
        t.domain = "test.localhost"
        t.kvk_number, t.btw_number, t.iban = "12345678", "NL000000000B01", "NL91ABNA0417164300"
        t.save()
        self.vat_hoog = VatCategory.objects.get(tenant=t, slug="hoog")
        self.brood = self._product("Desem", "4.85", self.vat_laag)
        self.koek = self._product("Speculaas", "6.20", self.vat_laag)
        self.mand = self._product("Broodzak", "3.95", self.vat_hoog)
        self.promo = self._code(PromoCode.KIND_EUR, "EURO", discount_amount=Decimal("1.87"))
        self.order = self._bestel("EURO", "mollie")

    def _product(self, naam: str, incl: str, vat: VatCategory) -> Product:
        product = Product.objects.create(
            tenant=self.tenant, name=naam, is_active=True, vat_category=vat
        )
        ProductPrice.objects.create(
            product=product,
            category=self.price_category,
            price=incl_to_excl(Decimal(incl), vat.rate),
        )
        return product

    def _code(self, kind: str, code: str, **fields: Any) -> PromoCode:
        return PromoCode.objects.create(
            tenant=self.tenant,
            code=code,
            kind=kind,
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=30),
            is_active=True,
            **fields,
        )

    def _bestel(self, code: str, method: str, email: str = "anne@example.com") -> Any:
        order, _token = create_order(
            customer=self.customer,
            lines=[
                OrderLineInput(product_id=self.brood.pk, quantity=3),
                OrderLineInput(product_id=self.koek.pk, quantity=1),
                OrderLineInput(product_id=self.mand.pk, quantity=2),
            ],  # 14,55 + 6,20 + 7,90 = 28,65
            fulfilment_type="pickup",
            payment_method=method,
            tenant=self.tenant,
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=PickupLocation.objects.get_or_create(tenant=self.tenant, name="Winkel")[
                0
            ],
            promo=prepare_promo_redemption(self.tenant, code, email, payment_method=method),
        )
        return order

    def _lines(self) -> list[OrderLine]:
        return list(self.order.lines.select_related("product"))


class DiscountReadSideTests(DiscountReadSideOpzet):

    def test_order_total_and_display_totals_are_discounted(self) -> None:
        self.assertEqual(self.order.total, Decimal("26.78"))
        lines = self._lines()
        self.assertEqual(sum(ln.promo_discount for ln in lines), Decimal("1.87"))
        self.assertEqual(sum(ln.display_total_incl_vat for ln in lines), Decimal("26.78"))
        self.assertEqual(sum(ln.line_total_incl_vat for ln in lines), Decimal("26.78"))

    def test_invoice_sums_to_order_total_with_vat_per_rate(self) -> None:
        invoice = create_invoice_for_order(self.order, self.tenant)
        items = invoice.line_items
        som = sum(Decimal(i["line_total"]) + Decimal(i["line_tax"]) for i in items)
        self.assertEqual(som, self.order.total)
        self.assertEqual(invoice.total_incl_vat, self.order.total)
        self.assertEqual(
            sum(Decimal(r["amount"]) for r in invoice.vat_breakdown), invoice.total_vat
        )
        self.assertEqual(
            {Decimal(r["rate"]) for r in invoice.vat_breakdown}, {Decimal("0.09"), Decimal("0.21")}
        )
        gekort = [i for i in items if i.get("promo_code")]
        self.assertEqual({i["promo_code"] for i in gekort}, {"EURO"})
        self.assertEqual(sum(Decimal(i["promo_discount"]) for i in gekort), Decimal("1.87"))
        note = promo_note_text(gekort[0])
        self.assertTrue(
            note.startswith("Actiekorting EURO: - ") and note.endswith("incl. btw"), note
        )
        self.assertEqual(promo_note_text({"line_total": "1.00"}), "")
        from orders.services.invoice_pdf_render import render_invoice_pdf

        self.assertTrue(render_invoice_pdf(invoice).startswith(b"%PDF"))

    def test_credit_notes_never_exceed_what_was_paid(self) -> None:
        invoice = create_invoice_for_order(self.order, self.tenant)
        Invoice.objects.filter(pk=invoice.pk).update(sent_at=timezone.now())
        invoice.refresh_from_db()
        brood_idx = next(
            i for i, it in enumerate(invoice.line_items) if it["product_id"] == self.brood.pk
        )
        part = create_credit_note(invoice, [{"line_index": brood_idx, "new_quantity": 2}])
        brood = self.order.lines.get(product=self.brood)
        self.assertLessEqual(-part.total_incl_vat, brood.line_total_incl_vat)
        rest = [
            # Correcties tellen vanaf de oorspronkelijke regel: van het brood al 1 terug.
            {"line_index": i, "new_quantity": 1 if i == brood_idx else 0}
            for i, it in enumerate(invoice.line_items)
            if it.get("type") != "order_header"
        ]
        full = create_credit_note(invoice, rest)
        self.assertEqual(-(part.total_incl_vat + full.total_incl_vat), self.order.total)

    def test_return_all_and_daily_revenue_equal_what_was_paid(self) -> None:
        lines = self._lines()
        self.assertEqual(_aggregate_revenue([self.order], lines)[2], self.order.total)
        retour = Retour.objects.create(
            tenant=self.tenant, order=self.order, status=RetourStatus.ONTVANGEN
        )
        for line in lines:
            RetourRegel.objects.create(
                retour=retour, orderregel=line, aantal=line.quantity, ontvangen_aantal=line.quantity
            )
        self.assertTrue(_hele_bestelling_terug(retour, lines))

    def test_confirmation_mail_shows_discount_note(self) -> None:
        context = build_order_confirmation_context(self.order)
        self.assertEqual(context["promo_discount"]["code"], "EURO")
        self.assertIn("1,87", context["promo_discount"]["amount"])
        html = render_to_string("emails/components/_price_breakdown.html", context)
        self.assertIn("Waarvan actiekorting EURO", html)
        self.assertNotIn("sats", html)

    @patch(RATE, return_value=Decimal("89123.45"))
    def test_sats_shows_the_sats_in_mail_and_page(self, _rate: MagicMock) -> None:
        self._code(PromoCode.KIND_SATS, "NODERUNNERS", discount_sats=2100)
        order = self._bestel("NODERUNNERS", "bitcoin", "bob@example.com")
        summary = promo_discount_summary(order)
        assert summary is not None
        self.assertEqual((summary.code, summary.sats), ("NODERUNNERS", 2100))
        html = render_to_string(
            "emails/components/_price_breakdown.html", build_order_confirmation_context(order)
        )
        self.assertIn("Waarvan actiekorting NODERUNNERS", html)
        self.assertIn("(2100 sats)", html)
        page = Client().get(f"/bevestiging/{order.tracking_token}/", HTTP_HOST="test.localhost")
        self.assertContains(page, "Actiekorting NODERUNNERS: -")
        self.assertContains(page, "(2100 sats)")

    def test_released_or_foreign_redemption_shows_nothing(self) -> None:
        PromoRedemption.objects.filter(order=self.order).update(released_at=timezone.now())
        self.assertIsNone(promo_discount_summary(self.order))
        line = self._lines()[0]
        self.assertEqual(invoice_promo_fields(None, line), {})
        self.assertIsNone(build_order_confirmation_context(self.order)["promo_discount"])

    def test_detail_json_carries_the_discounted_line_totals(self) -> None:
        """Koude blik 17 nov (4): de orderdetailpagina rekende aantal x stukprijs, zonder korting."""
        import json
        import re

        from django.urls import reverse

        resp = self.client.get(reverse("orders:detail", kwargs={"order_id": self.order.pk}))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        match = re.search(
            r'<script type="application/json" id="order-data-json">(.*?)</script>', html, re.S
        )
        assert match is not None
        lines = {line["id"]: line for line in json.loads(match.group(1))["orderLines"]}
        for line in self.order.lines.all():
            data = lines[line.pk]
            self.assertEqual(Decimal(data["totalIncl"]), line.line_total_incl_vat)
            self.assertEqual(Decimal(data["promoDiscount"]), line.promo_discount)
        som = sum((Decimal(d["totalIncl"]) for d in lines.values()), Decimal("0"))
        self.assertEqual(som, self.order.total)
        self.assertIn("data-promo-korting", html)
