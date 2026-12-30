"""Tests voor de magic-link verstuur-service en de toggle-migratie.

Kernzaken: anti-enumeratie (alleen een mail bij een bekend actief account),
een geldig kort-levend token in de link, en het migratie-gedrag (bestaande
tenants uit, nieuwe aan).
"""

from __future__ import annotations

import importlib

from django.apps import apps as global_apps
from django.contrib.auth.models import User
from django.core import mail, signing

from accounts.models import CustomerAccount
from accounts.services.magic_link import send_magic_link
from accounts.views.tokens import MAGIC_LOGIN_MAX_AGE
from core.models import Tenant
from core.test_base import MadeFlowTestCase
from customers.models import Customer


def _make_tenant(slug: str) -> Tenant:
    """Een verse tenant (na de migratie -> model-default magic_link_enabled True)."""
    return Tenant.objects.create(
        name=f"Bakker {slug}",
        slug=slug,
        domain=f"{slug}.example.com",
        domain_verified=True,
    )


class SendMagicLinkServiceTests(MadeFlowTestCase):
    """De verstuur-service stuurt hoogstens een mail aan een bekend actief account."""

    def setUp(self) -> None:
        super().setUp()
        self.email = "klant@example.com"
        self.shop_user = User.objects.create_user(
            username=self.email, email=self.email, password="geheim123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Klant Een",
            email=self.email,
            phone="0612345678",
        )
        self.account = CustomerAccount.objects.create(
            user=self.shop_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )

    def test_bekend_actief_account_krijgt_mail_met_geldig_kort_token(self) -> None:
        send_magic_link(self.tenant, self.email)

        self.assertEqual(len(mail.outbox), 1)
        alternatives = mail.outbox[0].alternatives  # type: ignore[union-attr]
        html = str(alternatives[0][0])
        self.assertIn("/account/inloglink/", html)

        token = html.split("/account/inloglink/")[1].split("/")[0]
        data = signing.loads(token, max_age=MAGIC_LOGIN_MAX_AGE)
        self.assertEqual(data["scope"], "magic")
        self.assertEqual(data["uid"], self.shop_user.pk)

    def test_onbekend_email_stuurt_geen_mail_en_geen_exception(self) -> None:
        send_magic_link(self.tenant, "bestaatniet@example.com")
        self.assertEqual(len(mail.outbox), 0)

    def test_inactief_account_stuurt_geen_mail(self) -> None:
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])
        send_magic_link(self.tenant, self.email)
        self.assertEqual(len(mail.outbox), 0)

    def test_account_van_andere_tenant_stuurt_geen_mail(self) -> None:
        # Het account hoort bij self.tenant; een aanvraag binnen een andere tenant matcht niet.
        andere = _make_tenant("andere-bk")
        send_magic_link(andere, self.email)
        self.assertEqual(len(mail.outbox), 0)


class AbsoluteBrandImageUrlTests(MadeFlowTestCase):
    """De sfeerfoto-URL wordt absoluut gemaakt voor e-mail (geen /media-pad)."""

    def test_geen_afbeelding_geeft_lege_string(self) -> None:
        from accounts.services.magic_link import _absolute_brand_image_url

        self.assertEqual(_absolute_brand_image_url(None, self.tenant), "")

    def test_media_pad_wordt_absolute_https_url(self) -> None:
        from accounts.services.magic_link import _absolute_brand_image_url

        class _FakeImage:
            url = "/media/tenants/1/branding/welcome/welcome.png"

        result = _absolute_brand_image_url(_FakeImage(), self.tenant)
        self.assertTrue(result.startswith("https://"))
        self.assertTrue(result.endswith("/media/tenants/1/branding/welcome/welcome.png"))


class MagicLinkToggleMigrationTests(MadeFlowTestCase):
    """Default aan voor nieuwe tenants, de migratie zet bestaande uit."""

    def test_nieuwe_tenant_heeft_magic_link_standaard_aan(self) -> None:
        # Een na de migratie aangemaakte tenant volgt de model-default True.
        nieuw = _make_tenant("verse-bk")
        self.assertTrue(nieuw.magic_link_enabled)

    def test_migratie_zet_bestaande_tenants_uit(self) -> None:
        nieuw = _make_tenant("verse-bk-2")
        self.assertTrue(nieuw.magic_link_enabled)

        migration = importlib.import_module("core.migrations.0057_tenant_magic_link_enabled")
        migration.disable_for_existing_tenants(global_apps, None)

        nieuw.refresh_from_db()
        self.assertFalse(nieuw.magic_link_enabled)
