"""Losse kassapagina's met een eigen <head> laden de JS-taalcatalogus als eerste script (BO01T019)."""

from __future__ import annotations

import re

from django.conf import settings
from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase

HOST = "kassa.testbakkerij.nl"


def eerste_script(html: str) -> str:
    head = html.split("</head>", 1)[0]
    gevonden = re.search(r'<script src="([^"]+)"', head)
    assert gevonden is not None, "geen script in <head>"
    return gevonden.group(1)


@override_settings(ALLOWED_HOSTS=["*"])
class KassaCatalogusTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["domain", "language_pack"])
        TenantRoutingMiddleware.invalidate_cache()

    def test_profielpagina_laadt_catalogus_van_de_medewerkertaal(self) -> None:
        for taal in ("de", "fr"):
            user = User.objects.create_user(
                username=f"kassa_{taal}", password="kassa-wachtwoord-1"  # noqa: S106
            )
            TenantStaff.objects.create(
                user=user,
                tenant=self.tenant,
                role=TenantStaff.ROLE_CASHIER,
                language_preference=taal,
            )
            client = Client()
            client.force_login(user)
            response = client.get("/profiel/", HTTP_HOST=HOST)
            self.assertEqual(response.status_code, 200)
            with self.subTest(taal=taal):
                self.assertRegex(
                    eerste_script(response.content.decode()), rf"i18n/{taal}[.\w]*\.js$"
                )

    def test_loginpagina_laadt_catalogus_van_de_taalcookie(self) -> None:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        response = client.get("/login/", HTTP_HOST=HOST)
        self.assertEqual(response.status_code, 200)
        self.assertRegex(eerste_script(response.content.decode()), r"i18n/fr[.\w]*\.js$")
