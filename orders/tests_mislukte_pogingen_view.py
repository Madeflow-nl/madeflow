"""Pagina Bestellingen > Mislukte bestelpogingen: rechten, periode, copy, escaping."""

from __future__ import annotations

from typing import Any

from django.urls import reverse

from core.models import TenantStaff
from orders.tests_services_mislukte_pogingen import MisluktePogingenBasis, _om


class MisluktePogingenViewTests(MisluktePogingenBasis):
    def _get(self, **params: str) -> Any:
        return self.client.get(
            reverse("orders:mislukte_pogingen"),
            params,
            HTTP_HOST=self.tenant.get_backoffice_domain(),
        )

    def test_lijst_met_bekende_klant_gast_en_botteller(self) -> None:
        self._poging(_om(5, 10, 1), klant=self.customer)
        self._poging(_om(6, 9, 0), email="anna@example.nl", naam="Anna")
        self._bot(_om(6, 3, 0))
        resp = self._get()
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Boerderij De Wilg")
        self.assertContains(resp, "Bekende klant")
        self.assertContains(resp, "Nieuwe gast")
        self.assertContains(resp, "mailto:anna@example.nl")
        self.assertContains(resp, f"/customers/{self.customer.pk}/?tab=tijdlijn")
        self.assertContains(resp, "1 poging van een bot niet getoond.")
        self.assertContains(resp, "Mislukte bestelpogingen")  # paginatitel

    def test_lege_periode(self) -> None:
        self._poging(_om(1, 9, 0), email="oud@x.nl")
        resp = self._get(periode="vandaag")
        self.assertContains(resp, "Geen mislukte bestelpogingen in deze periode.")
        self.assertNotContains(resp, "oud@x.nl")

    def test_html_in_naam_wordt_tekst(self) -> None:
        self._poging(_om(6, 9, 0), email="a@x.nl", naam="<script>x()</script>")
        resp = self._get()
        self.assertNotContains(resp, "<script>x()</script>")
        self.assertContains(resp, "&lt;script&gt;")

    def test_niet_ingelogd_gaat_naar_login(self) -> None:
        self.client.logout()
        resp = self._get()
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/login/", resp["Location"])

    def test_kassarol_heeft_geen_toegang_en_ziet_geen_menu_item(self) -> None:
        TenantStaff.objects.filter(user=self.user, tenant=self.tenant).update(
            role=TenantStaff.ROLE_CASHIER
        )
        self.assertEqual(self._get().status_code, 403)
        resp = self.client.get(
            reverse("orders:list"), HTTP_HOST=self.tenant.get_backoffice_domain()
        )
        self.assertContains(resp, reverse("orders:list"))  # de kassarol ziet het menu wel
        self.assertNotContains(resp, reverse("orders:mislukte_pogingen"))

    def test_andere_tenant_ziet_niets(self) -> None:
        self._poging(_om(6, 9, 0), tenant=self.other_tenant, email="geheim@x.nl")
        self.assertNotContains(self._get(), "geheim@x.nl")
