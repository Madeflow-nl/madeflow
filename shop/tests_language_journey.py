"""Interne bestelproef NL en EN: scherm, invoerfout, order, mail en factuur (COMMIT_89).

Eén synthetische order van twee broden van EUR 4,50 incl. btw loopt per taal door de echte keten:
catalogus, een geweigerde checkout, de geslaagde checkout, een herhaalde poging, de
mailqueue (echte enqueue en worker-render, alleen Celery afgevangen) en de factuur-pdf.
Bedragen en de regelsnapshot zijn in beide talen gelijk; alleen de getoonde taal verschilt.
"""

from __future__ import annotations

import io
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from pypdf import PdfReader
from rest_framework.test import APIClient

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from core.translation_content import object_source_hash
from notifications.email_queue.tasks import (
    MAIL_TYPE_REGISTRY,
    _prepare_message,
    _register_default_renderers,
)
from orders.models import Order, PickupLocation
from orders.services.invoice_pdf_render import render_invoice_pdf
from orders.services.invoice_service import create_invoice_for_order
from products.models import Product, ProductPrice, ProductTranslation

HOST = "taalbakker.nl"
UITLEG = {"nl": "Speltbrood met desem.", "en": "Spelt bread made with sourdough."}
# Vaste tekst die per taal verschilt: onderwerp van de bevestiging en de factuurkop.
MAILWOORD = {"nl": "bestelling", "en": "order"}
FACTUURWOORD = {"nl": "Factuur", "en": "Invoice"}


@override_settings(TURNSTILE_ENABLED=False, ALLOWED_HOSTS=["*"], MAIL_CONTEXT_EMISSION=True)
class JourneyBase(FrozenTimeMixin, TwoTenantTestCase):
    """Synthetische winkel en keten; ook de basis van `shop.tests_language_journeys` (C90)."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.domain = HOST
        self.tenant.kvk_number = "12345678"
        self.tenant.btw_number = "NL123456789B01"
        self.tenant.iban = "NL91ABNA0417164300"
        self.tenant.save(
            update_fields=["language_pack", "domain", "kvk_number", "btw_number", "iban"]
        )
        self.price_category.allowed_payment_methods = ["cod"]
        self.price_category.save(update_fields=["allowed_payment_methods"])
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Speltbrood",
            short_description=UITLEG["nl"],
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            # Prijs is excl. btw: 4,13 plus 9% is 4,50 per brood, dus 9,00 voor twee.
            product=self.product,
            category=self.price_category,
            price=Decimal("4.13"),
        )
        ProductTranslation.objects.create(
            tenant=self.tenant,
            product=self.product,
            field="short_description",
            language="en",
            text=UITLEG["en"],
            translation_version=1,
            source_hash=object_source_hash(self.product, "product", "short_description"),
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", address="Dorpsstraat 1", is_active=True
        )
        _register_default_renderers()

    def client_in(self, language: str) -> APIClient:
        client = APIClient()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        return client

    def payload(self, key: str, **override: Any) -> dict[str, Any]:
        data: dict[str, Any] = {
            "customer_name": "Gast Klant",
            "customer_email": "gast@example.com",
            "customer_phone": "0612345678",
            "lines": [{"product_id": self.product.pk, "quantity": 2}],
            "fulfilment_type": "pickup",
            "payment_method": "cod",
            "pickup_date": (timezone.localdate() + timedelta(days=2)).isoformat(),
            "pickup_location_id": self.location.pk,
            "idempotency_key": key,
        }
        data.update(override)
        return data

    def checkout(self, language: str, key: str, **override: Any) -> Any:
        return self.client_in(language).post(
            "/api/orders/", self.payload(key, **override), format="json", HTTP_HOST=HOST
        )

    def walk(self, language: str) -> dict[str, Any]:
        """Loop de hele keten in `language`; geef wat elke stap liet zien."""
        rows = self.client_in(language).get("/api/products/", HTTP_HOST=HOST)
        self.assertEqual(rows.status_code, 200)
        row = {r["id"]: r for r in rows.json()}[self.product.pk]

        key = str(uuid.uuid4())
        before = Order.objects.count()
        fout = self.checkout(language, key, customer_email="geen-adres")
        self.assertEqual(fout.status_code, 400, fout.content)
        self.assertEqual(Order.objects.count(), before)

        with (
            patch("notifications.email_queue.enqueue.send_email_task") as task,
            self.captureOnCommitCallbacks(execute=True),
        ):
            made = self.checkout(language, key)
        self.assertEqual(made.status_code, 201, made.content)
        order = Order.objects.get(idempotency_key=key)
        retry = self.checkout("de", key)
        self.assertEqual(retry.status_code, 200)

        mail = self.render_confirmation(task)
        invoice = create_invoice_for_order(order, self.tenant)
        pdf = PdfReader(io.BytesIO(render_invoice_pdf(invoice)))
        order.refresh_from_db()
        line = order.lines.get()
        return {
            "uitleg": row["short_description"],
            "naam": row["name"],
            "fout": fout.content.decode(),
            "order": order,
            "regel": (line.quantity, line.unit_price_incl, line.total_price, line.text_snapshot),
            "orders_met_sleutel": Order.objects.filter(idempotency_key=key).count(),
            "mail": mail,
            "factuur": invoice,
            "pdf": "\n".join(page.extract_text() for page in pdf.pages),
        }

    def render_confirmation(self, task: MagicMock) -> Any:
        calls = [
            c.kwargs
            for c in task.delay.call_args_list + task.apply_async.call_args_list
            if (c.kwargs.get("kwargs") or c.kwargs)["mail_type"] == "order_confirmation"
        ]
        self.assertEqual(len(calls), 1)
        kwargs = calls[0].get("kwargs") or calls[0]
        renderer = MAIL_TYPE_REGISTRY[kwargs["mail_type"]]
        return _prepare_message(
            renderer,
            kwargs["tenant_id"],
            kwargs["mail_type"],
            kwargs["recipient"],
            kwargs["context_ids"],
        )


class LanguageJourneyTests(JourneyBase):
    def test_dutch_and_english_walk_the_same_order_in_their_own_language(self) -> None:
        nl, en = self.walk("nl"), self.walk("en")
        for language, seen in (("nl", nl), ("en", en)):
            with self.subTest(language=language):
                self.assertEqual(seen["uitleg"], UITLEG[language])
                self.assertEqual(seen["order"].language, language)
                self.assertEqual(seen["orders_met_sleutel"], 1)
                self.assertIn(MAILWOORD[language], seen["mail"].subject.lower())
                self.assertEqual(seen["factuur"].language, language)
                self.assertIn(FACTUURWOORD[language], seen["pdf"])
                self.assertIn("9,00" if language == "nl" else "9.00", seen["pdf"])
        # Eigennaam, bedragen en snapshot zijn taalonafhankelijk.
        self.assertEqual(nl["naam"], en["naam"])
        self.assertEqual(nl["order"].total, Decimal("9.00"))
        self.assertEqual(en["order"].total, nl["order"].total)
        self.assertEqual(en["factuur"].total_incl_vat, nl["factuur"].total_incl_vat)
        self.assertEqual(nl["factuur"].total_incl_vat, Decimal("9.00"))
        self.assertEqual(en["regel"], nl["regel"])
        self.assertNotEqual(nl["fout"], en["fout"])

    def test_retry_in_another_language_keeps_the_first_language(self) -> None:
        seen = self.walk("en")
        seen["order"].refresh_from_db()
        self.assertEqual(seen["order"].language, "en")
        self.assertEqual(seen["mail"].to, ["gast@example.com"])

    def test_other_tenant_product_cannot_enter_this_order(self) -> None:
        elders = Product.objects.create(tenant=self.other_tenant, name="Elders", is_active=True)
        key = str(uuid.uuid4())
        response = self.checkout("en", key, lines=[{"product_id": elders.pk, "quantity": 2}])
        self.assertEqual(response.status_code, 400)
        self.assertFalse(Order.objects.filter(idempotency_key=key).exists())

    def test_unknown_language_cookie_falls_back_to_dutch(self) -> None:
        key = str(uuid.uuid4())
        self.assertEqual(self.checkout("xx", key).status_code, 201)
        self.assertEqual(Order.objects.get(idempotency_key=key).language, "nl")
