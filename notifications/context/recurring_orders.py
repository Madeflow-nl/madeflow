"""Email-context bouwer voor de auto-recurring order flow.

Apart van `order_lifecycle.py` zodat de eerste-bestelling-flow (confirmation,
ready-for-pickup) gescheiden blijft van de herhaling-flow. Hergebruikt
brand-tokens en pickup/delivery-helpers uit de bestaande modules.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.utils.translation import gettext, gettext_noop

from branding.models import BrandKit
from core.language_dates import taaldatum
from core.services.host_urls import host_url

from ._brand import _build_brand_context, _get_base_context
from ._footer import build_footer_context
from ._helpers import _in_mailtaal
from .factuurritme import factuurritme_taal
from .kaart_taal import datum_voluit, periode_kop, ritme_kop, ritme_zin
from .shop_links import vaste_bestelling_url

if TYPE_CHECKING:
    from datetime import date

    from core.models import Tenant
    from orders.models import Order
    from payments.models import DirectDebitMandate
    from recurring_orders.models import OrderSchedule, ScheduleExtraLine


_FREQUENCY_LABELS = {
    "weekly": "Wekelijks",
    "biweekly": "Tweewekelijks",
    "monthly": "Maandelijks",
    "specific_weekdays": "Op specifieke weekdagen",
    "custom_interval": "Op vast interval",
}


def _herhalingen_url(shop_domain: str) -> str:
    """Knop "Beheer je herhaling": het blok op Mijn bestellingen (`shop_links`), of ""."""
    return vaste_bestelling_url(shop_domain)


def _is_bezorging(schedule: Any) -> bool:
    """Draagt deze afspraak een bezorging? Bepaalt of de mail over bezorgen spreekt."""
    template = getattr(schedule, "template", None)
    return template is not None and template.fulfilment_type == "delivery"


def _fulfilment_blok_context(template: Any, eerste_tekst: str) -> dict[str, Any]:
    """De sleutels voor het afhaal- of het bezorgblok in een afspraak-mail.

    Waarheids-contract: het resultaat vult precies één van de twee blokken. Bij
    afhalen dezelfde sleutels als `_get_pickup_context`, bij bezorgen dezelfde
    als `_get_delivery_context`, zodat de bestaande blokken gedeeld blijven en er
    geen tweede vorm van dezelfde sleutels ontstaat.

    Een ScheduleTemplate kent geen tijdsblok; de datum is de eerste haalbare
    afhaal- of bezorgdag. Is er geen bruikbaar adres, dan blijven de adres-
    sleutels leeg en toont het blok die regels niet: dat is een fout uit een
    eerdere laag (de poort laat zo'n afspraak niet ontstaan) en een mail met een
    verzonnen adres zou erger zijn dan een mail zonder.
    """
    leeg_bezorg = {
        "delivery_date": "",
        "delivery_company": "",
        "delivery_name": "",
        "delivery_address": "",
        "delivery_postcode_city": "",
    }
    leeg_afhaal = {
        "pickup_date": "",
        "pickup_location": "",
        "pickup_address": "",
        "opening_hours": "",
        "pickup_time_window": "",
    }
    if template is None:
        return {"fulfilment_type": "pickup", "bezorgadres_regel": "", **leeg_afhaal, **leeg_bezorg}

    if template.fulfilment_type == "delivery":
        from orders.services.shipping_address import (
            MissingShippingAddressError,
            build_shipping_address_for_template,
            shipping_address_lines,
        )

        try:
            adres = build_shipping_address_for_template(template)
        except MissingShippingAddressError:
            adres = {}
        postcode_plaats = " ".join(
            deel
            for deel in (
                (adres.get("shipping_postcode") or "").strip(),
                (adres.get("shipping_city") or "").strip(),
            )
            if deel
        )
        return {
            "fulfilment_type": "delivery",
            "bezorgadres_regel": ", ".join(shipping_address_lines(adres)),
            **leeg_afhaal,
            "delivery_date": eerste_tekst,
            "delivery_company": (adres.get("shipping_company") or "").strip(),
            "delivery_name": (adres.get("shipping_name") or "").strip(),
            "delivery_address": (adres.get("shipping_address_1") or "").strip(),
            "delivery_postcode_city": postcode_plaats,
        }

    loc = template.pickup_location
    return {
        "fulfilment_type": "pickup",
        "bezorgadres_regel": "",
        **leeg_bezorg,
        "pickup_date": eerste_tekst,
        "pickup_location": loc.name if loc else "",
        "pickup_address": loc.address if loc else "",
        "opening_hours": loc.formatted_opening_hours if loc else "",
        "pickup_time_window": "",
    }


def _recurring_card_context(
    schedule: OrderSchedule,
    overview: Any,
    eerste_datum: date | None,
) -> dict[str, Any]:
    """Afhaalblok plus kaart "Je vaste bestelling" voor de herhaal-mails.

    Waarheids-contract: de regels en het bedrag komen uit ``overview``
    (``mandate_overview``), dezelfde bron als de bevestigpagina; het afhaalblok
    komt van de template-order, met de eerste haalbare afhaaldag als datum in
    plaats van de datum van de oorspronkelijke bestelling. Geen eerste datum
    betekent geen datumregel, nooit een lege of verzonnen datum. Muteert niets.
    """
    template = schedule.template
    shop_domain = schedule.tenant.get_shop_domain() if schedule.tenant else ""
    # Datum en ritme in de mailtaal (78T008); NL gelijk aan `format_date_nl` en `|lower`.
    eerste_tekst = datum_voluit(eerste_datum) if eerste_datum else ""
    return {
        **_fulfilment_blok_context(template, eerste_tekst),
        "eerste_datum_tekst": eerste_tekst,
        "kaart_ritme_zin": ritme_zin(overview),
        "pickup_location_name": overview.pickup_location_name,
        **recurring_kaart_context(overview, shop_domain),
    }


def recurring_kaart_context(overview: Any, shop_domain: str) -> dict[str, Any]:
    """De kaart "Je vaste bestelling": regels met foto, ritme, periode en totaal.

    Waarheids-contract: alles uit ``overview`` (``mandate_overview``), dezelfde bron als
    de bevestigpagina; de foto komt van het product (terugval op het hoofdproduct bij een
    variant), als absolute URL op het shop-domein, leeg zonder foto. Muteert niets.
    """
    from ._helpers import _format_price

    # Bedragen in de notatie van de mailtaal (78T005); NL gelijk aan `format_amount`.
    return {
        "kaart_regels": [
            {
                "quantity": line.quantity,
                "product_name": line.product_name,
                "bedrag": _format_price(line.amount) if line.amount is not None else "",
                "product_image_url": _kaart_foto(line.product, shop_domain),
            }
            for line in overview.lines
        ],
        "kaart_ritme_label": overview.ritme_label,
        # De koppen van de kaart in de mailtaal (78T005); `kaart_ritme_label` blijft NL
        # zolang de zinnen van de mails hem nog lezen.
        "kaart_ritme_kop": ritme_kop(overview),
        "kaart_period_label": periode_kop(overview),
        "kaart_totaal": _format_price(overview.total),
        "prijs_bekend": bool(overview.lines)
        and all(line.amount is not None for line in overview.lines),
    }


def _kaart_foto(product: Any, shop_domain: str) -> str:
    from ._helpers import _get_product_image_url

    if product is None:
        return ""
    url = _get_product_image_url(product, shop_domain)
    if not url and getattr(product, "parent", None) is not None:
        url = _get_product_image_url(product.parent, shop_domain)
    return url


@_in_mailtaal
def build_recurring_schedule_created_context(schedule: OrderSchedule) -> dict[str, Any]:
    """Bouw de bevestigingsmail voor een vaste bestelling zonder incasso (mailtaal, 78T008)."""
    from recurring_orders.services.explain import build_recurring_explain
    from recurring_orders.services.mandate_overview import (
        build_schedule_overview,
        first_confirmable_run_date,
    )

    tenant = schedule.tenant
    customer = schedule.customer
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit) if tenant else _get_base_context()
    overview = build_schedule_overview(schedule, customer)
    eerste_datum = first_confirmable_run_date(schedule)
    explain = build_recurring_explain(overview, eerste_datum=eerste_datum)
    shop_domain = tenant.get_shop_domain() if tenant else ""
    full_name = customer.name if customer else ""
    # Kost de afspraak niets (100% korting, afhalen, bedrag nul), dan "Niets te betalen"
    # in plaats van een factuurbelofte (besluit van de productowner 14 nov 2026, 3a).
    from accounts.utils import account_for_customer
    from recurring_orders.services.self_start import nulpad_voor_afspraak

    niets_te_betalen = customer is not None and nulpad_voor_afspraak(
        account_for_customer(customer), schedule, bedrag=overview.total
    )

    context.update(build_footer_context(customer, tenant, afmeld_soort=None))
    context.update(_recurring_card_context(schedule, overview, eerste_datum))
    context.update(
        {
            "subject": gettext("Je vaste bestelling is aangemaakt"),
            "preheader": gettext("Dit staat er voortaan voor je klaar"),
            "factuurritme": (
                "" if niets_te_betalen else factuurritme_taal(customer, incasso=False)
            ),
            "niets_te_betalen": niets_te_betalen,
            "voornaam": full_name.split()[0] if full_name else "",
            "explain": explain,
            "herhalingen_url": (_herhalingen_url(shop_domain)),
        }
    )
    return context


@_in_mailtaal
def build_auto_recurring_paused_context(
    schedule: OrderSchedule, resume_date: date, *, overgeslagen: date | None = None
) -> dict[str, Any]:
    """Bouw template-context voor de pauze-bevestigingsmail (klant).

    Order-loos (de pauze hangt aan de schedule, niet aan een order): gebruikt
    `_build_brand_context` voor de tenant-branding. `resume_date` is de eerste
    afhaal na de pauze (door de pauze-service berekend en meegegeven), als hele
    NL-zin-datum met weekdag en jaar getoond.

    `is_bezorging` bepaalt of de mail over afhalen of over bezorgen spreekt; een
    bezorgklant die leest dat zijn "afhaal" opschuift begrijpt niet waar het over
    gaat.

    Teksten en datums in de mailtaal (78T012); NL ongewijzigd.
    """
    from recurring_orders.services.levering_preview import dag_datum_taal

    tenant = schedule.tenant
    brandkit = BrandKit.load(tenant)

    if tenant:
        context = _build_brand_context(tenant, brandkit)
    else:
        context = _get_base_context()

    full_name = schedule.customer.name if schedule.customer else ""
    voornaam = full_name.split()[0] if full_name else ""

    shop_domain = tenant.get_shop_domain() if tenant else ""
    manage_url = _herhalingen_url(shop_domain)

    resume_date_display = datum_voluit(resume_date)

    frequency_label = _FREQUENCY_LABELS.get(schedule.frequency)
    frequency_label = gettext(frequency_label) if frequency_label else schedule.frequency
    bezorging = _is_bezorging(schedule)

    context.update(
        {
            "subject": gettext("Je vaste bestelling is gepauzeerd"),
            "preheader": gettext("Je volgende levering is weer op %(datum)s")
            % {"datum": resume_date_display},
            "customer_name": full_name,
            "voornaam": voornaam,
            "is_bezorging": bezorging,
            "resume_date_display": resume_date_display,
            "frequency_label": frequency_label,
            "manage_url": manage_url,
        }
    )
    if overgeslagen is not None:
        # Sla over: de mail noemt de levering die vervalt (beslissing 3, 29 sep 2026).
        context["overgeslagen_display"] = dag_datum_taal(overgeslagen)
        context["subject"] = gettext("Je levering van %(dag)s is overgeslagen") % {
            "dag": context["overgeslagen_display"]
        }
    return context


@_in_mailtaal
def build_recurring_extra_added_context(extra: ScheduleExtraLine) -> dict[str, Any]:
    """Bouw de bevestiging bij een eenmalig toegevoegd product (tekstvariant "alleen wat verandert").

    Waarheids-contract: de regels, het ritme, het afhaalpunt en de bedragen komen
    uit dezelfde bron als de kaart in Mijn herhalingen (`build_schedule_overview`
    plus `amount_for_line` voor de extra zelf), nooit uit losse strings. De
    afhaaldag is de run waar de extra aan hangt (`extra_gaat_mee_met`). Muteert niets.
    Teksten en datum in de mailtaal (78T010); NL ongewijzigd.
    """
    from notifications.email_queue.render_language import huidige_presentatietaal
    from recurring_orders.services.extra_lines import extra_gaat_mee_met
    from recurring_orders.services.mandate_overview import amount_for_line, build_schedule_overview

    from ._helpers import _format_price

    schedule = extra.schedule
    tenant = schedule.tenant
    customer = schedule.customer
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit) if tenant else _get_base_context()

    overview = build_schedule_overview(schedule, customer)
    bedrag_extra = amount_for_line(extra, customer)
    afhaaldatum = extra_gaat_mee_met(schedule)

    full_name = customer.name if customer else ""
    voornaam = full_name.split()[0] if full_name else ""
    shop_domain = tenant.get_shop_domain() if tenant else ""
    manage_url = _herhalingen_url(shop_domain)

    afhaaldag_display = datum_voluit(afhaaldatum)

    context.update(_recurring_card_context(schedule, overview, afhaaldatum))
    context.update(
        {
            "subject": gettext("Je vaste bestelling: één keer iets extra's"),
            "preheader": gettext("%(aantal)sx %(product)s gaat mee op %(dag)s")
            % {"aantal": extra.quantity, "product": extra.product.name, "dag": afhaaldag_display},
            "customer_name": full_name,
            "voornaam": voornaam,
            "afhaaldag_display": afhaaldag_display,
            "extra_quantity": extra.quantity,
            "extra_product_name": extra.product.name,
            "extra_bedrag": _format_price(bedrag_extra) if bedrag_extra is not None else "",
            "extra_prijs_bekend": bedrag_extra is not None,
            # Na de dubbele punt: NL houdt het label ("Elke zondag"), andere talen beginnen
            # klein ("every Sunday", "chaque dimanche").
            "extra_ritme": (
                overview.ritme_label if huidige_presentatietaal() == "nl" else ritme_zin(overview)
            ),
            "manage_url": manage_url,
        }
    )
    return context


# De msgid staat hier; de verval- en verschuifmail vertalen hem in de mailtaal (78T002, 78T003).
DEFAULT_CLOSURE_MESSAGE = gettext_noop("We zijn die dag gesloten.")


@_in_mailtaal
def build_recurring_closure_shifted_context(
    schedule: OrderSchedule,
    closed_date: date,
    new_date: date,
    closure_message: str | None,
) -> dict[str, Any]:
    """Bouw template-context voor de klantmail bij een verschuiving door een sluiting.

    Eigen copy, niet die van de pauze-mail: bij een sluiting heeft de klant niets
    gepauzeerd, de bakkerij was dicht. Die twee door elkaar halen levert een
    verwarrende mail op.

    `closure_message` is de tekst die de bakker zelf in het sluitingsbericht
    typte, en is alleen gevuld als dat bericht ook voor klanten zichtbaar is
    (`announcements.services.customer_visible_closure_message_for`). Is hij None,
    dan draagt de mail de neutrale standaardzin. De tekst wordt in het template
    met `linebreaks` gerenderd en dus geescaped: het is vrije invoer.
    """
    from django.utils.translation import override as translation_override

    from notifications.email_queue.render_language import huidige_presentatietaal

    tenant = schedule.tenant
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit) if tenant else _get_base_context()

    full_name = schedule.customer.name if schedule.customer else ""
    voornaam = full_name.split()[0] if full_name else ""

    shop_domain = tenant.get_shop_domain() if tenant else ""
    manage_url = _herhalingen_url(shop_domain)

    # Datums in de mailtaal (78T003); buiten een mailrender NL.
    with translation_override(huidige_presentatietaal()):
        closed_date_display = taaldatum(closed_date, "l j F Y")  # DE met komma en punt (76T018)
        new_date_display = taaldatum(new_date, "l j F Y")

    bezorging = _is_bezorging(schedule)

    context.update(
        {
            "subject": gettext("Je vaste bestelling schuift op"),
            "preheader": (
                gettext("Je volgende bezorging is op %(datum)s")
                if bezorging
                else gettext("Je volgende afhaal is op %(datum)s")
            )
            % {"datum": new_date_display},
            "customer_name": full_name,
            "voornaam": voornaam,
            "is_bezorging": bezorging,
            "closed_date_display": closed_date_display,
            "new_date_display": new_date_display,
            "closure_message": closure_message or gettext(DEFAULT_CLOSURE_MESSAGE),
            "manage_url": manage_url,
        }
    )
    return context


@_in_mailtaal
def build_recurring_mandate_request_context(
    mandate: DirectDebitMandate,
    confirm_url: str,
) -> dict[str, Any]:
    """Bouw de context voor de mail "Bevestig je vaste bestelling".

    Eigen copy, niet die van de ingeplande-order-mail: hier is er nog niets
    ingepland. De klant leest wat er elke keer klaarstaat, wat dat kost en dat
    de eerste betaling meteen de machtiging is.

    Het bedrag komt uit ``recurring_orders.services.mandate_overview``, dezelfde
    bron als de bevestigpagina: wat de klant leest is wat hij bevestigt. Teksten in de
    mailtaal (78T008); de bevestigpagina en het bewijs houden hun eigen labels.
    """
    from recurring_orders.services.mandate_overview import (
        build_mandate_overview,
        first_confirmable_run_date,
        format_amount,
    )

    tenant = mandate.tenant
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit) if tenant else _get_base_context()

    customer = mandate.customer
    full_name = customer.name if customer else ""
    voornaam = full_name.split()[0] if full_name else ""

    overview = build_mandate_overview(mandate)
    schedule = mandate.schedule

    context.update(build_footer_context(customer, tenant, afmeld_soort=None))
    if schedule is not None:
        context.update(
            _recurring_card_context(schedule, overview, first_confirmable_run_date(schedule))
        )
    context.update(
        {
            "subject": gettext("Bevestig je vaste bestelling bij %(bakkerij)s")
            % {"bakkerij": context.get("bakkerij_naam", "")},
            "factuurritme": factuurritme_taal(customer, incasso=True),
            "preheader": gettext("Nog een keer bevestigen, daarna staat het brood elke keer klaar"),
            "customer_name": full_name,
            "voornaam": voornaam,
            "period_label": overview.period_label,
            "period_total": format_amount(overview.total),
            "ritme_label": overview.ritme_label,
            "ritme_label_lower": overview.ritme_label.lower(),
            "pickup_location_name": overview.pickup_location_name,
            "confirm_url": confirm_url,
        }
    )
    return context


@_in_mailtaal
def build_recurring_order_cancelled_by_closure_context(
    schedule: OrderSchedule,
    cancelled_date: date,
    next_date: date | None,
    closure_message: str | None,
) -> dict[str, Any]:
    """Bouw de context voor "je vaste bestelling van {datum} vervalt".

    Eigen copy, niet die van de verschuif-mail: daar schuift een bestelling op,
    hier vervalt er een die al aangekondigd was. ``closure_message`` is alleen
    gevuld als het sluitingsbericht ook voor klantogen bedoeld is
    (``announcements.services.customer_visible_closure_message_for``); anders
    draagt de mail de neutrale standaardzin. De tekst wordt met ``linebreaks``
    gerenderd en dus geescaped: het is vrije invoer.
    """
    from django.utils.translation import override as translation_override

    from notifications.email_queue.render_language import huidige_presentatietaal

    tenant = schedule.tenant
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit) if tenant else _get_base_context()

    full_name = schedule.customer.name if schedule.customer else ""
    voornaam = full_name.split()[0] if full_name else ""
    shop_domain = tenant.get_shop_domain() if tenant else ""
    manage_url = _herhalingen_url(shop_domain)

    # Datums en zinnen in de mailtaal (78T002); buiten een mailrender NL.
    with translation_override(huidige_presentatietaal()):
        cancelled_display = taaldatum(cancelled_date, "l j F Y")
        next_display = taaldatum(next_date, "l j F Y") if next_date else ""

    context.update(build_footer_context(schedule.customer, tenant, afmeld_soort=None))
    context.update(
        {
            "subject": gettext("Je vaste bestelling vervalt een keer"),
            "preheader": gettext("%(datum)s zijn we gesloten") % {"datum": cancelled_display},
            "customer_name": full_name,
            "voornaam": voornaam,
            "cancelled_date_display": cancelled_display,
            "next_date_display": next_display,
            "closure_message": closure_message or gettext(DEFAULT_CLOSURE_MESSAGE),
            "manage_url": manage_url,
        }
    )
    return context


def _absolute_static(pad: str, shop_domain: str) -> str:
    """Statisch bestand als volledige URL, want een mail kent geen site-root.

    Zelfde patroon als het logo in `_brand.py`: zonder shop-domein geen halve
    URL teruggeven maar een lege string, zodat de template het beeld weglaat in
    plaats van een gebroken plaatje te tonen.
    """
    from django.templatetags.static import static

    url = static(pad)
    if url.startswith("http"):
        return url
    if not shop_domain:
        return ""
    return f"{host_url(shop_domain)}{url}"


@_in_mailtaal
def build_recurring_mandate_confirmed_context(
    mandate: DirectDebitMandate,
    password_url: str = "",
) -> dict[str, Any]:
    """Bouw de context voor de mail "Je vaste bestelling is bevestigd".

    Toont wat er nu loopt en wanneer de eerste keer is. Heeft de klant net een
    nieuw account gekregen, dan draagt de mail ook de wachtwoord-link; dat is de
    enige manier waarop hij ooit kan inloggen (het account heeft bewust geen
    bruikbaar wachtwoord). Kern van de mail in de mailtaal (78T014); NL ongewijzigd.
    """
    from recurring_orders.services.mandate_overview import (
        build_mandate_overview,
        first_confirmable_run_date,
    )

    from ._helpers import _format_price

    tenant = mandate.tenant
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit) if tenant else _get_base_context()

    customer = mandate.customer
    full_name = customer.name if customer else ""
    voornaam = full_name.split()[0] if full_name else ""

    overview = build_mandate_overview(mandate)
    snapshot = mandate.confirmation_snapshot or {}
    eerste = snapshot.get("eerste_afhaaldag") or ""
    if not eerste and mandate.schedule is not None:
        run_date = first_confirmable_run_date(mandate.schedule)
        eerste = datum_voluit(run_date) if run_date is not None else ""
    elif eerste:
        from datetime import date as _date

        try:
            eerste = datum_voluit(_date.fromisoformat(str(eerste)))
        except ValueError:
            eerste = str(eerste)

    shop_domain = tenant.get_shop_domain() if tenant else ""

    context.update(build_footer_context(customer, tenant, afmeld_soort=None))
    # Deze mail bouwt zijn eigen context en loopt niet langs `_recurring_card_context`;
    # zonder deze regel mist hij de fulfilment-vorm en zet hij een lege sterke tekst
    # neer waar het afhaalpunt hoort.
    context.update(
        _fulfilment_blok_context(
            mandate.schedule.template if mandate.schedule is not None else None, eerste
        )
    )
    context.update(
        {
            "subject": gettext("Je vaste bestelling is bevestigd"),
            "preheader": gettext("Je hoeft verder niets te doen"),
            "customer_name": full_name,
            "voornaam": voornaam,
            "ritme_label": ritme_kop(overview),
            "pickup_location_name": overview.pickup_location_name,
            "period_label": periode_kop(overview),
            "period_total": _format_price(overview.total),
            "eerste_afhaaldag": eerste,
            "password_url": password_url,
            "herhalingen_url": (_herhalingen_url(shop_domain)),
            "beeld_kaart_url": _absolute_static("img/email/herhaling-kaart.jpg", shop_domain),
            "beeld_wijzigen_url": _absolute_static("img/email/herhaling-wijzigen.jpg", shop_domain),
        }
    )
    return context


@_in_mailtaal
def build_recurring_mandate_ended_context(
    mandate: DirectDebitMandate,
    *,
    vervallen: bool,
) -> dict[str, Any]:
    """Bouw de context voor "aanvraag ingetrokken" en "aanvraag vervallen".

    Eén bouwer voor twee mails: het verschil zit in de aanleiding (de klant deed
    het zelf, of de termijn liep af), niet in wat de klant verder moet weten. In
    beide gevallen geldt hetzelfde: er is niets afgeschreven, en een nieuwe
    aanvraag kan altijd.

    Bewust geen bevestiglink in deze mails: die aanvraag bestaat niet meer.
    """
    tenant = mandate.tenant
    brandkit = BrandKit.load(tenant)
    context = _build_brand_context(tenant, brandkit) if tenant else _get_base_context()

    customer = mandate.customer
    full_name = customer.name if customer else ""
    voornaam = full_name.split()[0] if full_name else ""
    shop_domain = tenant.get_shop_domain() if tenant else ""

    context.update(build_footer_context(customer, tenant, afmeld_soort=None))
    context.update(
        {
            # Onderwerp en preheader in de mailtaal (78T001).
            "subject": (
                gettext("Je aanvraag voor een vaste bestelling is vervallen")
                if vervallen
                else gettext("Je aanvraag voor een vaste bestelling is ingetrokken")
            ),
            "preheader": gettext("Er is niets afgeschreven"),
            "customer_name": full_name,
            "voornaam": voornaam,
            "bestellen_url": f"{host_url(shop_domain)}/" if shop_domain else "",
        }
    )
    return context


def _markeer_eenmalige_regels(order: Order, order_lines: list[dict[str, Any]]) -> None:
    """Zet `is_eenmalig` op de regels die uit een eenmalige extra kwamen.

    Waarheids-contract: de bron is `ScheduleExtraLine.consumed_order`, niet een
    gok op de volgorde. Per verbruikte extra wordt de laatste passende regel
    (zelfde product en aantal) gemarkeerd, want de generator zet de extra's
    achter de vaste regels. Vindt hij er geen, dan blijft er niets gemarkeerd:
    liever geen woord dan een verkeerd woord. Muteert alleen de dicts.
    """
    from recurring_orders.models import ScheduleExtraLine

    extras = list(
        ScheduleExtraLine.objects.for_tenant(order.tenant)
        .filter(consumed_order=order)
        .select_related("product")
    )
    if not extras:
        return
    for extra in extras:
        for regel in reversed(order_lines):
            if regel.get("is_eenmalig"):
                continue
            if regel["quantity"] == extra.quantity and regel["product_name"] == extra.product.name:
                regel["is_eenmalig"] = True
                break


def build_tenant_vacation_skip_notice_context(
    tenant: Tenant, skips: list[dict[str, Any]]
) -> dict[str, Any]:
    """Bouw template-context voor de gebundelde sluiting-skip-notificatie.

    Gebundelde mail naar tenant.notification_email die meldt welke herhaal-orders
    de cron heeft overgeslagen omdat hun afhaaldatum op een sluiting viel, en op
    welke datum die afspraken nu staan.

    Args:
        skips: lijst van ``{"customer": naam, "date": ISO-datum, "reason": tekst,
            "new_date": ISO-datum of None}``. ``new_date`` is None als het
            doorschuiven niet lukte; het template meldt dat apart, zodat een
            vastzitter zichtbaar blijft in plaats van stil weg te vallen.
    """
    count = len(skips)
    return {
        "subject": f"Herhaal-orders verzet wegens sluiting ({count})",
        "preheader": f"{count} herhaal-orders verzet naar een dag na de sluiting",
        "tenant_name": tenant.name,
        "skipped_count": count,
        "skips": skips,
    }
