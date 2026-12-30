"""Lage-niveau helpers voor email-contexten: format, tint, contact-rows, lines."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date, datetime
from decimal import Decimal
from functools import wraps
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from django.utils.translation import gettext
from django.utils.translation import override as translation_override

from branding.models import BrandKit
from core.models import Tenant
from core.services.host_urls import host_url

if TYPE_CHECKING:
    from orders.models import Order, OrderLine, PickupLocation
    from products.models import Product


def _in_mailtaal[**P, T](functie: Callable[P, T]) -> Callable[P, T]:
    """Draai `functie` in de presentatietaal van de mail (73T002), zodat `gettext` erin klopt.

    Zelfde regel als `{% mailtaal %}`: buiten een mailrender met vastgelegde taal NL, nooit de
    actieve taal van een request of medewerker.
    """

    @wraps(functie)
    def binnen(*args: P.args, **kwargs: P.kwargs) -> T:
        from notifications.email_queue.render_language import huidige_presentatietaal

        with translation_override(huidige_presentatietaal()):
            return functie(*args, **kwargs)

    return binnen


#: Korte datum per presentatietaal (73T003): NL "15-05-2026", DE "15.05.2026".
_KORTE_DATUM = {"nl": "%d-%m-%Y", "en": "%d/%m/%Y", "de": "%d.%m.%Y", "fr": "%d/%m/%Y"}


def _format_date(value: date | datetime | str | None, fmt: str | None = None) -> str:
    """Korte datum in de presentatietaal van de mail; leeg voor None.

    Zonder `fmt` de notatie van de presentatietaal (buiten een mailrender NL).
    """
    if value is None:
        return ""
    if isinstance(value, date | datetime):
        if fmt is None:
            from notifications.email_queue.render_language import huidige_presentatietaal

            fmt = _KORTE_DATUM.get(huidige_presentatietaal(), _KORTE_DATUM["nl"])
        return value.strftime(fmt)
    return str(value)


def _format_price(value: Decimal | float | None) -> str:
    """Bedrag met twee decimalen in de presentatietaal: '12,50', in het Engels '12.50'.

    Alleen weergave (COMMIT_82): het bedrag zelf en de afronding veranderen nooit. Buiten
    een mailrender met vastgelegde taal is het altijd de NL-notatie.
    """
    if value is None:
        return ""
    from notifications.email_queue.render_language import huidige_presentatietaal

    tekst = f"{value:.2f}"
    return tekst if huidige_presentatietaal() == "en" else tekst.replace(".", ",")


def _get_vat_rate_display(order: Order) -> str:
    """Return VAT rate display string (e.g. '9%') from first order line with tax_rate."""
    for line in order.lines.all():
        if line.tax_rate:
            pct = line.tax_rate * 100
            if pct == int(pct):
                return f"{int(pct)}%"
            return f"{pct:.1f}%".replace(".", ",")
    return ""


def tint_color(hex_color: str, opacity: float) -> str:
    """Mix *hex_color* with white at the given opacity (0-1).

    Returns a 7-char hex string (e.g. ``"#fde8e8"``).
    """
    hex_color = hex_color.lstrip("#")
    if len(hex_color) == 3:
        hex_color = "".join(c * 2 for c in hex_color)
    r = int(hex_color[0:2], 16)
    g = int(hex_color[2:4], 16)
    b = int(hex_color[4:6], 16)
    r = round(r * opacity + 255 * (1 - opacity))
    g = round(g * opacity + 255 * (1 - opacity))
    b = round(b * opacity + 255 * (1 - opacity))
    return f"#{min(r, 255):02x}{min(g, 255):02x}{min(b, 255):02x}"


@_in_mailtaal
def _build_contact_rows(
    tenant: Tenant,
    brandkit: BrandKit,
) -> list[dict[str, str]]:
    """Build contact rows for the email contact block.

    Logic:
    - No WhatsApp, has phone    → "Bel" row
    - WhatsApp == phone         → "Bel / WhatsApp" row (link to wa.me)
    - WhatsApp != phone         → "Bel" row + "WhatsApp" row
    - No phone, has WhatsApp    → "WhatsApp" row
    - Has email                 → "E-mail" row (always last)
    """
    rows: list[dict[str, str]] = []

    phone = tenant.company_phone or ""
    phone_clean = re.sub(r"[^+\d]", "", phone)
    wa = brandkit.whatsapp_number or ""
    wa_clean = re.sub(r"[^+\d]", "", wa)
    email = tenant.notification_email or ""

    has_phone = bool(phone.strip())
    has_wa = bool(wa.strip())

    if has_phone and has_wa and phone_clean == wa_clean:
        # Same number: combined row
        rows.append(
            {
                "label": gettext("Bel / WhatsApp"),
                "value": phone,
                "href": f"https://wa.me/{wa_clean}",
            }
        )
    else:
        if has_phone:
            rows.append(
                {
                    "label": gettext("Bel"),
                    "value": phone,
                    "href": f"tel:{phone}",
                }
            )
        if has_wa:
            rows.append(
                {
                    "label": "WhatsApp",
                    "value": wa,
                    "href": f"https://wa.me/{wa_clean}",
                }
            )

    if email.strip():
        rows.append(
            {
                "label": gettext("E-mail"),
                "value": email,
                "href": f"mailto:{email}",
            }
        )

    return rows


def build_google_fonts_url(brandkit: BrandKit) -> str:
    """Return a Google Fonts ``@import`` URL for the heading font, or ``""``."""
    heading = (brandkit.font_family_heading or "").strip()
    if not heading:
        return ""
    # Extract the first font name from the CSS font-family stack
    first_font = heading.split(",")[0].strip().strip("'\"")
    # Skip generic / system fonts
    generic = {
        "Georgia",
        "Times New Roman",
        "serif",
        "sans-serif",
        "monospace",
        "cursive",
        "fantasy",
        "system-ui",
    }
    if first_font in generic:
        return ""
    family = quote(first_font)
    return f"https://fonts.googleapis.com/css2?family={family}:wght@400;700&display=swap"


def get_random_faq_tip(tenant: Tenant, order_pk: int) -> dict[str, Any] | None:
    """Vaste "willekeurige" FAQ-tip per order, of ``None`` zonder actieve FAQ.

    Vraag en antwoord in de presentatietaal van de mail als de bakkerij een geldige
    vertaling heeft (77T006, gedeelde leeskern); anders de actuele NL-tekst met
    `question_nl`/`answer_nl` voor `lang="nl"`. Buiten een mailrender NL, zonder extra
    query. Het item wordt alleen gelezen.
    """
    from notifications.email_queue.render_language import huidige_presentatietaal
    from shop.models import FaqItem
    from shop.services.translated_content import faq_teksten

    faqs = list(
        FaqItem.objects.filter(tenant=tenant, is_active=True)
        .order_by("sort_order", "pk")
        .only("pk", "question", "answer")
    )
    if not faqs:
        return None
    item = faqs[order_pk % len(faqs)]
    teksten = faq_teksten(tenant=tenant, language=huidige_presentatietaal(), items=[item])
    vraag, antwoord = teksten[(item.pk, "question")], teksten[(item.pk, "answer")]
    return {
        "question": vraag.text,
        "answer": antwoord.text,
        "question_nl": vraag.fallback,
        "answer_nl": antwoord.fallback,
    }


def _get_product_image_url(product: Product, domain: str) -> str:
    """Build absolute URL for product image, empty string if no image."""
    if not product.image:
        return ""
    image_url: str = product.image.url
    if image_url.startswith("/") and domain:
        return f"{host_url(domain)}{image_url}"
    return image_url


def _line_display_prices(line: OrderLine, prices_include_vat: bool) -> tuple[Decimal, Decimal]:
    """Geef ``(stukprijs, regeltotaal)`` van een orderregel in de btw-stand van de order.

    Contract: stukprijs en regeltotaal staan altijd in dezelfde stand, zodat
    stukprijs x aantal het regeltotaal geeft (op de centafronding van het
    snapshot na).

    - Incl-stand (consument): regeltotaal = ``line_total_incl_vat``, het bedrag
      dat de klant betaalt en dat optelt tot het ordertotaal. Stukprijs = de
      incl-snapshot ``unit_price_incl_vat`` (met de bestaande fallback voor oude
      regels). Die snapshot is alleen de basisprijs (ADR-0006 regel 2); heeft de
      regel opties of een teksttoeslag, dan zitten die wel in het regeltotaal en
      is de stukprijs het regeltotaal gedeeld door het aantal (patroon van de
      pakbonview en het klantoverzicht).
    - Excl-stand (zakelijk): stukprijs = ``unit_price`` en regeltotaal =
      ``total_price``, beide excl btw, gelijk aan de factuurregel. De regels
      tellen op tot het subtotaal in het totaalblok.
    """
    from pricing.utils import quantize_for_display

    if not prices_include_vat:
        return quantize_for_display(line.unit_price or Decimal("0")), line.line_total_excl_vat
    line_total = line.line_total_incl_vat
    has_surcharge = bool(line.selected_options) or bool(line.custom_text_fee)
    if has_surcharge and line.quantity:
        return quantize_for_display(line_total / line.quantity), line_total
    return line.unit_price_incl_vat, line_total


def _build_order_lines(order: Order, domain: str = "") -> list[dict[str, Any]]:
    """Build order line dicts with product info, Dutch price formatting.

    Prijzen per regel via ``_line_display_prices`` in de btw-stand van de order
    (``lines_include_vat``, dezelfde helper als order en factuur).
    """
    from orders.services.vat_mode import lines_include_vat

    order_lines = list(order.lines.select_related("product", "product__parent").all())
    prices_include_vat = lines_include_vat(order, order_lines)
    lines = []
    for line in order_lines:
        product = line.product
        unit_price, line_total = _line_display_prices(line, prices_include_vat)
        image_url = _get_product_image_url(product, domain) if product else ""
        # Variant zonder eigen foto: foto van het hoofdproduct (zelfde terugval
        # als _build_product_lines), anders een leeg vlak in de mail.
        if not image_url and product and product.parent:
            image_url = _get_product_image_url(product.parent, domain)
        lines.append(
            {
                "line_id": line.pk,
                "product_name": product.name if product else (line.line_description or ""),
                "product_image_url": image_url,
                # variant_name staat op het al-geladen product (geen extra join);
                # leeg voor hoofdproducten.
                "variant_name": product.variant_name if product else "",
                "quantity": line.quantity,
                "unit_price": _format_price(unit_price),
                "line_total": _format_price(line_total),
                "custom_text": line.custom_text or "",
            }
        )
    return lines


def _build_product_lines(
    order: Order, domain: str = "", *, zonder_verzendkosten: bool = False
) -> list[dict[str, object]]:
    """Build product line dicts (name + quantity, no prices).

    Variant in de naam ("Brood (Groot)") en foto-terugval op het hoofdproduct
    (variant heeft geen eigen foto), zodat de simpele mailkaart toont welke
    variant het is. ``zonder_verzendkosten``: zonder de verzendkostenregel
    (de verzendmails tonen wat er in de doos zit).
    """
    lines = []
    regels = order.lines.select_related("product", "product__parent").all()
    if zonder_verzendkosten:
        regels = regels.exclude(product__is_shipping_fee=True)
    for line in regels:
        product = line.product
        if product:
            product_name = product.name
            if product.variant_name:
                product_name = f"{product_name} ({product.variant_name})"
            image_url = _get_product_image_url(product, domain)
            if not image_url and product.parent:
                image_url = _get_product_image_url(product.parent, domain)
        else:
            product_name = line.line_description or ""
            image_url = ""
        lines.append(
            {
                "product_name": product_name,
                "product_image_url": image_url,
                "quantity": line.quantity,
            }
        )
    return lines


@_in_mailtaal
def _get_payment_display(order: Order) -> dict[str, str | bool]:
    """Build payment display dict for price breakdown.

    Returns e.g. {"label": "Betaling", "value": "Voldaan via iDEAL", "paid": True}
    or {"label": "Betaling", "value": "Te voldoen bij afhaal", "paid": False}.
    """
    pm = (order.payment_method or "").strip()
    betaling = gettext("Betaling")
    # Achteraf betaald via de betaallink: dezelfde bron als backoffice en pakbon (M3).
    via_link = pm in ("not_paid", "") and order.betaald_via_betaalverzoek
    if via_link or (pm == "mollie" and order.status not in ("pending_payment", "failed")):
        method_label = gettext("online betaling")
        paid_payment = order.payments.filter(status="paid").order_by("-paid_at").first()
        if not paid_payment:
            # Mollie-order zonder betaalde payment: een openstaand betaalverzoek
            # (status pending). Niet "Voldaan" tonen zolang het geld niet binnen is.
            return {"label": betaling, "value": gettext("Nog te voldoen"), "paid": False}
        if paid_payment.method:
            mollie_method_labels = {
                "ideal": "iDEAL",
                "bancontact": "Bancontact",
                "creditcard": gettext("creditcard"),
                "applepay": "Apple Pay",
                "googlepay": "Google Pay",
                "paypal": "PayPal",
                "sofort": "SOFORT",
                "eps": "EPS",
                "giropay": "Giropay",
                "belfius": "Belfius",
                "kbc": "KBC",
            }
            method_label = mollie_method_labels.get(paid_payment.method, paid_payment.method)
        return {
            "label": betaling,
            "value": gettext("Voldaan via %(methode)s") % {"methode": method_label},
            "paid": True,
        }
    if pm == "cod":
        return {"label": betaling, "value": gettext("Te voldoen bij afhaal"), "paid": False}
    if pm == "on_account":
        return {"label": betaling, "value": gettext("Op rekening"), "paid": False}
    if pm == "not_paid" or order.status in ("pending_payment", "failed"):
        return {"label": betaling, "value": gettext("Nog te voldoen"), "paid": False}
    return {}


@_in_mailtaal
def _get_pickup_context(order: Order) -> dict[str, Any]:
    """Build pickup-related context from order.

    ``pickup_time_window`` is het gekozen tijdsblok als hele zin in de mailtaal
    ("Tussen 10:00 en 11:00", 73T003) of "" als de order geen vast tijdsblok heeft.
    Is het blok na plaatsing verwijderd, dan alleen de starttijd ("Vanaf 10:00"). De
    `_pickup_block.html`-template is gedeeld door alle pickup-mails (bevestiging,
    op-rekening, klaar-voor-afhaal, datum-gewijzigd), dus deze ene plek dekt beide
    mail-routes (notifications + accounts).
    """
    # Kill switch (COMMIT_10): feature uit -> geen tijdsblok in de mail, ook niet
    # voor een order die historisch nog een pickup_time_start heeft.
    pickup_time_window = _tijdblok_zin(order) if order.tenant.time_slots_enabled else ""

    pickup_loc = order.pickup_location
    opening_hours, opening_hours_nl = (
        _openingstijden_in_mailtaal(order.tenant, pickup_loc) if pickup_loc else ("", False)
    )
    extra_dag = _extra_dag_tijden(order)
    if extra_dag:
        # Extra open dag: de weektekst klopt die dag niet (docs/features/extra-openingsdag.md).
        opening_hours, opening_hours_nl = extra_dag, False
    return {
        "pickup_date": _format_date(order.pickup_date),
        "pickup_location": pickup_loc.name if pickup_loc else "",
        "pickup_address": pickup_loc.address if pickup_loc else "",
        "opening_hours": opening_hours,
        "opening_hours_nl": opening_hours_nl,
        "pickup_time_window": pickup_time_window,
    }


def _openingstijden_in_mailtaal(tenant: Tenant, location: PickupLocation) -> tuple[str, bool]:
    """Openingstijden in de presentatietaal van de mail en of het NL-terugval is (73T006).

    Een rooster geeft de dagafkortingen in de mailtaal. Vrije tekst komt uit de vertalingen
    van de bakkerij (gedeelde leeskern); verouderd of ontbrekend geeft de actuele NL-tekst
    met `True` voor `lang="nl"`. NL zonder extra query; de locatie wordt alleen gelezen.
    """
    from notifications.email_queue.render_language import huidige_presentatietaal
    from shop.services.translated_content import openingstijden

    if location.opening_schedule:
        return location.formatted_opening_hours, False
    teksten = openingstijden(
        tenant=tenant, language=huidige_presentatietaal(), locations=[location]
    )
    tekst = teksten[(location.pk, "opening_hours")]
    return tekst.text, tekst.fallback


def _tijdblok_zin(order: Order) -> str:
    """Het tijdsblok als hele zin in de actieve taal, of "" zonder tijdslot."""
    from orders.services.slot_display import build_slot_lookup, format_pickup_time_window

    # "|" scheidt start en eind; zonder eind (blok na plaatsing verwijderd) alleen de start.
    blok = format_pickup_time_window(order, build_slot_lookup(order.tenant), sep="|")
    if not blok:
        return ""
    start, _, eind = blok.partition("|")
    if not eind:
        return gettext("Vanaf %(start)s") % {"start": start}
    return gettext("Tussen %(start)s en %(eind)s") % {"start": start, "eind": eind}


def _extra_dag_tijden(order: Order) -> str:
    """Tijden van een extra open dag ("Wo 23 dec 08:00-13:00", in de mailtaal), anders "".

    Een order die net in het geheugen is gemaakt kan de datum nog als tekst dragen.
    """
    pickup_loc, pickup_date = order.pickup_location, order.pickup_date
    if isinstance(pickup_date, str):
        try:
            pickup_date = date.fromisoformat(pickup_date)
        except ValueError:
            pickup_date = None
    if pickup_loc is None or pickup_date is None or not pickup_loc.is_extra_open_on(pickup_date):
        return ""
    return str(pickup_loc.opening_hours_on(pickup_date))


def _opening_hours_for(order: Order) -> str:
    """Openingstijden bij deze afhaaldag: de extra dag als die geldt, anders de weektekst."""
    pickup_loc = order.pickup_location
    if pickup_loc is None:
        return ""
    return _extra_dag_tijden(order) or _openingstijden_in_mailtaal(order.tenant, pickup_loc)[0]


def _get_delivery_context(order: Order) -> dict[str, str]:
    """Build delivery-related context from order.

    Used by delivery confirmation email instead of _get_pickup_context().
    Renders bezorgdatum + bezorgadres in plaats van afhaaldatum + afhaallocatie.
    """
    postcode_city = " ".join(
        part for part in [order.shipping_postcode or "", order.shipping_city or ""] if part
    )
    return {
        "delivery_date": _format_date(order.delivery_date),
        "delivery_company": order.shipping_company or "",
        "delivery_name": order.shipping_name or "",
        "delivery_address": order.shipping_address_1 or "",
        "delivery_postcode_city": postcode_city,
    }


def _get_voornaam(order: Order) -> str:
    """Extract first name from customer name."""
    name = order.customer.name if order.customer else ""
    return name.split()[0] if name else ""


def _get_cutoff_parts(order: Order, tenant: Tenant | None) -> dict[str, Any] | None:
    """Delen van de wijzigdeadline: dagen, tijd en bezorgen (26T007).

    Webshop (26T007) en mails (`emails/components/_wijzig_deadline.html`, 73T004/73T005)
    bouwen hiermee hele vertaalbare zinnen. Zonder tenant of sluittijd: None.
    """
    if not tenant or not tenant.cutoff_time:
        return None
    return {
        "days": tenant.order_cutoff_days,
        "time": tenant.cutoff_time.strftime("%H:%M"),
        "delivery": order.fulfilment_type == "delivery",
    }


@_in_mailtaal
def _get_customer_details(order: Order) -> list[dict[str, str]]:
    """Build customer details rows for the 'Jouw gegevens' block."""
    customer = order.customer
    if not customer:
        return []

    rows: list[dict[str, str]] = []
    if customer.name:
        rows.append({"label": gettext("Naam"), "value": customer.name})
    if customer.email:
        rows.append({"label": gettext("E-mail"), "value": customer.email})
    if customer.phone:
        rows.append({"label": gettext("Telefoon"), "value": customer.phone})
    if order.notes:
        rows.append({"label": gettext("Opmerking"), "value": order.notes})
    return rows


def _format_dutch_date(value: date | None) -> str:
    """Lange datum ('woensdag 2 april') in de presentatietaal van de mail (COMMIT_82).

    Binnen een render met vastgelegde taal die taal ('mercredi 1 avril'); daarbuiten NL,
    nooit de actieve taal van een medewerker of request.
    """
    if value is None:
        return ""
    from core.language_dates import taaldatum
    from notifications.email_queue.render_language import huidige_presentatietaal

    with translation_override(huidige_presentatietaal()):
        return taaldatum(value, "l j F")  # DE "Mittwoch, 1. April" (76T018)


def absolute_static_url(pad: str, shop_domain: str) -> str:
    """Absolute URL van een static-bestand voor in een mail.

    Mailclients laden geen relatieve paden en geen SVG; plaatjes voor in de
    mail staan als PNG onder ``static/img/email/`` en worden vanaf het
    shop-domein van de bakkerij geserveerd. Zonder shop-domein blijft het pad
    relatief, en de template die het gebruikt hoort dan terug te vallen op
    tekst.
    """
    from django.templatetags.static import static

    url: str = static(pad)
    if url.startswith("/") and shop_domain:
        return f"{host_url(shop_domain)}{url}"
    return url


def _verschil_terug(order: Order) -> str:
    """Net gestart verschil-refund (na verlagen) voor de wijzigingsmail, opgemaakt; anders "".

    Alleen refunds met ``metadata.soort == "verschil"`` die niet mislukt zijn en in het
    afgelopen uur zijn gestart: de mail volgt direct op de keuze in de modal, en een
    oude terugstorting hoort niet in een latere wijzigingsmail. Het bedrag komt uit de
    Refund-records, nooit uit de request.
    """
    from datetime import timedelta

    from django.utils import timezone

    grens = timezone.now() - timedelta(hours=1)
    bedrag = sum(
        (
            r.amount
            for p in order.payments.all()
            if p.status == "paid"
            for r in p.refunds.all()
            if r.status not in ("failed", "canceled")
            and (r.metadata or {}).get("soort") == "verschil"
            and r.created_at >= grens
        ),
        Decimal("0"),
    )
    return _format_price(bedrag) if bedrag > 0 else ""
