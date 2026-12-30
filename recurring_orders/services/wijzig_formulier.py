"""Wat de wijzig-modal in de backoffice nodig heeft om een vaste bestelling te tonen.

De bakker wijzigt namens de klant, dus prijzen, besteltijd en afhaalpunten komen
uit de context van de KLANT (prijscategorie, account), nooit van de ingelogde
medewerker (PLAN_HERHALING_WIJZIGEN_BAKKER, tripwire "prijs en cutoff van de
verkeerde persoon"). Alleen lezen; opslaan gaat via `wijzig_vaste_bestelling`.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext as _

from recurring_orders.models import FREQUENCY_CHOICES, OrderSchedule
from recurring_orders.services.levering import Levering, eerstvolgende_levering
from recurring_orders.services.levering_preview import dag_datum_taal
from recurring_orders.services.mandate_overview import build_schedule_overview

if TYPE_CHECKING:
    from orders.models import PickupLocation
    from products.models import Product

#: Zoveel dagen vooruit kan de bakker de volgende keer kiezen.
DAGEN_VOORUIT = 90


def wijzig_formulier(schedule: OrderSchedule) -> dict[str, Any]:
    """De formulierdata van de modal, als JSON-bare dict. Muteert niets.

    Contract:
        - `regels`: de vaste regels in volgorde (id), met opties, tekst en de
          stukprijs zoals de klant hem betaalt (`build_schedule_overview`, dezelfde
          bron als kaart en mail; None = geen prijs in zijn categorie).
        - `locaties`: vaste afhaalpunten van de bakkerij (zonder periode), zoals in
          Mijn herhalingen. `datums`: per afhaalpunt de dagen die de klant zou
          kunnen kiezen (zijn besteltijd, open dagen, sluitingen).
        - `melding`: of de klaarstaande bestelling meegaat, met
          `klaarstaande_order` om terug te sturen (409-grendel).
    """
    template = schedule.template
    if template is None:
        raise ValueError(f"Schedule {schedule.pk} heeft geen ScheduleTemplate.")
    klant = schedule.customer
    overzicht = build_schedule_overview(schedule, klant)
    # De vaste bestelling als geheel (zelfde regels als `build_schedule_overview`, zodat
    # de bedragen hieronder per regel kloppen); weekdag-sets bewerkt dit formulier niet.
    from recurring_orders.services.regels_voor import dagsets_hint, geheel_bron

    alle = list(template.lines.select_related("product__parent").order_by("id"))
    # Het geheel; heeft elke dag een eigen set, dan die van de volgende keer (bevinding 2).
    regels = geheel_bron(schedule, alle)
    bedragen = [r.amount for r in overzicht.lines]
    bezorging = template.fulfilment_type == "delivery"
    locaties = [] if bezorging else _vaste_locaties(schedule)
    levering = eerstvolgende_levering(schedule)
    melding = _melding(schedule, levering)
    return {
        "schedule_id": schedule.pk,
        "klant": klant.name,
        "klant_heeft_email": bool(klant.email),
        "price_category_id": klant.price_category_id,
        # Voor de productkiezer: hij rekent per categorie-slug (prijzen van de klant).
        "price_category_slug": klant.price_category.slug if klant.price_category else "retail",
        "incl_btw": overzicht.incl_vat,
        "periode_label": overzicht.period_label,
        # Zelfde labels als kaart en mail, zodat de modal meeschakelt met het ritme.
        "periode_labels": {
            "weekly": _("Per week"),
            "biweekly": _("Per keer"),
            "monthly": _("Per maand"),
            "specific_weekdays": _("Per keer"),
            "custom_interval": _("Per keer"),
        },
        "regels": [
            _regel(r, bedragen[i] if i < len(bedragen) else None) for i, r in enumerate(regels)
        ],
        "bezorging": bezorging,
        "locatie_id": template.pickup_location_id,
        # Met open dagen (ISO 1-7, leeg = altijd), zodat de bevestiging niet belooft dat
        # de klaarstaande bestelling meegaat naar een punt dat die dag dicht is.
        "locaties": [
            {"id": loc.pk, "name": loc.name, "open_days": list(loc.open_days or [])}
            for loc in locaties
        ],
        "datums": _datums(schedule, locaties, bezorging),
        "ritme": {
            "frequency": schedule.frequency,
            "weekday_mask": list(schedule.weekday_mask or []),
            "interval_days": schedule.interval_days,
        },
        "ritmes": [{"value": waarde, "label": str(label)} for waarde, label in FREQUENCY_CHOICES],
        # De echte volgende levering, niet een overgeslagen dag (koude blik Fase B, 8).
        # Zelfde waarschuwing als de klant ziet: opslaan geldt voor al je dagen (bevinding 3).
        "dagsets_hint": dagsets_hint(schedule, alle),
        "volgende_keer": schedule.volgende_levering.isoformat(),
        "volgende_keer_label": _label(schedule.volgende_levering),
        "melding": melding,
        "klaarstaande_order": melding["order_number"] if melding["soort"] == "mee" else "",
    }


def _regel(regel: Any, bedrag: Decimal | None) -> dict[str, Any]:
    product: Product = regel.product
    hoofd: Product = product.parent if product.parent is not None else product
    foto = product.image or (hoofd.image if hoofd is not product else None)
    opties = [
        {"id": int(o["id"]), "name": o.get("name", "")}
        for o in (regel.selected_options or [])
        if isinstance(o, dict) and str(o.get("id", "")).isdigit()
    ]
    stuk = (
        (bedrag / regel.quantity).quantize(Decimal("0.01")) if bedrag and regel.quantity else None
    )
    return {
        "line_id": regel.pk,
        "product_id": product.pk,
        "naam": hoofd.name if product.variant_name else product.name,
        "variant": product.variant_name or "",
        "opties": opties,
        "custom_text": regel.custom_text or "",
        "quantity": regel.quantity,
        "stukprijs": f"{stuk:.2f}" if stuk is not None else None,
        "foto": foto.url if foto else "",
    }


def _vaste_locaties(schedule: OrderSchedule) -> list[PickupLocation]:
    from orders.models import PickupLocation

    return list(
        PickupLocation.objects.for_tenant(schedule.tenant)
        .filter(available_from__isnull=True, available_until__isnull=True)
        .order_by("name")
    )


def _datums(
    schedule: OrderSchedule, locaties: list[PickupLocation], bezorging: bool
) -> dict[str, list[dict[str, str]]]:
    """Kiesbare dagen per afhaalpunt (sleutel = id als tekst; bezorgen: sleutel "bezorg")."""
    from accounts.utils import account_for_customer
    from announcements.services import blocked_dates_for
    from orders.services.available_dates import get_available_dates
    from pricing.services import get_effective_cutoff
    from recurring_orders.services.extra_open_day import extra_open_day_refusal

    klant = schedule.customer
    cutoff = get_effective_cutoff(
        schedule.tenant, klant.price_category, account_for_customer(klant)
    )
    plekken: list[tuple[str, PickupLocation | None]] = (
        [("bezorg", None)] if bezorging else [(str(loc.pk), loc) for loc in locaties]
    )
    uit: dict[str, list[dict[str, str]]] = {}
    for sleutel, locatie in plekken:
        dagen = get_available_dates(
            cutoff_time=cutoff.cutoff_time,
            days_ahead=DAGEN_VOORUIT,
            open_days=list(locatie.open_days or []) or None if locatie is not None else None,
            order_cutoff_days=cutoff.order_cutoff_days,
            blocked_dates=set(blocked_dates_for(schedule.tenant, locatie)),
            location=locatie,
        )
        # Een extra open dag is geen dag voor een vaste bestelling (extra_open_day.py).
        dagen = [d for d in dagen if not extra_open_day_refusal(locatie, d)]
        uit[sleutel] = [{"iso": d.isoformat(), "label": _label(d)} for d in dagen]
    return uit


def _label(dag: date) -> str:
    tekst = dag_datum_taal(dag)
    return tekst[:1].upper() + tekst[1:]


def _melding(schedule: OrderSchedule, levering: Levering) -> dict[str, str]:
    """Welke bestelling de wijziging raakt, in de woorden van de bakker.

    `soort`: "mee" (de klaarstaande verandert mee), "vast" (ligt vast of is online
    betaald, de wijziging geldt vanaf de keer erna) of "" (er staat niets klaar).
    """
    doel = levering.doel if levering.doel_aan_te_vullen else None
    if doel is not None:
        dag = levering.doel_datum or levering.datum
        nummer = doel.order_number or ""
        return {
            "soort": "mee",
            "order_number": nummer,
            "datum": dag.isoformat(),
            "tekst": _(
                "Dit geldt ook voor de bestelling die al klaarstaat: %(nummer)s "
                "(%(datum)s), en daarna voor elke volgende keer."
            )
            % {"nummer": nummer, "datum": dag_datum_taal(dag)},
        }
    order = levering.order
    if order is None:
        return {"soort": "", "order_number": "", "tekst": ""}
    nummer = order.order_number or ""
    vanaf = dag_datum_taal(levering.doel_datum or schedule.next_run_date)
    if order.payment_method == "mollie":
        tekst = _(
            "De bestelling van %(datum)s (%(nummer)s) is online betaald en "
            "blijft zoals hij was. De wijziging geldt vanaf %(vanaf)s."
        ) % {"datum": dag_datum_taal(levering.datum), "nummer": nummer, "vanaf": vanaf}
    else:
        tekst = _(
            "De bestelling van %(datum)s (%(nummer)s) ligt al vast en "
            "blijft zoals hij was. De wijziging geldt vanaf %(vanaf)s."
        ) % {"datum": dag_datum_taal(levering.datum), "nummer": nummer, "vanaf": vanaf}
    return {"soort": "vast", "order_number": nummer, "tekst": tekst}
