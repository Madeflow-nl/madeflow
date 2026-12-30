"""Notifications context-package: builders voor email-templates.

Split uit notifications/context.py voor onderhoudbaarheid:
- _helpers.py: lage-niveau helpers (format, tint, contact rows, lines).
- _brand.py: K5 token + brand-context bouwers + MADEFLOW_TOKENS.
- order_lifecycle.py: normale order-flow (confirmation .. order-shipped).
- order_invoice.py: on-account / factuur-flow.
- order_changes.py: cancel / wijziging-meldingen.
- account.py: welcome-emails (B2B + consumer).
- reminders.py: review-uitnodigingen.

Package-naam is exact 'context' (enkelvoud) zodat alle bestaande caller-
imports vanuit notifications.context onveranderd blijven werken via deze
re-export-laag. Inclusief private namen die door tests worden geimporteerd
(`_build_brand_context`, `MADEFLOW_TOKENS`).
"""

from __future__ import annotations

from ._brand import (
    MADEFLOW_BRAND_EXTRAS,
    MADEFLOW_TOKENS,
    _build_brand_context,
    _get_base_context,
    build_baker_email_context,
    build_email_context,
    build_madeflow_email_context,
)
from ._helpers import (
    _build_contact_rows,
    _build_order_lines,
    _build_product_lines,
    _format_date,
    _format_dutch_date,
    _format_price,
    _get_customer_details,
    _get_delivery_context,
    _get_payment_display,
    _get_pickup_context,
    _get_product_image_url,
    _get_vat_rate_display,
    _get_voornaam,
    build_google_fonts_url,
    get_random_faq_tip,
    tint_color,
)
from .account import (
    build_account_welcome_context,
    build_consumer_account_invite_context,
    build_consumer_welcome_context,
    build_signup_activation_context,
)
from .order_changes import (
    build_order_cancelled_context,
    build_order_modified_context,
    build_pickup_date_changed_context,
    build_pickup_location_changed_context,
)
from .order_invoice import (
    build_order_on_account_context,
    build_order_reminder_context,
    build_payment_received_context,
)
from .order_lifecycle import (
    bevestiging_template,
    build_baking_reminder_context,
    build_checkout_reminder_context,
    build_new_order_bakery_context,
    build_order_confirmation_context,
    build_order_shipped_context,
    build_payment_failed_context,
    build_payment_reminder_context,
    build_ready_for_pickup_context,
)
from .reminders import build_review_google_context, build_review_rating_context

__all__ = [
    "MADEFLOW_BRAND_EXTRAS",
    "MADEFLOW_TOKENS",
    "_build_brand_context",
    "_build_contact_rows",
    "_build_order_lines",
    "_build_product_lines",
    "_format_date",
    "_format_dutch_date",
    "_format_price",
    "_get_base_context",
    "_get_customer_details",
    "_get_delivery_context",
    "_get_payment_display",
    "_get_pickup_context",
    "_get_product_image_url",
    "_get_vat_rate_display",
    "_get_voornaam",
    "build_account_welcome_context",
    "build_baker_email_context",
    "build_baking_reminder_context",
    "build_checkout_reminder_context",
    "build_consumer_account_invite_context",
    "build_signup_activation_context",
    "build_consumer_welcome_context",
    "build_email_context",
    "build_google_fonts_url",
    "build_madeflow_email_context",
    "build_new_order_bakery_context",
    "build_order_cancelled_context",
    "bevestiging_template",
    "build_order_confirmation_context",
    "build_order_modified_context",
    "build_order_on_account_context",
    "build_order_reminder_context",
    "build_order_shipped_context",
    "build_payment_failed_context",
    "build_payment_received_context",
    "build_payment_reminder_context",
    "build_pickup_date_changed_context",
    "build_pickup_location_changed_context",
    "build_ready_for_pickup_context",
    "build_review_google_context",
    "build_review_rating_context",
    "get_random_faq_tip",
    "tint_color",
]
