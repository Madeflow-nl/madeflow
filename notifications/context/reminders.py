"""Email-context bouwers voor review-uitnodigingen (Google + product-rating)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, pgettext

from branding.models import BrandKit
from core.services.host_urls import host_url

from ._brand import _get_base_context, build_email_context
from ._helpers import _build_product_lines, _in_mailtaal

if TYPE_CHECKING:
    from orders.models import Order


@_in_mailtaal
def build_review_google_context(order: Order) -> dict[str, Any]:
    """Context voor het Google-reviewverzoek (nieuwe klanten); onderwerp in de mailtaal (77T014)."""
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit, email_type="review_google")
    else:
        context = _get_base_context()

    google_review_url = ""
    if tenant and tenant.google_place_id:
        google_review_url = (
            f"https://search.google.com/local/writereview?placeid={tenant.google_place_id}"
        )

    context.update(
        {
            "subject": gettext("Was het een cadeautje?") + " \U0001f381",
            "preheader": "Was het lekker? Heeft het je gesmaakt? Ben je blij?",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "google_review_url": google_review_url,
            "product_lines": _build_product_lines(
                order, tenant.get_shop_domain() if tenant else ""
            ),
        }
    )

    return context


@_in_mailtaal
def build_review_rating_context(order: Order) -> dict[str, Any]:
    """Context voor de beoordelingsmail (terugkerende klanten); onderwerp in de mailtaal (77T015).

    De productnaam is eigen inhoud en blijft zoals hij is; alleen het woord voor een order
    zonder product volgt de mailtaal.
    """
    tenant = order.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = build_email_context(order, tenant, brandkit, email_type="review_rating")
    else:
        context = _get_base_context()

    shop_domain = tenant.get_shop_domain() if tenant else ""

    # Pick first product for rating
    first_line = order.lines.select_related("product").first()
    first_product = (
        first_line.product.name
        if first_line and first_line.product
        else pgettext("beoordeling zonder product", "bestelling")
    )

    # Build star-rating URLs for the first product only (een vrije regel heeft geen product om te beoordelen)
    star_urls: dict[int, str] = {}
    if first_line and first_line.product:
        for stars in range(1, 6):
            if shop_domain and order.tracking_token:
                star_urls[stars] = (
                    f"{host_url(shop_domain)}/api/orders/{order.tracking_token}"
                    f"/rate/?product={first_line.product.pk}&stars={stars}"
                )
            else:
                star_urls[stars] = ""

    # Emoji faces for rating scale: 1=bad to 5=great
    rating_emojis = {
        1: "\U0001f615",
        2: "\U0001f610",
        3: "\U0001f642",
        4: "\U0001f60a",
        5: "\U0001f929",
    }
    rating_items = [{"emoji": rating_emojis[s], "url": star_urls.get(s, "")} for s in range(1, 6)]

    rating_product = {
        "product_name": first_product,
        "product_id": first_line.product.pk if first_line and first_line.product else None,
        "star_urls": star_urls,
        "rating_items": rating_items,
    }

    context.update(
        {
            "subject": gettext("Werd je 🤩 van je %(product)s?") % {"product": first_product},
            "preheader": "We hebben ons best voor je gedaan!",
            "order_number": order.order_number or "",
            "customer_name": order.customer.name if order.customer else "",
            "rating_product": rating_product,
            "first_product": first_product,
        }
    )

    return context
