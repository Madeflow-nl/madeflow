"""Shared test base classes for MadeFlow tests.

Provides ``MadeFlowTestCase`` with pre-built fixtures that almost every
test module needs: tenant, authenticated user/client, customer, price
category, and VAT category.

``TwoTenantTestCase`` extends this with a second tenant for cross-tenant
isolation tests.

Usage::

    from core.test_base import MadeFlowTestCase, TwoTenantTestCase

    class MyFeatureTests(MadeFlowTestCase):
        def test_something(self) -> None:
            # self.tenant, self.user, self.client, self.customer,
            # self.price_category, self.vat_laag are ready to use
            ...

    class MyIsolationTests(TwoTenantTestCase):
        def test_cross_tenant_blocked(self) -> None:
            # self.other_tenant, self.other_customer, self.other_user,
            # self.other_client are ready to use
            ...
"""

from __future__ import annotations

import sys
import unittest
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from typing import TypeVar, cast
from unittest import skipUnless
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, TenantStaff
from customers.models import Customer
from products.models import PriceCategory, VatCategory

_T = TypeVar("_T")


#: De eigen infrastructuur van MadeFlow (servers, crontabs, beheerscripts) gaat niet mee in de open
#: versie; deploy/madeflow.mk ook niet. Daaraan herkent een test de interne checkout.
INTERNE_CHECKOUT = (Path(__file__).resolve().parent.parent / "deploy" / "madeflow.mk").exists()


def alleen_intern(obj: _T) -> _T:
    """Sla een test over in de open versie: hij toetst eigen infrastructuur die daar niet in zit."""
    markering = cast(
        "Callable[[_T], _T]",
        skipUnless(INTERNE_CHECKOUT, "eigen infrastructuur, niet in de open versie"),
    )
    return markering(obj)


def vereist_app(naam: str) -> Callable[[_T], _T]:
    """Sla een test over als de (private) app niet geladen is, zoals in de open versie (D5b)."""
    return cast(
        "Callable[[_T], _T]", skipUnless(apps.is_installed(naam), f"app {naam} niet geladen")
    )


#: De begrensde Excel-parser (core/xlsx_worker.py) weigert bewust buiten Linux. Tests die een
#: echt Excelbestand door die parser sturen draaien dus alleen in de container; op een Mac
#: worden ze overgeslagen in plaats van rood te staan.
alleen_linux_xlsx = unittest.skipUnless(
    sys.platform == "linux", "begrensde Excel-parser draait alleen in de Linux-container"
)


class MadeFlowTestCase(TestCase):
    """Base test class with shared fixtures for the MadeFlow platform.

    Attributes (rows once per class in ``setUpTestData``; tenant and client per test in ``setUp``):

    * ``self.tenant``  – the singleton ``Tenant`` (``Tenant.load()``).
    * ``self.user``  – a ``User`` (username ``"testuser"``, password
      ``"testpass"``).
    * ``self.client``  – a ``Client`` already logged in as ``self.user``.
    * ``self.customer``  – a ``Customer`` linked to ``self.tenant``.
    * ``self.price_category``  – a *retail* ``PriceCategory``
      (``slug="retail"``, ``display_incl_vat=True``).
    * ``self.staff``  – a ``TenantStaff`` record linking ``self.user`` to
      ``self.tenant`` with role ``owner``.
    * ``self.vat_laag``  – ``VatCategory`` with ``slug="laag"`` (9 %).
      **Note:** this category is created by a data migration
      (``products/migrations``).  If tests run against a database without
      migrations applied, ``setUpTestData`` will fail with
      ``VatCategory.DoesNotExist``.

    Subclasses that override ``setUp`` **must** call ``super().setUp()``, and subclasses
    that override ``setUpTestData`` **must** call ``super().setUpTestData()``, to keep
    these fixtures available.
    """

    tenant: Tenant
    user: User
    staff: TenantStaff
    client: Client
    customer: Customer
    price_category: PriceCategory
    vat_laag: VatCategory

    # De vaste rijen (gebruiker, medewerker, klant, prijs- en btw-categorie) worden één keer
    # per testklasse aangemaakt in setUpTestData, niet per test: met ~27.000 tests scheelt dat
    # veel. Elke test draait in een transactie die na afloop terugrolt, en Django geeft elke
    # test een eigen kopie van deze klasse-attributen, dus een test die ze wijzigt raakt de
    # volgende niet. Wat per test vers moet zijn (cache, ingelogde client, tenant) zit in setUp.

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()
        tenant = Tenant.load()
        # Assume custom domains are verified by default — tests that need
        # the unverified/staging-fallback path set this to False explicitly.
        if not tenant.domain_verified:
            tenant.domain_verified = True
            tenant.save(update_fields=["domain_verified"])

        cls.user = User.objects.create_user(
            username="testuser",
            password="testpass",
        )

        cls.staff = TenantStaff.objects.create(
            user=cls.user,
            tenant=tenant,
            role=TenantStaff.ROLE_OWNER,
        )

        cls.customer = Customer.objects.create(
            tenant=tenant,
            name="Test Klant",
            email="test@example.com",
        )

        cls.price_category, _ = PriceCategory.objects.get_or_create(
            tenant=tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True, "is_default": True},
        )
        if not cls.price_category.is_default:
            cls.price_category.is_default = True
            cls.price_category.save(update_fields=["is_default"])

        cls.vat_laag = VatCategory.objects.get(slug="laag", tenant=tenant)

    def setUp(self) -> None:
        super().setUp()

        # Reset process-wide shared state so values cached in one test method
        # cannot leak into the next. The test cache is a single LocMemCache
        # (settings/test.py) and the tenant is always pk=1, so keys like
        # ``brandkit:1`` (24h TTL) survive between methods; the middleware
        # keeps a class-level domain map (300s TTL, opt-in invalidation).
        cache.clear()
        TenantRoutingMiddleware.invalidate_cache()

        # Per test vers uit de database: subklassen die de tenant vóór super().setUp()
        # aanpassen, zien hun wijziging zo terug in self.tenant.
        self.tenant = Tenant.load()

        self.client = Client()
        self.client.login(username="testuser", password="testpass")


@override_settings(ALLOWED_HOSTS=["*"])
class TwoTenantTestCase(MadeFlowTestCase):
    """Test base with two tenants for cross-tenant isolation tests.

    Extends ``MadeFlowTestCase`` with:

    * ``self.other_tenant`` – a second ``Tenant`` (slug ``"other"``).
    * ``self.other_user`` – a ``User`` (username ``"otheruser"``).
    * ``self.other_staff`` – ``TenantStaff`` linking other_user to other_tenant.
    * ``self.other_client`` – a ``Client`` logged in as ``other_user``.
    * ``self.other_customer`` – a ``Customer`` on ``other_tenant``.
    * ``self.other_price_category`` – retail ``PriceCategory`` on ``other_tenant``.
    * ``self.other_vat_laag`` – ``VatCategory`` on ``other_tenant``.

    Both tenants have a domain set (``TENANT_DOMAIN`` / ``OTHER_DOMAIN``)
    and ``ALLOWED_HOSTS=["*"]`` is applied via ``override_settings``.
    """

    TENANT_DOMAIN = "testbakkerij.nl"
    OTHER_DOMAIN = "anderbakkerij.nl"

    other_tenant: Tenant
    other_user: User
    other_staff: TenantStaff
    other_client: Client
    other_customer: Customer
    other_price_category: PriceCategory
    other_vat_laag: VatCategory

    @classmethod
    def setUpTestData(cls) -> None:
        super().setUpTestData()

        # Configure domain on primary tenant
        tenant = Tenant.load()
        tenant.domain = cls.TENANT_DOMAIN
        tenant.save(update_fields=["domain"])

        # Second tenant
        cls.other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="other",
            domain=cls.OTHER_DOMAIN,
            domain_verified=True,
        )

        cls.other_user = User.objects.create_user(
            username="otheruser",
            password="otherpass",
        )

        cls.other_staff = TenantStaff.objects.create(
            user=cls.other_user,
            tenant=cls.other_tenant,
            role=TenantStaff.ROLE_OWNER,
        )

        # Price/VAT categories must exist before Customer.save() looks them up
        cls.other_price_category, _ = PriceCategory.objects.get_or_create(
            tenant=cls.other_tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )

        cls.other_vat_laag, _ = VatCategory.objects.get_or_create(
            tenant=cls.other_tenant,
            slug="laag",
            defaults={"name": "BTW Laag", "rate": "0.09"},
        )

        cls.other_customer = Customer.objects.create(
            tenant=cls.other_tenant,
            name="Andere Klant",
            email="other@example.com",
        )

    def setUp(self) -> None:
        super().setUp()
        self.other_client = Client()
        self.other_client.login(username="otheruser", password="otherpass")


class FrozenTimeMixin:
    """Bevriest tijd op DJANGO-BRONNIVEAU op een vaste woensdag.

    Patcht `django.utils.timezone.now` en `django.utils.timezone.localdate` op het
    module-object zelf, niet per view-module. Elke module die
    `from django.utils import timezone` doet en `timezone.now()`/`timezone.localdate()`
    aanroept ziet daardoor de bevroren waarde, ongeacht wie patcht. Dat is robuuster
    dan het oude per-view-patchen (`ReportsTimeMixin`), de zwakte uit commit `fd44f18b`.

    Voorkomt weekday-flakiness waarbij `now() - timedelta(days=8)` op een maandag in
    week N-2 valt in plaats van vorige week, waardoor offset/trend-tests rood worden.

    Combineren met `MadeFlowTestCase`: `class X(FrozenTimeMixin, MadeFlowTestCase): ...`.
    Overschrijf `FIXED_NOW` per testklasse als een andere vaste datum nodig is.

    DEKKING: `timezone.now()` en `timezone.localdate()`. NIET gedekt: rauwe
    `datetime.date.today()` / `datetime.datetime.now()` (een C-type-methode die niet
    aan de bron te patchen is zonder freezegun, bewust uitgesloten via Beslissing A).
    Code die `date.today()` gebruikt en bevroren moet zijn: mock lokaal op de
    import-plek, of geef de test expliciete datums. Voorkeur: gebruik in prod-code
    `timezone.localdate()` i.p.v. `date.today()`.
    """

    FIXED_NOW = datetime(2026, 5, 6, 12, 0, 0)  # woensdag, ISO-week 19

    def setUp(self) -> None:
        super().setUp()  # type: ignore[misc]
        frozen_now = timezone.make_aware(self.FIXED_NOW)
        now_patcher = patch("django.utils.timezone.now", return_value=frozen_now)
        localdate_patcher = patch(
            "django.utils.timezone.localdate", return_value=self.FIXED_NOW.date()
        )
        now_patcher.start()
        localdate_patcher.start()
        self.addCleanup(now_patcher.stop)  # type: ignore[attr-defined]
        self.addCleanup(localdate_patcher.stop)  # type: ignore[attr-defined]

    def _fixed_now_minus(self, days_ago: int) -> datetime:
        return timezone.make_aware(self.FIXED_NOW) - timedelta(days=days_ago)


class ReportsTimeMixin(FrozenTimeMixin):
    """Dunne subclass van `FrozenTimeMixin`, behouden voor call-site-stabiliteit.

    De reports-view (`orders/views/reports_page.py`) leest tijd via
    `timezone.localdate()`, dus de bronniveau-patch van `FrozenTimeMixin` dekt 'm
    volledig - een eigen view-module-patch is niet meer nodig. Bestaande
    `class X(ReportsTimeMixin, MadeFlowTestCase)`-tests blijven daardoor ongewijzigd
    werken. Nieuwe tests gebruiken bij voorkeur direct `FrozenTimeMixin`.
    """


class LokaleApparatenAanMixin:
    """Zet de schakelaars voor ovenscherm en print-agent aan op beide testbakkerijen.

    Beide staan standaard uit (``Tenant.oven_screen_enabled`` en
    ``Tenant.pakbon_print_enabled``). Tests over de koppeling zelf zetten deze mixin
    vooraan in de basisklassen; tests over de schakelaar doen dat bewust niet.
    """

    def setUp(self) -> None:
        super().setUp()  # type: ignore[misc]
        velden = ["oven_screen_enabled", "pakbon_print_enabled"]
        for naam in ("tenant", "other_tenant"):
            tenant = getattr(self, naam, None)
            if tenant is not None:
                tenant.oven_screen_enabled = True
                tenant.pakbon_print_enabled = True
                tenant.save(update_fields=velden)


class WinkelvoorraadAanMixin:
    """Zet ``Tenant.winkelvoorraad_aan`` aan op beide testbakkerijen.

    Het veld staat standaard uit. Tests over het scherm Winkelvoorraad nu zetten deze mixin
    vooraan in de basisklassen; tests over de schakelaar doen dat bewust niet.
    """

    def setUp(self) -> None:
        super().setUp()  # type: ignore[misc]
        for naam in ("tenant", "other_tenant"):
            tenant = getattr(self, naam, None)
            if tenant is not None:
                tenant.winkelvoorraad_aan = True
                tenant.save(update_fields=["winkelvoorraad_aan"])


class AgendaEnBioAanMixin:
    """Zet de schakelaars voor de website-agenda en de biologische administratie aan.

    Beide staan standaard uit (``Tenant.website_agenda_enabled`` en
    ``Tenant.organic_admin_enabled``). Tests over de pagina's zelf zetten deze mixin
    vooraan in de basisklassen; tests over de schakelaar doen dat bewust niet.
    """

    def setUp(self) -> None:
        super().setUp()  # type: ignore[misc]
        velden = ["website_agenda_enabled", "organic_admin_enabled"]
        for naam in ("tenant", "other_tenant"):
            tenant = getattr(self, naam, None)
            if tenant is not None:
                tenant.website_agenda_enabled = True
                tenant.organic_admin_enabled = True
                tenant.save(update_fields=velden)
