"""Bouwer van de bezorgadres-dict die `create_order` leest.

Er zijn drie vormen van een adres in deze codebase en ze lijken genoeg op
elkaar om ze te verwisselen:

1. `Order.get_effective_shipping_address()` levert sleutels zonder voorvoegsel
   (`company`, `address_1`, `city`) en is bedoeld voor lezen en tonen.
2. `orders.services.address_resolver.resolve_packbon_address()` beantwoordt een
   andere vraag: wat druk ik af op de pakbon.
3. `create_order(shipping_address=...)` leest sleutels met voorvoegsel
   (`shipping_address_1`, `billing_name`), via `_apply_shipping_address`.

Vorm 3 is de enige die een order kan vullen, en `_apply_shipping_address` doet
overal `.get(..., "")` terwijl `_validate_delivery` alleen kijkt of de dict niet
leeg is. Geef je vorm 1 mee, dan krijg je een bezorgorder zonder adres en geen
enkele foutmelding. Deze module is daarom de enige plek waar vorm 3 ontstaat.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from customers.models import Address, Customer

if TYPE_CHECKING:
    from recurring_orders.models import ScheduleTemplate


class MissingShippingAddressError(ValueError):
    """Er is geen bruikbaar bezorgadres, dus er kan geen bezorgorder ontstaan."""


def build_shipping_address_for_customer(customer: Customer) -> dict[str, str]:
    """Bouw de `create_order`-adres-dict uit de klantkaart.

    Waarheids-contract: deze functie levert de vorm die `create_order` leest,
    met alle sleutels die `_apply_shipping_address` opvraagt, of hij gooit
    `MissingShippingAddressError`. Er is geen derde uitkomst; hij geeft nooit
    een lege of half gevulde dict terug, want die zou stil door
    `_validate_delivery` glippen.

    Valt terug op het factuuradres als er geen apart bezorgadres is: dat is het
    `same_as_billing`-geval, waarin het bezorgadres gelijk is aan het
    factuuradres en er geen shipping-record bestaat.
    """
    addr = customer.addresses.filter(kind=Address.KIND_SHIPPING).first()
    if not addr:
        addr = customer.addresses.filter(kind=Address.KIND_BILLING).first()
    if not addr:
        raise MissingShippingAddressError(
            f"Klant {customer.pk} heeft geen bezorg- of factuuradres."
        )

    naam = f"{addr.first_name or ''} {addr.last_name or ''}".strip()
    return _dict(
        customer=customer,
        shipping_name=naam or customer.name,
        shipping_company=addr.company or customer.company_name or "",
        shipping_address_1=addr.address_1 or "",
        shipping_address_2=addr.address_2 or "",
        shipping_postcode=addr.postcode or "",
        shipping_city=addr.city or "",
        shipping_country=addr.country or "NL",
    )


def build_shipping_address_for_template(template: ScheduleTemplate) -> dict[str, str]:
    """Bouw de `create_order`-adres-dict voor een bezorgafspraak.

    Waarheids-contract: gelijk aan `build_shipping_address_for_customer`, met
    dezelfde sleutelset en dezelfde uitzondering.

    Droeg de bronbestelling een afwijkend adres, dan staat dat in de snapshot op
    het sjabloon en wint dat. Bleef de snapshot leeg, dan wint het live adres van
    de klantkaart, zodat een verhuizing vanzelf meeloopt. Dat is dezelfde regel
    als `Order.get_effective_shipping_address()`, bewust niet een tweede.
    """
    if _snapshot_is_usable(template):
        return _dict(
            customer=template.customer,
            shipping_name=template.shipping_name or template.customer.name,
            shipping_company=template.shipping_company or template.customer.company_name or "",
            shipping_address_1=template.shipping_address_1,
            shipping_address_2=template.shipping_address_2,
            shipping_postcode=template.shipping_postcode,
            shipping_city=template.shipping_city,
            shipping_country=template.shipping_country or "NL",
        )
    return build_shipping_address_for_customer(template.customer)


def shipping_address_lines(adres: dict[str, str]) -> list[str]:
    """Zet een adres-dict om in leesbare regels, zonder lege regels ertussen.

    Neemt allebei de vormen aan: die met voorvoegsels (`shipping_address_1`) en
    die zonder (`address_1`, wat `Order.get_effective_shipping_address()` geeft).
    Dat is bewust: dit is de weergavekant, en een blok dat op één van de twee
    stilletjes leeg blijft is precies de val die dit bestand dichtzet.

    Levert hooguit drie regels: naam of bedrijf, straat, postcode plus plaats.
    Is er niets, dan een lege lijst, zodat de template zelf kan besluiten wat hij
    dan toont.
    """

    def haal(*sleutels: str) -> str:
        for sleutel in sleutels:
            waarde = (adres.get(sleutel) or "").strip()
            if waarde:
                return waarde
        return ""

    regels = [
        haal("shipping_company", "company", "shipping_name", "name"),
        haal("shipping_address_1", "address_1"),
        " ".join(
            deel
            for deel in (haal("shipping_postcode", "postcode"), haal("shipping_city", "city"))
            if deel
        ),
    ]
    return [regel for regel in regels if regel]


def shipping_address_lines_for_template(template: ScheduleTemplate) -> list[str]:
    """De leesbare bezorgregels van een vaste bestelling, of een lege lijst.

    Gebruikt dezelfde bron als de generator: de snapshot op het sjabloon als die
    gevuld is, anders het live adres van de klantkaart. Zo kan het scherm nooit
    een ander adres tonen dan waar de bestelling straks heen gaat. Is er nergens
    een adres, dan geen regels en geen fout: dit is de weergavekant.
    """
    try:
        return shipping_address_lines(build_shipping_address_for_template(template))
    except MissingShippingAddressError:
        return []


def _snapshot_is_usable(template: ScheduleTemplate) -> bool:
    """Zelfde regel als op Order: een naam alleen is nog geen adres."""
    return bool(
        (template.shipping_address_1 or "").strip()
        or (template.shipping_postcode or "").strip()
        or (template.shipping_city or "").strip()
        or (template.shipping_company or "").strip()
    )


def _dict(*, customer: Customer, **shipping: str) -> dict[str, str]:
    """De volledige sleutelset die `_apply_shipping_address` opvraagt.

    De billing-adresregels staan hier bewust niet in: `create_order` vult die
    direct na `_apply_shipping_address` uit het factuuradres van de klant
    (`_apply_billing_defaults`). Ze hier meesturen zou een tweede waarheid zijn.
    """
    return {
        "billing_name": customer.name,
        "billing_email": customer.email or "",
        "billing_phone": customer.phone or "",
        "billing_company": customer.company_name or "",
        "billing_vat_id": customer.vat_id or "",
        "billing_kvk_number": customer.kvk_number or "",
        **shipping,
    }
