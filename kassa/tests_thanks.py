"""Tests voor de QR-bedankpagina read-side (COMMIT_3 van #5).

Dekt de states (paid/pending/pending_slow/failed/not_found), de
media-fallback-keten, de review-knop, de afhaalregel, tenant-isolatie,
het query-plafond en de expliciete geen-PII-assertie.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.middleware import TenantRoutingMiddleware
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from core.test_utils import TempMediaMixin
from orders.models import Order, OrderLine
from payments.models import Payment
from products.models import Product, ProductPrice

# Query-budget van de betaalde bedankpagina (exact, plafond-stijl zoals
# tests_order_detail_cohesie): order-lookup + payment + order.tenant +
# bonregels (1 query, select_related product) = 4 voor de read-side zelf;
# de rest komt van site-brede context processors op de render (brandkit/
# bakerysettings, maintenance-state, pagina-nav, pickup-locaties, sessie).
# + 1: is de verkoop in delen betaald (betaalwijze op de bon)
THANKS_QUERY_BUDGET = 13


def _make_image_upload(name: str = "welkom.jpg") -> SimpleUploadedFile:
    from PIL import Image

    img = Image.new("RGB", (40, 30), color="green")
    buf = BytesIO()
    img.save(buf, format="JPEG")
    buf.seek(0)
    return SimpleUploadedFile(name=name, content=buf.read(), content_type="image/jpeg")


class ThanksPageTestsBase(TempMediaMixin, MadeFlowTestCase):
    """Gedeelde fixtures: kassa-host, product en een order-factory."""

    def setUp(self) -> None:
        super().setUp()
        # BrandKit.load cachet instances; locmem-cache overleeft test-isolatie.
        cache.clear()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        self.product = Product.objects.create(
            tenant=self.tenant, name="Zuurdesem wit", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )
        self.web = Client()  # anoniem: dit is de klant-telefoon

    def tearDown(self) -> None:
        cache.clear()
        super().tearDown()

    def _order(
        self,
        *,
        fulfilment_type: str = "counter",
        payment_status: str = "paid",
        payment_created_ago_seconds: int = 0,
        with_payment: bool = True,
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            pickup_date=timezone.localdate() if fulfilment_type == "pickup" else None,
            fulfilment_type=fulfilment_type,
            payment_method="mollie",
            total=Decimal("7.00"),
            total_tax=Decimal("0.58"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=Decimal("3.21"),
            total_price=Decimal("6.42"),
            total_tax=Decimal("0.58"),
            tax_rate=Decimal("0.0900"),
        )
        if with_payment:
            payment = Payment.objects.create(
                order=order,
                method="ideal",
                amount=Decimal("7.00"),
                status=payment_status,
                paid_at=timezone.now() if payment_status == "paid" else None,
            )
            if payment_created_ago_seconds:
                Payment.objects.filter(pk=payment.pk).update(
                    created_at=timezone.now() - timedelta(seconds=payment_created_ago_seconds)
                )
        return order

    def _get(self, order: Order) -> Any:
        return self.web.get(f"/betaald/{order.tracking_token}/", HTTP_HOST=self.kassa_host)


@override_settings(ALLOWED_HOSTS=["*"])
class ThanksPagePaidTests(ThanksPageTestsBase):
    def test_paid_order_toont_bon_zonder_pii(self) -> None:
        order = self._order()
        resp = self._get(order)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Betaald", html)
        self.assertIn("Zuurdesem wit", html)
        self.assertIn("7,00", html)
        self.assertIn("iDEAL", html)
        self.assertIn(order.order_number or "", html)
        # Expliciete geen-PII-asserties (misbruikscenario uit de spec).
        self.assertNotIn(self.customer.name, html)
        for veld in ("billing_name", "billing_email", "billing_phone"):
            waarde = getattr(order, veld, "") or ""
            if waarde:
                self.assertNotIn(waarde, html)

    def test_counter_order_geen_afhaalregel(self) -> None:
        order = self._order(fulfilment_type="counter")
        html = self._get(order).content.decode()
        self.assertNotIn("Afhalen:", html)

    def test_pickup_order_toont_afhaalregel(self) -> None:
        order = self._order(fulfilment_type="pickup")
        html = self._get(order).content.decode()
        self.assertIn("Afhalen:", html)

    def test_review_knop_alleen_bij_review_url(self) -> None:
        order = self._order()
        html = self._get(order).content.decode()
        self.assertNotIn("Laat een review achter", html)

        brandkit = BrandKit.load(self.tenant)
        brandkit.review_url = "https://example.com/review"
        brandkit.save()
        html = self._get(order).content.decode()
        self.assertIn("Laat een review achter", html)
        self.assertIn("https://example.com/review", html)

    def test_review_knop_via_google_koppeling_fallback(self) -> None:
        order = self._order()
        self.tenant.google_place_id = "ChIJabc123"
        self.tenant.save()
        html = self._get(order).content.decode()
        self.assertIn("Laat een review achter", html)
        self.assertIn("writereview", html)

    def test_media_fallback_keten(self) -> None:
        order = self._order()
        brandkit = BrandKit.load(self.tenant)

        # Geen media: geen video, geen welkom-foto (logo-tak).
        html = self._get(order).content.decode()
        self.assertNotIn("<video", html)

        # Alleen welkom-foto -> img.
        brandkit.welcome_image = _make_image_upload()
        brandkit.save()
        html = self._get(order).content.decode()
        self.assertNotIn("<video", html)
        self.assertIn("k-media-img", html)

        # Filmpje wint van de foto; de foto wordt poster.
        brandkit.thanks_video = SimpleUploadedFile(
            "bedankt.mp4", b"\x00\x00\x00\x18ftypisom" + b"\x00" * 244, content_type="video/mp4"
        )
        brandkit.save()
        html = self._get(order).content.decode()
        self.assertIn("<video", html)
        self.assertIn("muted", html)
        self.assertIn("playsinline", html)
        self.assertIn("poster=", html)

    def test_query_plafond(self) -> None:
        order = self._order()
        BrandKit.load(self.tenant)  # vul de brandkit-cache zoals in productie
        with self.assertNumQueries(THANKS_QUERY_BUDGET):
            resp = self._get(order)
        self.assertEqual(resp.status_code, 200)


@override_settings(ALLOWED_HOSTS=["*"])
class ThanksPageStateTests(ThanksPageTestsBase):
    def test_pending_toont_wachten_met_refresh_geen_bon(self) -> None:
        order = self._order(payment_status="pending")
        resp = self._get(order)
        html = resp.content.decode()
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Je betaling wordt verwerkt", html)
        self.assertIn('http-equiv="refresh"', html)
        self.assertNotIn("Zuurdesem wit", html)  # fail-closed: nooit bon bij pending

    def test_pending_slow_stopt_met_verversen(self) -> None:
        order = self._order(payment_status="pending", payment_created_ago_seconds=180)
        html = self._get(order).content.decode()
        self.assertIn("duurt langer dan verwacht", html)
        self.assertNotIn('http-equiv="refresh"', html)

    def test_failed_toont_mislukt_kaart_zonder_bon(self) -> None:
        order = self._order(payment_status="failed")
        html = self._get(order).content.decode()
        self.assertIn("Betaling niet gelukt", html)
        self.assertNotIn("Zuurdesem wit", html)

    def test_random_token_geeft_404_kaart(self) -> None:
        resp = self.web.get(f"/betaald/{uuid4()}/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 404)
        self.assertIn("niet (meer) geldig", resp.content.decode())

    def test_tokenloze_route_blijft_kale_kaart(self) -> None:
        resp = self.web.get("/betaald/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        self.assertIn("Je kunt dit scherm sluiten", resp.content.decode())


_SEND_RECEIPT_PATH = "kassa.services.thanks.enqueue_receipt"


@override_settings(ALLOWED_HOSTS=["*"])
class ThanksMailTests(ThanksPageTestsBase):
    """Bon-per-e-mail: Form aan de buitendeur, guards in mail_receipt (COMMIT_4)."""

    def _post(self, order: Order, email: str) -> Any:
        return self.web.post(
            f"/betaald/{order.tracking_token}/",
            {"email": email},
            HTTP_HOST=self.kassa_host,
        )

    @patch(_SEND_RECEIPT_PATH, return_value=True)
    def test_happy_mail_prg_en_verstuurd_staat(self, mock_send: MagicMock) -> None:
        order = self._order()
        resp = self._post(order, "klant@example.com")
        self.assertEqual(resp.status_code, 302)  # PRG
        mock_send.assert_called_once_with(order, "klant@example.com")
        order.refresh_from_db()
        self.assertEqual(order.receipt_email, "klant@example.com")

        html = self._get(order).content.decode()
        self.assertIn("Je ontvangt de bon in je mailbox (klant@example.com)", html)
        self.assertNotIn("Mail mijn bon", html)  # knop weg in verzonden-staat

    @patch(_SEND_RECEIPT_PATH, return_value=True)
    def test_invalid_email_inline_fout_geen_mail(self, mock_send: MagicMock) -> None:
        order = self._order()
        resp = self._post(order, "geen-adres")
        self.assertEqual(resp.status_code, 200)  # geen redirect
        self.assertIn("Vul een geldig e-mailadres in", resp.content.decode())
        mock_send.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.receipt_email, "")

    @patch(_SEND_RECEIPT_PATH, return_value=True)
    def test_dubbel_verzoek_dedupe_geen_tweede_mail(self, mock_send: MagicMock) -> None:
        order = self._order()
        self._post(order, "klant@example.com")
        resp = self._post(order, "ander@example.com")
        self.assertEqual(resp.status_code, 302)
        mock_send.assert_called_once()  # tweede POST mailt NIET
        order.refresh_from_db()
        self.assertEqual(order.receipt_email, "klant@example.com")

    @patch(_SEND_RECEIPT_PATH, return_value=True)
    def test_onbetaalde_order_service_guard_weigert(self, mock_send: MagicMock) -> None:
        from kassa.services.thanks import ReceiptMailError, mail_receipt

        order = self._order(payment_status="pending")
        # Laag 2: directe service-call (vangnet).
        with self.assertRaises(ReceiptMailError):
            mail_receipt(order, "klant@example.com")
        # Laag 1+2 via de view: POST -> geen mail, geen crash.
        resp = self._post(order, "klant@example.com")
        self.assertEqual(resp.status_code, 302)
        mock_send.assert_not_called()
        order.refresh_from_db()
        self.assertEqual(order.receipt_email, "")

    def test_receipt_email_al_bekend_toont_verstuurd(self) -> None:
        order = self._order()
        Order.objects.filter(pk=order.pk).update(receipt_email="kassa@example.com")
        html = self._get(order).content.decode()
        self.assertIn("Je ontvangt de bon in je mailbox (kassa@example.com)", html)

    @patch(_SEND_RECEIPT_PATH, return_value=True)
    def test_post_random_token_geeft_404_geen_mail(self, mock_send: MagicMock) -> None:
        resp = self.web.post(
            f"/betaald/{uuid4()}/", {"email": "klant@example.com"}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 404)
        mock_send.assert_not_called()

    @override_settings(RATELIMIT_ENABLE=True)
    @patch(_SEND_RECEIPT_PATH, return_value=True)
    def test_ratelimit_blokkeert_na_5_posts(self, mock_send: MagicMock) -> None:
        order = self._order(payment_status="pending")  # guard houdt mail tegen
        for _ in range(5):
            resp = self._post(order, "klant@example.com")
            self.assertEqual(resp.status_code, 302)
        resp = self._post(order, "klant@example.com")
        self.assertEqual(resp.status_code, 403)

    def test_mail_blok_niet_op_pending_pagina(self) -> None:
        order = self._order(payment_status="pending")
        html = self._get(order).content.decode()
        self.assertNotIn("Mail mijn bon", html)


@override_settings(ALLOWED_HOSTS=["*"])
class ThanksPageTenantIsolationTests(TempMediaMixin, TwoTenantTestCase):
    """Token van tenant A op het domein van tenant B -> 404."""

    def setUp(self) -> None:
        super().setUp()
        cache.clear()

    def tearDown(self) -> None:
        cache.clear()
        super().tearDown()

    def test_token_andere_tenant_geeft_404(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            fulfilment_type="counter",
            payment_method="mollie",
            total=Decimal("3.50"),
        )
        OrderLine.objects.create(
            order=order,
            product=product,
            quantity=1,
            unit_price=Decimal("3.21"),
            total_price=Decimal("3.21"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.0900"),
        )
        Payment.objects.create(
            order=order,
            method="ideal",
            amount=Decimal("3.50"),
            status="paid",
            paid_at=timezone.now(),
        )

        self.other_tenant.domain = "anderebakker.nl"
        self.other_tenant.save(update_fields=["domain"])
        TenantRoutingMiddleware.invalidate_cache()

        resp = Client().get(f"/betaald/{order.tracking_token}/", HTTP_HOST="kassa.anderebakker.nl")
        self.assertEqual(resp.status_code, 404)
