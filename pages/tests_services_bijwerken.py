"""werk_pagina_bij: de ene schrijver voor pagina's (scherm en agent-ingang)."""

from __future__ import annotations

from typing import Any

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from pages.models import Page
from pages.services_bijwerken import PaginaFout, huidige_velden, werk_pagina_bij


class WerkPaginaBijTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.page = Page.objects.create(
            tenant=self.tenant, title="Over ons", slug="over-ons", page_type=Page.TYPE_CONTENT
        )

    def _velden(self, **wijzig: Any) -> dict[str, Any]:
        return {**huidige_velden(self.page), **wijzig}

    def test_inhoud_wordt_opgeschoond_en_opgeslagen(self) -> None:
        werk_pagina_bij(
            self.tenant,
            self.page.pk,
            self._velden(content="<p>Hoi</p><script>x</script>", title=" Over ons "),
            actor=self.user,
        )
        self.page.refresh_from_db()
        self.assertEqual(self.page.title, "Over ons")
        self.assertNotIn("<script>", self.page.content)

    def test_dubbele_slug_geweigerd(self) -> None:
        Page.objects.create(tenant=self.tenant, title="Contact", slug="contact")
        with self.assertRaises(PaginaFout):
            werk_pagina_bij(self.tenant, self.page.pk, self._velden(slug="contact"), actor=None)

    def test_pagina_van_andere_tenant_niet_gevonden(self) -> None:
        ander = Tenant.objects.create(name="Ander", slug="ander-pagina")
        with self.assertRaises(PaginaFout):
            werk_pagina_bij(ander, self.page.pk, self._velden(), actor=None)
