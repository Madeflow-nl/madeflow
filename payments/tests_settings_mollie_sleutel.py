"""Kaart "Mollie koppelen" op Instellingen > Betalingen (PLAN_BACKOFFICE_OPRUIMEN COMMIT_3).

Altijd zichtbaar voor de eigenaar (productowner, 29 nov 2026: 1a), ook zonder eigen sleutel.
Opslaan loopt via ``payments.services_mollie_sleutel`` (fail-closed live-check).
"""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import User
from django.http import HttpResponseBase
from django.test import Client, override_settings
from django.urls import reverse

from core.models import ActivityLog, Tenant, TenantStaff
from core.test_base import TwoTenantTestCase

_GOED = "live_aBcD1234567890aBcD1234567890xy"
_VERIFY = "payments.services_mollie_sleutel.verify_mollie_api_key"


@override_settings(ROOT_URLCONF="bakery_backoffice.urls")
class MollieSleutelKaartTests(TwoTenantTestCase):
    def _url(self) -> str:
        return reverse("core:settings_tab", kwargs={"tab": "betalingen"})

    def _post(self, sleutel: str, client: Client | None = None) -> HttpResponseBase:
        return (client or self.client).post(
            self._url(), {"mollie_key_form": "1", "mollie_api_key": sleutel}, follow=True
        )

    def _sleutel(self) -> str:
        return Tenant.objects.get(pk=self.tenant.pk).mollie_api_key or ""

    def test_kaart_staat_er_ook_zonder_sleutel(self) -> None:
        resp = self.client.get(self._url())
        self.assertContains(resp, 'name="mollie_key_form"')
        self.assertContains(resp, "Mollie koppelen")

    def test_werkende_sleutel_wordt_opgeslagen(self) -> None:
        with patch(_VERIFY, return_value=True):
            resp = self._post(_GOED)
        self.assertEqual(self._sleutel(), _GOED)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="mollie_sleutel_ingesteld"
            ).exists()
        )
        self.assertContains(resp, "Mollie is gekoppeld")

    def test_sleutel_komt_nooit_terug_in_de_pagina(self) -> None:
        Tenant.objects.filter(pk=self.tenant.pk).update(mollie_api_key=_GOED)
        resp = self.client.get(self._url())
        self.assertNotContains(resp, _GOED)
        self.assertContains(resp, _GOED[-4:])

    def test_geweigerde_sleutel_blijft_weg_met_melding(self) -> None:
        with patch(_VERIFY, return_value=False):
            resp = self._post(_GOED)
        self.assertEqual(self._sleutel(), "")
        self.assertContains(resp, "werkt niet bij Mollie")

    def test_verkeerde_vorm_vraagt_mollie_niets(self) -> None:
        with patch(_VERIFY, return_value=True) as verify:
            resp = self._post("geen-sleutel")
        verify.assert_not_called()
        self.assertEqual(self._sleutel(), "")
        # Meldingen gaan via escapejs naar een toast; een streepje wordt dan \u002D.
        self.assertContains(resp, "geen geldige Mollie")

    def test_medewerker_kan_geen_sleutel_zetten(self) -> None:
        medewerker = User.objects.create_user(username="medewerker", password="x")
        TenantStaff.objects.create(
            user=medewerker, tenant=self.tenant, role=TenantStaff.ROLE_EMPLOYEE
        )
        client = Client()
        client.login(username="medewerker", password="x")
        with patch(_VERIFY, return_value=True):
            client.post(self._url(), {"mollie_key_form": "1", "mollie_api_key": _GOED})
        self.assertEqual(self._sleutel(), "")

    def test_zonder_csrf_wordt_niets_opgeslagen(self) -> None:
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        with patch(_VERIFY, return_value=True):
            resp = client.post(self._url(), {"mollie_key_form": "1", "mollie_api_key": _GOED})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self._sleutel(), "")
