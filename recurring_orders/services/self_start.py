"""Mag hier een vaste bestelling ontstaan, en zo nee, waarom niet?

Eén bron voor de knop "Herhaal automatisch". Hij staat op vijf plekken (de
checkout, de bevestigingspagina, de bestelkaart, de wijzigpagina en de
backoffice-orderdetail), en die hingen op verschillende voorwaarden: de lijst op
het rekening-vinkje, de wijzigpagina op de incasso-poort, de checkout liet
bezorgklanten hard vallen. Daardoor zag dezelfde klant de knop op de ene pagina
wel en op de andere niet, of beloofde een knop iets wat de server daarna
weigerde.

De vraag is drieledig:

1. **Account**: is er een webshop-account, en koopt de klant op rekening of kan
   hij automatische incasso gebruiken?
2. **Fulfilment**: mag deze vorm herhaald worden? Een toonbankverkoop niet, en
   bezorgen alleen als de bakkerij bezorgt.
3. **Bezorgvoorwaarden**: bij bezorgen moet er een bezorgadres zijn en een
   bruikbaar verzendkostenproduct, anders loopt de cron elke week stuk op een
   ValueError of levert hij een bestelling zonder adres.

Zie ``docs/features/herhaling-incasso.md`` en
``docs/features/vaste-bestelling-zelf-regelen.md``.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from django.utils.translation import gettext, gettext_noop

#: Waarom incasso (en elke betaalwijze per keer) niet kan voor een bestelling die de
#: klant niets kost. Eén tekst voor de klant (400 bij aanmaken), de bakker (400 bij
#: omzetten naar incasso) en de service, zodat niemand twee verhalen leest.
REASON_NIETS_TE_BETALEN = gettext_noop(
    "Bij 100% korting valt er niets te betalen. Je vaste bestelling loopt daarom op "
    "rekening, zonder incasso."
)

#: Een bestelling die niets kost maar niet zonder incasso kan (bezorgen, besluit 1a):
#: incasso kan ook niet, want er valt niets af te schrijven en Mollie weigert een
#: eerste betaling van nul.
REASON_NUL_GEEN_INCASSO = gettext_noop(
    "Deze bestelling kost niets, dus automatische incasso kan niet: er valt niets af te "
    "schrijven. Neem contact op met de bakkerij als je hem vast wilt laten terugkomen."
)

#: De klant zonder rekening koos "geen incasso", maar deze bestelling kost iets
#: (bij 100% korting en afhalen kan dat sinds "gratis is gratis" niet meer; dit is
#: het vangnet): dan is incasso de weg.
REASON_NIET_GRATIS = gettext_noop(
    "Deze bestelling kost iets, dus je vaste bestelling loopt via automatische incasso. "
    "Kies automatische incasso."
)

#: Reden die de klant of de bakker onder de knop leest. Leeg betekent: er valt
#: niets te tonen, de knop hoort er gewoon niet te staan (een gast bijvoorbeeld).
REASON_NO_DELIVERY_ADDRESS = gettext_noop(
    "Deze klant heeft geen bezorgadres; vul dat eerst in op de klantkaart."
)
REASON_NO_SHIPPING_PRODUCT = gettext_noop("Stel eerst een verzendkostenproduct in.")
REASON_DELIVERY_DISABLED = gettext_noop(
    "Deze bakkerij bezorgt niet, dus dit kan niet automatisch terugkomen."
)
REASON_COUNTER = gettext_noop("Een verkoop aan de toonbank kan niet automatisch terugkomen.")


def reden_in_taal(reden: str | None) -> str:
    """Een weigerreden (Nederlandse bron, ``gettext_noop``) in de taal van het scherm.

    Alleen voor tonen: vergelijk, log en bewaar de Nederlandse constante zelf.
    """
    return gettext(reden) if reden else ""


@dataclass(frozen=True)
class RecurringStart:
    """Het antwoord van de poort: mag het, en zo nee, wat lees je eronder."""

    allowed: bool
    reason: str = ""


def klant_betaalt_niets(account: Any) -> bool:
    """Betaalt deze klant niets, omdat hij 100% persoonlijke korting heeft?

    Waarheids-contract: True alleen als er een actief account is met
    ``discount_percentage`` van 100 of meer. Geen account, inactief account, geen
    of minder korting: False.

    Alleen het percentage: dat is een voorwaarde, geen bewijs dat er niets te
    betalen valt: bezorgkosten volgen ``discount_includes_shipping``. Opties en
    tekst-toeslag zijn bij 100% wel gratis (``pricing.services.optiekorting_geldt``,
    ``tekst_toeslag``). Of een bestelling echt nul kost, beslist
    ``nulpad_voor_bestelling``; alleen die opent het pad zonder incasso.

    Pure functie: leest alleen al geladen kolommen, geen query.
    """
    if account is None or not getattr(account, "is_active", False):
        return False
    korting = getattr(account, "discount_percentage", None)
    return korting is not None and Decimal(korting) >= Decimal("100")


def nulpad_voor_bestelling(account: Any, order: Any, *, bedrag: Any = None) -> bool:
    """Kost deze bestelling, als vaste bestelling, deze klant echt niets?

    Waarheids-contract (besluit van de productowner 14 nov 2026, 1a): True alleen als álle drie
    gelden: de klant heeft 100% korting (``klant_betaalt_niets``), het is afhalen
    (bezorgen kost verzendkosten) en het live bedrag per keer is nul. Dat bedrag
    komt uit dezelfde rekensom als de modal en de checkout tonen
    (``mandate_overview.build_order_overview``). Bij afhalen en 100% korting is dat
    sinds "gratis is gratis" altijd nul, ook met opties of tekst; de toets blijft
    als vangnet staan. Alleen dan is er geen incasso nodig (en ook niet mogelijk: Mollie weigert
    een eerste betaling van nul) en loopt de afspraak op rekening. Anders False, en
    gelden de gewone wegen (op rekening of incasso).

    ``bedrag``: een al uitgerekend bedrag per keer, om dubbel rekenen te sparen.
    Muteert niets. Geen query als de klant geen 100% korting heeft; anders de
    prijsberekening van de regels.
    """
    if order is None or not klant_betaalt_niets(account):
        return False
    if (getattr(order, "fulfilment_type", "") or "pickup") != "pickup":
        return False
    if bedrag is None:
        from recurring_orders.services.mandate_overview import build_order_overview

        bedrag = build_order_overview(order, order.customer).total
    return Decimal(bedrag) <= Decimal("0")


def nulpad_voor_afspraak(account: Any, schedule: Any, *, bedrag: Any = None) -> bool:
    """Kost deze bestaande vaste bestelling de klant echt niets?

    Waarheids-contract: dezelfde drie voorwaarden als ``nulpad_voor_bestelling``
    (100% korting, afhalen, live bedrag nul), maar op de afspraak zelf: het bedrag
    komt uit ``mandate_overview.build_schedule_overview`` (de regels van de template
    tegen de prijs van nu), de vorm uit de template. Voor de aanmaakmail en voor het
    omzetten naar incasso, waar de afspraak er al is. Zonder template: False.

    ``bedrag``: een al uitgerekend bedrag per keer. Muteert niets. Geen query als de
    klant geen 100% korting heeft.
    """
    template = getattr(schedule, "template", None)
    if template is None or not klant_betaalt_niets(account):
        return False
    if (template.fulfilment_type or "pickup") != "pickup":
        return False
    if bedrag is None:
        from recurring_orders.services.mandate_overview import build_schedule_overview

        bedrag = build_schedule_overview(schedule, schedule.customer).total
    return Decimal(bedrag) <= Decimal("0")


def bestelling_kost_niets(order: Any) -> bool:
    """Kost deze bestelling, als vaste bestelling, de klant aantoonbaar niets?

    Waarheids-contract: True alleen als er regels zijn, elke regel een bekende prijs
    heeft en het live bedrag per keer (``build_order_overview``, inclusief
    verzendkosten en opties) nul is. Dan kan incasso niet: Mollie weigert een eerste
    betaling van nul (``mandate_confirm``). Een regel zonder bekende prijs of een lege
    bestelling is geen bewijs van nul; dan beslist ``mandate_confirm`` zelf. Anders
    dan ``nulpad_voor_bestelling`` zegt dit niets over het pad zonder incasso; dat
    blijft alleen voor afhalen (1a). Muteert niets; rekent de regels.
    """
    if order is None:
        return False
    from recurring_orders.services.mandate_overview import build_order_overview

    return _aantoonbaar_nul(build_order_overview(order, order.customer))


def afspraak_kost_niets(schedule: Any) -> bool:
    """Kost deze bestaande vaste bestelling de klant aantoonbaar niets?

    Zelfde vraag als ``bestelling_kost_niets``, op de template van de afspraak
    (``build_schedule_overview``). Zonder template: False. Muteert niets.
    """
    if getattr(schedule, "template", None) is None:
        return False
    from recurring_orders.services.mandate_overview import build_schedule_overview

    return _aantoonbaar_nul(build_schedule_overview(schedule, schedule.customer))


def _aantoonbaar_nul(overview: Any) -> bool:
    """Productregels, alle regels met een bekende prijs, en samen nul.

    Een verzendregel (zonder product) alleen telt niet als bestelling.
    """
    regels = list(overview.lines)
    return (
        any(regel.product is not None for regel in regels)
        and all(regel.amount is not None for regel in regels)
        and Decimal(overview.total) <= Decimal("0")
    )


def can_start_recurring(tenant: Any, customer: Any, account: Any) -> bool:
    """Kan deze klant zichzelf een vaste bestelling geven?

    Het account-deel van de vraag, zonder fulfilment. Blijft bestaan voor de
    aanroepers die geen bestelling in de hand hebben (de mailcontext bijvoorbeeld).
    Wie wél een bestelling heeft, hoort `evaluate_recurring_start` te vragen.

    Waarheids-contract: True als er een account is en de klant ofwel al op
    rekening koopt, ofwel automatische incasso kan gebruiken. Die tweede weg
    draagt zijn eigen beveiliging (de eerste bestelling gaat via iDEAL) en heeft
    het rekening-vinkje dus niet vooraf nodig: dat gaat juist pas aan nadat er
    betaald is. Het vooraf eisen zou betekenen dat niemand zichzelf ooit kan
    machtigen. Het pad zonder incasso voor een bestelling van nul hangt aan de
    bestelling en staat dus niet hier maar in ``evaluate_recurring_start``.

    Muteert niets. Doet één query (de incasso-poort, gecachet per uur per
    bakkerij).
    """
    if account is None or customer is None:
        return False
    if account.allows_on_account:
        return True

    from recurring_orders.services.mandate import direct_debit_refusal_reason

    return direct_debit_refusal_reason(tenant, customer) is None


def evaluate_recurring_start(
    tenant: Any,
    customer: Any,
    account: Any,
    *,
    order: Any = None,
    fulfilment_type: str | None = None,
) -> RecurringStart:
    """Mag hier een vaste bestelling ontstaan, en zo nee, met welke reden?

    Waarheids-contract: `allowed` is True alleen als álle drie de vragen uit de
    module-docstring met ja beantwoord zijn. Is hij False, dan is `reason` de
    tekst die onder de knop hoort, of leeg als er niets te melden valt (een
    gast leest geen uitleg over een knop die er niet is).

    `order` is de bestelling waarop de knop staat; daaruit komen de vorm en het
    eventuele afwijkende adres. Heeft de aanroeper nog geen bestelling (de
    checkout), dan geeft hij `fulfilment_type` mee. Zonder allebei wordt alleen
    het account-deel gevraagd, precies zoals `can_start_recurring`.

    Een klant met 100% korting komt ook door als zijn bestelling echt niets kost
    (``nulpad_voor_bestelling``). Zonder bestelling (checkout, bestellingenlijst)
    is dat voorlopig: afhalen met 100% korting mag de knop tonen; de echte toets
    op het bedrag gebeurt op de bestelling zelf (wijzigpagina, serializer,
    checkout-service na het rekenen).

    Muteert niets. De bezorgvragen kosten hooguit twee extra queries, en alleen
    op een bezorgbestelling; de bedragtoets alleen bij 100% korting.
    """
    nulpad = _nulpad_mogelijk(account, order, fulfilment_type)
    if not can_start_recurring(tenant, customer, account) and not nulpad:
        return RecurringStart(allowed=False)
    # Alleen via incasso, maar de bestelling kost niets (bijvoorbeeld bezorgen met 100%
    # korting ook over verzending): incasso kan dan niet, dus geen werkende knop.
    if (
        order is not None
        and not nulpad
        and not getattr(account, "allows_on_account", False)
        and klant_betaalt_niets(account)
        and bestelling_kost_niets(order)
    ):
        return RecurringStart(allowed=False, reason=gettext(REASON_NUL_GEEN_INCASSO))

    reden = fulfilment_refusal_reason(
        tenant, customer, account, order=order, fulfilment_type=fulfilment_type
    )
    if reden:
        return RecurringStart(allowed=False, reason=reden)
    return RecurringStart(allowed=True)


def _nulpad_mogelijk(account: Any, order: Any, fulfilment_type: str | None) -> bool:
    """Kan het pad zonder incasso hier gelden? Met bestelling definitief, zonder voorlopig."""
    if order is not None:
        return nulpad_voor_bestelling(account, order)
    return klant_betaalt_niets(account) and fulfilment_type != "delivery"


def fulfilment_refusal_reason(
    tenant: Any,
    customer: Any,
    account: Any = None,
    *,
    order: Any = None,
    fulfilment_type: str | None = None,
) -> str:
    """Waarom kan déze vorm niet automatisch terugkomen? Lege string = hij kan.

    Het fulfilment-deel van de poort, los aanroepbaar omdat de backoffice de
    account-vraag niet stelt: de bakker mag een afspraak maken voor een klant
    zonder webshop-account. De klant-ingangen stellen allebei de vragen via
    `evaluate_recurring_start`, zodat er één bron blijft.

    Muteert niets. Kost alleen queries op een bezorgbestelling, en dan hooguit
    twee: het bezorgadres en het verzendkostenproduct.
    """
    vorm = fulfilment_type or (order.fulfilment_type if order is not None else None)
    if vorm == "counter":
        return gettext(REASON_COUNTER)
    if vorm != "delivery":
        return ""

    from pricing.services import get_effective_fulfilment_mode

    price_category = getattr(customer, "price_category", None) if customer else None
    if get_effective_fulfilment_mode(tenant, price_category, account) == "pickup_only":
        return gettext(REASON_DELIVERY_DISABLED)
    if not _heeft_bezorgadres(customer, order):
        return REASON_NO_DELIVERY_ADDRESS
    if not _heeft_verzendkostenproduct(tenant):
        return REASON_NO_SHIPPING_PRODUCT
    return ""


def _heeft_bezorgadres(customer: Any, order: Any) -> bool:
    """Is er straks een adres om de bestelling heen te sturen?

    Zelfde regel als `ensure_template_for_schedule`: het adres op de bestelling
    zelf telt, en anders dat op de klantkaart. Alleen een naam is geen adres.
    """
    from orders.services.shipping_address import (
        MissingShippingAddressError,
        build_shipping_address_for_customer,
    )

    if order is not None and (
        (order.shipping_address_1 or "").strip()
        or (order.shipping_postcode or "").strip()
        or (order.shipping_city or "").strip()
        or (order.shipping_company or "").strip()
    ):
        return True
    try:
        build_shipping_address_for_customer(customer)
    except MissingShippingAddressError:
        return False
    return True


def _heeft_verzendkostenproduct(tenant: Any) -> bool:
    """Kan `create_order` straks een verzendregel maken?

    Spiegelt `orders.services.order_create._get_shipping_product`, dat zonder
    actief verzendkostenproduct of zonder btw-categorie daarop een ValueError
    gooit. Die val hoort bij de knop geweigerd te worden, niet 's nachts in de
    cron.
    """
    from products.services.verzendproduct import verzendproduct_voor

    # Dezelfde keuze als `_get_shipping_product`: verzendproduct_voor(tenant,
    # "bezorgen"), en dat moet een btw-categorie hebben. "Er bestaat er een die
    # voldoet" zou ja zeggen terwijl create_order een ander, kapot product pakt
    # en elke run stukloopt.
    product = verzendproduct_voor(tenant, "bezorgen")
    return product is not None and product.vat_category_id is not None
