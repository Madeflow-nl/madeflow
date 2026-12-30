from __future__ import annotations

from decimal import Decimal

from django.db.models import Avg, Count

from products.models import Product


def update_product_rating(product: Product) -> None:
    """Recalculate rating_score and rating_count from ProductRatings."""
    agg = product.ratings.aggregate(avg=Avg("stars"), cnt=Count("id"))
    count: int = agg["cnt"] or 0
    if count > 0:
        product.rating_score = Decimal(str(round(agg["avg"], 1)))
        product.rating_count = count
    else:
        product.rating_score = None
        product.rating_count = 0
    product.save(update_fields=["rating_score", "rating_count"])
