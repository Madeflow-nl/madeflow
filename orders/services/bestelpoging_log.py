"""Mislukte webshop-bestelpoging vastleggen voor de klant-tijdlijn en het overzicht.

Eén ingang (``log_bestelpoging``) die de checkout bij elke weigering aanroept. Een
poging wordt als ``ActivityLog`` vastgelegd, met een botfilter ervoor zodat lijst B
(mislukte pogingen) alleen echte mensen toont. Zie ``docs/features/observability.md``
sectie "Mislukte bestelpogingen" en ``docs/plans/PLAN_KLANT_TIJDLIJN.md``.

Botfilter, in deze volgorde:
1. Een bekende klant van deze tenant (ingelogd account, of e-mailadres van een klant)
   wordt altijd vastgelegd, ook bij twijfel over de andere regels: een echte klant
   mag nooit wegvallen.
2. Anders moet de serializer de invoer hebben goedgekeurd (``data`` is niet ``None``).
3. Het verzoek komt van de eigen webshop-pagina: ``Origin`` (of ``Referer``) heeft
   dezelfde host. Elke browser stuurt ``Origin`` bij een POST; een bot die rechtstreeks
   op het endpoint schiet meestal niet. (Het plan noemde "bestaande sessie", maar een
   gast zonder account heeft op de checkout geen sessie; zie Tripwires in het plan.)
4. Geen bekende bot- of script-user-agent.
Wat wegvalt wordt alleen geteld: een kale ``bestelpoging_bot``-rij met de reden-code,
zonder e-mail of mandje.

Privacy: geen IP-adres of user-agent opslaan; ``log_activity`` krijgt geen request.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from accounts.utils import get_customer_account
from core.bot_user_agent import is_script_of_crawler
from core.logging import get_logger
from core.services.activity_log import log_activity
from customers.models import Customer
from orders.services.capacity_error import CapacityError
from pricing.services import resolve_price
from products.models import PriceCategory, Product

if TYPE_CHECKING:
    from django.http import HttpRequest

logger = get_logger(__name__)

ACTIE_GEWEIGERD = "bestelpoging_geweigerd"
ACTIE_BOT = "bestelpoging_bot"
TARGET_POGING = "bestelpoging"

REDEN_BOTCONTROLE = "botcontrole"
REDEN_VALIDATIE = "validatie"
REDEN_CAPACITEIT = "capaciteit"
REDEN_DAG_NIET_MOGELIJK = "dag_niet_mogelijk"
REDEN_TIJDSLOT_VOL = "tijdslot_vol"
REDEN_OVERIG = "overig"
REDENEN = frozenset(
    {
        REDEN_BOTCONTROLE,
        REDEN_VALIDATIE,
        REDEN_CAPACITEIT,
        REDEN_DAG_NIET_MOGELIJK,
        REDEN_TIJDSLOT_VOL,
        REDEN_OVERIG,
    }
)

# Hoeveel regels een poging hooguit bewaart; het totaal aantal producten staat apart.
MAX_REGELS = 50
MAX_MELDING = 300


def log_bestelpoging(
    request: HttpRequest,
    *,
    reden: str,
    data: dict[str, Any] | None = None,
    melding: str = "",
) -> None:
    """Leg een geweigerde bestelpoging vast. Fail-open: gooit nooit.

    Contract: ``request.tenant`` bepaalt de tenant; een klant wordt alleen binnen die
    tenant gevonden. ``data`` is de door de serializer goedgekeurde invoer, of ``None``
    als de serializer hem afkeurde. ``melding`` is de foutzin die de klant zag. Een
    onbekende reden wordt ``overig``. Bekende klant -> ``bestelpoging_geweigerd`` op de
    klant; echte gast -> ``bestelpoging_geweigerd`` zonder target; bot -> alleen een
    ``bestelpoging_bot``-teller.
    """
    try:
        _log(request, reden=reden if reden in REDENEN else REDEN_OVERIG, data=data, melding=melding)
    except Exception:  # noqa: BLE001 - loggen mag de checkout nooit breken
        logger.warning("bestelpoging_log_failed", reden=reden, exc_info=True)


def reden_voor_fout(exc: Exception) -> str:
    """Reden-code voor een ``ValueError``/``ValidationError`` uit de checkout-flow.

    Een ``CapacityError`` is een volle dag of pot; de rest is een validatiefout waarvan
    de foutzin (``melding``) het verhaal vertelt. Bewust geen tekst-matching op meldingen.
    """
    return REDEN_CAPACITEIT if isinstance(exc, CapacityError) else REDEN_VALIDATIE


def log_afgekeurde_invoer(request: HttpRequest, *, errors: Any, initial_data: Any) -> None:
    """Leg een door de serializer afgekeurde bestelling vast. Fail-open: gooit nooit.

    Contract: de invoer is niet goedgekeurd, dus er wordt niets uit het mandje bewaard.
    Alleen het e-mailadres wordt gelezen, na ``validate_email``, en alleen om een bekende
    klant van deze tenant te herkennen (een echte klant valt nooit weg, ook niet als een
    bedrijfsregel in de serializer weigerde, zoals een vol tijdsblok). ``melding`` is de
    eerste foutzin die de klant zag. Een onbekende afzender telt alleen als bot. De
    adresvraag bij verzenden per post ("Klopt dit: ...?", ``adres_voorstel``) is geen
    weigering en wordt niet vastgelegd.
    """
    if isinstance(errors, Mapping) and "adres_voorstel" in errors:
        return  # de adresvraag bij verzenden per post is een vraag, geen weigering
    try:
        _log(
            request,
            reden=REDEN_VALIDATIE,
            data=None,
            melding=_eerste_foutzin(errors),
            email=_geldig_email(initial_data),
        )
    except Exception:  # noqa: BLE001 - loggen mag de checkout nooit breken
        logger.warning("bestelpoging_log_failed", reden=REDEN_VALIDATIE, exc_info=True)


def _eerste_foutzin(errors: Any) -> str:
    """De eerste foutzin uit (geneste) serializer-errors, begrensd in lengte."""
    if isinstance(errors, Mapping):
        errors = list(errors.values())
    if isinstance(errors, list | tuple):
        for fout in errors:
            if zin := _eerste_foutzin(fout):
                return zin
        return ""
    return str(errors)[:MAX_MELDING]


def _geldig_email(initial_data: Any) -> str:
    email = initial_data.get("customer_email") if isinstance(initial_data, Mapping) else None
    if not isinstance(email, str) or len(email) > 254:
        return ""
    try:
        validate_email(email.strip())
    except ValidationError:
        return ""
    return email.strip()


def _log(
    request: HttpRequest,
    *,
    reden: str,
    data: dict[str, Any] | None,
    melding: str,
    email: str = "",
) -> None:
    tenant = request.tenant  # type: ignore[attr-defined]
    if getattr(tenant, "is_demo", False):
        # Demo: de volgende bezoeker leest de backoffice; naam of mandje van een
        # bezoeker hoort daar niet. Alleen de kale teller, zoals bij een bot.
        log_activity(
            tenant=tenant,
            actor=None,
            action=ACTIE_BOT,
            target_type=TARGET_POGING,
            changes={"reden": reden},
        )
        return
    actor = request.user if request.user.is_authenticated else None
    klant = _vind_klant(request, email or (data or {}).get("customer_email") or "")
    if klant is None and (data is None or _is_waarschijnlijk_bot(request)):
        log_activity(
            tenant=tenant,
            actor=actor,
            action=ACTIE_BOT,
            target_type=TARGET_POGING,
            changes={"reden": reden},
        )
        return
    log_activity(
        tenant=tenant,
        actor=actor,
        action=ACTIE_GEWEIGERD,
        target_type="customer" if klant else TARGET_POGING,
        target_id=klant.pk if klant else None,
        # Naam mag in target_label, een mailadres niet (observability.md, audit-trail).
        target_label=(klant.name if klant else (data or {}).get("customer_name", ""))[:200],
        changes={
            **_inhoud(reden, data, melding[:MAX_MELDING], email),
            **_geschat_bedrag(tenant, klant, data),
        },
    )


def _vind_klant(request: HttpRequest, email: str) -> Customer | None:
    """Bekende klant van deze tenant: ingelogd account, anders op e-mailadres."""
    tenant = request.tenant  # type: ignore[attr-defined]
    account = get_customer_account(request)
    if account is not None and account.is_active and account.tenant_id == tenant.pk:
        return account.customer
    if not email:
        return None
    klant: Customer | None = (
        Customer.objects.for_tenant(tenant).filter(email__iexact=email.strip()).first()
    )
    return klant


def _is_waarschijnlijk_bot(request: HttpRequest) -> bool:
    """Geen verzoek van de eigen webshop-pagina, of een script/crawler-user-agent."""
    if is_script_of_crawler(request.META.get("HTTP_USER_AGENT", "")):
        return True
    herkomst = request.META.get("HTTP_ORIGIN") or request.META.get("HTTP_REFERER") or ""
    return urlsplit(herkomst).netloc.lower() != request.get_host().lower()


def _geschat_bedrag(
    tenant: Any, klant: Customer | None, data: dict[str, Any] | None
) -> dict[str, Any]:
    """Geschat bedrag van het mandje (``bedrag`` als string, ``bedrag_incl_btw``).

    "Ca.": basisprijs per product in de klantgroep van de bekende klant, anders de
    standaardgroep van de tenant; opties, kortingen en verzendkosten tellen niet mee.
    Incl. btw als die klantgroep prijzen incl. btw toont. Fail-open: lukt het niet, dan
    geen bedrag (de poging wordt toch vastgelegd). Alleen de bewaarde regels tellen.
    """
    if data is None or not data.get("lines"):
        return {}
    try:
        groep = (
            klant.price_category
            if klant is not None and klant.price_category_id
            else PriceCategory.objects.filter(tenant=tenant, is_default=True).first()
        )
        if groep is None:
            return {}
        regels = data["lines"][:MAX_REGELS]
        producten = (
            Product.objects.for_tenant(tenant)
            .select_related("vat_category")
            .in_bulk([regel["product_id"] for regel in regels])
        )
        totaal = Decimal("0")
        for regel in regels:
            product = producten.get(regel["product_id"])
            prijs = resolve_price(product, groep) if product else None
            if prijs is None:
                continue
            if groep.display_incl_vat and product.vat_category_id:
                prijs = prijs * (1 + product.vat_category.rate)
            totaal += prijs * regel["quantity"]
    except Exception:  # noqa: BLE001 - een schatting mag het vastleggen nooit breken
        logger.warning("bestelpoging_bedrag_failed", exc_info=True)
        return {}
    return {
        "bedrag": str(totaal.quantize(Decimal("0.01"))),
        "bedrag_incl_btw": groep.display_incl_vat,
    }


def _inhoud(
    reden: str, data: dict[str, Any] | None, melding: str, email: str = ""
) -> dict[str, Any]:
    """De ``changes``-inhoud: reden, foutzin, contact en mandje. Geen IP of user-agent.

    Het mandje is begrensd (``MAX_REGELS``); ``aantal_producten`` telt alle regels mee,
    zodat een enorm mandje van een script geen rij van megabytes wordt.
    """
    if data is None:
        inhoud: dict[str, Any] = {"reden": reden, "melding": melding}
        if email:
            inhoud["email"] = email
        return inhoud
    datum = data.get("delivery_date") or data.get("pickup_date")
    lines = data.get("lines", [])
    return {
        "reden": reden,
        "melding": melding,
        "email": data.get("customer_email", ""),
        "naam": data.get("customer_name", ""),
        "telefoon": data.get("customer_phone", ""),
        "fulfilment": data.get("fulfilment_type", ""),
        "datum": datum.isoformat() if datum else None,
        "aantal_producten": sum(regel["quantity"] for regel in lines),
        "regels": [
            {"product_id": regel["product_id"], "aantal": regel["quantity"]}
            for regel in lines[:MAX_REGELS]
        ],
    }
