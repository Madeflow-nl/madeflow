"""Renderer van de mail "wachtwoord vergeten" voor een medewerker (NL-4).

De renderer wordt direct aangeroepen: er gaat geen mail uit. Getoetst: de inhoud, de
link per rol en dat de instelroute hem aanneemt, en de gevallen waarin er geen mail
mag komen (andere bakkerij, gedeactiveerd, onbekend).
"""

from __future__ import annotations

import re
from typing import Any
from unittest.mock import patch
from urllib.parse import urlsplit

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.test import Client

from core.models import Tenant, TenantStaff
from core.services.staff_forgot_token import staff_forgot_token_generator
from core.services.staff_password_forgot import MAIL_TYPE
from core.test_base import TwoTenantTestCase
from notifications.email_queue._renderers_staff import render_staff_password_forgot
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.exceptions import MailPermanent

RENDER = "django.template.loader.render_to_string"


def platte_tekst(html: object) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(html)).split())


class RenderStaffPasswordForgotTest(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.member, self.member_staff = self._medewerker("sanne@example.com", "Sanne")

    def _medewerker(
        self,
        email: str,
        voornaam: str = "",
        role: str = TenantStaff.ROLE_BAKER,
        tenant: Tenant | None = None,
    ) -> tuple[User, TenantStaff]:
        user = User.objects.create_user(
            username=email, email=email, password="OudW8woord!", first_name=voornaam
        )
        staff = TenantStaff.objects.create(user=user, tenant=tenant or self.tenant, role=role)
        return user, staff

    def _render(self, staff: TenantStaff | None = None) -> tuple[str, str, str, str]:
        doel = staff or self.member_staff
        return render_staff_password_forgot(self.tenant.pk, {"staff_id": doel.pk})

    def _link(self, html: str) -> str:
        links = re.findall(r'href="([^"]*wachtwoord-instellen/[^"]+)"', html)
        self.assertEqual(len(links), 1)
        return str(links[0])

    def _assert_geen_mail(self, context_ids: dict[str, Any], tenant_id: int | None = None) -> None:
        with patch(RENDER) as render, self.assertRaises(MailPermanent):
            render_staff_password_forgot(tenant_id or self.tenant.pk, context_ids)
        render.assert_not_called()
        self.assertEqual(mail.outbox, [])

    def test_geregistreerd_onder_het_mailtype_van_de_aanvraag(self) -> None:
        self.assertIs(MAIL_TYPE_REGISTRY[MAIL_TYPE], render_staff_password_forgot)

    def test_onderwerp_html_en_platte_tekst(self) -> None:
        subject, html, plain, from_email = self._render()
        self.assertEqual(subject, f"Nieuw wachtwoord instellen voor {self.tenant.name}")
        tekst = platte_tekst(html)
        for zin in (
            "Hoi Sanne,",
            f"Er is een nieuw wachtwoord aangevraagd voor je account bij {self.tenant.name} .",
            "Met de knop hieronder stel je een nieuw wachtwoord in.",
            "Nieuw wachtwoord instellen",
            "De link werkt één uur.",
            "Heb je dit niet zelf aangevraagd, dan hoef je niets te doen. Er verandert dan niets.",
            "Je ontvangt deze e-mail omdat er een nieuw wachtwoord is aangevraagd voor het"
            f" bestelsysteem van {self.tenant.name}.",
        ):
            self.assertIn(zin, tekst)
        # De tekstversie houdt de link (de knop) en de termijn.
        self.assertIn(f"Nieuw wachtwoord instellen: {self._link(html)}", plain)
        self.assertIn("De link werkt één uur.", plain)
        self.assertTrue(from_email)
        # Mail met een inloglink: geen afmeld- of voorkeurenknop.
        for knop in ("afmelden", "voorkeuren"):
            self.assertNotIn(knop, plain.lower())
        self.assertEqual(mail.outbox, [])

    def test_link_per_rol_naar_de_juiste_host_en_de_route_neemt_hem_aan(self) -> None:
        kassa = f"kassa.{self.TENANT_DOMAIN}"
        backoffice = f"backoffice.{self.TENANT_DOMAIN}"
        cases = [
            (TenantStaff.ROLE_CASHIER, kassa, "/wachtwoord-instellen/"),
            (TenantStaff.ROLE_EMPLOYEE, kassa, "/wachtwoord-instellen/"),
            (TenantStaff.ROLE_BAKER, backoffice, "/account/wachtwoord-instellen/"),
            (TenantStaff.ROLE_OWNER, backoffice, "/account/wachtwoord-instellen/"),
        ]
        for index, (role, host, pad) in enumerate(cases):
            with self.subTest(role=role):
                user, staff = self._medewerker(f"rol{index}@example.com", "Rol", role=role)
                _subject, html, _plain, _van = self._render(staff)
                delen = urlsplit(self._link(html))
                self.assertEqual(delen.netloc, host)
                self.assertTrue(delen.path.startswith(pad), msg=delen.path)
                token = delen.path.rstrip("/").rsplit("/", 1)[1]
                # Het vergeten-token van één uur, niet de uitnodiging van drie dagen.
                self.assertTrue(staff_forgot_token_generator.check_token(user, token))
                self.assertFalse(default_token_generator.check_token(user, token))
                self.assertEqual(Client().get(delen.path, HTTP_HOST=host).status_code, 200)

    def test_zonder_voornaam_geen_lege_aanhef(self) -> None:
        _user, staff = self._medewerker("zondernaam@example.com")
        _subject, html, _plain, _van = self._render(staff)
        self.assertIn("Hoi zondernaam@example.com,", platte_tekst(html))
        self.assertNotIn("Hoi ,", platte_tekst(html))

    def test_medewerker_van_andere_bakkerij_geeft_geen_mail(self) -> None:
        _user, elders = self._medewerker("elders@example.com", "Els", tenant=self.other_tenant)
        self._assert_geen_mail({"staff_id": elders.pk})
        # En andersom: de eigen medewerker onder de andere bakkerij.
        self._assert_geen_mail({"staff_id": self.member_staff.pk}, tenant_id=self.other_tenant.pk)

    def test_gedeactiveerd_tussen_aanvraag_en_verzending_geeft_geen_mail(self) -> None:
        self.member_staff.is_active = False
        self.member_staff.save(update_fields=["is_active"])
        self._assert_geen_mail({"staff_id": self.member_staff.pk})

    def test_inactieve_gebruiker_geeft_geen_mail(self) -> None:
        self.member.is_active = False
        self.member.save(update_fields=["is_active"])
        self._assert_geen_mail({"staff_id": self.member_staff.pk})

    def test_onbekende_of_ongeldige_medewerker_geeft_geen_mail(self) -> None:
        for context_ids in ({}, {"staff_id": 999999}, {"staff_id": "1"}, {"staff_id": None}):
            with self.subTest(context_ids=context_ids):
                self._assert_geen_mail(context_ids)
