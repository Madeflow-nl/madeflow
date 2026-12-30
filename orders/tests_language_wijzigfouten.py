"""Weigerteksten van het wijzigpad in de taal van de klant (tekstbatch 51T012)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone, translation

from orders.models import OrderLine
from orders.services.order_edit import (
    INVOICED_LINES_LOCKED,
    OrderEditNotAllowed,
    OrderEditService,
    _apply_pickup_date,
)
from orders.services.prepaid_edit import ensure_prepaid_edit_allowed
from products.models import Product, ProductPrice
from shop.tests_language_wijzigpagina import _WijzigBasis


@override_settings(ALLOWED_HOSTS=["*"])
class WijzigfoutenViaDeApiTests(_WijzigBasis):
    """De API-aanvraag van de klant draait in zijn taal; de servertekst volgt."""

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        OrderLine.objects.create(
            order=self.order,
            product=self.product,
            quantity=5,
            unit_price=Decimal("3.50"),
            total_price=Decimal("17.50"),
            total_tax=Decimal("1.58"),
            tax_rate=Decimal("0.0900"),
        )

    def post(self, taal: str, pad: str, data: Mapping[str, object]) -> str:
        self.customer.language_preference = taal
        self.customer.save(update_fields=["language_preference"])
        self.client.force_login(self.klant)
        response = self.client.post(
            f"/api/orders/edit/{self.order.pk}/{pad}/",
            json.dumps(data),
            content_type="application/json",
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(response.status_code, 400, response.content)
        return str(response.json()["detail"])

    def test_bijbetaling_start_niet(self) -> None:
        """Mollie wordt nooit aangeroepen: de bijbetaling faalt hier met opzet."""
        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        regels = {"lines": [{"product_id": self.product.pk, "quantity": 9}]}
        verwacht = {
            "nl": "Bijbetaling kan nu niet worden gestart.",
            "en": "The additional payment can’t be started right now.",
            "de": "Die Nachzahlung kann gerade nicht gestartet werden.",
            "fr": "Le paiement complémentaire ne peut pas être lancé pour le moment.",
        }
        with (
            patch("orders.api.order_edit_views.requires_online_payment", return_value=True),
            patch(
                "orders.api.order_edit_views.create_modification_payment",
                side_effect=RuntimeError("proef"),
            ),
        ):
            for taal, tekst in verwacht.items():
                with self.subTest(taal=taal):
                    self.assertIn(tekst, self.post(taal, "lines", regels))

    def test_bijbetalingsfout_lekt_geen_technische_details(self) -> None:
        """De klant krijgt alleen de nette zin; de uitzondering gaat naar de serverlog."""
        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        self.customer.language_preference = "nl"
        self.customer.save(update_fields=["language_preference"])
        self.client.force_login(self.klant)
        regels = {"lines": [{"product_id": self.product.pk, "quantity": 9}]}
        with (
            patch("orders.api.order_edit_views.requires_online_payment", return_value=True),
            patch(
                "orders.api.order_edit_views.create_modification_payment",
                side_effect=RuntimeError("mollie-key ongeldig op host x"),
            ),
            self.assertLogs("orders.api.order_edit_views", level="ERROR") as logs,
        ):
            response = self.client.post(
                f"/api/orders/edit/{self.order.pk}/lines/",
                json.dumps(regels),
                content_type="application/json",
                HTTP_HOST=self.TENANT_DOMAIN,
            )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(set(response.json()), {"detail"})
        self.assertNotIn("mollie-key", response.content.decode())
        uitzondering = logs.records[0].exc_info
        self.assertIsNotNone(uitzondering)
        self.assertIn("mollie-key ongeldig op host x", str(uitzondering[1]))  # type: ignore[index]

    def test_online_betaald_niet_verlagen(self) -> None:
        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        regels = {"lines": [{"product_id": self.product.pk, "quantity": 3}]}
        verwacht = {
            "nl": "Annuleer de bestelling en plaats een nieuwe.",
            "en": "Cancel the order and place a new one.",
            "de": "Storniere die Bestellung und gib eine neue auf.",
            "fr": "Annulez la commande et passez-en une nouvelle.",
        }
        for taal, tekst in verwacht.items():
            with self.subTest(taal=taal):
                self.assertIn(tekst, self.post(taal, "lines", regels))


class WijzigfoutenInDeServiceTests(_WijzigBasis):
    """Vertaald op het moment van weigeren; de NL-constante blijft de msgid."""

    #: Vaste "vandaag", al vóór de basis-setUp: de bestelling ligt dan op een vaste dag.
    #: Met de live klok viel de gezochte woensdag op woensdag samen met de bestaande
    #: afhaaldatum (vandaag + 7): geen wijziging, dus ook geen weigering.
    VANDAAG = datetime(2026, 5, 6, 12, 0)

    def setUp(self) -> None:
        nu = timezone.make_aware(self.VANDAAG)
        for doel, waarde in (
            ("django.utils.timezone.now", nu),
            ("django.utils.timezone.localdate", nu.date()),
        ):
            patcher = patch(doel, return_value=waarde)
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()

    def test_gesloten_dag_met_datum_in_de_taal(self) -> None:
        dag = self.VANDAAG.date() + timedelta(days=14)  # de bestelling ligt op vandaag + 7
        verwacht = {
            "nl": f"De bakkerij is gesloten op {dag:%d-%m-%Y} (<b>Vakantie</b>).",
            "en": f"The bakery is closed on {dag:%d/%m/%Y} (<b>Vakantie</b>).",
            "de": f"Die Bäckerei ist am {dag:%d.%m.%Y} geschlossen (<b>Vakantie</b>).",
            "fr": f"La boulangerie est fermée le {dag:%d/%m/%Y} (<b>Vakantie</b>).",
        }
        with patch(
            "announcements.services.blocked_dates_for", return_value={dag: "<b>Vakantie</b>"}
        ):
            for taal, tekst in verwacht.items():
                with self.subTest(taal=taal), translation.override(taal):
                    with self.assertRaisesMessage(OrderEditNotAllowed, tekst):
                        _apply_pickup_date(self.order, dag, self.tenant, cutoff_exempt=True)

    def test_gefactureerd_en_online_betaald_ophogen(self) -> None:
        self.order.payment_method = "bitcoin"
        with translation.override("de"):
            with self.assertRaisesMessage(ValueError, "melde dich beim Bäcker."):
                ensure_prepaid_edit_allowed(self.order, Decimal("500.00"))
        self.assertTrue(INVOICED_LINES_LOCKED.startswith("Deze bestelling is al gefactureerd"))
        self.order.invoice_id = 999  # alleen in het geheugen: de vergrendeling kijkt naar het veld
        with translation.override("en"):
            with self.assertRaisesMessage(OrderEditNotAllowed, "already been invoiced"):
                OrderEditService._ensure_lines_editable(self.order, "update_lines")
