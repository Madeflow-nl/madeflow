from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import get_language, gettext, pgettext

from core.services.bestelproces import shipping_fee_for_display
from core.templatetags.core_tags import bedrag
from orders.services.adres_splitsen import splits_adres_nl
from orders.services.verzendquote import post_vanaf
from pricing.services import get_effective_bezorgdag_kiezen, get_effective_fulfilment_mode
from products.models import PriceCategory
from recurring_orders.services.consent import consent_text_for
from shop.seo import build_meta_context
from shop.services import deur as deur_svc
from shop.services.checkout_context import (
    build_checkout_customer_context,
    build_checkout_recurring_options,
    build_checkout_upsell_products,
)
from shop.services.eerder_besteld import eerder_besteld
from shop.services.populair import populaire_product_ids
from shop.services.winkelweergave import (
    lege_lade_tekst,
    ophaal_plaats,
    venster_verzendregel,
    winkel_context,
)


def products(request: HttpRequest) -> HttpResponse:
    """Webshop product list page with shipping info for fulfilment hints."""
    from accounts.utils import get_customer_account
    from orders.models import Order
    from pages.models import Page

    tenant = request.tenant  # type: ignore[attr-defined]
    _remember_promo_link(request, tenant)  # vóór de doorstuur: de code valt anders weg

    # Redirect to order landing if no date/browse/reorder/product param, tenzij de
    # webshop direct de winkel opent (Tenant.webshop_dag_vooraf uit). Een link naar
    # een categorie of zoekopdracht (winkelweergave) opent ook direct de winkel.
    params = request.GET
    deur = deur_svc.deur_na_link(request, params)
    if tenant.webshop_dag_vooraf and not deur_svc.opent_winkel(deur, params):
        return redirect("shop-order-landing")
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=gettext("Assortiment"),
        description=f"Bekijk het assortiment van {tenant.name}.",
    )

    # Override meta_description from system page if available
    page_meta = (
        Page.objects.filter(tenant=tenant, slug="assortiment", is_active=True)
        .values("meta_description")
        .first()
    )
    if page_meta and page_meta["meta_description"]:
        meta["meta_description"] = page_meta["meta_description"][:160]

    # JS-safe threshold (avoid Dutch locale comma rendering)
    free_shipping_threshold_js = (
        str(tenant.free_shipping_threshold)
        if tenant.free_shipping_threshold is not None
        else "null"
    )

    # Handle reorder param from email link (uses tracking_token UUID).
    # Bouw cart-items via de canonieke service zodat alle drie reorder-entry-points
    # dezelfde 9-key shape en huidige-prijs-logica delen.
    from shop.services.reorder import build_cart_items_from_order

    reorder_items: list[dict[str, Any]] = []
    reorder_skipped_count = 0
    reorder_token = request.GET.get("reorder")
    if reorder_token:
        try:
            order = Order.objects.get(tracking_token=reorder_token, tenant=tenant)
            reorder_items, reorder_skipped_count = build_cart_items_from_order(order)
        except Order.DoesNotExist:
            pass

    # B2B check for hiding free shipping bar
    account = get_customer_account(request)
    allows_on_account = bool(
        account and account.is_active and account.tenant == tenant and account.allows_on_account
    )

    # Resolve price category and customer type for fulfilment cascade
    price_category: PriceCategory | None
    if account and account.is_active:
        price_category = account.customer.price_category
        if price_category and price_category.slug != "retail":
            customer_type = "business"
        else:
            customer_type = "retail"
    else:
        price_category = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
        customer_type = "anonymous"

    # Verzendprijs op dezelfde basis als de productprijzen (incl btw waar de
    # categorie incl toont), zoals de checkout hem rekent.
    shipping_fee_display = None
    actief_account = account if account and account.is_active else None
    shipping_fee = shipping_fee_for_display(tenant, price_category, actief_account)
    if shipping_fee is not None:
        shipping_fee_display = _euro_taal(shipping_fee.price)

    fulfilment_mode = get_effective_fulfilment_mode(tenant, price_category, account)
    deuren = deur_svc.deuren_aan(tenant, price_category, actief_account)
    fulfilment_mode = deur_svc.winkel_modus(fulfilment_mode, deuren, deur)
    post_zonder_dag = _post_zonder_dag(tenant, price_category, account, fulfilment_mode)
    post_vanaf_display = _post_vanaf_display(
        tenant, post_zonder_dag, price_category, actief_account
    )
    return render(
        request,
        "webshop/products.html",
        {
            **meta,
            "fulfilment_mode": fulfilment_mode,
            "shipping_fee_display": shipping_fee_display,
            "free_shipping_threshold": tenant.free_shipping_threshold,
            "free_shipping_threshold_js": free_shipping_threshold_js,
            "reorder_items": reorder_items if reorder_items else None,
            "reorder_skipped_count": reorder_skipped_count,
            "allows_on_account": allows_on_account,
            "customer_type": customer_type,
            **deur_svc.winkel_context(tenant, deuren, deur),
            "post_zonder_dag": post_zonder_dag,
            "post_vanaf_display": post_vanaf_display,
            "voordeur": _voordeur_aan(request, tenant, post_zonder_dag),
            "promo_link_code": _take_promo_link(request, tenant),
            "ophalen_kan": fulfilment_mode == "pickup_and_delivery",
            **_lege_lade_context(tenant, fulfilment_mode, post_zonder_dag),
            "eerder_besteld": _eerder_besteld(tenant, account),
            "winkel": winkel_context(tenant),
        },
    )


def _remember_promo_link(request: HttpRequest, tenant: Any) -> bool:
    """Deeplink ``?code=X`` (docs/features/actiecodes.md, Deeplink) in de sessie bewaren."""
    from promotions.forms import PromoLinkForm
    from promotions.services.link import remember_promo_link

    code = PromoLinkForm(request.GET).promo_code()
    return remember_promo_link(request.session, tenant, code)


def _take_promo_link(request: HttpRequest, tenant: Any) -> str:
    from promotions.services.link import take_promo_link

    return take_promo_link(request.session, tenant)


def _voordeur_aan(request: HttpRequest, tenant: Any, post_zonder_dag: bool) -> bool:
    """Vraagt de eerste "In mandje" zonder dag eerst de dag? (docs/features/uitverkocht-duidelijk.md, C)

    Alleen bij "Eerst de dag vragen" (``webshop_dag_vooraf``). Niet bij post zonder
    dag (er is geen dag te kiezen), niet via de voorbeeldlink van een dichte winkel
    en niet in de demo-rondleiding: die kijken rond en vullen het mandje zelf.
    Boekingen slaat de browser per product over (``voordeur.js``).
    """
    from shop.middleware_winkel_dicht import winkel_is_dicht

    if not tenant.webshop_dag_vooraf or post_zonder_dag:
        return False
    if winkel_is_dicht(request):  # tot hier gekomen = via de voorbeeldlink
        return False
    return not request.session.get("demo_tour")


def _euro(bedrag: Decimal) -> str:
    """Bedrag als "€ 1.234,50" met harde spatie, zoals de webshop prijzen toont."""
    return f"€\u00a0{bedrag:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def _euro_taal(waarde: Decimal) -> str:
    """Bedrag in de paginataal (49T012): NL ongewijzigd via `_euro`, EN/DE/FR via `bedrag`.

    Alleen weergave; de rekenwaarde blijft het Decimal-bedrag (besluit 2026-11-09).
    """
    if (get_language() or "nl")[:2] == "nl":
        return _euro(waarde)
    return bedrag(waarde)


def _eerder_besteld(tenant: Any, account: Any) -> list[dict[str, int]] | None:
    """Knopje "Eerder besteld" (winkelweergave): alleen ingelogd en bij rijen.

    ``None`` = geen knop en geen query (niet ingelogd, ander tenant-account of raster).
    """
    if tenant.winkel_weergave != "rijen" or not account or not account.is_active:
        return None
    if account.tenant_id != tenant.pk:
        return None
    return eerder_besteld(tenant, account.customer)


def _lege_lade_context(tenant: Any, fulfilment_mode: str, post: bool) -> dict[str, Any]:
    """Lade en productvenster van de winkelweergave: populaire ids, afhaalplaats, zinnen.

    Alleen bij rijen (twee queries); de rasterwinkel krijgt niets extra.
    """
    if tenant.winkel_weergave != "rijen":
        return {"populair_ids": [], "ophaal_plaats": "", "lege_lade_tekst": "", "verzendregel": ""}
    plaats = ophaal_plaats(tenant)
    return {
        "populair_ids": populaire_product_ids(tenant),
        "ophaal_plaats": plaats,
        "lege_lade_tekst": lege_lade_tekst(fulfilment_mode, plaats),
        "verzendregel": venster_verzendregel(fulfilment_mode, plaats, post),
    }


def _post_vanaf_display(
    tenant: Any, post_zonder_dag: bool, price_category: PriceCategory | None, account: Any
) -> str | None:
    """Vast mandje van de winkelweergave: "per post vanaf € x".

    Alleen bij rijen en post zonder dag, zodat de rasterwinkel geen extra query krijgt.
    """
    if not post_zonder_dag or tenant.winkel_weergave != "rijen":
        return None
    vanaf = post_vanaf(tenant, price_category, account)
    return _euro_taal(vanaf) if vanaf is not None else None


def _post_zonder_dag(
    tenant: Any, price_category: PriceCategory | None, account: Any, fulfilment_mode: str
) -> bool:
    """Bestelt deze klant per post zonder dag? Dan vraagt de mand de verzending op (mand-verzending.js)."""
    if fulfilment_mode == "pickup_only":
        return False
    return not get_effective_bezorgdag_kiezen(tenant, price_category, account)


def _bezorgen_eerst(
    initial_data: dict[str, Any],
    tenant: Any,
    price_category: PriceCategory | None,
    account: Any,
    fulfilment_mode: str,
) -> bool:
    """Postbakkerij met ook afhalen: Bezorgen eerst en voorgekozen (docs/features/checkout-post.md).

    Zet dan ook ``bezorgen_eerst`` in ``initial_data`` voor de browser; anders
    blijft ``initial_data`` zoals hij was.
    """
    if fulfilment_mode != "pickup_and_delivery":
        return False
    actief = account if account and account.is_active else None
    if not _post_zonder_dag(tenant, price_category, actief, fulfilment_mode):
        return False
    initial_data["bezorgen_eerst"] = True
    return True


def _adres_in_delen(
    initial_data: dict[str, Any],
    tenant: Any,
    price_category: PriceCategory | None,
    account: Any,
    fulfilment_mode: str,
) -> None:
    """Post: het opgeslagen adres van de klant als straat, huisnummer en toevoeging.

    De checkout vraagt bij post eerst postcode en huisnummer (docs/features/checkout-post.md,
    punt 6). Alleen als het splitsen zeker is; anders blijft het huisnummer leeg en vult
    de klant het zelf in. Zonder opgeslagen adres of zonder post: niets.
    """
    regel = initial_data.get("shipping_address_1")
    actief = account if account and account.is_active else None
    if not regel or not _post_zonder_dag(tenant, price_category, actief, fulfilment_mode):
        return
    delen = splits_adres_nl(regel)
    initial_data["shipping_address_1"] = delen.straat if delen.zeker else regel
    if delen.zeker:
        initial_data["shipping_house_number"] = delen.nummer
        initial_data["shipping_house_number_suffix"] = delen.toevoeging


def cart(request: HttpRequest) -> HttpResponse:
    """Redirect cart page to checkout - sidebar IS the cart."""
    return redirect("shop-checkout")


def _geen_herhaling() -> dict[str, bool | int | str | None]:
    """De lege uitkomst: geen knop, geen uitleg, geen klant-id."""
    return {
        "can_start_recurring": False,
        "recurring_blocked_reason": "",
        "direct_debit_available": False,
        "recurring_customer_id": None,
        "recurring_requires_activation": False,
        "recurring_has_valid_mandate": False,
        "recurring_has_pending_mandate": False,
        "recurring_niets_te_betalen": False,
    }


def _gast_herhaling(tenant: Any, fulfilment_mode: str) -> dict[str, bool | int | str | None]:
    """Een gast (niet ingelogd) mag kiezen als de bakkerij incasso aanbiedt.

    Alleen de bakkerijpoort: geen klant-lookup en geen reden naar buiten, zodat de
    pagina niets verraadt over een e-mailadres (dat kent de checkout hier ook nog
    niet). Alleen afhalen; de vaste bestelling start pas na de klik in de mail
    (``docs/features/vaste-bestelling-als-gast.md``).
    """
    from recurring_orders.services.mandate import direct_debit_tenant_refusal_reason

    if fulfilment_mode == "delivery_only" or direct_debit_tenant_refusal_reason(tenant):
        return _geen_herhaling()
    return {
        "can_start_recurring": True,
        "recurring_blocked_reason": "",
        "direct_debit_available": True,
        "recurring_customer_id": None,
        "recurring_requires_activation": True,
        "recurring_has_valid_mandate": False,
        "recurring_has_pending_mandate": False,
        "recurring_niets_te_betalen": False,
    }


def _recurring_context(
    tenant: Any, account: Any, fulfilment_mode: str = "pickup_only"
) -> dict[str, bool | int | str | None]:
    """Mag deze bezoeker straks het vinkje "laat dit terugkomen" zien?

    Een gast volgt de tenantpoort via `_gast_herhaling` en moet een nieuwe
    herhaalwens eerst activeren. Inactieve en vreemde accounts krijgen geen
    herhaalcontext. De incasso-poort cachet zijn Mollie-check een uur;
    een open incassopad leest daarnaast de bestaande machtiging.

    De voorwaarde zelf staat één keer, in `self_start`. Hier wordt hem alleen de
    vraag gesteld, en precies één keer: niet in het template en niet twee keer in
    deze view.

    Een `delivery_only`-klant viel hier tot 8 sep 2026 hard af. Dat raakte precies
    de groep waar een vaste bestelling het meest waard is (wholesale en horeca),
    en het was ook de verkeerde plek voor die vraag: of een bezorging kan
    terugkomen hangt af van het bezorgadres en het verzendkostenproduct, en dat
    weet de poort.
    """
    if account is None:
        return _gast_herhaling(tenant, fulfilment_mode)
    if not account.is_active:
        return _geen_herhaling()
    if account.tenant != tenant:
        return _geen_herhaling()

    from recurring_orders.services.mandate import direct_debit_refusal_reason
    from recurring_orders.services.self_start import (
        evaluate_recurring_start,
        klant_betaalt_niets,
        reden_in_taal,
    )

    # Bij `delivery_only` wordt het zeker een bezorging, dus stellen we de
    # bezorgvragen nu al. Bij `both` kiest de bezoeker straks zelf; dan is de
    # afhaalweg altijd open en hoeft de knop niet vooraf te verdwijnen.
    vorm = "delivery" if fulfilment_mode == "delivery_only" else None
    poort = evaluate_recurring_start(tenant, account.customer, account, fulfilment_type=vorm)
    from payments.services_direct_debit import open_mandate_for

    incasso = direct_debit_refusal_reason(tenant, account.customer) is None
    # Zelfde lookup als checkout_needs_first_payment: een lopende machtiging (geldig of
    # wachtend op de bakkersbevestiging) slaat de eerste incassobetaling over.
    lopend = open_mandate_for(account.customer) if incasso else None
    return {
        "can_start_recurring": poort.allowed,
        "recurring_blocked_reason": reden_in_taal(poort.reason),
        "direct_debit_available": incasso,
        "recurring_customer_id": account.customer_id,
        "recurring_requires_activation": False,
        # Alleen bij open incasso: bepaalt welke betaaltekst waar is (COMMIT_18).
        "recurring_has_valid_mandate": lopend is not None and lopend.status == "valid",
        "recurring_has_pending_mandate": lopend is not None and lopend.status == "pending",
        # 100% korting: misschien niets te betalen. Voorlopig; de browser toont "Niets te
        # betalen" alleen bij afhalen met een totaal van nul, en de service toetst het
        # bedrag na het rekenen (`_toets_nulpad_na_rekenen`).
        "recurring_niets_te_betalen": klant_betaalt_niets(account),
    }


def _rekening_ritme(account: Any, allows_on_account: bool) -> str:
    """Factuurritme voor de uitleg "Je betaalt ... op rekening"; leeg zonder rekening."""
    from notifications.context.factuurritme import factuurritme

    if not allows_on_account or account is None:
        return ""
    return factuurritme(account.customer, incasso=False)


def _recurring_amount_vat_text(price_category: PriceCategory | None) -> str:
    """Btw-toevoeging achter het live bedrag in het uitlegblok.

    Leeg voor een consumentenprijs (incl. btw is de norm en staat er niet bij);
    " excl. btw" voor een zakelijke prijscategorie. Het uitlegblok gebruikt hem
    sinds 61T003 alleen als vlag en kiest dan de hele vertaalde zin met "excl. btw".
    """
    if price_category is None or price_category.display_incl_vat:
        return ""
    return " excl. btw"


def checkout(request: HttpRequest) -> HttpResponse:
    """Webshop checkout page with fulfilment mode for UI toggles."""
    from accounts.utils import get_customer_account
    from branding.models import BrandKit
    from branding.services.fonts import get_checkout_fonts_context_url
    from promotions.services.quote import promo_field_visible

    tenant = request.tenant  # type: ignore[attr-defined]
    brandkit = BrandKit.load(tenant)
    meta = build_meta_context(
        request=request,
        tenant=tenant,
        title_suffix=pgettext("paginatitel", "Bestellen"),
        noindex=True,
    )

    account = get_customer_account(request)
    customer_context = build_checkout_customer_context(tenant, account)
    initial_data = customer_context.initial_data
    allows_on_account = customer_context.allows_on_account
    price_category = customer_context.price_category

    upsell_products = build_checkout_upsell_products(tenant, brandkit.upsell_category_id)

    fulfilment_mode = get_effective_fulfilment_mode(
        tenant, price_category, account if account and account.is_active else None
    )
    fulfilment_mode = deur_svc.effectieve_modus(
        request, tenant, price_category, account, fulfilment_mode
    )
    bezorgen_eerst = _bezorgen_eerst(initial_data, tenant, price_category, account, fulfilment_mode)
    _adres_in_delen(initial_data, tenant, price_category, account, fulfilment_mode)

    recurring_context = _recurring_context(tenant, account, fulfilment_mode)
    recurring_options = build_checkout_recurring_options(recurring_context, allows_on_account)

    return render(
        request,
        "webshop/checkout.html",
        {
            **meta,
            # Rustige koppen in gewicht 500 (checkout-only); wint van de context processor.
            "brandkit_google_fonts_url": get_checkout_fonts_context_url(brandkit.font_preset),
            "fulfilment_mode": fulfilment_mode,
            "bezorgen_eerst": bezorgen_eerst,
            "upsell_products": json.dumps(upsell_products) if upsell_products else None,
            "is_checkout_page": True,
            "initial_data_json": json.dumps(initial_data),
            "recurring_options_json": json.dumps(recurring_options),
            "recurring_amount_vat_text": _recurring_amount_vat_text(price_category),
            # Uitleg "Je betaalt 1x per week op rekening": ritme van het account.
            "recurring_rekening_ritme": _rekening_ritme(account, allows_on_account),
            "direct_debit_consent_text": consent_text_for(tenant),
            "allows_on_account": allows_on_account,
            # Actiecode-veld alleen bij een actieve code (docs/features/actiecodes.md, state 1).
            "promo_field_visible": promo_field_visible(tenant),
            **recurring_context,
        },
    )
