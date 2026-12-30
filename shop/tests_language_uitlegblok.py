"""Uitlegblok van de vaste bestelling in de taal van de klant (tekstbatch 61T002)."""

from __future__ import annotations

from decimal import Decimal

from django.template.loader import render_to_string
from django.test import override_settings
from django.utils import translation

from accounts.models import CustomerAccount
from orders.models import OrderLine
from products.models import Product, ProductPrice
from recurring_orders.services.explain import RecurringExplain
from recurring_orders.services.mandate_overview import MandateLine
from shop.tests_language_wijzigpagina import _WijzigBasis


@override_settings(ALLOWED_HOSTS=["*"])
class UitlegblokTests(_WijzigBasis):
    VERWACHT = {
        "nl": (
            "<strong>2x Pain aux céréales</strong>en<strong>1x Desem</strong>.",
            "Dat is<strong>€ ",
            " per keer</strong>.",
            "Je betaalt 1x per maand via automatische incasso.",
            "Aanpassen, toevoegen, pauzeren of stoppen kan altijd via je account.",
        ),
        "en": (
            "<strong>2x Pain aux céréales</strong>and<strong>1x Desem</strong>.",
            "That’s<strong>€",
            " per order</strong>.",
            "You pay once a month by direct debit.",
            "You can always change, add to, pause or stop it from your account.",
        ),
        "de": (
            "<strong>2x Pain aux céréales</strong>und<strong>1x Desem</strong>.",
            "Das sind<strong>",
            " € pro Bestellung</strong>.",
            "Du zahlst einmal im Monat per Lastschrift.",
            "Ändern, ergänzen, pausieren oder beenden kannst du jederzeit in deinem Konto.",
        ),
        "fr": (
            "<strong>2x Pain aux céréales</strong>et<strong>1x Desem</strong>.",
            "Cela fait<strong>",
            " € par commande</strong>.",
            "Vous payez une fois par mois par prélèvement automatique.",
            "Vous pouvez toujours modifier, compléter, suspendre ou arrêter depuis votre compte.",
        ),
    }

    def setUp(self) -> None:
        super().setUp()
        CustomerAccount.objects.filter(user=self.klant).update(allows_on_account=True)
        for naam, aantal, prijs in (("Pain aux céréales", 2, "5.00"), ("Desem", 1, "4.50")):
            product = Product.objects.create(
                tenant=self.tenant, name=naam, is_active=True, vat_category=self.vat_laag
            )
            ProductPrice.objects.create(
                product=product, category=self.price_category, price=Decimal(prijs)
            )
            OrderLine.objects.create(
                order=self.order,
                product=product,
                quantity=aantal,
                unit_price=Decimal(prijs),
                total_price=Decimal(prijs) * aantal,
                total_tax=Decimal("0.00"),
                tax_rate=Decimal("0.0900"),
            )

    def test_uitlegblok_in_vier_talen_met_productnaam_letterlijk(self) -> None:
        for taal, teksten in self.VERWACHT.items():
            with self.subTest(taal=taal):
                html = self.html(taal)
                for tekst in teksten:
                    self.assertIn(tekst, html)

    def test_excl_btw_als_hele_zin(self) -> None:
        explain = RecurringExplain(
            lines=[MandateLine(quantity=1, product_name="<b>Brood</b>", amount=Decimal("3.50"))],
            ritme_label="elke week",
            eerste_datum_tekst="",
            bedrag_tekst="3,50",
            incl_vat=False,
            totaal=Decimal("3.50"),
        )
        verwacht = {
            "nl": "Dat is <strong>€ 3,50 per keer</strong> excl. btw.",
            "en": "That’s <strong>€3.50 per order</strong> excl. VAT.",
            "de": "Das sind <strong>3,50 € pro Bestellung</strong> zzgl. MwSt.",
            "fr": "Cela fait <strong>3,50 € par commande</strong> HT.",
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal), translation.override(taal):
                html = render_to_string(
                    "shop/account/_recurring_explain.html", {"explain": explain}
                )
                self.assertIn(tekst, " ".join(html.split()))
                self.assertIn("&lt;b&gt;Brood&lt;/b&gt;", html)
