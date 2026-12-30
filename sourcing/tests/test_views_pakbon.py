"""Tests voor de pakbon-upload-view (sourcing C4b).

Tenant-scoped; de achtergrond-kick wordt gemockt (geen subprocess in de test).
"""

from __future__ import annotations

import tempfile
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from django.urls import reverse

from core.test_base import MadeFlowTestCase
from core.tests_upload_fixtures import upload_jpeg
from sourcing.models import Levering, LeveringStatus


@override_settings(MEDIA_ROOT=tempfile.mkdtemp())
class PakbonUploadViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("sourcing:pakbon_upload")

    def test_upload_creates_concept_levering_and_kicks_worker(self) -> None:
        foto = upload_jpeg("pakbon.jpg")

        with patch("sourcing.services.bon_aanbieden.kick_parse_pakbon") as kick:
            resp = self.client.post(self.url, {"foto": foto})

        self.assertEqual(resp.status_code, 201, resp.content)
        levering = Levering.objects.get()
        self.assertEqual(levering.tenant, self.tenant)
        self.assertEqual(levering.status, LeveringStatus.CONCEPT)
        self.assertTrue(levering.foto)
        kick.assert_called_once_with(levering.pk)

    def test_rejects_non_image(self) -> None:
        bad = SimpleUploadedFile("x.txt", b"hi", content_type="text/plain")

        with patch("sourcing.services.bon_aanbieden.kick_parse_pakbon"):
            resp = self.client.post(self.url, {"foto": bad})

        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Levering.objects.count(), 0)

    def test_requires_authentication(self) -> None:
        resp = Client().post(self.url, {})

        self.assertIn(resp.status_code, (302, 403))
