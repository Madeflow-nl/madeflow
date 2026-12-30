"""Bedank-filmpje op de webshop-bevestigingspagina (COMMIT_3).

Hits de confirmation-view, dus ``TwoTenantTestCase`` (host->tenant-routing +
tenant-isolatie) - een ``MadeFlowTestCase``-subclass.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import TwoTenantTestCase
from orders.models import Order


@override_settings(ALLOWED_HOSTS=["*"])
class ConfirmationThanksVideoTests(TwoTenantTestCase):
    """Filmpje i.p.v. het vinkje op /bevestiging/; de confetti blijft altijd staan."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_number="CONF-200",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            total_tax=Decimal("0.90"),
            status="confirmed",
            tracking_token=uuid.uuid4(),
        )
        self.brandkit_pk = BrandKit.load(self.tenant).pk
        self.url = f"/bevestiging/{self.order.tracking_token}/"

    def tearDown(self) -> None:
        cache.clear()  # BrandKit.load cachet; voorkom kruisbesmetting tussen tests

    def _set_thanks_video(self, value: str, *, brandkit_pk: int | None = None) -> None:
        """Zet thanks_video rauw (geen save/processing) en leeg de cache zodat de view vers leest."""
        BrandKit.objects.filter(pk=brandkit_pk or self.brandkit_pk).update(thanks_video=value)
        cache.clear()

    def test_geen_filmpje_toont_vinkje(self) -> None:
        resp = self.client.get(self.url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "status-icon success")
        self.assertNotContains(resp, "<video")
        self.assertContains(resp, "confetti-container")

    def test_mp4_toont_video_i_p_v_vinkje(self) -> None:
        self._set_thanks_video("branding/thanks/clip.mp4")
        resp = self.client.get(self.url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(resp, "<video")
        self.assertContains(resp, "branding/thanks/clip.mp4")
        self.assertNotContains(resp, "status-icon success")  # vinkje verdwenen
        self.assertContains(resp, "confetti-container")  # confetti blijft

    def test_gif_toont_img_geen_video(self) -> None:
        self._set_thanks_video("branding/thanks/anim.gif")
        resp = self.client.get(self.url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertNotContains(resp, "<video")
        self.assertContains(resp, "branding/thanks/anim.gif")
        self.assertNotContains(resp, "status-icon success")
        self.assertContains(resp, "confetti-container")

    def test_context_heeft_video_url(self) -> None:
        self._set_thanks_video("branding/thanks/clip.mp4")
        resp = self.client.get(self.url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertTrue(resp.context["thanks_video_url"].endswith("branding/thanks/clip.mp4"))

    def test_welkomfoto_alleen_toont_geen_video_maar_vinkje(self) -> None:
        # Geen thanks_video, wel een welkom-foto: op de webshop blijft het vinkje (verschilt
        # bewust van de kassa-QR-pagina, die de welkom-foto wel als terugval toont).
        BrandKit.objects.filter(pk=self.brandkit_pk).update(welcome_image="branding/welcome/w.jpg")
        cache.clear()
        resp = self.client.get(self.url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(resp, "status-icon success")
        self.assertNotContains(resp, "<video")
        self.assertNotContains(resp, "branding/welcome/w.jpg")

    def test_tenant_isolatie_geen_video_lek(self) -> None:
        other_pk = BrandKit.load(self.other_tenant).pk
        self._set_thanks_video("branding/thanks/leak.mp4", brandkit_pk=other_pk)
        resp = self.client.get(self.url, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertNotContains(resp, "leak.mp4")
        self.assertNotContains(resp, "<video")
        self.assertContains(resp, "status-icon success")
