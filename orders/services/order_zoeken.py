"""Eén zoekregel voor bestellingen: bestellijst en AI-assistent gebruiken hem allebei.

Zoekt op bestelnummer, naam en bedrijf, en op e-mail en telefoon van de bestelling
en van de klant. Telefoon is ongevoelig voor schrijfwijze (zie ``core.phone``).
Datumvensters horen hier niet: de caller bepaalt de periode.
"""

from __future__ import annotations

from django.db.models import Q, QuerySet

from core.phone import normalize_phone, telefoon_cijfers
from orders.models import Order

# Onder dit aantal cijfers is een telefoon-match te breed (bijna elk nummer raakt).
MIN_TELEFOON_CIJFERS = 3


def filter_op_zoekterm(orders: QuerySet[Order], tekst: str) -> QuerySet[Order]:
    """Beperk ``orders`` tot bestellingen die bij ``tekst`` passen; lege tekst = ongewijzigd."""
    tekst = (tekst or "").strip()
    if not tekst:
        return orders
    voorwaarde = (
        Q(order_number__icontains=tekst)
        | Q(billing_company__icontains=tekst)
        | Q(billing_name__icontains=tekst)
        | Q(billing_email__icontains=tekst)
        | Q(customer__name__icontains=tekst)
        | Q(customer__email__icontains=tekst)
    )
    cijfers = normalize_phone(tekst)
    if len(cijfers) >= MIN_TELEFOON_CIJFERS:
        orders = orders.annotate(
            _zoek_tel_bestelling=telefoon_cijfers("billing_phone"),
            _zoek_tel_klant=telefoon_cijfers("customer__phone"),
        )
        voorwaarde |= Q(_zoek_tel_bestelling__contains=cijfers) | Q(
            _zoek_tel_klant__contains=cijfers
        )
    return orders.filter(voorwaarde).distinct()
