"""Eén levering anders maken: "alleen za 17 okt" (PLAN_HERHAALBESTELLING_BEGRIJPELIJK stap 10).

Vakterm: recurrence edit scope, zoals Google Agenda. Twee scopes: "alleen deze"
(`wijzig_alleen_deze`) en "deze en alle volgende" (`wijzig_deze_en_volgende`). Twee soorten
leveringen bij "alleen deze":

- **klaarstaand**: de bestelling bestaat al. Die bestelling verandert (regels via
  `levering_wijzig.breng_regels_naar_stand`, overslaan = annuleren zoals Sla over);
  de vaste bestelling blijft zoals hij is.
- **gepland**: nog geen bestelling. Dan een `ScheduleRunException` (afwijkend of
  overslaan) die de generator later toepast (COMMIT_13).

"Toch mijn gewone bestelling" zet een levering terug op de vaste regels van die dag.
Fail-closed: vaste bestelling loopt niet, bestelling ligt vast of is al betaald, of de
datum is geen levering.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any, Literal

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.models.audit_log import ActorType

if TYPE_CHECKING:
    from orders.models import Order
    from recurring_orders.models import OrderSchedule, ScheduleRunException

SCOPE_ALLEEN_DEZE = "alleen_deze"
SCOPE_DEZE_EN_VOLGENDE = "deze_en_volgende"

Actie = Literal["regels", "overslaan", "gewoon", "datum"]


class GeenLeveringError(ValueError):
    """Op die datum is er geen levering van deze vaste bestelling."""


class LeveringVastError(ValueError):
    """Deze bestelling kan niet meer veranderen (besteltijd voorbij, betaald, online)."""


@dataclass(frozen=True)
class LeveringUitkomst:
    """Wat er met de levering gebeurde."""

    run_date: date
    soort: Literal["klaarstaand", "gepland"]
    actie: Actie
    order: Order | None = None
    uitzondering: ScheduleRunException | None = None
    #: Alleen bij actie "datum": de dag waarop de levering nu komt.
    nieuwe_datum: date | None = None
    #: De levering ging bij een losse bestelling op die dag (`order`), COMMIT_8.
    samengevoegd: bool = False


def wijzig_alleen_deze(
    schedule: OrderSchedule,
    run_date: date,
    *,
    actie: Actie,
    regels: list[dict[str, Any]] | None = None,
    nieuwe_datum: date | None = None,
    samenvoegen: bool | None = None,
    actor_user: Any | None,
    actor_type: str = ActorType.CUSTOMER,
) -> LeveringUitkomst:
    """Maak alleen de levering van `run_date` anders; de vaste bestelling blijft.

    Contract:
        - `actie` "regels" vraagt `regels` in de vorm van `regels_snapshot`
          (`product_id`, `quantity`, optioneel `option_ids`, `custom_text`), minstens één.
        - Klaarstaande bestelling: onder een grendel (schedule, dan order) opnieuw
          getoetst; vast, betaald of online te betalen geeft `LeveringVastError`.
        - Geplande datum: moet op de reeks liggen, na vandaag en binnen de besteltijd van
          de klant; anders `GeenLeveringError` of `DateNotBookableError`. Regels door de
          deur-checks van een extra (assortiment, leverbaar, prijs, opties, tekst) en de
          volledige capaciteit op die dag.
        - `actie` "datum" vraagt `nieuwe_datum` en verzet alleen deze levering; regels en
          weigeringen (`NieuweDagError`) staan in `levering_datum`. Staat er op die dag
          een losse bestelling, dan beslist `samenvoegen` (None: `SamenvoegVraag`).
        - Vaste bestelling loopt niet: `InactiveScheduleError`.
        - Logt `recurring_levering_alleen_deze` met datum, soort en actie.
    """
    from recurring_orders.models import OrderSchedule
    from recurring_orders.services.template_edit import InactiveScheduleError

    if actie == "regels" and not regels:
        raise GeenLeveringError(gettext("Kies minstens één product voor deze levering."))
    if actie == "datum":
        from recurring_orders.services.levering_datum import toets_nieuwe_datum

        nieuwe_datum = toets_nieuwe_datum(run_date, nieuwe_datum)
    with transaction.atomic():
        OrderSchedule.objects.for_tenant(schedule.tenant).select_for_update().get(pk=schedule.pk)
        schedule.refresh_from_db()
        if not schedule.is_active or schedule.awaiting_confirmation:
            raise InactiveScheduleError(gettext("Deze vaste bestelling loopt niet."))
        order = _klaarstaande_op(schedule, run_date)
        if order is not None:
            uitkomst = _klaarstaand(
                schedule,
                order,
                run_date,
                actie,
                regels,
                actor_user,
                actor_type,
                nieuwe_datum,
                samenvoegen,
            )
        elif nieuwe_datum is not None and actie == "datum":
            from recurring_orders.services.levering_datum import verzet_geplande

            uitkomst = verzet_geplande(
                schedule,
                run_date,
                nieuwe_datum,
                samenvoegen=samenvoegen,
                actor_user=actor_user,
                actor_type=actor_type,
            )
        else:
            uitkomst = _gepland(schedule, run_date, actie, regels, actor_type)
        _log(schedule, uitkomst, actor_user)
    return uitkomst


def _klaarstaande_op(schedule: OrderSchedule, run_date: date) -> Order | None:
    from recurring_orders.services.levering import klaarstaande_links
    from recurring_orders.services.order_link import afhaaldag

    for link in klaarstaande_links(schedule):
        if afhaaldag(link) == run_date:
            return link.order
    return None


def _klaarstaand(
    schedule: OrderSchedule,
    order: Order,
    run_date: date,
    actie: Actie,
    regels: list[dict[str, Any]] | None,
    actor_user: Any | None,
    actor_type: str,
    nieuwe_datum: date | None = None,
    samenvoegen: bool | None = None,
) -> LeveringUitkomst:
    from orders.models import Order as OrderModel
    from orders.services.order_cancel import OrderCancelService
    from recurring_orders.services.levering import al_betaald, levering_te_wijzigen
    from recurring_orders.services.levering_wijzig import breng_regels_naar_stand
    from recurring_orders.services.skip_levering import _heropen_extras

    vers = (
        OrderModel.objects.for_tenant(schedule.tenant)
        .select_for_update()
        .filter(pk=order.pk, schedule_link__schedule=schedule)
        .first()
    )
    if vers is None or not levering_te_wijzigen(vers):
        raise LeveringVastError(
            gettext("Deze bestelling ligt al vast en kan niet meer veranderen.")
        )
    if al_betaald(vers):
        raise LeveringVastError(gettext("Deze bestelling is al betaald en gaat zo door."))
    if actie == "overslaan":
        OrderCancelService().cancel(
            vers, actor=actor_user, reason="Levering overgeslagen", notify_customer=False
        )
        _heropen_extras(vers)
        return LeveringUitkomst(run_date=run_date, soort="klaarstaand", actie=actie, order=vers)
    if vers.payment_method == "mollie":
        raise LeveringVastError(
            gettext("Een online betaalde bestelling pas je aan via Mijn bestellingen.")
        )
    if actie == "datum" and nieuwe_datum is not None:
        from recurring_orders.services.levering_datum import verzet_klaarstaande

        return verzet_klaarstaande(
            schedule, vers, run_date, nieuwe_datum, actor_user, actor_type, samenvoegen
        )
    nieuw = regels if actie == "regels" else _vaste_snapshot(schedule, run_date)
    breng_regels_naar_stand(
        vers,
        schedule,
        _order_snapshot(vers),
        list(nieuw or []),
        run_date,
        actor_user=actor_user,
        actor_type=actor_type,
    )
    vers.recalculate_totals()
    # De klant koos zelf: de vraag "niet alles paste, wil je iets anders?" is beantwoord.
    from recurring_orders.models import ScheduleRunException

    ScheduleRunException.objects.for_tenant(schedule.tenant).filter(
        toegepast_op_order=vers
    ).exclude(niet_ingepland=[]).update(niet_ingepland=[])
    return LeveringUitkomst(run_date=run_date, soort="klaarstaand", actie=actie, order=vers)


def _gepland(
    schedule: OrderSchedule,
    run_date: date,
    actie: Actie,
    regels: list[dict[str, Any]] | None,
    actor_type: str,
) -> LeveringUitkomst:
    from recurring_orders.models import (
        SOORT_AFWIJKEND,
        SOORT_OVERSLAAN,
        ScheduleRunException,
    )

    _toets_geplande_datum(schedule, run_date, open_vereist=actie != "overslaan")
    bestaand = (
        ScheduleRunException.objects.for_tenant(schedule.tenant)
        .filter(schedule=schedule, run_date=run_date)
        .first()
    )
    if actie == "gewoon":
        if bestaand is not None:
            bestaand.delete()
        return LeveringUitkomst(run_date=run_date, soort="gepland", actie=actie)
    uitzondering = bestaand or ScheduleRunException(
        tenant=schedule.tenant, schedule=schedule, run_date=run_date
    )
    uitzondering.created_by_actor = actor_type
    # Nu een keuze van de klant, ook als het een vastgezette dag was.
    uitzondering.behoud = False
    if actie == "overslaan":
        uitzondering.soort, uitzondering.regels = SOORT_OVERSLAAN, []
    else:
        uitzondering.soort = SOORT_AFWIJKEND
        uitzondering.regels = _toets_regels(schedule, run_date, list(regels or []))
    uitzondering.full_clean()
    uitzondering.save()
    return LeveringUitkomst(
        run_date=run_date, soort="gepland", actie=actie, uitzondering=uitzondering
    )


def _toets_regels(
    schedule: OrderSchedule,
    run_date: date,
    regels: list[dict[str, Any]],
    *,
    capaciteit: bool = True,
) -> list[dict[str, Any]]:
    """Dezelfde deur als een eenmalige extra, plus opties en tekst; geeft de opslagvorm.

    `capaciteit` False als er op die dag al een bestelling klaarstaat: die telt dan
    al mee in de bezetting en gaat door de eigen toets van `breng_regels_naar_stand`.
    """
    from products.models import Product
    from recurring_orders.services.extra_lines import (
        _ensure_product_heeft_prijs,
        _ensure_product_in_assortment,
        _ensure_product_leverbaar_op,
        _valideer_volledige_capaciteit,
        extra_gaat_mee_met,
        lock_open_extra_lines,
    )
    from recurring_orders.services.template_edit import InvalidProductForTemplateError
    from recurring_orders.services.template_regels import _optie_snapshot, _schone_tekst

    assert schedule.template is not None
    opgeslagen: list[dict[str, Any]] = []
    gevraagd: list[tuple[Product, int]] = []
    for regel in regels:
        product = (
            Product.objects.for_tenant(schedule.tenant).filter(pk=int(regel["product_id"])).first()
        )
        if product is None:
            raise InvalidProductForTemplateError(
                gettext("Dit product hoort niet bij deze bakkerij.")
            )
        _ensure_product_in_assortment(schedule, product)
        _ensure_product_leverbaar_op(schedule, product, run_date)
        _ensure_product_heeft_prijs(schedule, product)
        aantal = int(regel["quantity"])
        opgeslagen.append(
            {
                "product_id": product.pk,
                "quantity": aantal,
                "selected_options": _optie_snapshot(
                    schedule.template, product, list(regel.get("option_ids") or [])
                ),
                "custom_text": _schone_tekst(product, regel.get("custom_text")),
            }
        )
        gevraagd.append((product, aantal))
    if not capaciteit:
        return opgeslagen
    # Open extra's gaan mee met hun run; zelfde grendel en volle toets als add_extra_line.
    extras = list(lock_open_extra_lines(schedule).select_related("product"))
    if extras and extra_gaat_mee_met(schedule) == run_date:
        gevraagd += [(extra.product, extra.quantity) for extra in extras]
    _valideer_volledige_capaciteit(gevraagd, run_date, schedule.tenant)
    return opgeslagen


def _vaste_snapshot(schedule: OrderSchedule, run_date: date) -> list[dict[str, Any]]:
    """De vaste regels van die dag in de vorm van `regels_snapshot`."""
    from recurring_orders.services.regels_voor import vaste_regels_voor
    from recurring_orders.services.template_regels import _optie_ids

    assert schedule.template is not None
    return [
        {
            "product_id": regel.product_id,
            "quantity": regel.quantity,
            "option_ids": _optie_ids(regel.selected_options),
            "custom_text": regel.custom_text or "",
        }
        for regel in vaste_regels_voor(schedule.template.lines.all(), run_date).regels
    ]


def _order_snapshot(order: Order) -> list[dict[str, Any]]:
    """Het vaste deel van de bestelling (zonder eenmalige extra's) als snapshot."""
    from django.db.models import Sum

    from recurring_orders.models import ScheduleExtraLine

    extra = dict(
        ScheduleExtraLine.objects.for_tenant(order.tenant)
        .filter(consumed_order=order)
        .values("product_id")
        .annotate(totaal=Sum("quantity"))
        .values_list("product_id", "totaal")
    )
    return vaste_deel_snapshot(list(order.lines.select_related("product")), extra)


def vaste_deel_snapshot(
    regels: list[Any], extra_per_product: dict[int, int]
) -> list[dict[str, Any]]:
    """Het vaste deel van een bestelling uit al geladen regels en extra's; geen query.

    Contract: zelfde rekensom als `levering_wijzig._vast_deel` met als bekende sleutels die
    van de bestelling zelf: per sleutel (product, opties, tekst) het totaal van de regels
    met precies die sleutel, min de eenmalige extra's van dat product als er een kale
    regel bij is (extra's zijn altijd kaal), nooit onder nul. Eén bron voor de API en de
    lade op Mijn bestellingen (koude blik ronde 3, bevinding 3). Verzendregels (bezorgkosten,
    post, toeslag) horen er niet bij: die beheert de server, anders haalde de lade ze weg.
    """
    from recurring_orders.services.levering_wijzig import _kaal, _regel_sleutel

    per_sleutel: dict[Any, list[Any]] = {}
    for regel in regels:
        if regel.product_id and not regel.product.is_shipping_fee:
            per_sleutel.setdefault(_regel_sleutel(regel), []).append(regel)
    uit = []
    for sleutel in sorted(per_sleutel):
        groep = per_sleutel[sleutel]
        totaal = sum(int(r.quantity) for r in groep)
        extra = extra_per_product.get(sleutel[0], 0) if _kaal(sleutel) else 0
        uit.append(
            {
                "product_id": sleutel[0],
                "quantity": max(totaal - extra, 0),
                "option_ids": list(sleutel[1]),
                "custom_text": sleutel[2],
            }
        )
    return uit


@dataclass(frozen=True)
class VolgendeUitkomst:
    """Wat "deze en alle volgende" deed."""

    run_date: date
    #: De weekdag-set die veranderde, of None voor de gedeelde regels.
    weekday: int | None
    #: Geplande leveringen vóór de datum die hun oude regels houden (als uitzondering).
    behouden: list[date]
    #: Klaarstaande bestellingen op of na de datum die meegingen.
    meegegaan: list[Order]
    #: Klaarstaande bestellingen op of na de datum die niet meer konden (vast, online).
    blijft_staan: list[Order]


def wijzig_deze_en_volgende(
    schedule: OrderSchedule,
    run_date: date,
    *,
    regels: list[dict[str, Any]],
    actor_user: Any | None,
    actor_type: str = ActorType.CUSTOMER,
    mail: bool = True,
) -> VolgendeUitkomst:
    """Vanaf `run_date` geldt deze bestelling voor elke volgende levering.

    Contract:
        - Leveringen vóór `run_date` blijven zoals ze waren: een geplande krijgt een
          uitzondering met de huidige regels (tenzij er al een is), een klaarstaande
          wordt niet aangeraakt.
        - Eén vaste dag: de gedeelde regels veranderen. Meerdere vaste dagen (besluit
          3a): alleen de set van die weekdag; de eerste keer worden de gedeelde regels
          naar die set gekopieerd en daarna gewijzigd.
        - Klaarstaande bestellingen op of na `run_date` (van die weekdag) gaan mee als ze
          nog te wijzigen zijn; anders blijven ze staan en komen ze terug in de uitkomst.
        - Zelfde deur als "alleen deze" voor `run_date` (op de reeks, besteltijd klant,
          assortiment, prijs, opties, tekst, capaciteit op die dag). Fail-closed.
        - Logt `recurring_schedule_changed` en stuurt de bestaande wijzigmail (`mail`).
    """
    from recurring_orders.models import OrderSchedule, ScheduleRunException
    from recurring_orders.services.template_edit import InactiveScheduleError
    from recurring_orders.services.template_regels import nieuwe_regels, regels_snapshot

    if not regels:
        raise GeenLeveringError(gettext("Kies minstens één product voor je vaste bestelling."))
    with transaction.atomic():
        OrderSchedule.objects.for_tenant(schedule.tenant).select_for_update().get(pk=schedule.pk)
        schedule.refresh_from_db()
        if not schedule.is_active or schedule.awaiting_confirmation:
            raise InactiveScheduleError(gettext("Deze vaste bestelling loopt niet."))
        template = schedule.template
        assert template is not None
        klaar_op_datum = _klaarstaande_op(schedule, run_date) is not None
        if not klaar_op_datum:
            _toets_geplande_datum(schedule, run_date)
        gecontroleerd = _toets_regels(
            schedule, run_date, list(regels), capaciteit=not klaar_op_datum
        )
        weekday = run_date.weekday() if _meerdere_dagen(schedule) else None

        behouden = _behoud_eerdere(schedule, run_date, weekday, actor_type)
        if weekday is not None and not template.lines.filter(weekday=weekday).exists():
            _kopieer_gedeeld_naar(template, weekday)
        oud = regels_snapshot(template, weekday)
        nieuwe_regels(
            template,
            [
                {
                    "product_id": r["product_id"],
                    "quantity": r["quantity"],
                    "selected_option_ids": [int(o["id"]) for o in r["selected_options"]],
                    "custom_text": r["custom_text"],
                }
                for r in gecontroleerd
            ],
            weekday=weekday,
        )
        nieuw = regels_snapshot(template, weekday)
        # Op de gekozen dag zelf geldt nu de nieuwe vaste bestelling: een open
        # uitzondering daar (eenmalig anders of overgeslagen) vervalt (koude blik Fase B, 4).
        ScheduleRunException.objects.for_tenant(schedule.tenant).filter(
            schedule=schedule, run_date=run_date, toegepast_op_order__isnull=True
        ).delete()
        meegegaan, blijft_staan = _klaarstaande_mee(
            schedule, run_date, weekday, nieuw, actor_user, actor_type
        )
        vanaf = {
            "datum": run_date.isoformat(),
            "weekday": weekday,
            "mee_ids": [o.pk for o in meegegaan],
            "vast_ids": [o.pk for o in blijft_staan],
            "behouden": [d.isoformat() for d in behouden],
        }
        log_en_mail_wijziging(schedule, oud, nieuw, actor_user, actor_type, mail=mail, vanaf=vanaf)
    return VolgendeUitkomst(
        run_date=run_date,
        weekday=weekday,
        behouden=behouden,
        meegegaan=meegegaan,
        blijft_staan=blijft_staan,
    )


def _toets_geplande_datum(
    schedule: OrderSchedule, run_date: date, *, open_vereist: bool = True
) -> None:
    """Is `run_date` een komende levering die de klant nog mag aanpassen?

    Fail-closed: na vandaag, op de reeks, binnen de besteltijd van de klant, en (met
    `open_vereist`) het afhaalpunt open op die dag. Overslaan mag op een dichte dag; daar
    kiezen niet (E2E Fase B: de lade accepteerde producten op een gesloten dinsdag).
    """
    from recurring_orders.services.ritme_start import _toets_klantgrens
    from recurring_orders.services.uitzondering_opruimen import _is_levering

    if run_date <= timezone.localdate() or not _is_levering(schedule, run_date):
        raise GeenLeveringError(gettext("Op die dag is er geen levering van je vaste bestelling."))
    _toets_klantgrens(schedule, run_date)
    template = schedule.template
    locatie = (
        template.pickup_location if template and template.fulfilment_type == "pickup" else None
    )
    if open_vereist and locatie is not None and not locatie.is_open_on(run_date):
        raise GeenLeveringError(
            gettext("Op die dag is %(locatie)s dicht. Kies een levering waarop je kunt afhalen.")
            % {"locatie": locatie.name}
        )


def _meerdere_dagen(schedule: OrderSchedule) -> bool:
    from recurring_orders.models import FREQUENCY_SPECIFIC_WEEKDAYS

    return (
        schedule.frequency == FREQUENCY_SPECIFIC_WEEKDAYS and len(schedule.weekday_mask or []) > 1
    )


#: Zoveel geplande leveringen vóór de datum beschermen we hoogstens (ruim een jaar wekelijks).
_MAX_BEHOUDEN = 60


def _behoud_eerdere(
    schedule: OrderSchedule, run_date: date, weekday: int | None, actor_type: str
) -> list[date]:
    """Geplande leveringen vóór `run_date` houden hun huidige regels (als uitzondering)."""
    from recurring_orders.models import SOORT_AFWIJKEND, ScheduleRunException
    from recurring_orders.schedule_helpers import calculate_next_run_date
    from recurring_orders.services.order_link import dag_is_gedekt
    from recurring_orders.services.regels_voor import vaste_regels_voor

    assert schedule.template is not None
    bestaand = set(
        ScheduleRunException.objects.for_tenant(schedule.tenant)
        .filter(schedule=schedule, run_date__lt=run_date)
        .values_list("run_date", flat=True)
    )
    behouden: list[date] = []
    dag = schedule.next_run_date
    for _ in range(_MAX_BEHOUDEN):
        if dag >= run_date:
            break
        if (weekday is None or dag.weekday() == weekday) and dag not in bestaand:
            if dag > timezone.localdate() and not dag_is_gedekt(schedule, dag):
                regels = vaste_regels_voor(schedule.template.lines.all(), dag).regels
                ScheduleRunException.objects.create(
                    tenant=schedule.tenant,
                    schedule=schedule,
                    run_date=dag,
                    soort=SOORT_AFWIJKEND,
                    regels=[
                        {
                            "product_id": r.product_id,
                            "quantity": r.quantity,
                            "selected_options": list(r.selected_options or []),
                            "custom_text": r.custom_text,
                        }
                        for r in regels
                    ],
                    created_by_actor=actor_type,
                    # Vastgezet, geen keuze van de klant: telt niet als "eenmalig anders"
                    # en wijkt voor een latere wijziging van het geheel (bevinding 7).
                    behoud=True,
                )
                behouden.append(dag)
        dag = calculate_next_run_date(
            frequency=schedule.frequency,
            weekday_mask=list(schedule.weekday_mask or []),
            interval_days=schedule.interval_days,
            from_date=dag,
        )
    return behouden


def _kopieer_gedeeld_naar(template: Any, weekday: int) -> None:
    """De eerste keer voor deze weekdag: de gedeelde regels worden de set van die dag."""
    from recurring_orders.models import ScheduleTemplateLine

    ScheduleTemplateLine.objects.bulk_create(
        [
            ScheduleTemplateLine(
                template=template,
                product_id=r.product_id,
                quantity=r.quantity,
                selected_options=list(r.selected_options or []),
                custom_text=r.custom_text,
                weekday=weekday,
            )
            for r in template.lines.filter(weekday__isnull=True).order_by("id")
        ]
    )


def _klaarstaande_mee(
    schedule: OrderSchedule,
    run_date: date,
    weekday: int | None,
    nieuw: list[dict[str, Any]],
    actor_user: Any | None,
    actor_type: str,
) -> tuple[list[Order], list[Order]]:
    """Klaarstaande bestellingen op of na de datum naar de nieuwe stand, waar het kan."""
    from orders.models import Order as OrderModel
    from recurring_orders.services.levering import (
        al_betaald,
        klaarstaande_links,
        levering_te_wijzigen,
    )
    from recurring_orders.services.levering_wijzig import _terugval_fouten, breng_regels_naar_stand
    from recurring_orders.services.order_link import afhaaldag

    meegegaan: list[Order] = []
    blijft_staan: list[Order] = []
    links = klaarstaande_links(schedule)
    # Alle orders vóór de eerste deegpotlock: anders houdt order A een pot
    # vast terwijl een gelijktijdige verplaatsing van order B op die pot wacht.
    orders = {
        order.pk: order
        for order in OrderModel.objects.for_tenant(schedule.tenant)
        .filter(pk__in=[link.order_id for link in links])
        .order_by("pk")
        .select_for_update()
    }
    for link in links:
        order = orders.get(link.order_id)
        if order is None:
            continue
        link.order = order
        dag = afhaaldag(link)
        if dag < run_date or (weekday is not None and dag.weekday() != weekday):
            continue
        if not levering_te_wijzigen(order) or al_betaald(order) or order.payment_method == "mollie":
            blijft_staan.append(order)
            continue
        try:
            with transaction.atomic():
                breng_regels_naar_stand(
                    order,
                    schedule,
                    _order_snapshot(order),
                    nieuw,
                    dag,
                    actor_user=actor_user,
                    actor_type=actor_type,
                )
                order.recalculate_totals()
            meegegaan.append(order)
        except _terugval_fouten():
            order.refresh_from_db()
            blijft_staan.append(order)
    return meegegaan, blijft_staan


def log_en_mail_wijziging(
    schedule: OrderSchedule,
    oud: list[dict[str, Any]],
    nieuw: list[dict[str, Any]],
    actor_user: Any | None,
    actor_type: str,
    *,
    mail: bool,
    vanaf: dict[str, Any] | None = None,
) -> None:
    """Zelfde log en wijzigmail als het gewone wijzigpad, zodat de klant één verhaal krijgt.

    `vanaf`: bij "deze en alle volgende" wat er precies geraakt is (vanaf welke dag, welke
    weekdag, welke klaarstaande mee of niet, welke eerdere dagen blijven); de mail zegt
    dat in plaats van de gewone klaarstaande-zin (koude blik Fase B, bevinding 5).
    """
    from recurring_orders.services.vaste_bestelling_wijzig import Verandering, WijzigUitkomst
    from recurring_orders.services.vaste_bestelling_wijzig import _log as log_wijziging

    if oud == nieuw:
        return
    veranderingen = [Verandering("regels", oud, nieuw)]
    actie_id = log_wijziging(schedule, veranderingen, actor_user, actor_type)
    if mail:
        from recurring_orders.services.vaste_bestelling_mail import plan_wijzig_mail

        plan_wijzig_mail(
            WijzigUitkomst(
                schedule=schedule, veranderingen=veranderingen, actie_id=actie_id, vanaf=vanaf
            ),
            door_bakkerij=actor_type == ActorType.STAFF,
        )


def _log(schedule: OrderSchedule, uitkomst: LeveringUitkomst, actor_user: Any | None) -> None:
    from core.services.activity_log import log_activity

    log_activity(
        tenant=schedule.tenant,
        actor=actor_user,
        action="recurring_levering_alleen_deze",
        target_type="order_schedule",
        target_id=schedule.pk,
        target_label=str(schedule),
        changes={
            "scope": SCOPE_ALLEEN_DEZE,
            "run_date": uitkomst.run_date.isoformat(),
            "soort": uitkomst.soort,
            "actie": uitkomst.actie,
            "order": uitkomst.order.order_number if uitkomst.order is not None else None,
            **(
                {"nieuwe_datum": uitkomst.nieuwe_datum.isoformat()} if uitkomst.nieuwe_datum else {}
            ),
            **({"samengevoegd": True} if uitkomst.samengevoegd else {}),
        },
    )
