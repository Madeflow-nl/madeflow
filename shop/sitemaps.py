"""Sitemap configuratie voor de webshop."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from django.contrib.sitemaps import Sitemap
from django.contrib.sitemaps.views import sitemap as django_sitemap_view
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse
from django.urls import reverse

from products.models import Product


class StaticPagesSitemap(Sitemap[dict[str, Any]]):
    """Vaste pagina's: homepage, assortiment, juridisch, over ons."""

    protocol = "https"
    tenant: Any = None

    def items(self) -> list[dict[str, Any]]:
        return [
            {"name": "shop-home", "priority": 1.0, "changefreq": "weekly"},
            {"name": "shop-products", "priority": 0.9, "changefreq": "daily"},
            {"name": "shop-about", "priority": 0.4, "changefreq": "monthly"},
            {"name": "shop-privacy", "priority": 0.2, "changefreq": "monthly"},
            {"name": "shop-terms", "priority": 0.2, "changefreq": "monthly"},
            {"name": "shop-cookies", "priority": 0.2, "changefreq": "monthly"},
        ]

    def location(self, item: dict[str, Any]) -> str:
        return reverse(item["name"])

    def priority(self, item: dict[str, Any]) -> float:
        return float(item["priority"])

    def changefreq(self, item: dict[str, Any]) -> str:
        return str(item["changefreq"])

    def get_domain(self, site: Any | None = None) -> str:
        """Gebruik tenant shop domain i.p.v. Site framework."""
        if self.tenant and self.tenant.domain:
            return str(self.tenant.get_shop_domain())
        return super().get_domain(site)


class ProductSitemap(Sitemap[Product]):
    """Alle actieve producten; leeg zodra de winkelpagina's aan staan.

    Met het vinkje aan stuurt ``/product/<id>/`` door naar ``/winkel/<slug>/`` en noemt de
    winkelsitemap de producten. Een doorverwijzing hoort niet in een sitemap.
    """

    protocol = "https"
    changefreq = "weekly"
    priority = 0.8
    tenant: Any = None

    def items(self) -> QuerySet[Product]:
        # tenant-unscoped: for_tenant op de volgende regel
        qs = Product.objects.filter(is_active=True, is_shipping_fee=False)
        if self.tenant:
            if self.tenant.winkelpaginas_aan:
                return qs.none()
            qs = qs.for_tenant(self.tenant)
        # Verberg-buiten-periode producten horen niet in de sitemap (geen datum).
        return qs.visible_for_customer()

    def location(self, obj: Product) -> str:
        return reverse("shop-product-detail", kwargs={"product_id": obj.pk})

    def lastmod(self, obj: Product) -> datetime:
        return obj.updated_at

    def get_domain(self, site: Any | None = None) -> str:
        """Gebruik tenant shop domain i.p.v. Site framework."""
        if self.tenant and self.tenant.domain:
            return str(self.tenant.get_shop_domain())
        return super().get_domain(site)


class WebsiteSitemap(Sitemap[str]):
    """De website op het hoofddomein: homepage, verhaalpagina's en juridisch, geen producten."""

    protocol = "https"
    tenant: Any = None

    def items(self) -> list[str]:
        from pages.models import Page

        vast = ["/", reverse("shop-about"), reverse("shop-privacy"), reverse("shop-terms")]
        if self.tenant is None:
            return vast
        paginas = Page.objects.filter(
            tenant=self.tenant,
            is_active=True,
            is_landing=False,
            is_system=False,
            page_type=Page.TYPE_CONTENT,
        )
        return vast + [
            reverse("page-detail", kwargs={"slug": p.slug})
            for p in paginas
            if not p.is_doorverwijzing
        ]

    def location(self, item: str) -> str:
        return item

    def get_domain(self, site: Any | None = None) -> str:
        from core.hostnames import website_domein

        if self.tenant and website_domein(self.tenant):
            return website_domein(self.tenant)
        return super().get_domain(site)


def tenant_sitemap_view(
    request: HttpRequest, sitemaps: dict[str, type[Sitemap[Any]]], **kwargs: Any
) -> HttpResponse:
    """Wrap Django's sitemap view to pass tenant to sitemap classes."""
    tenant = getattr(request, "tenant", None)
    tenant_sitemaps: dict[str, type[Sitemap[Any]] | Sitemap[Any]] = {}
    for section, sitemap_cls in sitemaps.items():
        instance = sitemap_cls()
        instance.tenant = tenant  # type: ignore[attr-defined]
        tenant_sitemaps[section] = instance
    return django_sitemap_view(request, tenant_sitemaps, **kwargs)
