"""Twee deuren in de webshop: brood ophalen of thuis laten bezorgen.

Plan: (intern plan) De klant kiest bij de ingang hoe hij
het krijgt. Achter de deur ophalen vervalt de keuze bezorgen of afhalen in de checkout;
achter de postdeur blijft afhalen bij het afrekenen te kiezen. Vers brood
(``Product.niet_per_post``) staat alleen achter de deur ophalen.

De deuren staan alleen aan als deze klant echt beide routes heeft: afhalen en bezorgen
per post zonder dag. Een zakelijke klant met een bezorgdag ziet ze nooit.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest

from pricing.services import get_effective_bezorgdag_kiezen, get_effective_fulfilment_mode

OPHALEN = "ophalen"
POST = "post"
DEUREN = (OPHALEN, POST)

SESSIE_SLEUTEL = "webshop_deur"


def deuren_aan(tenant: Any, price_category: Any, account: Any) -> bool:
    """Heeft deze klant zowel afhalen als post zonder dag? Alleen dan twee deuren."""
    # audit: geen gebruikersactie - pure afleiding uit de cascade
    if get_effective_fulfilment_mode(tenant, price_category, account) != "pickup_and_delivery":
        return False
    return not get_effective_bezorgdag_kiezen(tenant, price_category, account)


def deuren_voor_bezoeker(request: HttpRequest, tenant: Any) -> bool:
    """Ziet deze bezoeker de deuren? Prijscategorie en account zoals de ingang ze bepaalt."""
    # audit: geen gebruikersactie - pure afleiding uit de cascade
    from accounts.utils import get_customer_account
    from products.models import PriceCategory

    account = get_customer_account(request)
    price_category: PriceCategory | None
    if account:
        price_category = account.customer.price_category
    else:
        price_category = PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
    actief = account if account and account.is_active else None
    return deuren_aan(tenant, price_category, actief)


def gekozen_deur(request: HttpRequest) -> str | None:
    deur = request.session.get(SESSIE_SLEUTEL)
    return deur if deur in DEUREN else None


def zet_deur(request: HttpRequest, deur: str) -> None:
    if deur not in DEUREN:
        raise ValueError(f"Onbekende deur: {deur}")
    request.session[SESSIE_SLEUTEL] = deur


def modus_voor_deur(fulfilment_mode: str, deur: str | None) -> str:
    """De afhandeling die de checkout en de winkel tonen, gegeven de gekozen deur."""
    if fulfilment_mode != "pickup_and_delivery" or deur is None:
        return fulfilment_mode
    return "pickup_only" if deur == OPHALEN else "delivery_only"


def deur_fotos(tenant: Any) -> dict[str, str]:
    """Een foto per deur, zodat je zonder lezen ziet wat erachter zit.

    Brood: het eerste brood (``niet_per_post``) met foto. Winkel: het eerste product
    met foto dat wel per post kan, bij voorkeur meel. Leeg = geen foto, de deur blijft tekst.
    """
    # audit: geen gebruikersactie - leest twee productfoto's voor de ingang
    from products.models import Product

    basis = (
        Product.objects.for_tenant(tenant)
        .filter(is_active=True, is_shipping_fee=False, parent__isnull=True)
        .exclude(image="")
    )
    brood = basis.filter(niet_per_post=True).order_by("webshop_order", "name").first()
    winkel = (
        basis.filter(niet_per_post=False, categories__name__icontains="meel").first()
        or basis.filter(niet_per_post=False).order_by("webshop_order", "name").first()
    )
    return {
        "brood": brood.image.url if brood else "",
        "winkel": winkel.image.url if winkel else "",
    }


def open_categorie_ids(tenant: Any) -> list[int]:
    """De categorie die achter de deur Brood open staat: de eerste webshopcategorie met vers brood."""
    # audit: geen gebruikersactie - leest een categorie voor de weergave
    from products.models import ProductCategory

    cat = (
        ProductCategory.objects.for_tenant(tenant)
        .filter(
            is_active=True,
            show_in_webshop=True,
            products__niet_per_post=True,
            products__is_active=True,
        )
        .order_by("display_order", "name")
        .first()
    )
    return [cat.pk] if cat else []


def deur_na_link(request: HttpRequest, params: Any) -> str | None:
    """De deur voor deze winkelbezoek; oude links (``?date=``, ``?reorder=``) gaan altijd naar ophalen."""
    deur = gekozen_deur(request)
    if deur and (params.get("date") or params.get("reorder")):
        zet_deur(request, OPHALEN)
        return OPHALEN
    return deur


def effectieve_modus(
    request: HttpRequest, tenant: Any, price_category: Any, account: Any, fulfilment_mode: str
) -> str:
    """De afhandeling voor checkout en checkout-config: de deur als die aan staat, anders de cascade.

    Achter de deur Meel & bakspullen mag de klant bij het afrekenen nog afhalen kiezen
    (1 nov): de checkout houdt dan beide, met Bezorgen eerst. Brood staat niet in
    die winkel en de server weigert het per post.
    """
    account = account if account is not None and getattr(account, "is_active", False) else None
    if not deuren_aan(tenant, price_category, account):
        return fulfilment_mode
    deur = gekozen_deur(request)
    if deur == POST:
        return fulfilment_mode
    return modus_voor_deur(fulfilment_mode, deur)


def winkel_context(tenant: Any, deuren: bool, deur: str | None) -> dict[str, Any]:
    """Wat de winkelpagina over de deur nodig heeft (docs/features/twee-deuren.md)."""
    # audit: geen gebruikersactie - leest catalogus voor de weergave
    from products.models import Product

    if not deuren or deur is None:
        return {
            "dag_vooraf": tenant.webshop_dag_vooraf,
            "deur": None,
            "winkel_open_ids": [],
            "deur_fotos": {},
            "niet_per_post_ids": None,
        }
    post = deur == POST
    return {
        # Achter de postdeur is er geen dag te kiezen: geen datumbalk.
        "dag_vooraf": tenant.webshop_dag_vooraf and not post,
        "deur": deur,
        # Deur Brood: de eerste broodcategorie staat open (heel, als raster) bovenaan.
        "winkel_open_ids": [] if post else open_categorie_ids(tenant),
        # Beide deuren tonen een kaart met foto naar de andere deur (_deurbalk.html).
        "deur_fotos": deur_fotos(tenant),
        "niet_per_post_ids": (
            list(
                Product.objects.for_tenant(tenant)
                .filter(niet_per_post=True)
                .values_list("pk", flat=True)
            )
            if post
            else None
        ),
    }


WINKEL_PARAMS = ("date", "browse", "reorder", "product", "categorie", "zoek")


def opent_winkel(deur: str | None, params: Any) -> bool:
    """Gaat dit bezoek direct de winkel in (in plaats van eerst dag en afhaalpunt)?"""
    return deur == POST or any(params.get(k) for k in WINKEL_PARAMS)


def winkel_modus(fulfilment_mode: str, deuren: bool, deur: str | None) -> str:
    return modus_voor_deur(fulfilment_mode, deur if deuren else None)


def winkel_bestellink(request: HttpRequest, tenant: Any, product: Any, variant: Any = None) -> str:
    """Bestellink van een winkelpagina die product en gekozen zak vasthoudt.

    Met deuren: brood (``niet_per_post``) door de deur Brood, de rest door de postdeur, met het
    product (en de zak) erbij, zodat de klant na de deur bij precies dit product uitkomt.
    Zonder deuren: direct het productpaneel in de winkel.
    """
    # audit: geen gebruikersactie - alleen een link opbouwen
    return _bestellink(product, variant, deuren_voor_bezoeker(request, tenant))


def winkel_bestellinks(
    request: HttpRequest, tenant: Any, product: Any, varianten: list[Any]
) -> list[str]:
    """Eén bestellink per zak, in dezelfde volgorde; de deurvraag wordt één keer gesteld.

    De winkelpagina zet ze op de zakkeuze, zodat de knop meewisselt als de klant een
    andere zak kiest zonder de pagina te herladen.
    """
    # audit: geen gebruikersactie - alleen links opbouwen
    deuren = deuren_voor_bezoeker(request, tenant)
    return [_bestellink(product, v, deuren) for v in varianten]


def _bestellink(product: Any, variant: Any, deuren: bool) -> str:
    from django.urls import reverse

    waar = f"?product={product.pk}"
    if variant is not None and variant.pk != product.pk:
        waar += f"&variant={variant.pk}"
    if not deuren:
        return f"{reverse('shop-products')}{waar}"
    if product.niet_per_post:
        return f"{reverse('shop-kies-deur', args=[OPHALEN])}{waar}"
    return f"{reverse('shop-kies-deur', args=[POST])}{waar}"
