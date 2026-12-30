"""De pagina "Winkelvoorraad nu": wie mag erbij en wat staat erin."""

from __future__ import annotations

import json
from typing import Any

from django.urls import reverse

from core.models import TenantStaff
from core.test_base import WinkelvoorraadAanMixin
from products.tests.test_services_prepared_layer import WOENSDAG, _Base


class WinkelvoorraadPaginaTests(WinkelvoorraadAanMixin, _Base):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("production:winkelvoorraad")
        self._extra(WOENSDAG, 6)

    def _data(self, inhoud: str) -> dict[str, object]:
        start = inhoud.index('id="winkelvoorraad-data"')
        start = inhoud.index(">", start) + 1
        eind = inhoud.index("</script>", start)
        data: dict[str, object] = json.loads(inhoud[start:eind])
        return data

    def test_pagina_opent_met_de_stand_ingebakken(self) -> None:
        antwoord = self.client.get(self.url)
        self.assertEqual(antwoord.status_code, 200)
        self.assertContains(antwoord, "Winkelvoorraad nu")
        self.assertContains(antwoord, 'data-stand-url="/api/v1/winkelstand/"')
        data = self._data(antwoord.content.decode())
        broden = data["broden"]
        assert isinstance(broden, list)
        self.assertEqual(broden[0]["vrij"], 6)

    def test_menu_heeft_een_ingang(self) -> None:
        self.assertContains(self.client.get(self.url), f'href="{self.url}"')

    def test_kassamedewerker_mag_de_pagina_zien(self) -> None:
        self.staff.role = TenantStaff.ROLE_CASHIER
        self.staff.save(update_fields=["role"])
        self.client.force_login(self.user)  # een rolwijziging beeindigt de sessie
        antwoord = self.client.get(self.url)
        self.assertEqual(antwoord.status_code, 200, antwoord.get("Location"))

    def test_niet_ingelogd_gaat_naar_de_login(self) -> None:
        self.client.logout()
        antwoord = self.client.get(self.url)
        self.assertEqual(antwoord.status_code, 302)
        self.assertIn("/login/", antwoord["Location"])

    def test_alleen_get(self) -> None:
        self.assertEqual(self.client.post(self.url).status_code, 405)


class WinkelvoorraadCorrectieTests(WinkelvoorraadAanMixin, _Base):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("production:winkelvoorraad_correctie")
        self._extra(WOENSDAG, 6)

    def _post(self, data: object) -> Any:
        return self.client.post(self.url, json.dumps(data), content_type="application/json")

    def test_telling_geeft_de_nieuwe_stand_terug(self) -> None:
        antwoord = self._post({"product": self.brood.pk, "geteld": 4})
        self.assertEqual(antwoord.status_code, 200)
        (brood,) = antwoord.json()["broden"]
        self.assertEqual((brood["ligt_er"], brood["gecorrigeerd"], brood["vrij"]), (4, -2, 4))

    def test_ongeldige_invoer_geeft_400_en_boekt_niets(self) -> None:
        from production.models import StockCorrection

        vreemd = self._product("Vreemd", self.other_tenant)
        for data in (
            {"product": self.brood.pk, "geteld": -1},
            {"product": vreemd.pk, "geteld": 1},
            {"product": self._product("Nietgepland").pk, "geteld": 1},
            {"geteld": 1},
            ["geen", "object"],
        ):
            self.assertEqual(self._post(data).status_code, 400, data)
        kapot = self.client.post(self.url, "{geen json", content_type="application/json")
        self.assertEqual(kapot.status_code, 400)
        self.assertFalse(StockCorrection.objects.exists())

    def test_niet_ingelogd_en_get_worden_geweigerd(self) -> None:
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.client.logout()
        self.assertEqual(self._post({"product": self.brood.pk, "geteld": 4}).status_code, 302)
