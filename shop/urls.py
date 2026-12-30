from django.apps import apps
from django.conf import settings
from django.conf.urls.static import static
from django.urls import include, path
from django.views.generic import RedirectView

from accounts.views import (
    email_preferences_update,
    magic_login,
    mail_unsubscribe,
    reminder_activate_view,
    shop_account_setup,
    shop_auto_login,
    shop_login,
    shop_logout,
    shop_magic_link_request,
    shop_orders,
    shop_password_forgot,
    shop_password_set,
    shop_profile,
    shop_reminder_disable,
    shop_reminder_dismiss,
    shop_reminder_set,
    shop_reminder_update,
    shop_settings,
    shop_signup_activate,
    shop_signup_request,
    shop_unsubscribe,
    shop_welcome,
)
from accounts.views.shop_recept import shop_recept_opnieuw
from core.views_csp import csp_report
from core.views_language import language_preference
from customers.views_newsletter import newsletter_unsubscribe
from kassa.views import qr_thanks as kassa_qr_thanks
from pages import views as pages_views
from shop.sitemaps import ProductSitemap, StaticPagesSitemap, tenant_sitemap_view
from shop.sitemaps_winkel import winkel_sitemap_view
from shop.views import kaart as kaart_views
from shop.views import seo as seo_views
from shop.views import winkel as winkel_views
from shop.views import winkel_artikelen as winkel_artikel_views
from shop.views import winkel_vragen as winkel_vragen_views

from . import views
from .views import recurring as recurring_views
from .views.boeklink import boek_link
from .views.contact import contact_versturen
from .views.herroepen import herroepen
from .views.invoice_pay import invoice_pay
from .views.order_edit import shop_order_edit
from .views.recurring_activation import guest_recurring_activation
from .views.recurring_confirm import mandate_confirm, mandate_confirm_return
from .views.reserveer import reserveer, reserveer_status, reserveer_terug
from .views.selfservice_pickup import (
    SelfServicePickupCatalogView,
    selfservice_pickup_checkout,
    selfservice_pickup_page,
)
from .views.winkel_voorbeeld import winkel_voorbeeld

# Custom error handlers for shop
handler403 = views.custom_403
handler404 = views.custom_404
handler500 = views.custom_500

sitemaps = {
    "static": StaticPagesSitemap,
    "products": ProductSitemap,
}


urlpatterns = [
    path("taal/", language_preference, name="shop-language"),
    path(
        "account/mail/afmelden/nieuwsbrief/<str:token>/",
        newsletter_unsubscribe,
        name="newsletter-unsubscribe",
    ),
    path("cadeau/", include("gifts.urls")),
    path("csp-report/", csp_report, name="shop-csp-report"),
    # Account / auth
    path("login/", RedirectView.as_view(pattern_name="shop-login", permanent=True)),
    path("account/login/", shop_login, name="shop-login"),
    path("account/auto-login/<str:token>/", shop_auto_login, name="shop-auto-login"),
    path("account/inloglink/", shop_magic_link_request, name="shop-magic-link"),
    path("account/inloglink/<str:token>/", magic_login, name="shop-magic-login"),
    path(
        "account/mail/afmelden/<str:token>/<str:soort>/",
        mail_unsubscribe,
        name="shop-mail-unsubscribe",
    ),
    path("account/logout/", shop_logout, name="shop-logout"),
    path("account/wachtwoord-vergeten/", shop_password_forgot, name="shop-password-forgot"),
    path(
        "account/wachtwoord-instellen/<uidb64>/<token>/",
        shop_password_set,
        name="shop-password-set",
    ),
    # Specifiek vóór de token-route van de order-uitnodiging hieronder.
    path("account/aanmaken/", shop_signup_request, name="shop-signup"),
    path(
        "account/activeren/<str:token>/",
        shop_signup_activate,
        name="shop-signup-activate",
    ),
    path(
        "account/aanmaken/<str:token>/",
        shop_account_setup,
        name="shop-account-setup",
    ),
    path("account/welkom/", shop_welcome, name="shop-welcome"),
    path("account/bestellingen/", shop_orders, name="shop-orders"),
    path(
        "account/bestellingen/<int:order_id>/wijzig/",
        shop_order_edit,
        name="shop-order-edit",
    ),
    path(
        "account/mijn-herhalingen/",
        recurring_views.shop_recurring_orders,
        name="shop-recurring-orders",
    ),
    path("account/gegevens/", shop_profile, name="shop-profile"),
    path("account/instellingen/", shop_settings, name="shop-settings"),
    path(
        "account/instellingen/email-voorkeuren/",
        email_preferences_update,
        name="shop-email-preferences",
    ),
    path("account/herinnering/instellen/", shop_reminder_set, name="shop-reminder-set"),
    path(
        "account/recept/<int:regel_id>/opnieuw/",
        shop_recept_opnieuw,
        name="shop-recept-opnieuw",
    ),
    path("account/herinnering/weigeren/", shop_reminder_dismiss, name="shop-reminder-dismiss"),
    path("account/herinnering/update/", shop_reminder_update, name="shop-reminder-update"),
    path(
        "account/herinnering/uitschrijven-interface/",
        shop_reminder_disable,
        name="shop-reminder-disable",
    ),
    path(
        "account/herinnering/uitschrijven/<uuid:token>/",
        shop_unsubscribe,
        name="shop-unsubscribe",
    ),
    path(
        "account/herinnering/activeer/<uuid:token>/",
        reminder_activate_view,
        name="reminder_activate",
    ),
    # Branding (shared with backoffice — needed for brandkit.css in base template)
    path("branding/", include("branding.urls")),
    # SEO
    path("robots.txt", views.robots_txt, name="shop-robots-txt"),
    path("llms.txt", seo_views.llms_txt, name="shop-llms-txt"),
    path("sitemap.xml", tenant_sitemap_view, {"sitemaps": sitemaps}, name="shop-sitemap"),
    # Pages: de landingspagina van de bakkerij staat op de root
    path("", pages_views.landing, name="shop-home"),
    path("bestellen/start/", views.order_landing, name="shop-order-landing"),
    path("bestellen/deur/<str:deur>/", views.kies_deur, name="shop-kies-deur"),
    path("assortiment/", views.products, name="shop-products"),
    path("product/<int:product_id>/", views.product_detail, name="shop-product-detail"),
    path("winkel/", winkel_views.winkel_overzicht, name="shop-winkel"),
    path("winkel/sitemap.xml", winkel_sitemap_view, name="shop-winkel-sitemap"),
    path("winkel/feed.xml", winkel_views.winkel_feed, name="shop-winkel-feed"),
    path("winkel/indexnow.txt", winkel_views.indexnow_sleutel, name="shop-winkel-indexnow"),
    path(
        "winkel/kennis/bloemtypen/",
        winkel_views.kennis_bloemtypen,
        name="shop-winkel-kennis-bloemtypen",
    ),
    path(
        "bloemkiezer/venster/",
        winkel_views.bloemkiezer_venster,
        name="shop-bloemkiezer-venster",
    ),
    path(
        "winkel/verkooppunten/",
        winkel_views.kennis_verkooppunten,
        name="shop-winkel-verkooppunten",
    ),
    path(
        "winkel/bloemkiezer/",
        winkel_views.kennis_bloemkiezer,
        name="shop-winkel-bloemkiezer",
    ),
    path(
        "winkel/bloemkiezer/<slug:keuze>/",
        winkel_views.kennis_bloemkiezer_keuze,
        name="shop-winkel-bloemkiezer-keuze",
    ),
    path(
        "winkel/kennis/watertemperatuur/",
        winkel_views.kennis_watertemperatuur,
        name="shop-winkel-kennis-watertemperatuur",
    ),
    path(
        "winkel/kennis/vragen/",
        winkel_vragen_views.kennis_vragen,
        name="shop-winkel-kennis-vragen",
    ),
    path(
        "winkel/kennis/vragen/<slug:slug>/",
        winkel_vragen_views.kennis_vraag,
        name="shop-winkel-kennis-vraag",
    ),
    path(
        "winkel/kennis/oogst-<int:jaar>/",
        winkel_views.kennis_oogst,
        name="shop-winkel-kennis-oogst",
    ),
    # Na de vaste kennispagina's: een artikel kan hun adres niet innemen (GERESERVEERD).
    path(
        "winkel/kennis/<slug:slug>/",
        winkel_artikel_views.kennis_artikel,
        name="shop-winkel-kennis-artikel",
    ),
    path("winkel/<slug:slug>/", winkel_views.winkel_adres, name="shop-winkel-product"),
    path("winkelwagen/", views.cart, name="shop-cart"),
    path("bestellen/", views.checkout, name="shop-checkout"),
    # Boeklink: zet een boeking (workshop) in het mandje en opent de afrekenpagina
    path("boek/<int:product_id>/", boek_link, name="shop-boek"),
    # Self-service ophaalpunt-QR (opt-in per tenant)
    path("ophaalpunt/", selfservice_pickup_page, name="shop-selfservice-pickup"),
    path(
        "ophaalpunt/producten/",
        SelfServicePickupCatalogView.as_view(),
        name="shop-selfservice-pickup-products",
    ),
    path(
        "ophaalpunt/afrekenen/",
        selfservice_pickup_checkout,
        name="shop-selfservice-pickup-checkout",
    ),
    # Bedankpagina = de bestaande publieke kassa-QR-bedankpagina (qr_thanks):
    # direct-betaald, bon, paid/pending/mislukt + auto-refresh. Host-onafhankelijk.
    path(
        "ophaalpunt/bedankt/<uuid:token>/",
        kassa_qr_thanks,
        name="shop-selfservice-pickup-thanks",
    ),
    # Reserveer direct vanuit 'Vandaag nog te koop' (docs/features/reserveer-direct.md)
    path("vandaag/reserveer/", reserveer, name="shop-reserveer"),
    path(
        "vandaag/reserveer/terug/<str:tracking_token>/",
        reserveer_terug,
        name="shop-reserveer-terug",
    ),
    path(
        "vandaag/reserveer/status/<str:tracking_token>/",
        reserveer_status,
        name="shop-reserveer-status",
    ),
    # Payment flow pages (E6-E9)
    path("betaling/terug/<str:tracking_token>/", views.payment_return, name="shop-payment-return"),
    path("bevestiging/<str:tracking_token>/", views.confirmation, name="shop-confirmation"),
    path(
        "bevestiging/<str:tracking_token>/account/",
        views.create_consumer_account_view,
        name="create_consumer_account",
    ),
    path(
        "bevestiging/<str:tracking_token>/agenda.ics",
        views.confirmation_ical,
        name="shop-confirmation-ical",
    ),
    path(
        "betaling/mislukt/<str:tracking_token>/", views.payment_failed, name="shop-payment-failed"
    ),
    path("betaling/opnieuw/<str:tracking_token>/", views.payment_retry, name="shop-payment-retry"),
    path("bestelling/<str:tracking_token>/", views.order_status, name="shop-order-status"),
    # Publieke factuur-betaalpagina (stabiele URL op mail, PDF en backoffice-knop)
    path("betaal/f/<str:pay_token>/", invoice_pay, name="shop-invoice-pay"),
    # Bevestigen van een vaste bestelling met automatische incasso (token uit de mail,
    # geen login; zie docs/features/herhaling-incasso.md)
    path(
        "herhaling/bevestigen/<str:token>/",
        mandate_confirm,
        name="shop-mandate-confirm",
    ),
    path(
        "herhaling/bevestigd/<str:token>/",
        mandate_confirm_return,
        name="shop-mandate-confirm-return",
    ),
    # Activeren van een vaste bestelling als gast (token uit de mail na de eerste
    # betaling; zie docs/features/vaste-bestelling-als-gast.md)
    path(
        "vaste-bestelling/activeren/<str:token>/",
        guest_recurring_activation,
        name="shop-guest-recurring-activation",
    ),
    # Legal pages
    path("privacy/", views.privacy, name="shop-privacy"),
    path("voorwaarden/", views.terms, name="shop-terms"),
    path("cookies/", views.cookies, name="shop-cookies"),
    # About page
    path("over-ons/", views.about, name="shop-about"),
    path("kaart/", kaart_views.kaart, name="shop-kaart"),
    path("contact/versturen/", contact_versturen, name="shop-contact-versturen"),
    path("herroepen/", herroepen, name="shop-herroepen"),
    path("winkel-voorbeeld/<str:token>/", winkel_voorbeeld, name="shop-winkel-voorbeeld"),
    # Workshop Desembrood (publieke aanvraagpagina, gated per tenant-slug)
    path("workshop/", views.workshop_doorverwijzing, name="workshop"),
    # API endpoints — zelfde als backoffice
    path("api/", include("api.urls")),
    path("api/order-schedules/", include("recurring_orders.urls")),
    # Pages: catch-all voor content pagina's (MOET ONDERAAN staan)
    path("<slug:slug>/", pages_views.page_detail, name="page-detail"),
]

# Media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# Geleide demo-rondleiding (private app demo_tour): alleen als die geladen is.
if apps.is_installed("demo_tour"):
    urlpatterns.insert(0, path("", include("demo_tour.urls")))
