"""Urlconf van de website op het hoofddomein van een bestelmodule-winkel.

Docs: docs/features/website-thema.md, "Website op het hoofddomein". Bovenaan wat de website zelf
serveert. Daarna een vangnet: verhaalpagina's toont hij, al het andere gaat naar hetzelfde pad op
bestellen. Onderaan de patronen van de winkel, alleen zodat {% url 'shop-cart' %} en dergelijke in
de templates blijven werken; die paden komen nooit voorbij het vangnet.
"""

from django.urls import include, path, re_path

from api import views as api_views
from core.views_csp import csp_report
from core.views_language import language_preference
from pages import views as pages_views
from shop import urls as winkel
from shop import views
from shop.sitemaps import WebsiteSitemap, tenant_sitemap_view
from shop.views.contact import contact_versturen
from shop.views.kaart import kaart
from shop.views.seo import robots_txt_website
from shop.views.website import website_of_winkel

handler403 = winkel.handler403
handler404 = winkel.handler404
handler500 = winkel.handler500

urlpatterns = [
    path("taal/", language_preference, name="shop-language"),
    path("", pages_views.landing),
    path("robots.txt", robots_txt_website),
    path("sitemap.xml", tenant_sitemap_view, {"sitemaps": {"website": WebsiteSitemap}}),
    path("branding/", include("branding.urls")),
    path("csp-report/", csp_report),
    path("privacy/", views.privacy),
    path("voorwaarden/", views.terms),
    path("cookies/", views.cookies),
    path("over-ons/", views.about),
    path("kaart/", kaart),
    path("contact/versturen/", contact_versturen),
    # Alleen-lezen catalogus voor de zoeksuggesties in de kop.
    path("api/products/", api_views.ProductListView.as_view()),
    path("api/categories/", api_views.CategoryListView.as_view()),
    re_path(r"^(?P<pad>.*)$", website_of_winkel),
    *winkel.urlpatterns,
]
