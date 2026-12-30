__all__ = [
    "about",
    "cart",
    "checkout",
    "confirmation",
    "confirmation_ical",
    "cookies",
    "create_consumer_account_view",
    "custom_403",
    "custom_404",
    "custom_500",
    "homepage",
    "order_landing",
    "kies_deur",
    "order_status",
    "payment_failed",
    "payment_retry",
    "payment_return",
    "privacy",
    "product_detail",
    "products",
    "robots_txt",
    "terms",
    "workshop_doorverwijzing",
]

from shop.views.checkout import cart, checkout, products
from shop.views.errors import custom_403, custom_404, custom_500
from shop.views.homepage import homepage, product_detail
from shop.views.legal import about, cookies, privacy, terms
from shop.views.order_landing import kies_deur, order_landing
from shop.views.seo import robots_txt
from shop.views.status import (
    confirmation,
    confirmation_ical,
    create_consumer_account_view,
    order_status,
    payment_failed,
    payment_retry,
    payment_return,
)
from shop.views.workshop import workshop_doorverwijzing
