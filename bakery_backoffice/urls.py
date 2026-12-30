"""
URL configuration for bakery_backoffice project.
"""

from axes.decorators import axes_dispatch
from django.apps import apps
from django.conf import settings
from django.conf.urls.static import static
from django.contrib.auth.views import LoginView, LogoutView
from django.urls import include, path
from django_ratelimit.decorators import ratelimit

from accounts.views import backoffice_password_set, demo_auto_login
from accounts.views.backoffice_password_forgot import backoffice_password_forgot
from accounts.views.hercontrole import hercontrole_2fa
from accounts.views.totp import totp_enroll, totp_recovery_login, totp_verify
from core.admin import maintenance_tools, platform_admin
from core.views_settings import log_support_click, submit_support_question
from orders import views as order_views
from orders.views.setup_wizard_accountant import accountant_code
from recurring_orders.views import recurring_overview, schedule_quickview
from recurring_orders.views_wijzig_modal import schedule_wijzigen_fragment

# De inrichtingswizard (private app onboarding) staat vóór core.urls, zodat zijn paden
# voorrang houden zoals voorheen; zonder de app vervalt de regel (D5b).
_onboarding_urls = [path("", include("onboarding.urls"))] if apps.is_installed("onboarding") else []

urlpatterns = [
    path("cadeau/", include("gifts.urls")),
    # Webhooks (before tenant-scoped routes)
    path("notifications/", include("notifications.urls")),
    # Login (public, no namespace). axes_dispatch geeft de brute-force-lockout
    # (zelfde bescherming als de shop-login); zonder dit telt axes wel maar
    # blokkeert het de staff-login nooit. De IP-rem begrenst raden over veel
    # accounts tegelijk (axes telt per account + IP, AUTH-01).
    path(
        "login/",
        ratelimit(key="ip", rate="30/h", method="POST", block=True)(
            axes_dispatch(LoginView.as_view(template_name="auth/login.html"))
        ),
        name="login",
    ),
    # Backoffice-logout: eigen route (POST), wist de sessie en landt op het eigen
    # inlogscherm. NIET admin:logout gebruiken - dat bounced niet-superusers naar
    # het admin-inlogscherm zonder uit te loggen.
    path("logout/", LogoutView.as_view(next_page="/login/"), name="logout"),
    # Demo auto-login (signed token, 30 days)
    path("demo-login/<str:token>/", demo_auto_login, name="demo_auto_login"),
    # Staff invitation: password set
    path(
        "account/wachtwoord-instellen/<uidb64>/<token>/",
        backoffice_password_set,
        name="backoffice-password-set",
    ),
    # Wachtwoord vergeten voor medewerkers: publiek, maakt geen sessie (IP-rem in de view).
    path(
        "account/wachtwoord-vergeten/",
        backoffice_password_forgot,
        name="backoffice-password-forgot",
    ),
    # Backoffice TOTP-2FA (enrollment + verify). Enforcement-gate komt in COMMIT_08.
    path("account/2fa/instellen/", totp_enroll, name="totp-enroll"),
    path("account/2fa/verifieren/", totp_verify, name="totp-verify"),
    path("account/2fa/herstelcode/", totp_recovery_login, name="totp-recovery-login"),
    # Bewust NIET onder /account/2fa/: die prefix is TOTP-exempt; hercontrole eist een
    # al geverifieerde sessie.
    path("account/hercontrole/", hercontrole_2fa, name="hercontrole-2fa"),
    # Maintenance routes MUST come BEFORE admin catch-all pattern
    path("admin/maintenance/", maintenance_tools, name="admin_maintenance_tools"),
    # Django admin (superusers only via PlatformAdminSite)
    path("admin/", platform_admin.urls),
    *_onboarding_urls,
    path("", include("core.urls")),
    # Vast adres voor de boekhouder: code uit de mail invullen (boekhoudwizard, 2 dec 2026).
    path("boekhouder/", accountant_code, name="accountant_code"),
    path("orders/", include("orders.urls")),
    path("customers/", include("customers.urls")),
    path("klanten/accounts/", include("accounts.urls")),
    path("mededelingen/", include("announcements.urls")),
    path("production/", include("production.urls")),
    path("branding/", include("branding.urls")),
    path("payments/", include("payments.urls")),
    path("recipes/", include("recipes.urls")),
    path("leveringen/", include("sourcing.urls")),
    path("kassatelling/", include("kassa.urls_backoffice")),
    path("products/", include("products.urls")),
    # Alerts API
    path("", include("alerts.urls")),
    # API endpoints
    # Agent-ingang (ADR-0018): alleen op de backoffice-host, eigen auth-schema per route.
    path("api/v1/agent/", include("api.urls_agent")),
    path("api/", include("api.urls")),
    path("api/forecasting/", include("forecasting.urls")),
    path("api/order-schedules/", include("recurring_orders.urls")),
    path("herhalingen/", recurring_overview, name="recurring-overview"),
    path("herhalingen/<int:pk>/paneel/", schedule_quickview, name="recurring-quickview"),
    path(
        "herhalingen/<int:pk>/wijzigen/",
        schedule_wijzigen_fragment,
        name="recurring-wijzigen",
    ),
    path("orders/api/products/", order_views.api_products, name="api_products"),
    path("api/support-click/", log_support_click, name="log_support_click"),
    path("api/support-question/", submit_support_question, name="submit_support_question"),
]

# Permissie-decorators (core/mixins.py) raisen PermissionDenied; deze handler
# rendert de backoffice-403 (auth/403.html met backoffice-chrome).
handler403 = "bakery_backoffice.views.permission_denied"
# Een adres dat niet bestaat: eigen pagina in de schermtaal (alleen deze urlconf).
handler404 = "bakery_backoffice.views.page_not_found"

# Private MadeFlow-apps (D5b): alleen routes als de app geladen is.
if apps.is_installed("platform_admin"):
    urlpatterns += [path("platform/", include("platform_admin.urls"))]
if apps.is_installed("platform_mail"):
    urlpatterns += [path("platform/mailbox/", include("platform_mail.urls"))]
if apps.is_installed("demo_tour"):
    urlpatterns += [path("", include("demo_tour.urls_backoffice"))]

# Serve static and media files in development
if settings.DEBUG:
    from django.contrib.staticfiles.urls import staticfiles_urlpatterns

    urlpatterns += staticfiles_urlpatterns()
    # Serve media files (user uploads like logos)
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
