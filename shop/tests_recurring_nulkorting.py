"""Wat de klant met 100% korting leest bij "Vaste bestelling" (13 nov 2026).

Geen incasso- of iDEAL-tekst en geen verplichte incasso-keuze, wel "Niets te
betalen". Op de wijzigpagina (modal) en in de checkout.

Zie ``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.test import RequestFactory, override_settings

from core.test_base import MadeFlowTestCase
from orders.models.order_line import OrderLine
from products.models import Product, ProductPrice
from shop.tests_order_edit import ShopOrderEditTestBase
from shop.views.checkout import checkout

_INCASSO_OPEN = "recurring_orders.services.mandate.direct_debit_tenant_refusal_reason"


class WijzigpaginaNulklantTests(ShopOrderEditTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.account.allows_on_account = False
        self.account.discount_percentage = Decimal("100.00")
        self.account.save(update_fields=["allows_on_account", "discount_percentage"])
        product = Product.objects.create(
            tenant=self.tenant, name="Desembrood", vat_category=self.vat_laag, is_active=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("8.00")
        )
        OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=1,
            unit_price=Decimal("0.00"),
            total_price=Decimal("0.00"),
            total_tax=Decimal("0.00"),
            tax_rate=Decimal("0.0900"),
        )

    def test_modal_zegt_niets_te_betalen_en_geen_incasso(self) -> None:
        with patch(_INCASSO_OPEN, return_value=None):
            response = self.client.get(self.url)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["can_start_recurring"])
        self.assertFalse(response.context["direct_debit_available"])
        self.assertTrue(response.context["niets_te_betalen"])
        inhoud = " ".join(response.content.decode().split())
        self.assertIn("Je hoeft niets te betalen.", inhoud)
        self.assertIn("Je hoeft niets te betalen.", inhoud)
        self.assertNotIn("Automatische incasso", inhoud)
        self.assertNotIn("paymentMethod = 'direct_debit'", inhoud)

    def test_optie_met_meerprijs_toont_incasso_en_niet_niets_te_betalen(self) -> None:
        """Besluit 1a: er valt iets te betalen, dus incasso gewoon open."""
        from products.models import ProductOption

        regel = self.order.lines.get()
        assert regel.product is not None
        optie = ProductOption.objects.create(
            product=regel.product, name="Gesneden", price_adjustment=Decimal("0.50")
        )
        regel.selected_options = [{"id": str(optie.pk), "name": "Gesneden", "price": "0.50"}]
        regel.save(update_fields=["selected_options"])
        # Bij 100% korting is ook de optie gratis; met 99% valt er iets te betalen.
        self.account.discount_percentage = Decimal("99.00")
        self.account.save(update_fields=["discount_percentage"])
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        with (
            patch(_INCASSO_OPEN, return_value=None),
            patch(
                "recurring_orders.services.mandate.account_possible_for", return_value=(True, "")
            ),
        ):
            response = self.client.get(self.url)

        self.assertFalse(response.context["niets_te_betalen"])
        self.assertTrue(response.context["direct_debit_available"])
        inhoud = response.content.decode()
        self.assertIn("paymentMethod = 'direct_debit'", inhoud)
        # De vaste regel in de modal; de uitleg-x-text bevat de zin altijd als keuze.
        self.assertNotIn('class="rec-modal-input">Je hoeft niets te betalen.</p>', inhoud)

    def test_gewone_klant_zonder_rekening_ziet_nog_steeds_incasso(self) -> None:
        """Regressie: zonder 100% korting blijft de incassoregel staan."""
        self.account.discount_percentage = None
        self.account.save(update_fields=["discount_percentage"])
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])
        with (
            patch(_INCASSO_OPEN, return_value=None),
            patch(
                "recurring_orders.services.mandate.account_possible_for", return_value=(True, "")
            ),
        ):
            response = self.client.get(self.url)

        self.assertFalse(response.context["niets_te_betalen"])
        self.assertIn("paymentMethod = 'direct_debit'", response.content.decode())


@override_settings(ALLOWED_HOSTS=["*"])
class CheckoutNulklantTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        from accounts.models import CustomerAccount

        self.account = CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
            discount_percentage=Decimal("100.00"),
        )

    def _context(self) -> dict[str, Any]:
        request = RequestFactory().get("/bestellen/", HTTP_HOST="testserver")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        request.user = self.user
        with patch("shop.views.checkout.render") as mock_render:
            mock_render.return_value = "ok"
            checkout(request)
            return dict(mock_render.call_args[0][2])

    def test_checkout_biedt_de_vaste_bestelling_aan_zonder_incasso(self) -> None:
        """Incasso staat uit bij de bakkerij: het nulpad (voorlopig) houdt de knop open."""
        context = self._context()

        self.assertTrue(context["can_start_recurring"])
        self.assertFalse(context["direct_debit_available"])
        self.assertTrue(context["recurring_niets_te_betalen"])
        self.assertIn('"nietsTeBetalen": true', context["recurring_options_json"])

    def test_gewone_klant_heeft_geen_niets_te_betalen_vlag(self) -> None:
        self.account.discount_percentage = None
        self.account.save(update_fields=["discount_percentage"])
        context = self._context()
        self.assertFalse(context["recurring_niets_te_betalen"])
        self.assertIn('"nietsTeBetalen": false', context["recurring_options_json"])

    def test_checkout_template_toont_niets_te_betalen(self) -> None:
        """De betaalregel in het paneel en in de betaaluitleg, en geen iDEAL-belofte."""
        from django.template.loader import render_to_string

        html = render_to_string(
            "webshop/checkout/_recurring_option.html",
            {"can_start_recurring": True, "recurring_niets_te_betalen": True},
        )
        inhoud = " ".join(html.split())
        self.assertIn('x-if="recurring.nulpadActief"', inhoud)
        # Alleen bij afhalen met een totaal van nul; anders gewoon incasso.
        self.assertIn("syncNulpad(fulfilmentType === 'pickup' && totalAmount <= 0)", inhoud)
        self.assertIn("Je hoeft niets te betalen.", inhoud)
        pay = " ".join(render_to_string("webshop/checkout/_pay_section.html", {}).split())
        self.assertIn("Je hoeft niets te betalen", pay)
        # "Start meteen" staat alleen in het blok dat aan het nulpad hangt.
        blok = pay.split("Je vaste bestelling start meteen")[0].rsplit("<div", 1)[1]
        self.assertIn("recurring.nulpadActief", blok)
