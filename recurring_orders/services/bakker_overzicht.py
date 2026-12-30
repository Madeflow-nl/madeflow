"""Wat de bakker in het paneel van één vaste bestelling ziet (backoffice-quickview).

Drie vragen, één bron per vraag: welke bestellingen staan al klaar (om te openen),
welke eenmalige extra's hangen eraan en waar landen ze (om weg te halen), en wat
zit er elke keer vast in (dezelfde bron als de generator, niet de oude
`template_order` waaruit de afspraak ooit ontstond).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date

from django.db.models import Prefetch, Q, prefetch_related_objects
from django.utils.translation import get_language
from django.utils.translation import gettext as _

from orders.models import Order
from recurring_orders.models import OrderSchedule, ScheduleExtraLine, ScheduleTemplateLine
from recurring_orders.services.extra_lines import extra_gaat_mee_met
from recurring_orders.services.levering import klaarstaande_links, levering_te_wijzigen
from recurring_orders.services.mandate_overview import MandateOverview, build_schedule_overview
from recurring_orders.services.order_link import afhaaldag


@dataclass(frozen=True)
class KlaarstaandeBestelling:
    """Een al gemaakte bestelling van deze herhaling die nog geleverd moet worden."""

    order: Order
    datum: date
    aantal_eenmalig: int


@dataclass(frozen=True)
class ExtraPlek:
    """Een eenmalige extra en waar hij landt: in `order`, of (None) in de run van `datum`."""

    extra: ScheduleExtraLine
    datum: date
    order: Order | None
    weg_te_halen: bool

    @property
    def product_label(self) -> str:
        """Naam met maat ("Colombia Filter (1 kg)"): een variant heet als zijn hoofdproduct."""
        product = self.extra.product
        return f"{product.name} ({product.variant_name})" if product.variant_name else product.name


@dataclass(frozen=True)
class UitzonderingRij:
    """Een komende eenmalige aanpassing die de klant koos (COMMIT_18)."""

    datum: date
    #: "overgeslagen", "alleen deze keer anders" of "blijft op de oude bestelling" (behoud).
    label: str
    #: Bij afwijkend: "2x Croissant, 1x Desem"; anders leeg.
    regels: str


@dataclass(frozen=True)
class BakkerOverzicht:
    klaarstaand: list[KlaarstaandeBestelling]
    extras: list[ExtraPlek]
    vast: MandateOverview
    uitzonderingen: list[UitzonderingRij] = field(default_factory=list)


def bakker_overzicht(schedule: OrderSchedule) -> BakkerOverzicht:
    """Stel het paneel-overzicht van één herhaling samen. Muteert niets.

    Waarheids-contract:
    - `klaarstaand`: `klaarstaande_links` (niet vervallen, leverdag vandaag of later),
      op leverdag gesorteerd, met de order-regels voorgeladen.
    - `extras`: eerst die via de kaart al in een klaarstaande bestelling staan, dan de
      open extra's (die gaan mee met `extra_gaat_mee_met`). Een extra in een bestelling
      is weg te halen onder dezelfde regel als `extra_in_order._vergrendel`: nog te
      wijzigen en niet online betaald. Een open extra is altijd weg te halen.
    - `vast`: `build_schedule_overview` met de klant van deze herhaling.
    - `uitzonderingen`: komende, nog niet toegepaste uitzonderingen (overgeslagen of
      alleen die keer anders), zodat de bakker het ziet als de klant belt. Alleen lezen.
    """
    links = klaarstaande_links(schedule)
    orders = [link.order for link in links]
    prefetch_related_objects(orders, "lines")
    per_order = {link.order_id: (link.order, afhaaldag(link)) for link in links}

    # Eén query voor beide soorten: open, of via de kaart in een klaarstaande bestelling.
    extras = list(
        ScheduleExtraLine.objects.for_tenant(schedule.tenant)
        .filter(schedule=schedule)
        .filter(
            Q(consumed_at__isnull=True)
            | Q(consumed_order_id__in=list(per_order), consumed_order_line__isnull=False)
        )
        .select_related("product")
        .order_by("id")
    )
    in_bestelling = [
        e for e in extras if e.consumed_order_id in per_order and e.consumed_order_line_id
    ]
    open_extras = [e for e in extras if e.consumed_at is None]

    plekken = [_plek_in_bestelling(extra, per_order) for extra in in_bestelling]
    if open_extras:
        volgende = extra_gaat_mee_met(schedule)
        plekken += [ExtraPlek(e, volgende, None, weg_te_halen=True) for e in open_extras]

    klaarstaand = [
        KlaarstaandeBestelling(
            order=order,
            datum=per_order[order.pk][1],
            aantal_eenmalig=sum(1 for e in in_bestelling if e.consumed_order_id == order.pk),
        )
        for order in orders
    ]
    if schedule.template is not None:
        # Product, btw en hoofdproduct (foto) in één ronde: anders twee queries per regel.
        prefetch_related_objects(
            [schedule.template],
            Prefetch(
                "lines",
                queryset=ScheduleTemplateLine.objects.select_related(
                    "product__vat_category", "product__parent"
                ),
            ),
        )
    return BakkerOverzicht(
        klaarstaand=klaarstaand,
        extras=plekken,
        vast=_vast_in_schermtaal(build_schedule_overview(schedule, schedule.customer)),
        uitzonderingen=_uitzonderingen(schedule),
    )


def _vast_in_schermtaal(vast: MandateOverview) -> MandateOverview:
    """Ritme en bedragkop in de taal van de medewerker; NL blijft de labels van de bron.

    Dezelfde vertalingen als de kaart in de mails (`notifications.context.kaart_taal`),
    onder de presentatietaal van het scherm in plaats van die van een mailrender.
    """
    from notifications.context.kaart_taal import periode_kop, ritme_kop, ritme_zin
    from notifications.email_queue.render_language import presentatietaal

    with presentatietaal((get_language() or "nl")[:2]):
        return replace(
            vast,
            ritme_label=ritme_kop(vast),
            period_label=periode_kop(vast),
            ritme_zin=ritme_zin(vast),
        )


def _uitzonderingen(schedule: OrderSchedule) -> list[UitzonderingRij]:
    from django.utils import timezone

    from products.models import Product
    from recurring_orders.models import SOORT_OVERSLAAN, ScheduleRunException

    vandaag = timezone.localdate()
    vooraf = getattr(schedule, "_prefetched_objects_cache", {}).get("run_exceptions")
    if vooraf is not None:
        # Geprefetcht door een lijst (klantdetail): geen query per herhaling.
        rijen = sorted(
            (u for u in vooraf if u.toegepast_op_order_id is None and u.run_date >= vandaag),
            key=lambda u: u.run_date,
        )
    else:
        rijen = list(
            ScheduleRunException.objects.for_tenant(schedule.tenant)
            .filter(schedule=schedule, toegepast_op_order__isnull=True, run_date__gte=vandaag)
            .order_by("run_date")
        )
    ids = {r["product_id"] for u in rijen for r in u.regels}
    namen = (
        dict(
            Product.objects.for_tenant(schedule.tenant).filter(pk__in=ids).values_list("pk", "name")
        )
        if ids
        else {}
    )
    return [
        UitzonderingRij(
            datum=u.run_date,
            label=(
                _("overgeslagen")
                if u.soort == SOORT_OVERSLAAN
                else _("blijft op de oude bestelling") if u.behoud else _("alleen deze keer anders")
            ),
            regels=", ".join(
                f"{r['quantity']}x {namen.get(r['product_id'], 'product')}" for r in u.regels
            ),
        )
        for u in rijen
    ]


def _plek_in_bestelling(
    extra: ScheduleExtraLine, per_order: dict[int, tuple[Order, date]]
) -> ExtraPlek:
    assert extra.consumed_order_id is not None
    order, datum = per_order[extra.consumed_order_id]
    return ExtraPlek(
        extra=extra,
        datum=datum,
        order=order,
        weg_te_halen=levering_te_wijzigen(order) and order.payment_method != "mollie",
    )
