"""Tests voor de publieke contact-view.

Twee dingen liggen hier vast: waar de bezoeker na het versturen landt, en dat
die bestemming niet naar een vreemde site kan wijzen.
"""

from __future__ import annotations

from unittest.mock import patch

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from shop.models import ContactBericht


@override_settings(ROOT_URLCONF="shop.urls")
class ContactVersturenTest(MadeFlowTestCase):
    """De view slaat op, mailt en stuurt terug naar de pagina."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "bakker@voorbeeld.nl"
        self.tenant.save()
        self.url = "/contact/versturen/"

    def _post(self, **extra: str):  # type: ignore[no-untyped-def]
        gegevens = {
            "naam": "Marieke",
            "email": "marieke@voorbeeld.nl",
            "bericht": "Wanneer zijn jullie open?",
        }
        gegevens.update(extra)
        with patch("shop.services.contact.send_email", return_value=True):
            return self.client.post(self.url, gegevens)

    def test_bericht_wordt_opgeslagen(self) -> None:
        self._post()

        self.assertEqual(ContactBericht.objects.filter(tenant=self.tenant).count(), 1)

    def test_bezoeker_landt_terug_op_de_pagina(self) -> None:
        response = self._post(terug="/contact/")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/contact/")

    def test_een_vreemde_bestemming_wordt_genegeerd(self) -> None:
        """Een open redirect is een phishing-ingang."""
        response = self._post(terug="https://kwaadaardig.nl/inloggen")

        self.assertEqual(response.status_code, 302)
        self.assertNotIn("kwaadaardig.nl", response["Location"])

    def test_zonder_bestemming_terug_naar_de_homepage(self) -> None:
        response = self._post()

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response["Location"], "/")

    def test_onvolledig_bericht_wordt_niet_opgeslagen(self) -> None:
        self._post(bericht="")

        self.assertEqual(ContactBericht.objects.filter(tenant=self.tenant).count(), 0)

    def test_spam_wordt_niet_opgeslagen(self) -> None:
        self._post(website="http://spam.nl")

        self.assertEqual(ContactBericht.objects.filter(tenant=self.tenant).count(), 0)

    def test_get_wordt_geweigerd(self) -> None:
        """Er is geen losse contactpagina; het formulier hoort bij een blok."""
        response = self.client.get(self.url)

        self.assertEqual(response.status_code, 405)
