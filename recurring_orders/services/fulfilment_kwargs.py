"""De fulfilment-helft van de `create_order`-kwargs voor een vaste bestelling.

Twee plekken maken een bestelling uit een afspraak: de generator
(`services/generate.py`) en het incassopad, dat de eerste bestelling zelf
aanmaakt (`services/mandate_confirm.py`). Ze moeten hetzelfde antwoord geven op
de vraag "waar gaat deze bestelling heen", anders werkt de zakelijke route half.
Daarom staat dat antwoord hier, op één plek.

Waarom het scheelt dat het één functie is: bij bezorgen moet `pickup_date`
expliciet `None` zijn (`_validate_delivery` weigert anders hard) en moet de
adres-dict de vorm met voorvoegsels hebben (zie
`orders/services/shipping_address.py`). Dat twee keer uitschrijven is precies
hoe de twee paden uit elkaar gaan lopen.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from orders.services.shipping_address import build_shipping_address_for_template

if TYPE_CHECKING:
    from datetime import date

    from recurring_orders.models import ScheduleTemplate


def fulfilment_kwargs_for_template(
    template: ScheduleTemplate,
    run_date: date,
) -> dict[str, Any]:
    """Bouw de fulfilment-kwargs voor `create_order` op basis van de vorm van het sjabloon.

    Waarheids-contract: het resultaat is compleet en klopt met wat
    `_validate_pickup` of `_validate_delivery` eist, of deze functie gooit. Er
    komt nooit een half gevulde set uit; een bezorging zonder bruikbaar adres
    levert `MissingShippingAddressError` en dus geen bestelling.

    Bij bezorgen is de bezorgdatum de run-datum, staat er geen afhaalpunt op en
    komt het adres uit de snapshot op het sjabloon of, als die leeg is, van de
    klantkaart. `production_date` en de verzendregel laten we bewust aan
    `create_order`: die kent de levertijd en het verzendkostenproduct.

    Afhaal-afspraken krijgen bewust geen afhaaltijd (`pickup_time_start=None`):
    de template kent geen tijdsblok en de bezetting verschilt per week, dus de
    bakker plant het blok later via de edit-flow.
    """
    if template.fulfilment_type == "delivery":
        return {
            "fulfilment_type": "delivery",
            "delivery_date": run_date,
            "pickup_date": None,
            "pickup_location": None,
            "shipping_address": build_shipping_address_for_template(template),
        }
    return {
        "fulfilment_type": "pickup",
        "pickup_date": run_date,
        "pickup_location": template.pickup_location,
        "pickup_time_start": None,
    }
