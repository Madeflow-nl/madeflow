"""Data-migratie helper: vul `ScheduleTemplate` + `ScheduleTemplateLine` op basis
van bestaande `OrderSchedule.template_order`-records.

Wordt aangeroepen vanuit migratie 0004 (COMMIT_5) en vanuit tests. Gebruikt
`apps.get_model(...)` zodat de migratie tegen de juiste snapshot werkt; voor
tests werkt het ook met `django.apps.apps`.

Idempotent: tweede run skipt schedules waarvoor al een ScheduleTemplate met
hetzelfde `legacy_schedule_id` bestaat. Afhalen en bezorgen leveren allebei een
sjabloon op; een toonbankverkoop nooit.

Sinds COMMIT_6 wordt `ensure_template_for_schedule` ook door de dual-write-pad
in `recurring_orders/services/create.py` aangeroepen voor nieuwe schedules.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)


_DEFAULT_PAYMENT_METHOD = "on_account"

# Adres-snapshot voor een bezorgsjabloon, veld voor veld gelijk aan `Order`.
_SHIPPING_FIELDS = (
    "shipping_name",
    "shipping_company",
    "shipping_address_1",
    "shipping_address_2",
    "shipping_postcode",
    "shipping_city",
    "shipping_country",
)


def _address_snapshot(source: Any) -> dict[str, str]:
    """Kopieer de shipping_*-velden van een order naar een platte dict."""
    return {field: (getattr(source, field, "") or "").strip() for field in _SHIPPING_FIELDS}


def _afwijkende_adres_snapshot(apps: Any, template_order: Any, customer_id: int) -> dict[str, str]:
    """De adres-snapshot, maar alleen als de bestelling bewust afweek van de klantkaart.

    Dit is de kern van de afspraak "het adres volgt de klantkaart, tenzij er
    bewust een afwijkend adres op de bronbestelling stond". Elke bezorgorder
    draagt zijn adresvelden gevuld (`create_order` weigert een bezorging zonder
    adres en schrijft de dict veld voor veld weg), dus klakkeloos snapshotten
    bevriest het adres altijd. Dan verhuist de klant, past hij zijn gegevens aan,
    en blijft de cron toch elke week naar het oude adres bezorgen; er is nergens
    een plek om dat sjabloon-adres nog te wijzigen.

    Daarom vergelijken we met het adres dat de klantkaart op dit moment geeft.
    Zijn ze gelijk, dan blijft de snapshot leeg en wint bij elke generatie het
    live klantadres, precies wat de schermen beloven. Wijkt de bestelling af, dan
    was dat een bewuste keuze en houden we hem vast.
    """
    snapshot = _address_snapshot(template_order)
    if not _snapshot_is_usable(snapshot):
        return snapshot
    klantadres = _customer_address_snapshot(apps, customer_id)
    if klantadres is not None and _zelfde_adres(snapshot, klantadres):
        return dict.fromkeys(_SHIPPING_FIELDS, "")
    return snapshot


def _customer_address_snapshot(apps: Any, customer_id: int) -> dict[str, str] | None:
    """Het adres van de klantkaart in dezelfde vorm als de snapshot, of None.

    Kiest hetzelfde adres als `build_shipping_address_for_customer`: het eerste
    bezorgadres, en anders het factuuradres. Anders zou de vergelijking hierboven
    op een ander adres slaan dan de generator straks gebruikt.
    """
    Address = apps.get_model("customers", "Address")
    for soort in ("shipping", "billing"):
        addr = Address.objects.filter(customer_id=customer_id, kind=soort).order_by("id").first()
        if addr is None:
            continue
        naam = f"{addr.first_name or ''} {addr.last_name or ''}".strip()
        return {
            "shipping_name": naam,
            "shipping_company": (addr.company or "").strip(),
            "shipping_address_1": (addr.address_1 or "").strip(),
            "shipping_address_2": (addr.address_2 or "").strip(),
            "shipping_postcode": (addr.postcode or "").strip(),
            "shipping_city": (addr.city or "").strip(),
            "shipping_country": (addr.country or "").strip(),
        }
    return None


def _zelfde_adres(links: dict[str, str], rechts: dict[str, str]) -> bool:
    """Wijzen deze twee adressen naar dezelfde deur?

    Alleen de velden die de bezorger nodig heeft, hoofdletter- en
    spatie-ongevoelig. Naam en bedrijfsnaam tellen niet mee: die verschillen
    vaak in schrijfwijze zonder dat het een ander adres is, en daarop matchen zou
    het adres alsnog onnodig bevriezen. Het land telt alleen mee als allebei het
    ingevuld hebben; `create_order` vult daar "NL" in waar de klantkaart leeg kan
    zijn.
    """

    def norm(waarde: str) -> str:
        return " ".join((waarde or "").split()).casefold()

    for veld in ("shipping_address_1", "shipping_address_2", "shipping_postcode", "shipping_city"):
        if norm(links.get(veld, "")) != norm(rechts.get(veld, "")):
            return False
    linkerland = norm(links.get("shipping_country", ""))
    rechterland = norm(rechts.get("shipping_country", ""))
    return not (linkerland and rechterland) or linkerland == rechterland


def _snapshot_is_usable(snapshot: dict[str, str]) -> bool:
    """Zelfde regel als `Order.get_effective_shipping_address`: wat telt als echt adres.

    Een naam alleen is geen adres; er moet straat, postcode, plaats of bedrijf
    staan. Wijkt deze regel af van die op Order, dan zou een sjabloon kunnen
    ontstaan dat bij generatie alsnog leeg blijkt.
    """
    return bool(
        snapshot["shipping_address_1"]
        or snapshot["shipping_postcode"]
        or snapshot["shipping_city"]
        or snapshot["shipping_company"]
    )


def _customer_has_shipping_address(apps: Any, customer_id: int) -> bool:
    """Heeft de klantkaart een bruikbaar adres om op terug te vallen?

    Kijkt naar hetzelfde adres dat de generator straks pakt
    (`orders.services.shipping_address.build_shipping_address_for_customer`):
    het eerste shipping-adres op id, en anders het factuuradres. Die terugval
    hoort erbij, want zonder haar zegt de poort bij de knop ja en weigert deze
    functie daarna alsnog: dan klikt de bakker op een knop die niets oplevert.

    Een tweede, wel gevuld adres van dezelfde soort redt de dag niet: ook dat is
    hoe de bouwer kiest.
    """
    Address = apps.get_model("customers", "Address")
    for soort in ("shipping", "billing"):
        addr = Address.objects.filter(customer_id=customer_id, kind=soort).order_by("id").first()
        if addr is None:
            continue
        if (
            (addr.address_1 or "").strip()
            or (addr.postcode or "").strip()
            or (addr.city or "").strip()
            or (addr.company or "").strip()
        ):
            return True
    return False


def _tenant_has_shipping_product(apps: Any, tenant_id: int) -> bool:
    """Kan `create_order` straks een verzendregel maken voor deze tenant?

    Spiegelt `orders.services.order_create._get_shipping_product`, dat een
    `ValueError` gooit zonder actief verzendkostenproduct of zonder btw-categorie
    daarop. Die val hoort aan de voordeur geweigerd te worden en niet 's nachts
    in de cron.
    """
    Product = apps.get_model("products", "Product")
    # Dezelfde keuze als `_get_shipping_product` (`verzendproduct_voor(tenant,
    # "bezorgen")`): het actieve bezorgproduct op laagste pk, en dat moet een
    # btw-categorie hebben. Filteren op "er bestaat er een die voldoet" zou ja
    # zeggen terwijl create_order een ander, kapot product pakt en elke cron-run
    # stukloopt. Zonder soort won op naam een post- of toeslagproduct (koude blik
    # toeslag). In een oude migratie bestaat `shipping_kind` nog niet.
    producten = Product.objects.filter(tenant_id=tenant_id, is_shipping_fee=True, is_active=True)
    if any(f.name == "shipping_kind" for f in Product._meta.get_fields()):
        producten = producten.filter(shipping_kind="bezorgen")
    product = producten.order_by("pk").first()
    return product is not None and product.vat_category_id is not None


def ensure_template_for_schedule(apps: Any, schedule: Any) -> tuple[Any | None, str]:
    """Vind of maak een ScheduleTemplate voor de meegegeven schedule.

    Idempotent: als er al een template is gelinkt via `legacy_schedule_id`, geef
    die terug zonder iets te wijzigen. Anders maakt een nieuwe template + lines
    op basis van `schedule.template_order`. Afhalen en bezorgen leveren allebei
    een sjabloon op; toonbankverkoop nooit.

    Bij bezorgen wordt het adres van de bestelling zelf gesnapshot, en alleen
    dat. Stond er op de bestelling geen afwijkend adres, dan blijft de snapshot
    leeg en wint bij generatie het live adres van de klantkaart: dat is dezelfde
    regel als `Order.get_effective_shipping_address()`, zodat een verhuizing
    vanzelf meeloopt en een bewust afwijkend adres blijft staan.

    Returns een tuple `(template_or_None, status)` waar status een van:
    - `"existing"`: al gelinkt via legacy_schedule_id, niets gewijzigd
    - `"created"`: nieuwe template aangemaakt
    - `"skipped_counter"`: template_order is een toonbankverkoop
    - `"skipped_no_pickup_location"`: afhaalbestelling zonder afhaalpunt
    - `"skipped_no_delivery_address"`: bezorging zonder bruikbaar adres, ook
      niet op de klantkaart
    - `"skipped_no_shipping_product"`: de bakkerij heeft geen bruikbaar
      verzendkostenproduct, dus `create_order` zou elke run stuklopen

    De oude status `skipped_non_pickup` bestaat niet meer. Die naam zei "alles
    wat geen afhalen is" en dat is sinds bezorgen kan een leugen; een naam die
    het verkeerde belooft is erger dan een naam die verandert.
    """
    ScheduleTemplate = apps.get_model("recurring_orders", "ScheduleTemplate")
    ScheduleTemplateLine = apps.get_model("recurring_orders", "ScheduleTemplateLine")
    OrderLine = apps.get_model("orders", "OrderLine")

    # tenant-unscoped: data-migratie backfill, geen klantinput
    existing = ScheduleTemplate.objects.filter(legacy_schedule_id=schedule.id).first()
    if existing is not None:
        return existing, "existing"

    template_order = schedule.template_order
    fulfilment_type = template_order.fulfilment_type or "pickup"
    if fulfilment_type == "counter":
        logger.info(
            "ensure_template_skipped_counter",
            extra={"schedule_id": schedule.id},
        )
        return None, "skipped_counter"

    snapshot = dict.fromkeys(_SHIPPING_FIELDS, "")
    if fulfilment_type == "delivery":
        snapshot = _afwijkende_adres_snapshot(apps, template_order, schedule.customer_id)
        if not _snapshot_is_usable(snapshot) and not _customer_has_shipping_address(
            apps, schedule.customer_id
        ):
            logger.info(
                "ensure_template_skipped_no_delivery_address",
                extra={"schedule_id": schedule.id, "template_order_id": template_order.id},
            )
            return None, "skipped_no_delivery_address"
        if not _tenant_has_shipping_product(apps, schedule.tenant_id):
            logger.warning(
                "ensure_template_skipped_no_shipping_product",
                extra={"schedule_id": schedule.id, "tenant_id": schedule.tenant_id},
            )
            return None, "skipped_no_shipping_product"
    elif template_order.pickup_location_id is None:
        logger.warning(
            "ensure_template_skipped_no_pickup_location",
            extra={"schedule_id": schedule.id, "template_order_id": template_order.id},
        )
        return None, "skipped_no_pickup_location"

    template = ScheduleTemplate.objects.create(
        tenant_id=schedule.tenant_id,
        customer_id=schedule.customer_id,
        fulfilment_type=fulfilment_type,
        pickup_location_id=(
            None if fulfilment_type == "delivery" else template_order.pickup_location_id
        ),
        payment_method=(template_order.payment_method or _DEFAULT_PAYMENT_METHOD),
        notes=template_order.notes or "",
        legacy_schedule_id=schedule.id,
        **snapshot,
    )
    # De verzendregel is geen afspraak maar een gevolg van bezorgen: `create_order`
    # zet hem bij elke run zelf. Meekopieren gaf er twee per bezorgorder.
    bron_regels = OrderLine.objects.filter(order=template_order).exclude(
        product__is_shipping_fee=True
    )
    for line in bron_regels.order_by("id"):
        # De persoonlijke tekst gaat mee (koude blik 3, vondst 3): zonder tekst rekende de
        # template zonder tekst-toeslag en week zijn bedrag af van dat van de bestelling.
        # Alleen als er een tekst is, zodat de historische migratie (0004, waar het veld
        # nog niet bestond) zonder data gewoon blijft werken.
        tekst = _geldige_tekst(line)
        extra = {"custom_text": tekst} if tekst else {}
        ScheduleTemplateLine.objects.create(
            template=template,
            product_id=line.product_id,
            quantity=line.quantity,
            selected_options=line.selected_options or [],
            **extra,
        )
    return template, "created"


def _geldige_tekst(line: Any) -> str | None:
    """De persoonlijke tekst van een orderregel als die nog mag, anders None.

    Zelfde toets als het wijzigpad (``schone_custom_text``, koude blik 5, punt 2): een
    tekst op een product dat geen tekst (meer) toelaat of die te lang is, gaat niet mee
    naar de template; de regel zelf wel. In een historische migratie (modellen zonder
    die methodes) gaat er geen tekst mee.
    """
    tekst = getattr(line, "custom_text", None)
    if not (tekst or "").strip():
        return None
    product = line.product
    if not hasattr(product, "effective_custom_text_max_chars"):
        return None
    from orders.services.custom_text_pricing import CustomTextPricingError, schone_custom_text

    try:
        return schone_custom_text(product, tekst)
    except CustomTextPricingError:
        logger.info("ensure_template_tekst_niet_meegenomen", extra={"product_id": product.pk})
        return None


def run(apps: Any) -> dict[str, int]:
    """Maak ScheduleTemplate + lines voor elke OrderSchedule.

    Returns een dict met counters voor verificatie en logging:
        {"templates_created": N, "skipped_existing": N, "skipped_counter": N,
         "skipped_no_pickup_location": N, "skipped_no_delivery_address": N,
         "skipped_no_shipping_product": N, "lines_copied": N}

    Let op: vermijd `created` als counter-key. Python's `LogRecord` heeft
    `created` als ingebouwd attribuut (timestamp) en weigert overschrijving
    in `logger.info(..., extra=...)`.
    """
    OrderSchedule = apps.get_model("recurring_orders", "OrderSchedule")

    counters = {
        "templates_created": 0,
        "skipped_existing": 0,
        "skipped_counter": 0,
        "skipped_no_pickup_location": 0,
        "skipped_no_delivery_address": 0,
        "skipped_no_shipping_product": 0,
        "lines_copied": 0,
    }

    # tenant-unscoped: historische RunPython-backfill over alle tenants; geen verzoekingang.
    for schedule in OrderSchedule.objects.select_related("template_order").iterator():
        template, status = ensure_template_for_schedule(apps, schedule)
        if status == "created":
            assert template is not None  # status == "created" implies template
            counters["templates_created"] += 1
            counters["lines_copied"] += template.lines.count()
        elif status == "existing":
            counters["skipped_existing"] += 1
        elif status in counters:
            counters[status] += 1

    logger.info("backfill_schedule_templates_done", extra=counters)
    return counters


def reverse(apps: Any) -> int:
    """Verwijder ScheduleTemplate-records die uit deze migratie zijn ontstaan.

    Reverseerbaar voor lokale dev: pakt alleen records met `legacy_schedule_id IS NOT NULL`,
    laat handmatig aangemaakte templates (toekomst) ongemoeid. Returns aantal verwijderd.
    """
    ScheduleTemplate = apps.get_model("recurring_orders", "ScheduleTemplate")
    # tenant-unscoped: reverse-migratie cleanup, geen klantinput
    count, _ = ScheduleTemplate.objects.filter(legacy_schedule_id__isnull=False).delete()
    logger.info("backfill_reversed", extra={"deleted": count})
    return int(count)
