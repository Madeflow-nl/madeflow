"""Tests voor de archief-endpoints (massabalans-archief C4).

Twee voordeuren: handmatig archiveren (JSON-POST, bakker-rol, log_activity) en een auth-gated
download van de bevroren PDF (tenant-scoped, nooit kale media-URL). De serializer-validatie
zelf staat in ``test_serializers_massabalans_archief.py``.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from unittest import mock

from django.core.files.base import ContentFile
from django.http import HttpResponse
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.models import ActivityLog, TenantStaff
from core.test_base import AgendaEnBioAanMixin, FrozenTimeMixin, TwoTenantTestCase
from sourcing.models import MassabalansArchief
from sourcing.tests.test_services_massabalans import IN_PERIODE, MassabalansTestMixin

MEI_START = date(2026, 5, 1)
MEI_END = date(2026, 5, 31)


class MassabalansArchiveerEndpointTests(
    AgendaEnBioAanMixin, MassabalansTestMixin, FrozenTimeMixin, TwoTenantTestCase
):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()
        self._levering(Decimal("50000"), "g", IN_PERIODE)
        self._order(qty=2, status="completed", production_date=IN_PERIODE)
        self.url = reverse("sourcing:massabalans_archiveer")

    def _post(self, client: Client, start: str, end: str) -> HttpResponse:
        resp = client.post(
            self.url,
            data=json.dumps({"periode_start": start, "periode_end": end}),
            content_type="application/json",
        )
        return resp  # type: ignore[return-value]

    def test_post_maakt_archief_en_logt(self) -> None:
        resp = self._post(self.client, "2026-05-01", "2026-05-31")
        self.assertEqual(resp.status_code, 201)

        archieven = MassabalansArchief.objects.for_tenant(self.tenant)
        self.assertEqual(archieven.count(), 1)
        archief = archieven.get()
        self.assertEqual(archief.periode_start, MEI_START)
        self.assertEqual(archief.periode_end, MEI_END)
        self.assertEqual(json.loads(resp.content)["id"], archief.pk)

        self.assertTrue(
            ActivityLog.objects.for_tenant(self.tenant)
            .filter(action="massabalans_gearchiveerd", target_id=archief.pk)
            .exists()
        )

    def test_lege_niet_bio_periode_400(self) -> None:
        """De service is fail-closed (None bij lege/niet-bio) -> de view geeft 400, geen rij."""
        with mock.patch("sourcing.views_massabalans.archiveer_massabalans", return_value=None):
            resp = self._post(self.client, "2026-05-01", "2026-05-31")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(MassabalansArchief.objects.for_tenant(self.tenant).count(), 0)

    def test_omgekeerde_periode_400(self) -> None:
        resp = self._post(self.client, "2026-05-31", "2026-05-01")
        self.assertEqual(resp.status_code, 400)

    def test_niet_bakker_403(self) -> None:
        cashier = self._cashier_client()
        resp = self._post(cashier, "2026-05-01", "2026-05-31")
        self.assertEqual(resp.status_code, 403)

    def _cashier_client(self) -> Client:
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(username="kassa", password="kassa123")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassa", password="kassa123")
        return client


class MassabalansArchiefDownloadTests(
    AgendaEnBioAanMixin, MassabalansTestMixin, FrozenTimeMixin, TwoTenantTestCase
):
    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()
        self._levering(Decimal("50000"), "g", IN_PERIODE)
        from sourcing.services.massabalans_archief import archiveer_massabalans

        archief = archiveer_massabalans(self.tenant, MEI_START, MEI_END)
        assert archief is not None
        self.archief = archief

    def _download_url(self, pk: int) -> str:
        return reverse("sourcing:massabalans_archief_download", args=[pk])

    def test_eigen_archief_200_pdf(self) -> None:
        resp = self.client.get(self._download_url(self.archief.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")

    def test_andermans_archief_404(self) -> None:
        andermans = MassabalansArchief.objects.create(
            tenant=self.other_tenant,
            periode_start=MEI_START,
            periode_end=MEI_END,
            periode_label="Mei 2026",
            gegenereerd_at=timezone.now(),
            data=[],
        )
        andermans.pdf_file.save("x.pdf", ContentFile(b"%PDF-1.4 test"), save=True)
        resp = self.client.get(self._download_url(andermans.pk))
        self.assertEqual(resp.status_code, 404)

    def test_niet_ingelogd_redirect(self) -> None:
        anon = Client()
        resp = anon.get(self._download_url(self.archief.pk))
        self.assertIn(resp.status_code, (301, 302))

    def test_niet_bakker_403(self) -> None:
        from django.contrib.auth import get_user_model

        user = get_user_model().objects.create_user(username="kassa2", password="kassa123")
        TenantStaff.objects.create(user=user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassa2", password="kassa123")
        resp = client.get(self._download_url(self.archief.pk))
        self.assertEqual(resp.status_code, 403)


class MassabalansArchiefSectieRenderTests(
    AgendaEnBioAanMixin, MassabalansTestMixin, FrozenTimeMixin, TwoTenantTestCase
):
    """Read-side check: het massabalans-scherm toont de archief-sectie + download-link."""

    def setUp(self) -> None:
        super().setUp()
        self._maak_bio_product()
        self._levering(Decimal("50000"), "g", IN_PERIODE)
        from sourcing.services.massabalans_archief import archiveer_massabalans

        self.archief = archiveer_massabalans(self.tenant, MEI_START, MEI_END)
        self.url = reverse("sourcing:massabalans_page")

    def test_archief_sectie_en_download_link_renderen(self) -> None:
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("Archief", html)
        self.assertIn("Archiveer deze periode nu", html)
        assert self.archief is not None
        self.assertIn(
            reverse("sourcing:massabalans_archief_download", args=[self.archief.pk]), html
        )

    def test_andermans_archief_niet_zichtbaar(self) -> None:
        andermans = MassabalansArchief.objects.create(
            tenant=self.other_tenant,
            periode_start=MEI_START,
            periode_end=MEI_END,
            periode_label="Geheim Andermans",
            gegenereerd_at=timezone.now(),
            data=[],
        )
        resp = self.client.get(self.url)
        self.assertNotContains(resp, "Geheim Andermans")
        self.assertNotContains(
            resp, reverse("sourcing:massabalans_archief_download", args=[andermans.pk])
        )
