"""Tests voor de printbare ophaalpunt-QR-poster (COMMIT_6, bakker-kant).

Fail-closed: 404 als de self-service-vlag uit staat; bij aan rendert de poster
met de QR + de publieke URL. Owner-only erft de view van het backoffice-auth-
patroon (login + ROLE_OWNER).
"""

from __future__ import annotations

from django.urls import reverse

from core.test_base import MadeFlowTestCase


class OphaalpuntQrPrintTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:ophaalpunt-qr-print")

    def test_404_when_disabled(self) -> None:
        # Vlag staat default uit -> fail-closed.
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 404)

    def test_200_with_qr_when_enabled(self) -> None:
        self.tenant.selfservice_pickup_enabled = True
        self.tenant.save(update_fields=["selfservice_pickup_enabled"])
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "settings/ophaalpunt_qr_print.html")
        # QR als SVG data-URI + de publieke ophaalpunt-URL op de poster.
        self.assertContains(resp, "data:image/svg+xml")
        self.assertContains(resp, "/ophaalpunt/")
