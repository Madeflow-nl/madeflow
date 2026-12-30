"""Tests for TenantRoutingMiddleware dual-mode routing and staging domains."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings

from core.middleware import TenantRoutingMiddleware
from core.models import Tenant, validate_tenant_slug


def _ok_response(request: object) -> HttpResponse:
    return HttpResponse("OK")


@override_settings(ALLOWED_HOSTS=["*"])
class TenantRoutingMiddlewareTest(TestCase):
    """Tests for host-based routing to shop or backoffice URL configs."""

    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.load()
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain_verified"])

    def _get_middleware(self) -> TenantRoutingMiddleware:
        """Fresh middleware instance (empty cache) per test."""
        return TenantRoutingMiddleware(_ok_response)

    # --- Full hosting mode ---

    def test_full_mode_shop_routing(self) -> None:
        """Request to tenant.domain routes to shop.urls in full mode."""
        self.tenant.domain = "koekenhuis.example"
        self.tenant.hosting_mode = Tenant.HOSTING_FULL
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="koekenhuis.example")
        self._get_middleware()(request)

        self.assertEqual(request.urlconf, "shop.urls")  # type: ignore[attr-defined]

    def test_full_mode_backoffice_routing(self) -> None:
        """Request to backoffice.{domain} routes to backoffice.urls in full mode."""
        self.tenant.domain = "koekenhuis.example"
        self.tenant.hosting_mode = Tenant.HOSTING_FULL
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="backoffice.koekenhuis.example")
        self._get_middleware()(request)

        self.assertEqual(request.urlconf, "bakery_backoffice.urls")  # type: ignore[attr-defined]

    # --- Module hosting mode ---

    def test_module_mode_shop_routing(self) -> None:
        """Request to bestellen.{domain} routes to shop.urls in module mode."""
        self.tenant.domain = "korenschoof.example"
        self.tenant.hosting_mode = Tenant.HOSTING_MODULE
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="bestellen.korenschoof.example")
        self._get_middleware()(request)

        self.assertEqual(request.urlconf, "shop.urls")  # type: ignore[attr-defined]

    def test_module_mode_backoffice_routing(self) -> None:
        """Request to backoffice.{domain} routes to backoffice.urls in module mode."""
        self.tenant.domain = "korenschoof.example"
        self.tenant.hosting_mode = Tenant.HOSTING_MODULE
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="backoffice.korenschoof.example")
        self._get_middleware()(request)

        self.assertEqual(request.urlconf, "bakery_backoffice.urls")  # type: ignore[attr-defined]

    # --- Unknown domain ---

    def test_unknown_domain_returns_404(self) -> None:
        """Request to unknown domain returns 404 when domains are configured."""
        self.tenant.domain = "koekenhuis.example"
        self.tenant.hosting_mode = Tenant.HOSTING_FULL
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="unknown.example.com")
        response = self._get_middleware()(request)

        self.assertEqual(response.status_code, 404)

    # --- request.tenant ---

    def test_request_tenant_is_correct(self) -> None:
        """request.tenant is the matching Tenant instance."""
        self.tenant.domain = "koekenhuis.example"
        self.tenant.hosting_mode = Tenant.HOSTING_FULL
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="koekenhuis.example")
        self._get_middleware()(request)

        self.assertEqual(request.tenant.pk, self.tenant.pk)  # type: ignore[attr-defined]
        self.assertEqual(request.tenant.domain, "koekenhuis.example")  # type: ignore[attr-defined]

    # --- Host with port ---

    def test_host_with_port_works(self) -> None:
        """Host header with port (e.g. koekenhuis.example:8000) routes correctly."""
        self.tenant.domain = "koekenhuis.example"
        self.tenant.hosting_mode = Tenant.HOSTING_FULL
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="koekenhuis.example:8000")
        self._get_middleware()(request)

        self.assertEqual(request.urlconf, "shop.urls")  # type: ignore[attr-defined]

    # --- Dev/test fallback ---

    def test_no_domains_configured_falls_through(self) -> None:
        """When no tenant has a domain, middleware falls through to ROOT_URLCONF."""
        # Bypass model validation: we want to test middleware, not slug validator
        Tenant.objects.filter(pk=self.tenant.pk).update(slug="", domain="")
        self.tenant.refresh_from_db()

        request = self.factory.get("/", HTTP_HOST="localhost")
        self._get_middleware()(request)

        self.assertFalse(hasattr(request, "urlconf"))
        self.assertEqual(request.tenant.pk, self.tenant.pk)  # type: ignore[attr-defined]

    # --- Staging domain routing ---

    @override_settings(MADEFLOW_DOMAIN="madeflow.nl")
    def test_staging_shop_routing(self) -> None:
        """Request to {slug}.madeflow.nl routes to shop.urls."""
        self.tenant.slug = "korenschoof"
        self.tenant.domain = ""  # no custom domain
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="korenschoof.madeflow.nl")
        self._get_middleware()(request)

        self.assertEqual(request.urlconf, "shop.urls")  # type: ignore[attr-defined]
        self.assertEqual(request.tenant.pk, self.tenant.pk)  # type: ignore[attr-defined]

    @override_settings(MADEFLOW_DOMAIN="madeflow.nl")
    def test_staging_backoffice_routing(self) -> None:
        """Request to {slug}-backoffice.madeflow.nl routes to backoffice.urls."""
        self.tenant.slug = "korenschoof"
        self.tenant.domain = ""  # no custom domain
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="korenschoof-backoffice.madeflow.nl")
        self._get_middleware()(request)

        self.assertEqual(request.urlconf, "bakery_backoffice.urls")  # type: ignore[attr-defined]
        self.assertEqual(request.tenant.pk, self.tenant.pk)  # type: ignore[attr-defined]

    @override_settings(MADEFLOW_DOMAIN="madeflow.nl")
    def test_staging_works_alongside_custom_domain(self) -> None:
        """Staging domains work even when a custom domain is configured."""
        self.tenant.slug = "kek"
        self.tenant.domain = "koekenhuis.example"
        self.tenant.hosting_mode = Tenant.HOSTING_FULL
        self.tenant.save()

        # Custom domain still works
        request = self.factory.get("/", HTTP_HOST="koekenhuis.example")
        self._get_middleware()(request)
        self.assertEqual(request.urlconf, "shop.urls")  # type: ignore[attr-defined]

        # Staging also works
        request = self.factory.get("/", HTTP_HOST="kek.madeflow.nl")
        self._get_middleware()(request)
        self.assertEqual(request.urlconf, "shop.urls")  # type: ignore[attr-defined]

    @override_settings(MADEFLOW_DOMAIN="madeflow.nl")
    def test_staging_with_port(self) -> None:
        """Staging domain with port routes correctly."""
        self.tenant.slug = "korenschoof"
        self.tenant.domain = ""
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="korenschoof.madeflow.nl:8000")
        self._get_middleware()(request)

        self.assertEqual(request.urlconf, "shop.urls")  # type: ignore[attr-defined]

    @override_settings(MADEFLOW_DOMAIN="madeflow.nl")
    def test_madeflow_landing_not_hijacked_by_staging(self) -> None:
        """madeflow.nl itself still routes to landing page, not a tenant."""
        self.tenant.slug = "test"
        self.tenant.domain = ""
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="madeflow.nl")
        self._get_middleware()(request)

        # Landing page urlconf is set before domain_map lookup
        self.assertEqual(
            request.urlconf,  # type: ignore[attr-defined]
            "bakery_backoffice.urls_landing",
        )

    @override_settings(MADEFLOW_DOMAIN="madeflow.nl")
    def test_www_redirects_permanently_to_apex(self) -> None:
        """www.madeflow.nl -> 301 naar de apex (canoniek), niet zelf serveren."""
        request = self.factory.get("/", HTTP_HOST="www.madeflow.nl")
        response = self._get_middleware()(request)

        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "https://madeflow.nl/")
        # www serveert dus NIET zelf de landing-urlconf
        self.assertFalse(hasattr(request, "urlconf"))

    @override_settings(MADEFLOW_DOMAIN="madeflow.nl")
    def test_www_redirect_preserves_path_and_query(self) -> None:
        """Pad + querystring blijven behouden in de www->apex redirect."""
        request = self.factory.get("/blog/?ref=x", HTTP_HOST="www.madeflow.nl")
        response = self._get_middleware()(request)

        self.assertEqual(response.status_code, 301)
        self.assertEqual(response["Location"], "https://madeflow.nl/blog/?ref=x")

    @override_settings(MADEFLOW_DOMAIN="madeflow.nl")
    def test_dev_fallback_with_staging_only(self) -> None:
        """localhost falls through to ROOT_URLCONF even when staging domains exist."""
        self.tenant.slug = "default"
        self.tenant.domain = ""  # no custom domain, only staging
        self.tenant.save()

        request = self.factory.get("/", HTTP_HOST="localhost")
        self._get_middleware()(request)

        # Should NOT get urlconf set (falls through)
        self.assertFalse(hasattr(request, "urlconf"))
        self.assertEqual(request.tenant.pk, self.tenant.pk)  # type: ignore[attr-defined]


@override_settings(ALLOWED_HOSTS=["*"], MADEFLOW_DOMAIN="madeflow.nl")
class TenantIsActiveRoutingTest(TestCase):
    """Inactieve tenant (is_active=False) is volledig offline: alle domeinen 404."""

    def setUp(self) -> None:
        self.factory = RequestFactory()
        self.tenant = Tenant.load()
        self.tenant.slug = "korenschoof"
        self.tenant.domain = "korenschoof.example"
        self.tenant.hosting_mode = Tenant.HOSTING_FULL
        self.tenant.save()

    def _get_middleware(self) -> TenantRoutingMiddleware:
        """Fresh middleware instance (empty cache) per test."""
        return TenantRoutingMiddleware(_ok_response)

    def test_inactive_tenant_staging_domain_returns_404(self) -> None:
        """Staging-domein van een inactieve tenant geeft 404."""
        inactive = Tenant.objects.create(name="Oud", slug="oud", is_active=False)

        request = self.factory.get("/", HTTP_HOST="oud.madeflow.nl")
        response = self._get_middleware()(request)

        self.assertEqual(response.status_code, 404)
        self.assertFalse(Tenant.objects.get(pk=inactive.pk).is_active)

    def test_inactive_tenant_custom_domain_returns_404(self) -> None:
        """Custom domain van een inactieve tenant geeft 404."""
        Tenant.objects.create(name="Oud", slug="oud", domain="oudebakker.nl", is_active=False)

        request = self.factory.get("/", HTTP_HOST="oudebakker.nl")
        response = self._get_middleware()(request)

        self.assertEqual(response.status_code, 404)

    def test_active_tenant_keeps_working_next_to_inactive(self) -> None:
        """Actieve tenant blijft gewoon bereikbaar naast een inactieve."""
        Tenant.objects.create(name="Oud", slug="oud", is_active=False)

        request = self.factory.get("/", HTTP_HOST="korenschoof.madeflow.nl")
        response = self._get_middleware()(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(request.urlconf, "shop.urls")  # type: ignore[attr-defined]

    def test_deactivation_bypasses_stale_domain_map_cache(self) -> None:
        """Vangnet: deactivatie werkt direct, ook met een nog warme domain-map-cache."""
        fresh = Tenant.objects.create(name="Vers", slug="vers", is_active=True)
        middleware = self._get_middleware()

        # Warm de cache met de tenant nog actief
        request = self.factory.get("/", HTTP_HOST="vers.madeflow.nl")
        self.assertEqual(middleware(request).status_code, 200)

        # Deactiveer; de cache (TTL 300s) bevat 'vers' nog steeds
        Tenant.objects.filter(pk=fresh.pk).update(is_active=False)

        request = self.factory.get("/", HTTP_HOST="vers.madeflow.nl")
        self.assertEqual(middleware(request).status_code, 404)

    def test_dev_fallback_skips_inactive_tenant(self) -> None:
        """Dev-fallback (localhost) pakt de eerste actíeve tenant, niet een inactieve."""
        # Maak de enige bestaande tenant inactief en voeg een actieve toe
        Tenant.objects.filter(pk=self.tenant.pk).update(is_active=False, domain="")
        active = Tenant.objects.create(name="Actief", slug="actief", is_active=True)

        request = self.factory.get("/", HTTP_HOST="localhost")
        self._get_middleware()(request)

        self.assertEqual(request.tenant.pk, active.pk)  # type: ignore[attr-defined]


@override_settings(ALLOWED_HOSTS=["*"], MADEFLOW_DOMAIN="madeflow.nl")
class TenantStagingDomainFallbackTest(TestCase):
    """Tests for get_shop_domain / get_backoffice_domain staging fallback."""

    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.domain_verified = True
        self.tenant.save(update_fields=["domain_verified"])

    def test_shop_domain_fallback_to_staging(self) -> None:
        """get_shop_domain() returns staging domain when no custom domain."""
        self.tenant.slug = "korenschoof"
        self.tenant.domain = ""
        self.assertEqual(self.tenant.get_shop_domain(), "korenschoof.madeflow.nl")

    def test_backoffice_domain_fallback_to_staging(self) -> None:
        """get_backoffice_domain() returns staging domain when no custom domain."""
        self.tenant.slug = "korenschoof"
        self.tenant.domain = ""
        self.assertEqual(self.tenant.get_backoffice_domain(), "korenschoof-backoffice.madeflow.nl")

    def test_shop_domain_uses_custom_when_set(self) -> None:
        """get_shop_domain() returns custom domain when configured."""
        self.tenant.slug = "kek"
        self.tenant.domain = "koekenhuis.example"
        self.tenant.hosting_mode = Tenant.HOSTING_FULL
        self.assertEqual(self.tenant.get_shop_domain(), "koekenhuis.example")

    def test_backoffice_domain_uses_custom_when_set(self) -> None:
        """get_backoffice_domain() returns custom domain when configured."""
        self.tenant.slug = "kek"
        self.tenant.domain = "koekenhuis.example"
        self.assertEqual(self.tenant.get_backoffice_domain(), "backoffice.koekenhuis.example")

    def test_shop_url_uses_https(self) -> None:
        """get_shop_url() includes https:// prefix."""
        self.tenant.slug = "korenschoof"
        self.tenant.domain = ""
        self.assertEqual(self.tenant.get_shop_url(), "https://korenschoof.madeflow.nl")

    def test_backoffice_override_takes_precedence(self) -> None:
        """Explicit backoffice_domain overrides even when domain is empty."""
        self.tenant.slug = "korenschoof"
        self.tenant.domain = ""
        self.tenant.backoffice_domain = "custom-bo.example.com"
        self.assertEqual(self.tenant.get_backoffice_domain(), "custom-bo.example.com")


@override_settings(ALLOWED_HOSTS=["*"])
class TenantSlugValidatorTest(TestCase):
    """Tests for validate_tenant_slug."""

    def test_valid_slug(self) -> None:
        """Normal slug passes validation."""
        validate_tenant_slug("korenschoof")
        validate_tenant_slug("bakkerij-jan")
        validate_tenant_slug("de-gouden-aar")

    def test_underscore_rejected(self) -> None:
        """Slugs with underscores are rejected (invalid in DNS)."""
        with self.assertRaises(ValidationError):
            validate_tenant_slug("bakkerij_jan")

    def test_backoffice_suffix_rejected(self) -> None:
        """Slugs ending in '-backoffice' are rejected (collision)."""
        with self.assertRaises(ValidationError):
            validate_tenant_slug("korenschoof-backoffice")

    def test_kassa_suffix_rejected(self) -> None:
        """Slugs ending in '-kassa' are rejected (would take over another tenant's kassa host)."""
        with self.assertRaises(ValidationError):
            validate_tenant_slug("korenschoof-kassa")

    def test_reserved_slugs_rejected(self) -> None:
        """Reserved slugs are rejected."""
        for slug in ["www", "api", "admin", "mail", "madeflow"]:
            with self.assertRaises(ValidationError, msg=f"'{slug}' should be rejected"):
                validate_tenant_slug(slug)
