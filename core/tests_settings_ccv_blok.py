"""Het CCV-blok in de pinterminal-kaart, server-side gerenderd (CCV_7c)."""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from payments.models import TenantPaymentSettings

_SLEUTEL = "t_nepsleutel-die-nooit-in-de-pagina-mag"  # noqa: S105


class CcvBlokSleutelTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "betalingen"})

    def html(self) -> str:
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        return str(response.content.decode())

    def zet_sleutel(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.tenant).update(
            ccv_api_key=_SLEUTEL, ccv_api_key_checked_at=timezone.now()
        )

    def test_blok_staat_er_ook_zonder_mollie_sleutel_in_de_lege_staat(self) -> None:
        html = self.html()

        self.assertIn('x-data="ccvBlok"', html)
        self.assertIn(reverse("core:ccv_sleutel_opslaan"), html)
        self.assertIn("Geen sleutel", html)
        self.assertIn("Opslaan en controleren", html)
        self.assertIn("Nog niet ingesteld", html)
        self.assertNotIn("Sleutel gecontroleerd", html)

    def test_met_sleutel_toont_het_blok_gecontroleerd_en_nooit_de_sleutel(self) -> None:
        self.zet_sleutel()

        html = self.html()

        self.assertIn("Sleutel gecontroleerd", html)
        self.assertIn("Sleutel vervangen", html)
        self.assertIn("Gecontroleerd bij CCV op", html)
        self.assertIn("Ingesteld, vul in om te vervangen", html)
        self.assertNotIn(_SLEUTEL, html)
        self.assertNotIn(_SLEUTEL[:12], html)

    def test_mollie_blok_en_ccv_blok_staan_in_dezelfde_kaart(self) -> None:
        self.tenant.mollie_api_key = "live_eigenkey"
        self.tenant.save(update_fields=["mollie_api_key"])

        html = self.html()

        self.assertEqual(html.count('<h2 class="card-title">Pinterminal</h2>'), 1)
        self.assertLess(html.index('x-data="pinterminalCard"'), html.index('x-data="ccvBlok"'))

    def test_sleutelveld_is_een_wachtwoordveld_zonder_waarde(self) -> None:
        self.zet_sleutel()

        html = self.html()

        veld = html[html.index('id="ccv-sleutel"') - 80 : html.index('id="ccv-sleutel"') + 400]
        self.assertIn('type="password"', veld)
        self.assertIn('autocomplete="off"', veld)
        self.assertNotIn("value=", veld)

    def test_sleutel_van_de_andere_bakkerij_verandert_dit_blok_niet(self) -> None:
        TenantPaymentSettings.objects.filter(tenant=self.other_tenant).update(ccv_api_key=_SLEUTEL)

        self.assertIn("Geen sleutel", self.html())

    def test_kassier_ziet_de_instellingen_niet(self) -> None:
        kassier = User.objects.create_user(username="kassier", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=kassier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        client = Client()
        client.login(username="kassier", password="pw")  # noqa: S106

        self.assertNotEqual(client.get(self.url).status_code, 200)

    def test_script_van_het_blok_wordt_op_de_tab_geladen(self) -> None:
        self.assertIn("js/settings/ccv.js", self.html())
