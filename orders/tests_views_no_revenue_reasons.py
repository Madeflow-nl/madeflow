"""Tests: het scherm waar de bakkerij haar redenen voor "Geen omzet" beheert."""

from __future__ import annotations

from typing import Any

from django.urls import reverse

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from orders.forms_settlement import NoRevenueReasonForm
from orders.models import NoRevenueReason
from orders.services import no_revenue_reasons as reasons


class NoRevenueReasonFormTests(MadeFlowTestCase):
    def test_opslaan_vraagt_een_naam_en_wisselen_een_reden(self) -> None:
        self.assertFalse(NoRevenueReasonForm({"action": "save"}, tenant=self.tenant).is_valid())
        self.assertFalse(NoRevenueReasonForm({"action": "toggle"}, tenant=self.tenant).is_valid())
        self.assertTrue(
            NoRevenueReasonForm({"action": "save", "name": "Proef"}, tenant=self.tenant).is_valid()
        )

    def test_reden_van_een_andere_bakkerij_is_geen_keuze(self) -> None:
        andere = Tenant.objects.create(name="Andere", slug="andere-form")
        vreemd = NoRevenueReason.objects.create(tenant=andere, name="Vreemd")
        form = NoRevenueReasonForm(
            {"action": "toggle", "reason": str(vreemd.pk)}, tenant=self.tenant
        )
        self.assertFalse(form.is_valid())


class NoRevenueReasonViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)

    def _post(self, **data: str) -> Any:
        return self.client.post(reverse("orders:no_revenue_reason_save"), data)

    def test_toevoegen_hernoemen_en_uitzetten(self) -> None:
        response = self._post(action="save", name="Proefbrood")
        self.assertRedirects(
            response, "/settings/facturatie/#geen-omzet-redenen", fetch_redirect_response=False
        )
        nieuw = NoRevenueReason.objects.get(tenant=self.tenant, name="Proefbrood")
        self._post(action="save", name="Proeverij", reason=str(nieuw.pk))
        self._post(action="toggle", reason=str(nieuw.pk))
        nieuw.refresh_from_db()
        self.assertEqual((nieuw.name, nieuw.is_active), ("Proeverij", False))

    def test_dubbele_naam_wijzigt_niets(self) -> None:
        reasons.all_reasons(self.tenant)
        self._post(action="save", name="Gift")
        self.assertEqual(NoRevenueReason.objects.filter(tenant=self.tenant).count(), 5)

    def test_reden_van_een_andere_bakkerij_blijft_staan(self) -> None:
        andere = Tenant.objects.create(name="Andere", slug="andere-view")
        vreemd = NoRevenueReason.objects.create(tenant=andere, name="Vreemd")
        self._post(action="toggle", reason=str(vreemd.pk))
        self._post(action="save", name="Gekaapt", reason=str(vreemd.pk))
        vreemd.refresh_from_db()
        self.assertEqual((vreemd.name, vreemd.is_active), ("Vreemd", True))

    def test_alleen_post(self) -> None:
        self.assertEqual(self.client.get(reverse("orders:no_revenue_reason_save")).status_code, 405)

    def test_tab_facturatie_toont_de_redenen(self) -> None:
        response = self.client.get("/settings/facturatie/")
        self.assertContains(response, "Redenen voor geen omzet")
        self.assertContains(response, 'value="Gift"')
