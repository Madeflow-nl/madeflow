"""Rechten per medewerker in de kassa (PLAN_KASSA_RECHTEN_EN_DAGRAPPORT, de productowner 30 nov 2026).

Een kassamedewerker mag standaard geen derving invoeren, de la tellen of het dagrapport zien;
dat zet de eigenaar per medewerker aan. Zonder recht staat de knop niet in het profiel en geeft
het adres "geen toegang". Medewerker, bakker en eigenaar mogen het altijd.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase
from kassa.rechten import mag


@override_settings(ALLOWED_HOSTS=["*"])
class KassaRechtenTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        self.kassier_user = User.objects.create_user(
            username="sanne", password="sannepass", first_name="Sanne"  # noqa: S106
        )
        self.kassier = TenantStaff.objects.create(
            user=self.kassier_user, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.client = Client()
        self.client.login(username="sanne", password="sannepass")  # noqa: S106

    def _get(self, pad: str) -> int:
        return self.client.get(pad, HTTP_HOST=self.kassa_host).status_code

    def test_kassamedewerker_mag_standaard_niets(self) -> None:
        self.assertEqual(
            [mag(self.kassier, r) for r in ("derving", "kastelling", "dagrapport")],
            [False, False, False],
        )

    def test_andere_rollen_mogen_altijd(self) -> None:
        for rol in (TenantStaff.ROLE_EMPLOYEE, TenantStaff.ROLE_BAKER, TenantStaff.ROLE_OWNER):
            self.kassier.role = rol
            self.assertTrue(mag(self.kassier, "kastelling"), rol)
        self.kassier.is_active = False
        self.assertFalse(mag(self.kassier, "kastelling"))

    def test_zonder_recht_geen_toegang_via_het_adres(self) -> None:
        self.assertEqual(self._get("/dagafsluiten/"), 403)
        self.assertEqual(self._get("/kassatelling/"), 403)
        self.assertEqual(self._get("/kassatelling/eerdere/"), 403)

    def test_met_recht_wel_toegang(self) -> None:
        TenantStaff.objects.filter(pk=self.kassier.pk).update(mag_derving=True, mag_kastelling=True)
        self.assertEqual(self._get("/dagafsluiten/"), 200)
        self.assertEqual(self._get("/kassatelling/"), 200)

    def test_profiel_toont_alleen_wat_mag(self) -> None:
        html = self.client.get("/profiel/", HTTP_HOST=self.kassa_host).content.decode()
        self.assertNotIn("/dagafsluiten/", html)
        self.assertNotIn("/kassatelling/", html)
        TenantStaff.objects.filter(pk=self.kassier.pk).update(mag_derving=True)
        html = self.client.get("/profiel/", HTTP_HOST=self.kassa_host).content.decode()
        self.assertIn("/dagafsluiten/", html)
        self.assertNotIn("/kassatelling/", html)
        self.assertNotIn("#dagrapport", html)
        TenantStaff.objects.filter(pk=self.kassier.pk).update(mag_dagrapport=True)
        html = self.client.get("/profiel/", HTTP_HOST=self.kassa_host).content.decode()
        self.assertIn("#dagrapport", html)
