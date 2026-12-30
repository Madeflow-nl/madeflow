"""Endpoint-tests voor pakbon annuleren + opnieuw lezen (pakbon-intake hardening C2)."""

from __future__ import annotations

from unittest.mock import patch

from django.urls import reverse

from core.test_base import TwoTenantTestCase
from sourcing.models import Levering, LeveringStatus


class PakbonAnnulerenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.levering = Levering.objects.create(tenant=self.tenant, foto="pakbonnen/fake.jpg")

    def _url(self, levering: Levering) -> str:
        return reverse("sourcing:pakbon_annuleren", args=[levering.pk])

    def test_concept_annuleren_ok(self) -> None:
        resp = self.client.post(self._url(self.levering))

        self.assertEqual(resp.status_code, 200, resp.content)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.GEANNULEERD)

    def test_bevestigde_annuleren_400(self) -> None:
        self.levering.status = LeveringStatus.BEVESTIGD
        self.levering.save(update_fields=["status"])

        resp = self.client.post(self._url(self.levering))

        self.assertEqual(resp.status_code, 400)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.BEVESTIGD)

    def test_andere_tenant_404(self) -> None:
        vreemd = Levering.objects.create(tenant=self.other_tenant, foto="pakbonnen/fake.jpg")

        resp = self.client.post(self._url(vreemd))

        self.assertEqual(resp.status_code, 404)
        vreemd.refresh_from_db()
        self.assertEqual(vreemd.status, LeveringStatus.CONCEPT)


class PakbonHerlezenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.levering = Levering.objects.create(
            tenant=self.tenant, status=LeveringStatus.MISLUKT, foto="pakbonnen/fake.jpg"
        )

    def _url(self, levering: Levering) -> str:
        return reverse("sourcing:pakbon_herlezen", args=[levering.pk])

    def test_herlezen_kickt_worker_en_reset_status(self) -> None:
        with patch("sourcing.views_review.kick_parse_pakbon") as kick:
            resp = self.client.post(self._url(self.levering))

        self.assertEqual(resp.status_code, 200, resp.content)
        kick.assert_called_once_with(self.levering.pk)
        self.levering.refresh_from_db()
        self.assertEqual(self.levering.status, LeveringStatus.CONCEPT)

    def test_zonder_foto_400_geen_worker(self) -> None:
        zonder_foto = Levering.objects.create(tenant=self.tenant, status=LeveringStatus.MISLUKT)

        with patch("sourcing.views_review.kick_parse_pakbon") as kick:
            resp = self.client.post(self._url(zonder_foto))

        self.assertEqual(resp.status_code, 400)
        kick.assert_not_called()

    def test_andere_tenant_404(self) -> None:
        vreemd = Levering.objects.create(
            tenant=self.other_tenant, status=LeveringStatus.MISLUKT, foto="pakbonnen/fake.jpg"
        )

        with patch("sourcing.views_review.kick_parse_pakbon") as kick:
            resp = self.client.post(self._url(vreemd))

        self.assertEqual(resp.status_code, 404)
        kick.assert_not_called()
