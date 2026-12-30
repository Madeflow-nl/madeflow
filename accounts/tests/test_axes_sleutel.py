"""AUTH-01: de axes-lockout kijkt naar dezelfde sleutel als die geteld wordt.

`axes_dispatch` vraagt de username op zonder credentials (ruwe POST), de
`user_login_failed`-telling krijgt de credentials van authenticate(). Liepen die
uiteen (extra `email`-veld, spaties, hoofdletters), dan raakte de lockout nooit.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from core.models import TenantStaff
from core.test_base import MadeFlowTestCase

WACHTWOORD = "Juist-Wachtwoord-42"


class AxesSleutelGelijkTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.eigenaar = User.objects.create_user(
            username="eigenaar@example.com",
            email="eigenaar@example.com",
            password=WACHTWOORD,
            first_name="Marieke",
        )
        TenantStaff.objects.create(
            user=self.eigenaar, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.anoniem = Client(REMOTE_ADDR="203.0.113.7")

    def _raad(self, path: str, velden: list[dict[str, str]]) -> None:
        for data in velden:
            self.anoniem.post(path, data)

    def test_extra_email_veld_omzeilt_lockout_niet(self) -> None:
        self._raad(
            "/login/",
            [
                {"username": "eigenaar@example.com", "password": f"fout{i}", "email": f"x{i}"}
                for i in range(6)
            ],
        )
        response = self.anoniem.post(
            "/login/",
            {"username": "eigenaar@example.com", "password": WACHTWOORD, "email": "x"},
        )
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("_auth_user_id", self.anoniem.session)

    @override_settings(ROOT_URLCONF="kassa.urls")
    def test_extra_email_veld_kassa_login(self) -> None:
        self._raad(
            "/login/",
            [
                {"username": "eigenaar@example.com", "password": f"fout{i}", "email": f"x{i}"}
                for i in range(6)
            ],
        )
        response = self.anoniem.post(
            "/login/",
            {"username": "eigenaar@example.com", "password": WACHTWOORD, "email": "x"},
        )
        self.assertEqual(response.status_code, 429)

    def test_hoofdletters_voornaam_tellen_als_een_sleutel(self) -> None:
        self._raad(
            "/login/",
            [
                {"username": v, "password": "fout"}
                for v in ("marieke", "Marieke", "mArieke", "maRieke", "marIeke", "mariEke")
            ],
        )
        response = self.anoniem.post("/login/", {"username": "MARIEKE", "password": WACHTWOORD})
        self.assertEqual(response.status_code, 429)


@override_settings(ROOT_URLCONF="shop.urls")
class ShopLoginAxesTest(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.klant_user = User.objects.create_user(
            username="klant@example.com", email="klant@example.com", password=WACHTWOORD
        )
        CustomerAccount.objects.create(
            user=self.klant_user, customer=self.customer, tenant=self.tenant, is_active=True
        )
        self.anoniem = Client(REMOTE_ADDR="203.0.113.7")

    def test_spaties_en_extra_username_veld_omzeilen_lockout_niet(self) -> None:
        for i in range(3):
            self.anoniem.post(
                "/account/login/",
                {"email": "klant@example.com" + " " * (i + 1), "password": f"fout{i}"},
            )
        for i in range(3):
            self.anoniem.post(
                "/account/login/",
                {"email": "klant@example.com", "username": f"x{i}", "password": f"fout{i}"},
            )
        response = self.anoniem.post(
            "/account/login/",
            {"email": " klant@example.com", "username": "y", "password": WACHTWOORD},
        )
        self.assertEqual(response.status_code, 429)
        self.assertNotIn("_auth_user_id", self.anoniem.session)

    def test_juist_wachtwoord_zonder_klantaccount_zelfde_antwoord(self) -> None:
        User.objects.create_superuser("beheer@example.com", "beheer@example.com", WACHTWOORD)
        fout = self.anoniem.post(
            "/account/login/", {"email": "beheer@example.com", "password": "fout"}
        )
        juist = self.anoniem.post(
            "/account/login/", {"email": "beheer@example.com", "password": WACHTWOORD}
        )
        self.assertEqual(fout.status_code, juist.status_code)
        self.assertContains(juist, "Onjuist e-mailadres of wachtwoord")
        self.assertNotContains(juist, "Geen klantaccount")
