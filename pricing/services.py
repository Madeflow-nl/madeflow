from __future__ import annotations

from datetime import time
from decimal import Decimal
from typing import TYPE_CHECKING, NamedTuple

from core.models import Tenant
from pricing.utils import derived_price
from products.models import PriceCategory, Product, ProductOption, ProductPrice

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from orders.models import PickupLocation

TWO_PLACES = Decimal("0.01")


def resolve_price(product: Product, price_category: PriceCategory) -> Decimal | None:
    """Resolve the excl-BTW price for a product in a given price category.

    Lookup order:
    1. Direct ProductPrice for product + category (must be is_available=True)
    2. If variant without own price: fallback to parent product. Een variant met
       een eigen, op "niet actief" gezette prijsregel valt NIET terug: dat is een
       bewuste "niet te koop in deze categorie" (sinds 28 sep 2026; anders erfde
       zo'n zak de vanaf-prijs van het hoofdproduct en werd hij te goedkoop verkocht).
    3. If no ProductPrice and category has source_category: derive from source
       using discount_percentage
    4. None (no price found)

    Returns excl-BTW Decimal or None. Pure function: no side effects.
    """
    # Step 1: direct lookup (ook een uitgezette regel, zie stap 2)
    pp = _prijsregel(product, price_category)
    if pp is not None and pp.is_available:
        return pp.price
    if pp is not None and product.parent_id is not None:
        return None  # variant expliciet niet te koop in deze categorie

    # Step 2: variant fallback to parent (tenant-scoped, fail-closed)
    # The parent must belong to the same tenant as the variant; corrupt data
    # pointing parent_id cross-tenant must never leak another tenant's price.
    if product.parent_id is not None:
        parent_pp = _prijsregel_hoofdproduct(product, price_category)
        if parent_pp is not None:
            return parent_pp.price

    # Step 3: derived category (safety net — normally materialized into ProductPrice)
    # DEBUG, geen WARNING: een afgeleide categorie met een bewust kleiner assortiment
    # (bv. De Proef bij Korenschoof: 42 van 409 producten) komt hier voor elk ander product,
    # en de kassalijst schreef zo bij elke keer laden honderden regels (21 nov 2026).
    # Opslaan is geen oplossing: dat maakt die producten bestelbaar voor die klant.
    source = price_category.source_category
    if source is not None and price_category.discount_percentage is not None:
        import logging

        logger = logging.getLogger(__name__)
        logger.debug(
            "resolve_price_fallback: derived price not materialized "
            "product=%s category=%s — computing on-the-fly",
            product.pk,
            price_category.slug,
        )
        source_price = resolve_price(product, source)
        if source_price is not None:
            return derived_price(source_price, price_category.discount_percentage)

    # Step 4: no price
    return None


def _voorgeladen_prijzen(product: Product) -> list[ProductPrice] | None:
    """De prijsregels uit een `prefetch_related("prices")`, of None zonder prefetch."""
    cache = getattr(product, "_prefetched_objects_cache", None) or {}
    regels = cache.get("prices")
    return None if regels is None else list(regels)


def _prijsregel(product: Product, price_category: PriceCategory) -> ProductPrice | None:
    """De (unieke) prijsregel van product + categorie, ook een uitgezette.

    Gebruikt de voorgeladen prijzen als de aanroeper ze heeft opgehaald. Zonder dat
    deed de kassalijst één query per product per prijscategorie: bij een grote bakkerij honderden
    queries en 11 tot 14 seconden laden (20 nov 2026).
    """
    regels = _voorgeladen_prijzen(product)
    if regels is None:
        return ProductPrice.objects.filter(product=product, category=price_category).first()
    return next((r for r in regels if r.category_id == price_category.pk), None)


def _prijsregel_hoofdproduct(
    product: Product, price_category: PriceCategory
) -> ProductPrice | None:
    """De actieve prijsregel van het hoofdproduct van een variant, binnen dezelfde tenant."""
    hoofd = product._state.fields_cache.get("parent")
    regels = _voorgeladen_prijzen(hoofd) if hoofd is not None else None
    if hoofd is None or regels is None:
        return ProductPrice.objects.filter(
            product=product.parent_id,
            product__tenant_id=product.tenant_id,
            category=price_category,
            is_available=True,
        ).first()
    if hoofd.tenant_id != product.tenant_id:
        return None
    return next((r for r in regels if r.category_id == price_category.pk and r.is_available), None)


def resolve_option_adjustment(
    option: ProductOption, price_category: PriceCategory
) -> Decimal | None:
    """Meerprijs (excl BTW) van een optie voor een prijscategorie.

    De enige waarheid voor optieprijzen. Drie ondubbelzinnige gedragingen:

    - Rij (option, category) bestaat en is_available=True
        -> de rij-prijs (`ProductOptionPrice.price_adjustment`).
    - GEEN rij voor deze category
        -> terugval op `option.price_adjustment` (B1), de optie is beschikbaar.
    - Rij bestaat maar is_available=False
        -> `None`: de optie geldt niet voor deze categorie (A2).

    Let op het verschil tussen "geen rij" (terugval, beschikbaar) en "rij met
    is_available=False" (expliciet uitgezet, None). Pure functie, geen side-effects.

    Itereert bewust over `category_prices.all()` (niet `.filter()`): zo leest een
    geprefetchte relatie uit de prefetch-cache i.p.v. een verse query per optie
    (webshop-catalog, COMMIT_4). Zonder prefetch is dit nog steeds één query (alle
    rijen van deze optie, doorgaans een handvol - één per categorie).
    """
    for row in option.category_prices.all():
        if row.category_id == price_category.pk:
            return None if not row.is_available else row.price_adjustment
    return option.price_adjustment


def apply_account_discount(
    amount: Decimal | None, account: CustomerAccount | None
) -> Decimal | None:
    """Pas de persoonlijke klantkorting toe op een excl-BTW bedrag.

    Pure functie, geen DB: leest alleen `account.discount_percentage` (een al
    geladen kolom). Korting is multiplicatief op excl (ADR-0006), afgerond op
    twee decimalen. Fail-closed clamp naar [0, 100]: een corrupt percentage
    (negatief of >100) levert nooit een negatieve prijs of een prijs boven het
    basisbedrag op. Geen account of geen/0 percentage = bedrag onveranderd.
    """
    if amount is None or account is None or not account.discount_percentage:
        return amount
    pct = max(Decimal("0"), min(account.discount_percentage, Decimal("100")))
    return (amount * (Decimal("1") - pct / Decimal("100"))).quantize(TWO_PLACES)


def volle_korting(account: CustomerAccount | None) -> bool:
    """Heeft dit account 100% persoonlijke korting? Pure functie, geen DB."""
    pct = getattr(account, "discount_percentage", None) if account is not None else None
    return pct is not None and Decimal(pct) >= Decimal("100")


def optiekorting_geldt(account: CustomerAccount | None) -> bool:
    """Krijgen optie-meerprijzen de persoonlijke korting?

    Waarheids-contract: ja als het account ``discount_includes_options`` aan heeft,
    én altijd bij 100% korting ("gratis is gratis", besluit van de productowner 15 nov 2026): dan
    telt het vinkje als aan. Zonder account: nee. Pure functie, geen DB. De enige
    plek voor deze regel; orderregel, overzicht, catalogus en boeklink vragen hem hier.
    """
    if account is None:
        return False
    return bool(account.discount_includes_options) or volle_korting(account)


def tekst_toeslag(product: Product, account: CustomerAccount | None) -> Decimal:
    """De toeslag per stuk voor een regel mét persoonlijke tekst, voor dit account.

    Waarheids-contract: ``Product.custom_text_fee`` (of 0), behalve bij 100% korting:
    dan nul ("gratis is gratis"). Onder 100% krijgt de tekst-toeslag geen korting,
    zoals altijd. Of er een tekst is, beslist de aanroeper. Pure functie, geen DB.
    """
    if volle_korting(account):
        return Decimal("0.00")
    return product.custom_text_fee or Decimal("0.00")


def resolve_price_for_account(
    product: Product,
    price_category: PriceCategory,
    account: CustomerAccount | None = None,
) -> Decimal | None:
    """`resolve_price` met de persoonlijke klantkorting eroverheen.

    Zonder account exact gelijk aan `resolve_price` (geen stille korting). Met
    account wordt de korting bovenop de effectieve groepsprijs gelegd.
    """
    return apply_account_discount(resolve_price(product, price_category), account)


class ThresholdResult(NamedTuple):
    """Effectieve drempels na cascade: account -> categorie -> tenant -> None."""

    free_shipping_threshold: Decimal | None
    minimum_order_amount: Decimal | None


def get_effective_thresholds(
    tenant: Tenant,
    price_category: PriceCategory | None = None,
    account: CustomerAccount | None = None,
) -> ThresholdResult:
    """
    Bepaal effectieve drempels via cascade.

    Per veld apart:
      1. account override (als ingelogd + niet null)
      2. price_category waarde (als niet null)
      3. tenant waarde (globale fallback)
      4. None (geen drempel)

    Pure functie: geen DB queries, alles via parameters.
    """
    free_shipping = _cascade(
        account.free_shipping_threshold_override if account else None,
        price_category.free_shipping_threshold if price_category else None,
        tenant.free_shipping_threshold,
    )
    minimum_order = _cascade(
        account.minimum_order_amount_override if account else None,
        price_category.minimum_order_amount if price_category else None,
        tenant.minimum_order_amount,
    )
    return ThresholdResult(
        free_shipping_threshold=free_shipping,
        minimum_order_amount=minimum_order,
    )


class CutoffResult(NamedTuple):
    """Effectieve besteltijd na cascade.

    ``order_cutoff_days`` valt altijd terug op de tenant (niet-null default),
    dus is gegarandeerd een int. ``cutoff_time`` kan None zijn (tenant zonder
    ingestelde cutoff-tijd).
    """

    cutoff_time: time | None
    order_cutoff_days: int


def get_effective_cutoff(
    tenant: Tenant,
    price_category: PriceCategory | None = None,
    account: CustomerAccount | None = None,
) -> CutoffResult:
    """Bepaal de effectieve besteltijd via cascade.

    Twee dimensies met verschillende cascade-diepte:
      - ``order_cutoff_days``: account override -> price_category -> tenant.
      - ``cutoff_time``: price_category -> tenant (GEEN account-laag; tijdstip
        per losse klant is bewust geschrapt).

    Pure functie: geen DB queries, alles via parameters. Fail-closed: zonder
    price_category/account valt elk veld terug op de tenant-waarde.
    """
    days = _cascade(
        account.order_cutoff_days_override if account else None,
        price_category.order_cutoff_days if price_category else None,
        tenant.order_cutoff_days,
    )
    cutoff_time = _cascade(
        price_category.cutoff_time if price_category else None,
        tenant.cutoff_time,
    )
    return CutoffResult(
        cutoff_time=cutoff_time,
        # tenant.order_cutoff_days is non-null, dus days is hier altijd een int;
        # de expliciete fallback maakt de int-garantie zichtbaar voor de typer.
        order_cutoff_days=days if days is not None else tenant.order_cutoff_days,
    )


def get_effective_fulfilment_mode(
    tenant: Tenant,
    price_category: PriceCategory | None = None,
    account: CustomerAccount | None = None,
) -> str:
    """Bepaal effectieve fulfilment mode via cascade.

    Per-veld cascade:
      1. account override (als ingelogd + niet leeg)
      2. price_category waarde (als niet leeg)
      3. tenant waarde (globale fallback)
    """
    return _cascade_str(
        account.fulfilment_mode_override if account else "",
        price_category.fulfilment_mode if price_category else "",
        tenant.fulfilment_mode,
    )


def get_effective_bezorgdag_kiezen(
    tenant: Tenant,
    price_category: PriceCategory | None = None,
    account: CustomerAccount | None = None,
) -> bool:
    """Bepaal of de klant bij bezorgen zelf een dag kiest, via cascade.

    Per-veld cascade (``None`` = volg de volgende laag, ``False`` is een
    geldige keuze):
      1. account override
      2. price_category waarde
      3. tenant waarde (default True = huidig gedrag)

    Pure functie: geen DB queries. De caller zorgt dat price_category en
    account bij deze tenant horen, net als bij get_effective_fulfilment_mode.
    """
    value = _cascade(
        account.bezorgdag_kiezen_override if account else None,
        price_category.bezorgdag_kiezen if price_category else None,
        tenant.bezorgdag_kiezen,
    )
    # tenant.bezorgdag_kiezen is non-null; de fallback maakt de bool zichtbaar
    # voor de typer.
    return bool(value) if value is not None else bool(tenant.bezorgdag_kiezen)


def get_effective_payment_methods(
    tenant: Tenant,
    price_category: PriceCategory,
    customer_account: CustomerAccount | None = None,
    fulfilment_mode: str = "",
    pickup_location: PickupLocation | None = None,
) -> list[str]:
    """Return available payment methods for this context.

    Starts with PriceCategory.allowed_payment_methods, then filters:
    - on_account: alleen als customer_account actief en allows_on_account
    - cod: alleen als fulfilment niet delivery_only is
    - pickup_location exclusions: methodes die de locatie uitsluit
    """
    methods = list(price_category.allowed_payment_methods or ["mollie"])

    # on_account vereist actief account met toestemming
    if "on_account" in methods:
        if (
            not customer_account
            or not customer_account.is_active
            or not customer_account.allows_on_account
        ):
            methods.remove("on_account")

    # cod alleen bij afhalen (niet bij delivery_only)
    if "cod" in methods:
        effective_fulfilment = (
            fulfilment_mode
            or price_category.fulfilment_mode
            or tenant.fulfilment_mode
            or "pickup_only"
        )
        if effective_fulfilment == "delivery_only":
            methods.remove("cod")

    # Locatie-exclusies: trek excluded_payment_methods van de locatie af
    if pickup_location and pickup_location.excluded_payment_methods:
        methods = [m for m in methods if m not in pickup_location.excluded_payment_methods]

    # Bitcoin: drievoudige poort (feature-flag + complete BTCPay-config +
    # gezonde node). Fail-closed: elke ontbrekende voorwaarde filtert 'm weg,
    # ook als een prijscategorie 'm handmatig in allowed_payment_methods heeft.
    if "bitcoin" in methods and not bitcoin_gate_open(tenant):
        methods.remove("bitcoin")

    # Altijd minstens 1 methode
    if not methods:
        methods = ["mollie"]

    return methods


def bitcoin_configured(tenant: Tenant) -> bool:
    """True als deze tenant bitcoin aan heeft staan én de koppeling compleet is.

    De eerste twee poorten van ``bitcoin_gate_open``, zonder de node-ping. Puur
    databasevelden, dus bruikbaar op plekken die geen netwerk mogen doen (de
    mail-queue-renderer). Zegt "deze bakker doet aan bitcoin", niet "je kunt nu
    betalen": dat laatste blijft ``bitcoin_gate_open``.
    """
    if not tenant.bitcoin_enabled:
        return False
    settings_obj = getattr(tenant, "payment_settings", None)
    return settings_obj is not None and settings_obj.btcpay_configured


def bitcoin_gate_open(tenant: Tenant) -> bool:
    """True als bitcoin aangeboden mag worden: flag + config + gezonde node.

    De health komt uit de per-tenant cache van ``BtcpayService.health_ok``
    (~2 min TTL), dus dit hot path doet geen live netwerk-call per pageload.
    """
    if not bitcoin_configured(tenant):
        return False
    from payments.services_btcpay import BtcpayService  # lazy: geen app-cyclus

    return BtcpayService(tenant).health_ok()


def _cascade[T](*values: T | None) -> T | None:
    """Return eerste niet-None waarde uit de cascade."""
    for value in values:
        if value is not None:
            return value
    return None


def _cascade_str(*values: str) -> str:
    """Return eerste niet-lege string uit de cascade."""
    for value in values:
        if value:
            return value
    return ""


def bitcoin_inbound_room_eur(tenant: Tenant) -> Decimal | None:
    """Laatst gemeten Lightning-ontvangstruimte in euro, of None als onbekend.

    Leest wat de reconcile-cron heeft vastgelegd; doet zelf GEEN node-call, want
    dit draait in het afreken-pad van de kassa. Onbekend (nooit gemeten, geen
    node-sleutel, of geen koers bekend) betekent bewust "geen oordeel": de
    betaling gaat dan gewoon door en faalt hooguit bij de node zelf. Liever een
    betaling die alsnog lukt dan een knop die weigert op een aanname.
    """
    from orders.services.counter_bitcoin_payment import RATE_KEY
    from payments.models import Payment
    from payments.services_btcpay import BITCOIN_METHOD

    settings_obj = getattr(tenant, "payment_settings", None)
    sats = getattr(settings_obj, "btcpay_inbound_sats", None)
    if sats is None:
        return None

    payment = (
        Payment.objects.filter(
            method=BITCOIN_METHOD, order__tenant=tenant, metadata__has_key=RATE_KEY
        )
        .order_by("-created_at")
        .first()
    )
    if payment is None:
        return None
    try:
        rate = Decimal(str((payment.metadata or {}).get(RATE_KEY)))
    except (ArithmeticError, ValueError, TypeError):
        return None
    if rate <= 0:
        return None
    return (Decimal(sats) / Decimal(100_000_000)) * rate
