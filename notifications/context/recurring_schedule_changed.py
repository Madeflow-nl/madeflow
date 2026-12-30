"""Context voor de mail "Je vaste bestelling is aangepast" (PLAN_HERHALING_WIJZIGEN_BAKKER).

Verstuurd na elke opslag van een wijziging aan de vaste bestelling zelf, door de
klant in Mijn herhalingen of door de bakkerij in de backoffice (beslissing 2a).
Eigen module: `recurring_orders.py` zit op ruim 700 regels. Het verschil komt uit
`context_ids` (`recurring_orders/services/vaste_bestelling_mail.py`); de hele
nieuwe vaste bestelling uit `build_schedule_overview`, dezelfde bron als kaart en
pagina. Hele zinnen met placeholders (ADR-0010). Muteert niets.
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, gettext_noop, pgettext

from branding.models import BrandKit
from recurring_orders.services.levering_preview import dag_datum_taal

from ._brand import _build_brand_context
from ._footer import build_footer_context
from ._helpers import _in_mailtaal
from .kaart_taal import _dagnamen
from .recurring_orders import _herhalingen_url, recurring_kaart_context
from .uitzondering_vervallen import _dag_kort_taal

if TYPE_CHECKING:
    from recurring_orders.models import OrderSchedule

#: Ritmelabels; dezelfde msgids als de checkout (61T004). Vertaald in de mailtaal (78T016).
_RITME = {
    "weekly": gettext_noop("Elke week"),
    "biweekly": gettext_noop("Om de week"),
    "monthly": gettext_noop("Elke maand"),
}


@_in_mailtaal
def build_recurring_schedule_changed_context(
    schedule: OrderSchedule, gegevens: dict[str, Any]
) -> dict[str, Any]:
    """Bouw de mail uit de schedule (nu) en het verschil uit `gegevens` (context_ids)."""
    from recurring_orders.services.mandate_overview import build_schedule_overview

    tenant = schedule.tenant
    klant = schedule.customer
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    shop_domain = tenant.get_shop_domain()
    naam = klant.name if klant else ""
    context.update(build_footer_context(klant, tenant, afmeld_soort=None))
    vanaf = gegevens.get("vanaf") or None
    op_dag = (
        date.fromisoformat(vanaf["datum"]) if vanaf and vanaf.get("weekday") is not None else None
    )
    context.update(
        recurring_kaart_context(
            build_schedule_overview(schedule, klant, op_dag=op_dag), shop_domain
        )
    )
    context.update(_klaarstaande(schedule, gegevens))
    context["vanaf_zinnen"] = _vanaf_zinnen(schedule, vanaf) if vanaf else []
    context["kaart_intro"] = (
        gettext("Zo zien je %(dagen)s er vanaf dan uit:") % {"dagen": _meervoud(op_dag)}
        if op_dag is not None
        else gettext("Zo ziet je vaste bestelling er nu uit:")
    )
    context.update(
        {
            "subject": gettext("Je vaste bestelling is aangepast"),
            "preheader": gettext("Dit is er veranderd aan je vaste bestelling"),
            "voornaam": naam.split()[0] if naam else "",
            "door_bakkerij": gegevens.get("door") == "bakkerij",
            "veranderingen": _rijen(schedule, gegevens.get("veranderingen") or []),
            "herhalingen_url": _herhalingen_url(shop_domain),
        }
    )
    return context


def _rijen(schedule: OrderSchedule, veranderingen: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Per verandering een of meer rijen `{label, oud, nieuw}` zoals de mockup."""
    rijen: list[dict[str, str]] = []
    # Volgorde van de mockup: eerst de producten, dan afhaalpunt, ritme en datum.
    volgorde = [
        "regels",
        "afhaalpunt",
        "ritme",
        "volgende_keer",
        "daarna",
        "uitzondering_vervallen",
    ]
    gesorteerd = sorted(
        veranderingen,
        key=lambda v: volgorde.index(v["onderdeel"]) if v.get("onderdeel") in volgorde else 9,
    )
    for v in gesorteerd:
        soort = v.get("onderdeel")
        if soort == "regels":
            rijen += _regel_rijen(schedule, v.get("oud") or [], v.get("nieuw") or [])
        elif soort == "afhaalpunt":
            label = pgettext("locatietype", "Afhaalpunt")
            rijen.append({"label": label, "oud": str(v["oud"]), "nieuw": str(v["nieuw"])})
        elif soort == "ritme":
            rijen.append(
                {"label": gettext("Hoe vaak"), "oud": _ritme(v["oud"]), "nieuw": _ritme(v["nieuw"])}
            )
        elif soort == "dagsets_vervallen":
            # Koude blik ronde 2, bevinding 3: nooit stil, de klant leest dat het nu voor
            # al zijn dagen geldt.
            for dag in v["oud"] or []:
                rijen.append(
                    {
                        "label": gettext("Aparte bestelling"),
                        "oud": gettext("op %(dag)s") % {"dag": _dagnamen((int(dag),))},
                        "nieuw": gettext("vervalt, dit geldt nu voor al je dagen"),
                    }
                )
        elif soort == "uitzondering_vervallen":
            for dag in v.get("oud") or []:
                rijen.append(
                    {
                        "label": gettext("Eenmalige aanpassing"),
                        "oud": _dag_kort_taal(date.fromisoformat(dag)),
                        "nieuw": gettext("vervalt, die dag is geen levering meer"),
                    }
                )
        elif soort in ("volgende_keer", "daarna"):
            rijen.append(
                {
                    "label": (
                        gettext("Volgende keer")
                        if soort == "volgende_keer"
                        else gettext("De keer daarna")
                    ),
                    "oud": dag_datum_taal(date.fromisoformat(v["oud"])),
                    "nieuw": dag_datum_taal(date.fromisoformat(v["nieuw"])),
                }
            )
    return rijen


def _regel_rijen(
    schedule: OrderSchedule, oud: list[dict[str, Any]], nieuw: list[dict[str, Any]]
) -> list[dict[str, str]]:
    """Per product (met dezelfde opties): meer, minder, erbij of eraf."""
    from products.models import Product, ProductOption

    def tel(regels: list[dict[str, Any]]) -> dict[tuple[int, tuple[int, ...]], int]:
        uit: dict[tuple[int, tuple[int, ...]], int] = {}
        for r in regels:
            sleutel = (
                int(r["product_id"]),
                tuple(sorted(int(i) for i in r.get("option_ids") or [])),
            )
            uit[sleutel] = uit.get(sleutel, 0) + int(r["quantity"])
        return uit

    voor, na = tel(oud), tel(nieuw)
    sleutels = list(na) + [k for k in voor if k not in na]
    producten = {
        p.pk: p
        for p in Product.objects.for_tenant(schedule.tenant)
        .select_related("parent")
        .filter(pk__in={k[0] for k in sleutels})
    }
    opties = dict(
        ProductOption.objects.filter(
            lijst__tenant=schedule.tenant, pk__in={i for k in sleutels for i in k[1]}
        ).values_list("pk", "name")
    )
    rijen = []
    for pid, optie_ids in sleutels:
        a, b = voor.get((pid, optie_ids), 0), na.get((pid, optie_ids), 0)
        if a == b:
            continue
        label = _product_label(producten.get(pid), [opties.get(i, "") for i in optie_ids])
        if a and b:
            rijen.append({"label": label, "oud": f"{a}x", "nieuw": f"{b}x"})
        elif b:
            erbij = gettext("%(aantal)sx erbij") % {"aantal": b}
            rijen.append({"label": label, "oud": "", "nieuw": erbij})
        else:
            rijen.append({"label": label, "oud": "", "nieuw": pgettext("wijziging", "eraf")})
    return rijen


def _product_label(product: Any, opties: list[str]) -> str:
    if product is None:
        naam = gettext("Product")
    elif product.variant_name and product.parent is not None:
        naam = f"{product.parent.name} {product.variant_name}"
    else:
        naam = product.name
    extra = ", ".join(o.lower() for o in opties if o)
    return f"{naam} ({extra})" if extra else naam


def _ritme(ritme: dict[str, Any]) -> str:
    frequentie = ritme.get("frequency", "")
    if frequentie == "specific_weekdays":
        dagen = tuple(d for d in sorted(ritme.get("weekday_mask") or []) if 0 <= d <= 6)
        if not dagen:
            return gettext("Op vaste weekdagen")
        # NL gelijk aan de oude opbouw: "Elke maandag en vrijdag" (78T016).
        return gettext("Elke %(dagen)s") % {"dagen": _dagnamen(dagen)}
    if frequentie == "custom_interval":
        return gettext("Elke %(aantal)s dagen") % {"aantal": ritme.get("interval_days")}
    label = _RITME.get(frequentie)
    return gettext(label) if label else str(frequentie)


def _klaarstaande(schedule: OrderSchedule, gegevens: dict[str, Any]) -> dict[str, str]:
    """Wat er met de bestelling gebeurde die al klaarstond, als losse stukken voor de zin.

    `klaar_soort`: "mee" (ook aangepast), "vast" (blijft zoals hij was),
    "verhuisd" (naar de nieuwe dag), "blijft" (bleef op zijn dag) of "doorgaand"
    (ritmewissel, de bestelling gaat gewoon door), of "".
    Een bestelling buiten deze bakkerij of deze afspraak bestaat hier niet.
    """
    from orders.models import Order

    def order(order_id: Any) -> Order | None:
        if not order_id:
            return None
        gevonden: Order | None = (
            Order.objects.for_tenant(schedule.tenant)
            .filter(pk=order_id, schedule_link__schedule=schedule)
            .first()
        )
        return gevonden

    klaar = gegevens.get("klaarstaande")
    if klaar:
        o = order(klaar.get("order_id"))
        if o is not None:
            return {
                "klaar_soort": "mee" if klaar.get("toegepast") else "vast",
                "klaar_dag": dag_datum_taal(date.fromisoformat(klaar["datum"])),
                "klaar_nummer": o.order_number or "",
            }
    doorgaand = [o for o in (order(i) for i in gegevens.get("doorgaand_ids") or []) if o]
    if doorgaand:
        laatste = doorgaand[-1]
        return {
            "klaar_soort": "doorgaand" if len(doorgaand) == 1 else "doorgaand_meer",
            "klaar_dag": (
                dag_datum_taal(laatste.fulfilment_date) if laatste.fulfilment_date else ""
            ),
            "klaar_nummer": ", ".join(o.order_number or "" for o in doorgaand),
        }
    for sleutel, soort in (("verhuisd_id", "verhuisd"), ("blijft_staan_id", "blijft")):
        o = order(gegevens.get(sleutel))
        if o is not None and o.fulfilment_date is not None:
            return {
                "klaar_soort": soort,
                "klaar_dag": dag_datum_taal(o.fulfilment_date),
                "klaar_nummer": o.order_number or "",
            }
    return {"klaar_soort": "", "klaar_dag": "", "klaar_nummer": ""}


def _meervoud(dag: date) -> str:
    """Weekdag-meervoud in de mailtaal; dezelfde msgids als de agenda (61T019, 78T017)."""
    namen = (
        pgettext("weekdag meervoud", "maandagen"),
        pgettext("weekdag meervoud", "dinsdagen"),
        pgettext("weekdag meervoud", "woensdagen"),
        pgettext("weekdag meervoud", "donderdagen"),
        pgettext("weekdag meervoud", "vrijdagen"),
        pgettext("weekdag meervoud", "zaterdagen"),
        pgettext("weekdag meervoud", "zondagen"),
    )
    return namen[dag.weekday()]


def _vanaf_zinnen(schedule: OrderSchedule, vanaf: dict[str, Any]) -> list[str]:
    """Na "deze en alle volgende": wat er vanaf welke dag geraakt is, in hele zinnen.

    Alleen bestellingen van deze afspraak binnen deze bakkerij (zelfde toets als
    `_klaarstaande`); onbekende ids vallen stil weg. Koude blik Fase B, bevinding 5.
    """
    from orders.models import Order

    dag = date.fromisoformat(vanaf["datum"])
    weekday = vanaf.get("weekday")
    stukken = {"dag": dag_datum_taal(dag), "dagen": _meervoud(dag)}
    zinnen = [
        (
            gettext(
                "Dit geldt vanaf %(dag)s, alleen voor je %(dagen)s. "
                "Je andere dagen blijven zoals ze zijn."
            )
            % stukken
            if weekday is not None
            else gettext("Dit geldt vanaf %(dag)s.") % stukken
        )
    ]
    ids = [*(vanaf.get("mee_ids") or []), *(vanaf.get("vast_ids") or [])]
    orders = {
        o.pk: o
        for o in Order.objects.for_tenant(schedule.tenant).filter(
            pk__in=ids, schedule_link__schedule=schedule
        )
    }
    for sleutel, zin in (
        ("mee_ids", gettext("Je bestelling van %(dag)s (%(nummer)s) is ook al aangepast.")),
        (
            "vast_ids",
            gettext("Je bestelling van %(dag)s (%(nummer)s) lag al vast en blijft zoals hij was."),
        ),
    ):
        for order_id in vanaf.get(sleutel) or []:
            order = orders.get(order_id)
            if order is not None and order.fulfilment_date is not None:
                dag_tekst = dag_datum_taal(order.fulfilment_date)
                zinnen.append(zin % {"dag": dag_tekst, "nummer": order.order_number})
    behouden = [date.fromisoformat(d) for d in vanaf.get("behouden") or []]
    if behouden:
        dagen = [_dag_kort_taal(d) for d in behouden]
        lijst = (
            dagen[0]
            if len(dagen) == 1
            else pgettext("opsomming", "%(reeks)s en %(laatste)s")
            % {"reeks": ", ".join(dagen[:-1]), "laatste": dagen[-1]}
        )
        zinnen.append(
            gettext("Je levering op %(dagen)s blijft zoals hij was.") % {"dagen": lijst}
            if len(dagen) == 1
            else gettext("Je leveringen op %(dagen)s blijven zoals ze waren.") % {"dagen": lijst}
        )
    return zinnen
