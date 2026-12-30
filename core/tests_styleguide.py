"""Tests voor de levende styleguide-pagina's (UI-borging COMMIT_5/6).

Toegang (superuser-only) per gezicht, aanwezigheid van kern-component-classes en
een laag query-plafond (queryloos op de branding-context na).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db import connection
from django.test import Client, TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from core.models import Tenant, TenantStaff

# Plafond: base.html-render + branding-context, geen per-specimen data-queries.
STYLEGUIDE_QUERY_CEILING = 25

# Mixin erft runtime van object (wordt zo niet als test verzameld); voor mypy van
# TestCase zodat self.assertEqual/setUp resolven (echte base komt via de MRO).
if TYPE_CHECKING:
    _MixinBase = TestCase
else:
    _MixinBase = object


class _StyleguideAccessMixin(_MixinBase):
    """Gedeelde setup + toegangstests; subclass zet ``url_name``."""

    url_name = ""

    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.load()
        self.url = reverse(self.url_name)

        self.staff_user = User.objects.create_user(
            username="sgstaff", password="staffpass", is_staff=True
        )
        TenantStaff.objects.create(
            user=self.staff_user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )
        self.super_user = User.objects.create_superuser(username="sgadmin", password="adminpass")
        # Superuser ook tenant-staff zodat de chrome schoon rendert.
        TenantStaff.objects.create(
            user=self.super_user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER
        )

        self.staff_client = Client()
        self.staff_client.login(username="sgstaff", password="staffpass")
        self.super_client = Client()
        self.super_client.login(username="sgadmin", password="adminpass")
        self.anon_client = Client()

    def test_anon_redirects_to_login(self) -> None:
        resp = self.anon_client.get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp.url)  # type: ignore[attr-defined]

    def test_tenant_staff_forbidden(self) -> None:
        resp = self.staff_client.get(self.url)
        self.assertEqual(resp.status_code, 403)

    def test_superuser_ok(self) -> None:
        resp = self.super_client.get(self.url)
        self.assertEqual(resp.status_code, 200)


class StyleguideBackofficeAccessTests(_StyleguideAccessMixin, TestCase):
    """De backoffice-styleguide is alleen voor superusers."""

    url_name = "core:styleguide_backoffice"

    def test_contains_component_specimens(self) -> None:
        resp = self.super_client.get(self.url)
        content = resp.content.decode()
        self.assertIn("bo-btn-primary", content)
        self.assertIn("qvp-toggle", content)
        self.assertIn("pf-price-row", content)
        self.assertIn('data-specimen="', content)

    def test_query_ceiling_no_tenant_data(self) -> None:
        with CaptureQueriesContext(connection) as ctx:
            resp = self.super_client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        self.assertLessEqual(
            len(ctx),
            STYLEGUIDE_QUERY_CEILING,
            f"styleguide deed {len(ctx)} queries (plafond {STYLEGUIDE_QUERY_CEILING}); "
            "queryt de pagina tenant-data?",
        )


class StyleguideWebshopAccessTests(_StyleguideAccessMixin, TestCase):
    """De webshop-styleguide (standalone webshop-CSS) is alleen voor superusers."""

    url_name = "core:styleguide_webshop"

    def test_contains_webshop_specimens(self) -> None:
        resp = self.super_client.get(self.url)
        content = resp.content.decode()
        self.assertIn("card-counter", content)
        self.assertIn("btn-order", content)
        self.assertIn("cal-day", content)
        self.assertIn('data-specimen="', content)


class StyleguideKassaAccessTests(_StyleguideAccessMixin, TestCase):
    """De kassa-styleguide (standalone kassa-CSS) is alleen voor superusers."""

    url_name = "core:styleguide_kassa"

    def test_contains_kassa_specimens(self) -> None:
        resp = self.super_client.get(self.url)
        content = resp.content.decode()
        self.assertIn("pos-tile", content)
        self.assertIn("k-btn-pay", content)
        self.assertIn("k-afhaal-card", content)
        self.assertIn("k-qr-img", content)
        self.assertIn('data-specimen="', content)
