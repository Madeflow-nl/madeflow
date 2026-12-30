"""Tests voor het trace-scherm (sourcing C10b): render + terug/vooruit-resultaat."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.constants import ORDER_STATUS_COMPLETED
from core.test_base import AgendaEnBioAanMixin, FrozenTimeMixin, MadeFlowTestCase
from orders.models import Order, OrderLine
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeIngredient
from sourcing.models import Levering, Leveringsregel, LeveringStatus, Supplier


class TracePageTests(AgendaEnBioAanMixin, FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.bloem = Ingredient.objects.create(
            tenant=self.tenant, name="Bio Tarwebloem", is_organic=True
        )
        self.recipe = Recipe.objects.create(
            tenant=self.tenant, name="Bio Volkoren", final_weight=Decimal("1000")
        )
        RecipeIngredient.objects.create(
            recipe=self.recipe,
            ingredient=self.bloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Bio Volkorenbrood",
            sku="BIOVK",
            is_active=True,
            weight_grams=1000,
            recipe=self.recipe,
            vat_category=self.vat_laag,
        )
        supplier = Supplier.objects.create(tenant=self.tenant, name="Meneba")
        self.lev1 = self._levering(date(2026, 5, 1), supplier)
        self.lev2 = self._levering(date(2026, 5, 12), supplier)
        self._order(date(2026, 5, 5), 7)
        self.url = reverse("sourcing:trace_page")

    def _levering(self, datum: date, supplier: Supplier) -> Levering:
        lev = Levering.objects.create(
            tenant=self.tenant,
            supplier=supplier,
            leveringsdatum=datum,
            status=LeveringStatus.BEVESTIGD,
        )
        Leveringsregel.objects.create(
            levering=lev,
            ingredient=self.bloem,
            ruwe_naam="Tarwebloem",
            hoeveelheid=Decimal("25"),
            eenheid="kg",
            is_organic=True,
        )
        return lev

    def _order(self, datum: date, qty: int) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10"),
            status=ORDER_STATUS_COMPLETED,
            production_date=datum,
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=qty,
            unit_price=Decimal("5"),
            total_price=Decimal("35"),
        )

    def test_page_renders_zonder_invoer(self) -> None:
        resp = self.client.get(self.url)

        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "sourcing/trace.html")
        self.assertContains(resp, "Trace terug")

    def test_trace_terug_toont_dekkende_en_vorige_levering(self) -> None:
        resp = self.client.get(self.url, {"product": str(self.product.id), "bakdag": "2026-05-14"})

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Bio Tarwebloem")
        self.assertContains(resp, "dekkende levering")
        self.assertContains(resp, "12 mei 2026")  # de dekkende levering
        self.assertContains(resp, "1 mei 2026")  # de conservatieve vorige

    def test_trace_vooruit_toont_geraakt_product(self) -> None:
        resp = self.client.get(self.url, {"levering": self.lev1.id})

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Bio Volkorenbrood")  # product gemaakt in [1, 12] mei
        self.assertContains(resp, "7x")

    def test_ongeldige_invoer_toont_fout_geen_crash(self) -> None:
        resp = self.client.get(self.url, {"product": "999999", "bakdag": "2026-05-14"})

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Kies een product")

    def test_terug_resultaat_toont_export_knop(self) -> None:
        resp = self.client.get(self.url, {"product": str(self.product.id), "bakdag": "2026-05-14"})

        self.assertContains(resp, "PDF exporteren")

    def test_export_pdf_terug_download(self) -> None:
        url = reverse("sourcing:trace_export_pdf")
        resp = self.client.get(url, {"product": str(self.product.id), "bakdag": "2026-05-14"})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertEqual(
            resp["Content-Disposition"],
            'inline; filename="trace-terug-2026-05-14-bio-volkorenbrood.pdf"',
        )
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_export_pdf_vooruit_download(self) -> None:
        url = reverse("sourcing:trace_export_pdf")
        resp = self.client.get(url, {"levering": str(self.lev1.id)})

        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertTrue(resp["Content-Disposition"].startswith('inline; filename="trace-vooruit-'))
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_export_pdf_zonder_geldige_keuze_redirect(self) -> None:
        url = reverse("sourcing:trace_export_pdf")
        resp = self.client.get(url, {"product": "999999", "bakdag": "2026-05-14"})

        self.assertEqual(resp.status_code, 302)
        self.assertIn(reverse("sourcing:trace_page"), resp["Location"])
