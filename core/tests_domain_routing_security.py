"""Domeinen blijven uniek en routing vertrouwt uitsluitend bevestigde koppelingen."""

from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import HttpResponse
from django.test import RequestFactory, override_settings

from core.hostnames import unique_domain_map
from core.middleware import TenantRoutingMiddleware
from core.models import Tenant
from core.services.host_trust import _build_verified_hosts
from core.test_base import TwoTenantTestCase


@override_settings(ALLOWED_HOSTS=["*"])
class DomainRoutingSecurityTests(TwoTenantTestCase):
    def test_onbevestigd_custom_domein_geweigerd_staging_bereikbaar(self) -> None:
        self.tenant.domain_verified = False
        self.tenant.save(update_fields=["domain_verified"])
        middleware = TenantRoutingMiddleware(lambda request: HttpResponse("OK"))
        factory = RequestFactory()
        for host in (
            self.tenant.domain,
            f"backoffice.{self.tenant.domain}",
            f"kassa.{self.tenant.domain}",
        ):
            self.assertEqual(middleware(factory.get("/", HTTP_HOST=host)).status_code, 404)
        self.assertEqual(
            middleware(
                factory.get("/", HTTP_HOST=self.tenant.get_staging_shop_domain())
            ).status_code,
            200,
        )

    def test_intrekken_verificatie_werkt_ook_met_warme_routercache(self) -> None:
        middleware = TenantRoutingMiddleware(lambda request: HttpResponse("OK"))
        request = RequestFactory().get("/", HTTP_HOST=self.tenant.domain)
        self.assertEqual(middleware(request).status_code, 200)
        self.tenant.domain_verified = False
        self.tenant.save(update_fields=["domain_verified"])
        self.assertEqual(middleware(request).status_code, 404)

    def test_conflicterende_afgeleide_hosts_blokkeren_in_beide_volgordes(self) -> None:
        self.other_tenant.backoffice_domain = self.tenant.domain
        self.other_tenant.save(update_fields=["backoffice_domain"])
        for tenants in ([self.tenant, self.other_tenant], [self.other_tenant, self.tenant]):
            self.assertNotIn(self.tenant.domain, unique_domain_map(tenants))
        self.assertNotIn(self.tenant.domain, _build_verified_hosts())

    def test_inactieve_tenant_is_niet_csrf_vertrouwd(self) -> None:
        self.tenant.is_active = False
        self.tenant.save(update_fields=["is_active"])
        self.assertNotIn(self.tenant.domain, _build_verified_hosts())

    def test_domain_uniek_ook_bij_bulk_update_en_hoofdletters(self) -> None:
        with self.assertRaises(IntegrityError), transaction.atomic():
            Tenant.objects.filter(pk=self.other_tenant.pk).update(domain=self.tenant.domain.upper())
        self.other_tenant.domain = self.tenant.domain.upper()
        with self.assertRaises(ValidationError):
            self.other_tenant.save()
