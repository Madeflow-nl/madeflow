from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db.models import QuerySet
from django.utils import timezone
from django.utils.translation import gettext

from core.models import Tenant
from pricing.utils import price_excl_to_incl, quantize_for_display
from products.models import PriceCategory, Product


def winkelprijs(
    bedrag_excl: Decimal | None,
    product: Product,
    categorie: PriceCategory | None,
) -> Decimal | None:
    """De prijs die de bezoeker in de winkel ziet, inclusief btw waar dat hoort.

    Waarheids-contract: ``None`` blijft ``None``, zodat een product zonder prijs
    herkenbaar blijft in plaats van als 0,00 te verschijnen. Telt de btw erbij
    zodra de prijscategorie inclusief toont en het product een btw-categorie
    heeft; anders wordt het bedrag alleen afgerond. De omrekening en de afronding
    lopen via ``pricing.utils`` (ADR-0006), zodat de winkelrij, de productpagina
    en de Product-JSON-LD dezelfde cent noemen.

    ProductPrice.price heeft zes decimalen (products/models/pricing.py), en die
    komen zonder afronding als "4,750000" op de pagina. Elke plek die een prijs
    aan een template of aan markup geeft hoort hier langs.
    """
    if bedrag_excl is None:
        return None
    if categorie is not None and categorie.display_incl_vat and product.vat_category:
        return price_excl_to_incl(bedrag_excl, product.vat_category.rate)
    return quantize_for_display(bedrag_excl)


def winkel_producten(
    tenant: Tenant, met_kassa: bool = False
) -> tuple[QuerySet[Product], PriceCategory | None]:
    """De producten die een bezoeker op de homepage mag zien, met de standaard-prijscategorie.

    Waarheids-contract: actief, een hoofdproduct (geen variant), geen verzendkosten, een
    beschikbare prijs in de standaardcategorie, zichtbaar voor de klant (geen alleen-kassa,
    niet buiten een verborgen periode), en altijd binnen deze tenant. Dezelfde regel als de
    catalogus-API (``api/views/webshop_catalog.py``), zodat de homepage niets toont wat de
    winkel zelf verbergt.
    Zonder standaardcategorie een lege queryset en ``None``: dan valt er niets te prijzen.
    Gedeeld door de uitgelichte producten hier en de blokken in ``pages/services_winkel.py``,
    zodat er één regel is voor wat de homepage toont.

    ``met_kassa``: ook alleen-kassa-producten, voor een menukaart die laat zien wat je in de zaak
    kunt krijgen (``visible_on_menukaart``). Alleen om te tonen, nooit voor een mandje.
    """
    default_cat = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    if not default_cat:
        return Product.objects.none(), None
    basis = Product.objects.for_tenant(tenant).filter(
        is_active=True,
        is_shipping_fee=False,
        parent__isnull=True,
        prices__category=default_cat,
        prices__is_available=True,
    )
    # Geen alleen-kassa (behalve op de menukaart), niet buiten een verborgen periode.
    basis = basis.visible_on_menukaart() if met_kassa else basis.visible_for_customer()
    qs = basis.select_related("vat_category").prefetch_related("prices__category").distinct()
    return qs, default_cat


def zet_weergaveprijzen(products: list[Product], default_cat: PriceCategory) -> None:
    """Zet ``retail_price`` op elk product, uit de al geprefetchte prijzen (geen query per product)."""
    for p in products:
        pp = next(
            (
                prijs
                for prijs in p.prices.all()
                if prijs.category_id == default_cat.pk and prijs.is_available
            ),
            None,
        )
        p.retail_price = winkelprijs(  # type: ignore[attr-defined]
            pp.price if pp is not None else None, p, default_cat
        )


def get_featured_products(tenant: Tenant) -> list[Product]:
    """Return featured active products with annotated retail prices.

    Behaviour:
    - Products explicitly marked ``is_featured`` are preferred.
    - When more featured products exist than ``tenant.featured_product_count``,
      a random subset is returned (``order_by('?')``).
    - When *no* product is featured, the newest active products are returned
      as a fallback.
    - Each returned product has ``retail_price`` set so the template can
      render prices without extra queries.
    """
    count: int = tenant.featured_product_count or 3

    base_qs, default_cat = winkel_producten(tenant)
    if default_cat is None:
        return []

    featured_qs = base_qs.filter(is_featured=True)

    if featured_qs.exists():
        products = list(featured_qs.order_by("?")[:count])
    else:
        products = list(base_qs.order_by("-created_at")[:count])

    zet_weergaveprijzen(products, default_cat)
    return products


def get_google_reviews_for_display(
    place_id: str, tenant_id: int | str = "", sortering: str = "newest"
) -> dict[str, Any]:
    """Fetch and format Google Reviews for homepage display.

    Returns a dict with keys ``reviews``, ``review_score``, and ``review_count``.
    Reviews are filtered to >= 4 stars and limited to 5.

    Waarheids-contract: de volgorde van Google blijft staan. Die vraagt om
    ``reviews_sort=newest``, dus de nieuwste review staat vooraan. Hier stond
    een ``random.shuffle`` die dat weggooide, waardoor een verse review op een
    willekeurige plek belandde.
    """
    # Import here to avoid circular imports: core.services.google_reviews
    # depends on models that may transitively import from shop.
    from core.services.google_reviews import get_review_summary

    summary = get_review_summary(place_id, tenant_id=tenant_id, sortering=sortering)
    review_score = str(summary["rating"]) if summary["rating"] else ""
    review_count: int = summary["review_count"]

    # Filter reviews: min 4 stars, max 5 reviews, nieuwste eerst
    all_reviews = summary.get("reviews", [])
    filtered_reviews = [r for r in all_reviews if r.get("rating", 0) >= 4][:5]

    # Format reviews for template
    formatted: list[dict[str, Any]] = []
    for review in filtered_reviews:
        rating = review.get("rating", 0)
        stars_display = "★" * rating + "☆" * (5 - rating)
        author = review.get("author_name", "Anoniem")
        initials = "".join(word[0].upper() for word in author.split()[:2]) if author else "?"
        text = review.get("text", "")
        # Truncate text to 150 chars
        if len(text) > 150:
            text = text[:147] + "..."
        formatted.append(
            {
                "stars_display": stars_display,
                "name": author,
                "initials": initials,
                "text": text,
                "relative_time": review.get("relative_time_description", ""),
                "verified": False,  # Google reviews are not "verified" in our system
            }
        )

    return {
        "reviews": formatted,
        "review_score": review_score,
        "review_count": review_count,
    }


def build_shop_home_context(tenant: Tenant) -> dict[str, Any]:
    """Bouw de request-vrije content-context voor de webshop-homepage.

    Single source voor zowel de echte ``homepage``-view als de onboarding-
    preview-route (anti-drift): producten, brandkit, locaties, reviews,
    announcement, about, delivery, FAQ en showcase. De request-afhankelijke SEO
    (meta/canonical/jsonld) en de module-modus-redirect blijven in de view.

    Lokale model-imports (zoals ``get_google_reviews_for_display`` hierboven) om
    circulaire imports met de shop-modellen te vermijden.
    """
    from branding.models import BrandKit, ShowcaseCard
    from orders.models import PickupLocation
    from shop.models import FaqItem

    products_with_prices = get_featured_products(tenant)
    locations = (
        PickupLocation.objects.for_tenant(tenant).bookable_on(timezone.localdate()).order_by("name")
    )
    brandkit = BrandKit.load(tenant)

    google_reviews: list[dict[str, Any]] = []
    google_review_score = ""
    google_review_count = 0
    google_place_id = tenant.google_place_id
    if google_place_id:
        review_data = get_google_reviews_for_display(google_place_id, tenant_id=tenant.pk)
        google_reviews = review_data["reviews"]
        google_review_score = review_data["review_score"]
        google_review_count = review_data["review_count"]

    announcement_text = ""
    if (
        brandkit.announcement_active
        and brandkit.announcement_text
        and not brandkit.announcement_expired
    ):
        announcement_text = brandkit.announcement_text

    show_delivery_banner = (
        tenant.fulfilment_mode in ("delivery_only", "pickup_and_delivery")
        and tenant.delivery_area_text
    )
    free_shipping_display = (
        f"€{tenant.free_shipping_threshold:.0f}" if tenant.free_shipping_threshold else ""
    )

    return {
        "featured_products": products_with_prices,
        "pickup_locations": locations,
        "announcement_text": announcement_text,
        "hero_title": brandkit.hero_title,
        "reviews": google_reviews,
        "review_score": google_review_score,
        "review_count": google_review_count,
        "google_place_id": google_place_id,
        # Over ons (angled cards)
        "about_photo": brandkit.about_image if brandkit.about_image else None,
        "about_photo_caption": brandkit.about_photo_caption,
        "about_heading": brandkit.about_heading,
        "about_text": brandkit.about_text,
        "about_link_url": brandkit.about_link_url,
        "about_link_text": brandkit.about_link_text or gettext("Meer over onze werkwijze"),
        # FAQ items (conditioneel op homepage)
        "faq_items": (
            FaqItem.tenant_objects.for_tenant(tenant).filter(is_active=True)
            if tenant.show_faq
            else FaqItem.objects.none()
        ),
        # Uit de bakkerij (showcase cards, carousel)
        "showcase_cards": ShowcaseCard.objects.filter(tenant=tenant, is_active=True),
        "whatsapp_number": brandkit.whatsapp_number or "",
        "show_delivery_banner": show_delivery_banner,
        "delivery_area_text": tenant.delivery_area_text,
        "delivery_day_text": tenant.delivery_day_text,
        "free_shipping_display": free_shipping_display,
    }
