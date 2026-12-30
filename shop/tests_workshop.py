"""Tests voor de doorverwijzing van /workshop/ en het bewaarde WorkshopAanvraag-model."""

from __future__ import annotations

from django.http import HttpResponse
from django.test import override_settings

from core.test_base import MadeFlowTestCase
from shop.models import WorkshopAanvraag

SHOP_DOMAIN = "testbakkerij.nl"
EXTERN = "https://bakkerij.example.nl/workshop/"


class WorkshopAanvraagModelTest(MadeFlowTestCase):
    """Oude aanvragen blijven bewaard en tenant-gescoopt."""

    def test_aanvraag_is_tenant_scoped(self) -> None:
        WorkshopAanvraag.objects.create(tenant=self.tenant, naam="Sanne", email="s@example.nl")
        self.assertEqual(WorkshopAanvraag.objects.for_tenant(self.tenant).count(), 1)


@override_settings(ALLOWED_HOSTS=["*"])
class WorkshopDoorverwijzingTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = SHOP_DOMAIN
        self.tenant.save(update_fields=["domain"])

    def _get(self) -> HttpResponse:
        return self.client.get("/workshop/", HTTP_HOST=SHOP_DOMAIN)  # type: ignore[return-value]

    def test_met_externe_url_permanent_door(self) -> None:
        with override_settings(WORKSHOP_EXTERNE_URL={self.tenant.slug: EXTERN}):
            response = self._get()
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], EXTERN)

    def test_zonder_externe_url_404(self) -> None:
        with override_settings(WORKSHOP_EXTERNE_URL={}):
            self.assertEqual(self._get().status_code, 404)

    def test_externe_url_van_andere_tenant_geeft_404(self) -> None:
        with override_settings(WORKSHOP_EXTERNE_URL={"andere-bakker": EXTERN}):
            self.assertEqual(self._get().status_code, 404)

    def test_post_niet_toegestaan(self) -> None:
        with override_settings(WORKSHOP_EXTERNE_URL={self.tenant.slug: EXTERN}):
            response = self.client.post("/workshop/", {"naam": "x"}, HTTP_HOST=SHOP_DOMAIN)
        self.assertEqual(response.status_code, 405)
        self.assertEqual(WorkshopAanvraag.objects.count(), 0)
