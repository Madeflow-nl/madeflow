from django.urls import include, path
from rest_framework.routers import DefaultRouter

from api.views import keuzelijsten as kl
from api.views.dough_pool import DoughPoolViewSet
from api.views.oven_screen import OvenScreenWeekView
from api.views.oven_screen_bake import OvenScreenBakeView
from api.views.pakbon_print import PakbonPrintDagView
from api.views.printbrug import PrintOpdrachtenView, PrintResultaatView
from api.views.product_options import OptionCategoryPriceView
from api.views.productielijst_print import ProductielijstPrintView
from api.views.vandaag_te_koop import vandaag_te_koop_view
from api.views.webshop_dough_hold import dough_hold_view
from api.views.winkelstand import WinkelstandView
from orders.api.order_edit_views import OrderEditViewSet
from payments.views import webhook_view
from payments.views_btcpay_webhook import btcpay_webhook
from payments.views_invoice_webhook import invoice_payment_webhook
from payments.views_order_webhook import order_payment_webhook
from shop.views.faq_api import faq_order_page
from website_agenda.views_api import agenda_feed

from . import views

app_name = "api"

router = DefaultRouter()
router.register(r"products/manage", views.ProductViewSet, basename="product-manage")
router.register(r"orders/edit", OrderEditViewSet, basename="order-edit")
router.register(r"dough-pools", DoughPoolViewSet, basename="dough-pool")

# Nested option views (list/create + detail/update/delete)
option_list = views.ProductOptionViewSet.as_view({"get": "list", "post": "create"})
option_detail = views.ProductOptionViewSet.as_view(
    {"get": "retrieve", "patch": "partial_update", "delete": "destroy"}
)

urlpatterns = [
    path("health/", views.health, name="health"),
    path("v1/oven-screen/week/", OvenScreenWeekView.as_view(), name="oven-screen-week"),
    path("v1/oven-screen/bakes/", OvenScreenBakeView.as_view(), name="oven-screen-bakes"),
    path("v1/pakbon-print/dag/", PakbonPrintDagView.as_view(), name="pakbon-print-dag"),
    path("v1/printbrug/opdrachten/", PrintOpdrachtenView.as_view(), name="printbrug-opdrachten"),
    path(
        "v1/printbrug/opdrachten/<int:job_id>/resultaat/",
        PrintResultaatView.as_view(),
        name="printbrug-resultaat",
    ),
    path(
        "v1/productielijst-print/",
        ProductielijstPrintView.as_view(),
        name="productielijst-print",
    ),
    path("v1/winkelstand/", WinkelstandView.as_view(), name="winkelstand"),
    path("website/agenda/", agenda_feed, name="website-agenda"),
    path("winkel/vandaag/", vandaag_te_koop_view, name="vandaag-te-koop"),
    path("products/", views.ProductListView.as_view(), name="products"),
    path("categories/", views.CategoryListView.as_view(), name="categories"),
    path("pickup-locations/", views.PickupLocationListView.as_view(), name="pickup-locations"),
    path("available-dates/", views.available_dates, name="available-dates"),
    path("checkout-config/", views.checkout_config, name="checkout-config"),
    path("checkout-config/slots/", views.slot_availability_view, name="checkout-slots"),
    path("checkout-config/slot-hold/", views.slot_hold_view, name="checkout-slot-hold"),
    path("checkout-config/dough-hold/", dough_hold_view, name="checkout-dough-hold"),
    path("orders/", views.create_order_view, name="create-order"),
    path("verzendquote/", views.verzendquote_view, name="webshop-verzendquote"),
    path("promo/quote/", views.promo_quote_view, name="webshop-promo-quote"),
    path("postcode/", views.postcode_view, name="webshop-postcode"),
    path("open-order/<uuid:token>/", views.open_order_view, name="webshop-open-order"),
    path(
        "open-order/<uuid:token>/aanpassen/",
        views.open_order_aanpassen_view,
        name="webshop-open-order-aanpassen",
    ),
    path("herroepen/opzoeken/", views.herroepen_opzoeken_view, name="herroepen-opzoeken"),
    path("herroepen/bevestigen/", views.herroepen_bevestigen_view, name="herroepen-bevestigen"),
    path("orders/<str:tracking_token>/status/", views.order_status_view, name="order-status"),
    path("orders/<str:tracking_token>/rate/", views.rate_product_view, name="rate-product"),
    path(
        "orders/<str:tracking_token>/retour/", views.retour_aanmelden_view, name="retour-aanmelden"
    ),
    path(
        "orders/<str:tracking_token>/retour/<int:retour_id>/betalen/",
        views.retour_betalen_view,
        name="retour-betalen",
    ),
    path(
        "orders/<str:tracking_token>/rate/feedback/",
        views.submit_review_feedback_view,
        name="rate-feedback",
    ),
    path(
        "product-prices/<int:pk>/toggle-available/",
        views.ProductPriceToggleView.as_view(),
        name="product-price-toggle",
    ),
    path(
        "products/manage/<int:pk>/webshop/",
        views.ProductWebshopToggleView.as_view(),
        name="product-webshop-toggle",
    ),
    path(
        "products/manage/<int:product_pk>/options/",
        option_list,
        name="product-option-list",
    ),
    path(
        "products/manage/<int:product_pk>/options/<int:pk>/",
        option_detail,
        name="product-option-detail",
    ),
    path(
        "products/manage/<int:product_pk>/options/<int:option_pk>/category-prices/",
        OptionCategoryPriceView.as_view(),
        name="product-option-category-prices",
    ),
    # Keuzelijsten (ADR-0025)
    path("keuzelijsten/", kl.KeuzelijstenView.as_view(), name="keuzelijst-list"),
    path("keuzelijsten/<int:pk>/", kl.KeuzelijstView.as_view(), name="keuzelijst-detail"),
    path("keuzelijsten/<int:lijst_pk>/keuzes/", kl.KeuzesView.as_view(), name="keuze-list"),
    path(
        "keuzelijsten/<int:lijst_pk>/keuzes/<int:pk>/",
        kl.KeuzeView.as_view(),
        name="keuze-detail",
    ),
    path(
        "keuzelijsten/<int:lijst_pk>/keuzes/<int:option_pk>/category-prices/",
        kl.KeuzePrijzenView.as_view(),
        name="keuze-category-prices",
    ),
    path(
        "products/manage/<int:product_pk>/keuzelijsten/",
        kl.KoppelingenView.as_view(),
        name="product-keuzelijst-list",
    ),
    path(
        "products/manage/<int:product_pk>/keuzelijsten/<int:pk>/",
        kl.KoppelingView.as_view(),
        name="product-keuzelijst-detail",
    ),
    path("faq/order-page/", faq_order_page, name="faq-order-page"),
    path("analytics/view/", views.analytics_view_noop, name="analytics-view"),
    path("js-errors/", views.js_error_log_view, name="js-errors"),
    path("demo/send-email/", views.demo_send_email, name="demo-send-email"),
    path("payments/webhook/", webhook_view, name="payments-webhook"),
    path("payments/invoice-webhook/", invoice_payment_webhook, name="payments-invoice-webhook"),
    path("payments/order-webhook/", order_payment_webhook, name="payments-order-webhook"),
    path("payments/btcpay-webhook/", btcpay_webhook, name="payments-btcpay-webhook"),
    path("", include(router.urls)),
]
