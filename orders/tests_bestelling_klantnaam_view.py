"""Klantnaam op een bestelling: formulier en scherm (docs/features/bestelling-klantnaam.md)."""

from __future__ import annotations

from typing import Any

from django.urls import reverse

from core.models import TenantStaff
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.forms_klantnaam import BestellingKlantnaamForm
from orders.models import Order
from orders.tests_services_bestelling_klantnaam import _order


class BestellingKlantnaamFormTests(MadeFlowTestCase):
    def test_lege_naam_is_ongeldig(self) -> None:
        self.assertFalse(BestellingKlantnaamForm({"naam": "  "}, tenant=self.tenant).is_valid())

    def test_te_lange_naam_is_ongeldig(self) -> None:
        self.assertFalse(
            BestellingKlantnaamForm({"naam": "x" * 256}, tenant=self.tenant).is_valid()
        )

    def test_naam_wordt_geschoond(self) -> None:
        form = BestellingKlantnaamForm({"naam": " Kees "}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["naam"], "Kees")


class BestellingKlantnaamViewTests(TwoTenantTestCase):
    def _post(self, order: Order, naam: str) -> Any:
        return self.client.post(reverse("orders:klantnaam", args=[order.pk]), {"naam": naam})

    def test_post_wijzigt_naam_en_gaat_terug_naar_de_bestelling(self) -> None:
        order = _order(self.tenant, self.customer)
        resp = self._post(order, "Kees Zandbergen")
        self.assertRedirects(
            resp, reverse("orders:detail", args=[order.pk]), fetch_redirect_response=False
        )
        order.refresh_from_db()
        self.assertEqual(order.billing_name, "Kees Zandbergen")

    def test_bestelpagina_toont_het_bewerkveld(self) -> None:
        order = _order(self.tenant, self.customer)
        resp = self.client.get(reverse("orders:detail", args=[order.pk]))
        self.assertContains(resp, reverse("orders:klantnaam", args=[order.pk]))

    def test_lege_naam_geeft_melding_en_wijzigt_niets(self) -> None:
        order = _order(self.tenant, self.customer)
        self._post(order, "")
        order.refresh_from_db()
        self.assertEqual(order.billing_name, "Cees Zandbergen")

    def test_kassamedewerker_mag_niet(self) -> None:
        TenantStaff.objects.filter(pk=self.staff.pk).update(role=TenantStaff.ROLE_CASHIER)
        order = _order(self.tenant, self.customer)
        resp = self._post(order, "Kees Zandbergen")
        self.assertIn(resp.status_code, (302, 403))
        order.refresh_from_db()
        self.assertEqual(order.billing_name, "Cees Zandbergen")

    def test_andere_bakkerij_kan_de_naam_niet_wijzigen(self) -> None:
        order = _order(self.tenant, self.customer)
        resp = self.other_client.post(
            reverse("orders:klantnaam", args=[order.pk]),
            {"naam": "Indringer"},
            HTTP_HOST=self.OTHER_DOMAIN,
        )
        self.assertEqual(resp.status_code, 404)
        order.refresh_from_db()
        self.assertEqual(order.billing_name, "Cees Zandbergen")
