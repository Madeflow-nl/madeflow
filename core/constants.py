"""
Central constants for application logic.

These are truly constant values (security, mappings) that don't change per-client.
For client-specific styling/branding, use BrandKit.
"""

from __future__ import annotations

from typing import Any

from django.utils.translation import gettext_noop, pgettext_lazy

# Sort key whitelists (security - prevent SQL injection via sort parameter)
ORDER_SORT_KEYS = {
    "id": "id",
    "order_number": "order_number",
    "pickup_date": "pickup_date",
    "pickup_location": "pickup_location__name",
    "status": "status",
    "customer_name": "customer__name",
    "total": "total",
    "created_at": "created_at",
}

DASHBOARD_NEW_SORT_KEYS = {
    "customer": "customer__name",
    "pickup": "pickup_date",
    "amount": "total",
    "location": "pickup_location__name",
}

DASHBOARD_ACTION_SORT_KEYS = {
    "customer": "customer__name",
    "pickup": "pickup_date",
    "amount": "total",
    "type": "badge_text",
}

DASHBOARD_CONTACT_SORT_KEYS = {
    "date": "created_at",
}

CUSTOMER_SORT_KEYS = {
    "name": "name",
    "email": "email",
    "company": "company_name",
    "order_count": "order_count",
    "last_order_date": "last_order_date",
    "total_spent": "total_spent",
    "created_at": "created_at",
    "price_category": "price_category_sort",
    "outstanding_amount": "outstanding_amount",
    "has_account": "has_account",
    "has_override": "has_override",
}

ACCOUNT_SORT_KEYS = {
    "customer_name": "customer__name",
    "price_category": "price_category__name",
    "last_order_date": "last_order_date",
    "outstanding_amount": "outstanding_amount",
    "invoice_frequency": "invoice_frequency",
    "next_invoice_date": "next_invoice_date",
}

# Order statuses (single source of truth)
ORDER_STATUS_PENDING = "pending"
ORDER_STATUS_PROCESSING = "processing"
ORDER_STATUS_READY_PICKUP = "ready_pickup"
ORDER_STATUS_READY_SHIPPING = "ready_shipping"
ORDER_STATUS_COMPLETED = "completed"
ORDER_STATUS_CANCELLED = "cancelled"
ORDER_STATUS_REFUNDED = "refunded"
ORDER_STATUS_FAILED = "failed"

# Groepen
READY_STATUSES = (ORDER_STATUS_READY_PICKUP, ORDER_STATUS_READY_SHIPPING)
PRODUCTION_STATUSES = (
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
)
TERMINAL_STATUSES = (ORDER_STATUS_CANCELLED, ORDER_STATUS_REFUNDED)
REVENUE_STATUSES = (
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
    ORDER_STATUS_COMPLETED,
)
# Het productie-OVERZICHT (matrix/PDF's/dag-API) toont wat er voor een bakdag is
# GEMAAKT, dus inclusief afgeronde bestellingen - anders verdwijnt productie uit
# beeld zodra je een order voltooit. Lijnt uit met de massabalans
# (REVENUE_STATUSES). PRODUCTION_STATUSES zelf blijft "wat moet er nog gebakken".
PRODUCTION_OVERVIEW_STATUSES = PRODUCTION_STATUSES + (ORDER_STATUS_COMPLETED,)
# Statussen die de backoffice order-lijst standaard toont. Bewust losgekoppeld
# van PRODUCTION_STATUSES: de lijst toont OOK afgeronde bestellingen, zodat de
# bakker ziet wat al klaar is (grijs weergegeven, gesorteerd naar onderen).
ORDER_LIST_DEFAULT_STATUSES = PRODUCTION_STATUSES + (ORDER_STATUS_COMPLETED,)

# Nederlandse labels voor UI
STATUS_LABELS: dict[str, str] = {
    ORDER_STATUS_PENDING: "Wacht op betaling",
    ORDER_STATUS_PROCESSING: "In behandeling",
    ORDER_STATUS_READY_PICKUP: "Klaar voor afhaal",
    ORDER_STATUS_READY_SHIPPING: "Klaar voor verzending",
    ORDER_STATUS_COMPLETED: "Afgerond",
    ORDER_STATUS_CANCELLED: "Geannuleerd",
    ORDER_STATUS_REFUNDED: "Terugbetaald",
    ORDER_STATUS_FAILED: "Betaling mislukt",
}

# Statussen die zichtbaar zijn als keuze in de UI
UI_VISIBLE_STATUSES = (
    ORDER_STATUS_PENDING,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_CANCELLED,
    ORDER_STATUS_REFUNDED,
    ORDER_STATUS_FAILED,
)

# Badge CSS classes per status
STATUS_BADGE_CLASSES: dict[str, str] = {
    ORDER_STATUS_PENDING: "badge--accent",
    ORDER_STATUS_PROCESSING: "badge--warning",
    ORDER_STATUS_READY_PICKUP: "badge--success-light",
    ORDER_STATUS_READY_SHIPPING: "badge--success-light",
    ORDER_STATUS_COMPLETED: "badge--success",
    ORDER_STATUS_CANCELLED: "badge--danger",
    ORDER_STATUS_REFUNDED: "badge--neutral",
    ORDER_STATUS_FAILED: "badge--danger",
}

# Dot-kleuren per status (K5 tokens) voor statusmenu
STATUS_DOT_COLORS: dict[str, str] = {
    ORDER_STATUS_PENDING: "var(--color-accent)",
    ORDER_STATUS_PROCESSING: "var(--color-warning)",
    ORDER_STATUS_READY_PICKUP: "var(--green-dark)",
    ORDER_STATUS_READY_SHIPPING: "var(--green-dark)",
    ORDER_STATUS_COMPLETED: "var(--color-success)",
    ORDER_STATUS_CANCELLED: "var(--color-error)",
    ORDER_STATUS_REFUNDED: "var(--color-text-light)",
    ORDER_STATUS_FAILED: "var(--color-error)",
}

# Invoice status mapping (Invoice.status property: paid|sent|overdue|final|draft).
# Centrale single-source-of-truth voor labels + badge-classes; gebruikt door
# orders/templatetags/order_tags.py filters invoice_status_label /
# invoice_status_badge_class, door de facturenlijst-API (die de labels
# meeserveert) en door de factuurdetailpagina. Nergens anders hardcoden.
#
# Woordkeuze (2026-07-26): "Open" i.p.v. "Verstuurd" omdat de badge moet
# zeggen wat de factuur nú is, niet wat er ooit mee gebeurd is; "Te laat" i.p.v.
# "Verlopen" omdat dat laatste klinkt als een vervallen bon. Draft en final delen
# het label "Concept": beide betekenen voor de bakker "moet ik nog versturen".

# De waarden zijn vertaalbaar (lazy, context ``factuurstatus``); gebruik ``str()`` bij het
# serialiseren. Het label staat niet op de factuur-PDF of in de factuurmails (eigen documenttaal).
INVOICE_STATUS_LABELS: dict[str, Any] = {
    "paid": pgettext_lazy("factuurstatus", "Betaald"),
    "overdue": pgettext_lazy("factuurstatus", "Te laat"),
    "sent": pgettext_lazy("factuurstatus", "Open"),
    "final": pgettext_lazy("factuurstatus", "Concept"),
    "draft": pgettext_lazy("factuurstatus", "Concept"),
    # Creditfactuur: geld terug naar de klant (docs/features/creditfactuur-terugstorten.md)
    "refund_open": pgettext_lazy("factuurstatus", "Terug te betalen"),
    "refund_running": pgettext_lazy("factuurstatus", "Terugstorting loopt"),
    "refund_failed": pgettext_lazy("factuurstatus", "Terugstorting mislukt"),
    "refunded": pgettext_lazy("factuurstatus", "Terugbetaald"),
}

# Statussen van een creditfactuur die nog actie of afwachten vragen. Lijst-groep
# "Terug te betalen aan klant"; ``refunded`` hoort bij de betaalde facturen.
INVOICE_CREDIT_REFUND_PENDING_STATUSES: tuple[str, ...] = (
    "refund_open",
    "refund_running",
    "refund_failed",
)

INVOICE_STATUS_BADGE_CLASSES: dict[str, str] = {
    "paid": "badge--success",
    "overdue": "badge--danger",
    "sent": "badge--warning",
    "final": "badge--neutral",
    "draft": "badge--neutral",
    "refund_open": "badge--warning",
    "refund_running": "badge--neutral",
    "refund_failed": "badge--danger",
    "refunded": "badge--success",
}

# Email-delivery-event mapping (notifications.models.EmailDeliveryLog.EventType:
# delivered|permanent_fail|temporary_fail|complained). Gebruikt door de
# mail-historie op het klantprofiel.
EMAIL_EVENT_LABELS: dict[str, str] = {
    "delivered": "Bezorgd",
    "permanent_fail": "Bounced",
    "temporary_fail": "Tijdelijk mislukt",
    "complained": "Klacht (spam)",
}

EMAIL_EVENT_BADGE_CLASSES: dict[str, str] = {
    "delivered": "badge--success",
    "permanent_fail": "badge--danger",
    "temporary_fail": "badge--warning",
    "complained": "badge--warning",
}

# Convenience collections
ORDER_STATUSES_VALID = [
    ORDER_STATUS_PENDING,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_CANCELLED,
    ORDER_STATUS_REFUNDED,
    ORDER_STATUS_FAILED,
]

# ============================================================
# EU Allergens (Regulation 1169/2011)
# ============================================================
# The 14 mandatory allergens. Tuple of (code, Dutch label, search terms).
# Codes are English (machine-readable, i18n-ready).
# Labels are Dutch (current market), marked with gettext_noop: the Dutch text stays the msgid and
# the value; screens translate at display time via core.allergen_labels.allergeen_label().
# Search terms are Dutch (for hint-check against NL ingredient text).
#
# This is the SINGLE SOURCE OF TRUTH for allergen codes.
# Used by: Product.allergens, allergen_service hint-check,
# and future Ingredient.allergens (see PLAN_RECEPTUREN).

EU_ALLERGENS: tuple[tuple[str, str, tuple[str, ...]], ...] = (
    (
        "gluten",
        gettext_noop("Gluten"),
        (
            "tarwe",
            "rogge",
            "gerst",
            "haver",
            "spelt",
            "kamut",
            "bloem",
            "meel",
            "bulgur",
            "couscous",
            "seitan",
            "panko",
            "paneermeel",
            "crackers",
        ),
    ),
    ("crustaceans", gettext_noop("Schaaldieren"), ("garnaal", "kreeft", "krab", "scampi")),
    (
        "eggs",
        gettext_noop("Eieren"),
        (
            "ei",
            "eieren",
            "eigeel",
            "eiwit",
            "eipoeder",
            "meringue",
            "baiser",
            "marsepein",
        ),
    ),
    ("fish", gettext_noop("Vis"), ("vis", "haring", "zalm", "tonijn", "kabeljauw", "ansjovis")),
    ("peanuts", gettext_noop("Pinda's"), ("pinda", "pindakaas", "pindapasta")),
    ("soy", gettext_noop("Soja"), ("soja", "sojalecithine", "tofu", "tempeh", "edamame")),
    (
        "milk",
        gettext_noop("Melk"),
        (
            "melk",
            "boter",
            "room",
            "kaas",
            "wei",
            "lactose",
            "caseïne",
            "karnemelk",
            "yoghurt",
            "kwark",
            "crème",
            "ghee",
            "chocolade",
            "witte chocolade",
            "melkchocolade",
            "noga",
            "toffee",
            "karamel",
            "dulce",
        ),
    ),
    (
        "nuts",
        gettext_noop("Noten"),
        (
            "amandel",
            "hazelnoot",
            # Meervoud: "walnoot" zit niet in "walnoten" (bakkersproef 10 dec 2026, oranje).
            "hazelnoten",
            "walnoot",
            "walnoten",
            "paranoten",
            "cashew",
            "pecan",
            "paranoot",
            "pistache",
            "macadamia",
            "marsepein",
            "amandelspijs",
            "amandelmeel",
            "amandelschaafsel",
            "praline",
            "nougat",
            "gianduja",
            "frangipane",
            "notenpasta",
            "hazelnootpasta",
        ),
    ),
    ("celery", gettext_noop("Selderij"), ("selderij", "selderijzout", "selderijzaad")),
    ("mustard", gettext_noop("Mosterd"), ("mosterd", "mosterdzaad")),
    ("sesame", gettext_noop("Sesam"), ("sesam", "tahini", "sesamolie", "sesamzaad")),
    (
        "sulphites",
        gettext_noop("Sulfiet"),
        (
            "sulfiet",
            "sulfit",
            "zwavel",
            "gedroogd fruit",
            "abrikoos",
            "rozijn",
        ),
    ),
    ("lupin", gettext_noop("Lupine"), ("lupine", "lupinemeel")),
    ("molluscs", gettext_noop("Weekdieren"), ("mossel", "oester", "inktvis", "octopus", "slak")),
)

EU_ALLERGEN_CODES: tuple[str, ...] = tuple(code for code, _, _ in EU_ALLERGENS)

EU_ALLERGEN_LABELS: dict[str, str] = {code: label for code, label, _ in EU_ALLERGENS}

EU_ALLERGEN_HINTS: dict[str, tuple[str, ...]] = {code: terms for code, _, terms in EU_ALLERGENS}

# ============================================================
# Payment method codes (single source of truth)
# ============================================================
# These are the customer-facing payment methods that can be offered or excluded.
# "not_paid" is intentionally omitted — it is an internal/counter status, not selectable.
# "contant"/"pin" zijn bewust NIET hier: dat zijn kassa-only instrumenten, geen
# webshop-selecteerbare methoden (zie COUNTER_PAYMENT_METHODS).
VALID_PAYMENT_METHOD_CODES: frozenset[str] = frozenset({"mollie", "cod", "on_account", "bitcoin"})

# Backoffice "Nieuwe bestelling": op-rekening, nog-niet-betaald, of een
# betaalverzoek (mollie). "mollie" hier = de bakker stuurt de klant een
# betaallink-mail (order-betaalverzoek); de optie is in de UI alleen zichtbaar
# als de tenant een Mollie-key heeft en wordt aan de voordeur (Form) geweigerd
# zonder key of klant-e-mail. cod/contant/pin blijven kassa-only.
BACKOFFICE_ORDER_PAYMENT_METHODS: tuple[str, ...] = ("on_account", "not_paid", "mollie")

# Kassa-instrumenten: vastgelegd aan de toonbank via record_counter_payment.
# Landen op order.payment_method PLUS een Payment-record.
COUNTER_PAYMENT_METHODS: tuple[str, ...] = ("contant", "pin")

# Betaalwijzen van een pinterminal-aanbieder met een eigen waarde op de bestelling (ADR-0020;
# Mollie houdt "mollie"). Zo'n bestelling ontstaat alleen via de kassa met een gekoppelde
# terminal en is betaald zodra er een betaalde terminalbetaling aan hangt. Niet handmatig
# te kiezen: geen kassa-instrument (COUNTER_PAYMENT_METHODS) en geen backoffice-keuze.
TERMINAL_PAYMENT_METHODS: tuple[str, ...] = ("ccv",)

# Betaalmethoden die in de dagomzet-aggregatie meetellen. Single source of
# truth voor zowel daily_revenue (welke orders boeken) als de integriteits-
# orphan-check (welke orders verantwoord moeten zijn). contant/pin horen hier
# sinds de kassa ze vastlegt; anders vallen die verkopen stil uit de dagomzet.
# Grootboek-mapping/aanzetten blijft het aparte spoor (PLAN_DAGOMZET_BOEKINGSFIX.md).
REVENUE_PAYMENT_METHODS: tuple[str, ...] = (
    "mollie",
    "cod",
    "contant",
    "pin",
    "ccv",
    "cadeaubon",
    "bitcoin",
)
# Dezelfde lijst, gesplitst naar de dag waarop de omzet telt (zie
# orders/services/revenue_selection.py): online op de besteldag, balie op de dag
# van afronden. "ccv" (pin via de eigen terminal, ADR-0020) ontstaat alleen aan de kassa en
# telt daarom op de dag van afronden. Zo ook "cadeaubon" (betalen met een cadeaubon).
ONLINE_REVENUE_METHODS: tuple[str, ...] = ("mollie", "bitcoin")
COUNTER_REVENUE_METHODS: tuple[str, ...] = ("cod", "contant", "pin", "ccv", "cadeaubon")
# Geen afrekening vastgelegd op de bestelling. Telt alleen als omzet wanneer er
# daarna toch een betaling op de bestelling is binnengekomen.
UNSETTLED_PAYMENT_METHODS: tuple[str, ...] = ("not_paid", "")
# "Afrekenen bij afhalen" is een belofte, geen betaling. Bij het afronden moet
# vaststaan hoe er is afgerekend, anders boekt de dagomzet het bedrag op de
# tussenrekening van Mollie waar nooit een uitbetaling tegenover komt.
PAY_AT_PICKUP_METHOD = "cod"

# Cadeaubon (COMMIT_22, Exact-koppeling): een verkochte bon is tegoed, geen omzet. De kassa
# verkoopt hem als regel op 0% in een categorie met deze grootboekcode; de boeking zet hem op
# de rekening "Nog te leveren tegoedbonnen". Inwisselen is een betaling met deze methode, die
# dat tegoed weer afboekt.
GIFT_VOUCHER_METHOD = "cadeaubon"
GIFT_VOUCHER_LEDGER_CATEGORY = "tegoedbon"

# ============================================================
# Besteltijd-caps (single source of truth)
# ============================================================
# Bovengrens voor het aantal dagen-vooraf op de cascade-as
# (tenant, klantgroep, klant). Gelijk aan de bestaande tenant-cap.
MAX_ORDER_CUTOFF_DAYS = 7
# Bovengrens voor de product-ondergrens (lead-time). Hoger dan de
# cascade-cap omdat lange voorbereidingen (bespoke taarten) hier leven.
MAX_PRODUCT_LEAD_DAYS = 30

# ============================================================
# Alert types
# ============================================================
ALERT_TYPE_EMAIL_FAILED = "email_failed"
ALERT_TYPE_NEGATIVE_REVIEW = "negative_review"

# ============================================================
# Beoordelingen
# ============================================================
# Tot en met dit sterrental telt een beoordeling als klacht: de klant krijgt op de
# dankpagina de vraag wat er beter kan, de rij in de klant-tijdlijn is gemarkeerd als
# "misging", en de beoordeling staat in het negatieve blok van de dagmail. Eén bron,
# want een grens die op de ene plek anders ligt dan op de andere levert een categorie
# op die haar eigen uitleg mist (besluit 25 okt 2026: drie sterren is voor een
# bakker ook geen compliment).
BEOORDELING_KLACHT_TOT_STERREN = 3

# ============================================================
# Order limieten
# ============================================================
# Maximaal aantal per orderregel. Server-side bovengrens, gehandhaafd in twee
# lagen: de DRF-checkout-serializer (api/serializers/webshop_order.py) en als
# fail-closed vangnet in de service (orders/services/order_create.py). Spiegelt
# de frontend-cap in static/js/webshop/checkout.js.
MAX_QUANTITY_PER_LINE: int = 999

# Maximaal aantal regels per bestelling, en gekozen opties per regel. Ruim boven een
# echt mandje (de deeg-hold kapt het mandje ook op 100), laag genoeg om een publiek
# endpoint geen lijst van duizenden regels te laten verwerken.
MAX_LINES_PER_ORDER: int = 100

# MadeFlow merkbeeld voor platform-/operationele mails (absolute URLs, want
# mailclients laden alleen publiek bereikbare assets). Zie BRAND_IDENTITY.md.
MADEFLOW_LOGO_URL: str = "https://madeflow.nl/static/landing/img/madeflow-logo-horizontal.png"
MADEFLOW_FOOTER_FLOURISH_URL: str = (
    "https://madeflow.nl/static/landing/img/madeflow-footer-flourish.png"
)

# Maximale lengte van de synoniemenlijst van de winkelweergave
# (docs/features/winkelweergave.md); form en Tenant.clean delen hem.
WINKEL_SYNONIEMEN_MAX = 2000

# Maximale lengte van de tip van de bakker per product (docs/features/winkelweergave.md);
# serializer en Product.clean delen hem.
TIP_MAX = 280
