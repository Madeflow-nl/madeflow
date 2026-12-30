"""Eerstvolgende verzenddag voor een post-bestelling (docs/features/verzenden-per-post.md).

De klant kiest bij post geen dag; de server rekent uit wanneer het pakket de deur
uit gaat: de eerste verzenddag van de bakkerij na de bestelgrens die niet dicht is.
Eén waarheid voor cutoff en gesloten dagen: alles loopt via ``get_available_dates``
en ``blocked_dates_for``; deze module voegt geen eigen datumlogica toe.

Fail-closed: geen verzenddag te vinden betekent een ``GeenVerzenddagError``, nooit
een lege datum (zonder datum telt een order niet mee in voorraad en productie).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from announcements.services import blocked_dates_for
from orders.models import OrderCreatedVia
from orders.services.adres_splitsen import splits_adres_nl
from orders.services.available_dates import get_available_dates
from orders.services.verzendquote import post_vanaf
from pricing.services import get_effective_bezorgdag_kiezen, get_effective_cutoff

if TYPE_CHECKING:
    from accounts.models import CustomerAccount
    from core.models import Tenant
    from products.models import PriceCategory, Product

VERZENDDAG_LOOKAHEAD = 90


class GeenVerzenddagError(ValueError):
    """Er is geen verzenddag te vinden; de bestelling kan niet per post."""

    def __init__(self) -> None:
        super().__init__("Er is op dit moment geen verzenddag beschikbaar.")


@dataclass(frozen=True)
class PostPlan:
    """Wat de server bij een post-bestelling zelf invult."""

    verzenddag: date
    shipping_method: str


def eerstvolgende_verzenddag(
    tenant: Tenant,
    price_category: PriceCategory | None = None,
    account: CustomerAccount | None = None,
    min_dagen: int = 0,
) -> date:
    """Geef de eerste verzenddag na de bestelgrens die niet dicht is.

    Regels:
      - bestelgrens via ``get_effective_cutoff`` (account, prijscategorie, tenant);
      - alleen weekdagen uit ``tenant.verzenddagen``; leeg = geen verzenddag;
      - tenant-brede sluitingen (ook vakantie) schuiven door; een sluiting van
        één afhaallocatie telt niet, want post gaat niet via een afhaalpunt;
      - ``min_dagen``: de langste levertijd van een product in de mand; de
        besteltijd wordt dan max(bestelgrens, min_dagen), net als de
        product-ondergrens in ``order_create`` (koffie op bestelling: 7 dagen);
      - geen verzenddag binnen 90 dagen = ``GeenVerzenddagError``.

    De caller zorgt dat price_category en account bij deze tenant horen.
    """
    # audit: geen gebruikersactie - pure berekening
    verzenddagen = list(tenant.verzenddagen or [])
    if not verzenddagen:
        # get_available_dates leest een lege lijst als "alle dagen": hier dicht.
        raise GeenVerzenddagError()
    cutoff = get_effective_cutoff(tenant, price_category, account)
    dagen = get_available_dates(
        cutoff_time=cutoff.cutoff_time,
        days_ahead=VERZENDDAG_LOOKAHEAD,
        open_days=verzenddagen,
        order_cutoff_days=max(cutoff.order_cutoff_days, min_dagen),
        blocked_dates=set(blocked_dates_for(tenant)),
    )
    if not dagen:
        raise GeenVerzenddagError()
    return dagen[0]


def langste_levertijd(products: Iterable[Product]) -> int:
    """Grootste eigen besteltermijn (``effective_min_order_cutoff_days``) in de mand, of 0."""
    return max((p.effective_min_order_cutoff_days() or 0 for p in products), default=0)


def post_plan(
    tenant: Tenant,
    *,
    fulfilment_type: str,
    created_via: str,
    price_category: PriceCategory | None,
    account: CustomerAccount | None,
    products: Iterable[Product],
) -> PostPlan | None:
    """Bepaal of de server de dag kiest; zo ja de verzenddag en de verzendsoort.

    Alleen bij een bezorgbestelling uit de webshop voor een klant die geen dag
    kiest (besluit 5 okt 2026: backoffice en vaste bestellingen houden hun
    eigen datum). De verzenddag wacht op de langste levertijd in de mand, zodat
    alles samen in één pakket gaat. Fail-closed: ``GeenVerzenddagError`` gaat
    door naar de caller. Verzendsoort is voorlopig altijd ``pakket``.
    """
    # audit: geen gebruikersactie - pure berekening voor order_create
    if fulfilment_type != "delivery" or created_via != OrderCreatedVia.WEBSHOP:
        return None
    if get_effective_bezorgdag_kiezen(tenant, price_category, account):
        return None
    dag = eerstvolgende_verzenddag(
        tenant, price_category, account, min_dagen=langste_levertijd(products)
    )
    return PostPlan(verzenddag=dag, shipping_method="pakket")


def webshop_klant_kiest_dag(tenant: Tenant, account: CustomerAccount | None) -> bool:
    """Kiest deze webshopklant bij bezorgen zelf een dag? Voor de serializer (buitendeur).

    Zelfde prijscategorie-bron als de checkout (``resolve_checkout_price_context``),
    dus nooit uit client-input.
    """
    # audit: geen gebruikersactie - readonly resolutie voor de checkout
    from orders.services.webshop_checkout import resolve_checkout_price_context

    price_category, _slug, _loc = resolve_checkout_price_context(
        tenant=tenant, account=account, pickup_location_id=None
    )
    return get_effective_bezorgdag_kiezen(tenant, price_category, account)


def verzend_config(
    tenant: Tenant,
    price_category: PriceCategory | None,
    account: CustomerAccount | None,
    products: Iterable[Product],
) -> dict[str, object]:
    """Sleutels voor checkout-config: ``dag_kiezen``, ``ship_date`` en bij een fout ``ship_error``.

    Kiest de klant een dag, dan ``ship_date: None`` zonder extra queries. Anders
    de verzenddag volgens dezelfde regel als ``post_plan`` (langste levertijd in de
    meegegeven mand) plus ``post_vanaf``: het laagste posttarief voor de tegel
    Bezorgen (``None`` zonder posttarief). Geen verzenddag: ``ship_date: None``
    plus de nette tekst; de server weigert de order dan ook.
    """
    # audit: geen gebruikersactie - readonly berekening voor de checkout
    if get_effective_bezorgdag_kiezen(tenant, price_category, account):
        return {"dag_kiezen": True, "ship_date": None}
    vanaf = post_vanaf(tenant, price_category, account)
    post: dict[str, object] = {
        "dag_kiezen": False,
        "post_vanaf": None if vanaf is None else str(vanaf),
    }
    try:
        dag = eerstvolgende_verzenddag(
            tenant, price_category, account, min_dagen=langste_levertijd(products)
        )
    except GeenVerzenddagError as fout:
        return {**post, "ship_date": None, "ship_error": str(fout)}
    return {**post, "ship_date": dag.isoformat()}


def adres_met_delen(shipping_address: dict[str, Any] | None) -> dict[str, Any] | None:
    """Vangnet: een post-order heeft altijd straat en huisnummer voor het label.

    Staan de delen er al (de webshop-serializer splitste of de klant bevestigde),
    dan ongewijzigd. Anders zelf splitsen; bij twijfel een ``ValueError`` zodat
    geen enkele caller een post-order zonder bruikbaar adres maakt.
    """
    # audit: geen gebruikersactie - validatie in create_order
    if not shipping_address or shipping_address.get("shipping_house_number"):
        return shipping_address
    delen = splits_adres_nl(shipping_address.get("shipping_address_1", ""))
    if not delen.zeker:
        raise ValueError(f"Controleer je adres: {shipping_address.get('shipping_address_1', '')}")
    return {
        **shipping_address,
        "shipping_street": delen.straat,
        "shipping_house_number": delen.nummer,
        "shipping_house_number_suffix": delen.toevoeging,
    }
