"""Het kassascherm volgt de uitstraling van de zaak (PLAN_KEUZELIJSTEN COMMIT_22, anker K5a)."""

from __future__ import annotations

import re

from django.test import override_settings

from core.test_base import MadeFlowTestCase
from kassa.models import KassaSettings
from kassa.tests_korting_verkooppaden import _kassier


def _body_class(html: str) -> str:
    gevonden = re.search(r'<body class="([^"]*)"', html)
    assert gevonden is not None
    return gevonden.group(1).strip()


@override_settings(ALLOWED_HOSTS=["*"])
class UitstralingSchermTests(MadeFlowTestCase):
    kassa_host: str

    def _html(self, **velden: object) -> str:
        if velden:
            KassaSettings.objects.update_or_create(tenant=self.tenant, defaults=velden)
        kassa = _kassier(self, "kassa_k5a")
        return kassa.get("/", HTTP_HOST=self.kassa_host).content.decode()

    def test_standaard_huisstijl_foto_en_logo(self) -> None:
        html = self._html()

        self.assertEqual(_body_class(html), "kassa")
        self.assertIn("k-brand-logo", html)
        self.assertIn("css/kassa/uitstraling.css", html)

    def test_kleurset_komt_als_klasse_op_de_body(self) -> None:
        self.assertIn("k-set-kers", _body_class(self._html(kleurset="kers")))

    def test_tekst_tegels(self) -> None:
        self.assertIn("k-tegels-tekst", _body_class(self._html(tegels="tekst")))

    def test_logo_uit_toont_alleen_de_naam(self) -> None:
        html = self._html(logo_tonen=False)

        self.assertNotIn('class="k-brand-logo', html)
        self.assertNotIn("k-brand-logo-img", html)

    def test_onbekende_kleurset_valt_terug_op_de_standaard(self) -> None:
        html = self._html(kleurset="<script>", tegels="raar")

        self.assertEqual(_body_class(html), "kassa")
        self.assertNotIn("k-set-<script>", html)
