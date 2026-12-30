"""Bakker-melding wanneer een afhaaldag volgeboekt raakt (COMMIT_6b).

Eenmalig per (locatie, datum), gededupliceerd via ``SlotFullNotification``. Twee
kanalen, gestuurd door ``tenant.notification_preference``: een Alert in het
meldingencentrum (de bel) bij ``inbox``/``both`` en een mail bij ``email``/``both``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.conf import settings
from django.utils.formats import date_format

from alerts.services import AlertService
from orders.models import SlotFullNotification
from orders.services.slot_availability import full_booked_dates

if TYPE_CHECKING:
    from datetime import date as date_type

    from core.models import Tenant
    from orders.models import PickupLocation


def notify_if_day_full(
    tenant: Tenant,
    location: PickupLocation,
    pickup_date: date_type,
) -> None:
    """Meld de bakker eenmalig dat de afhaaldag vol is, als dat nu het geval is.

    No-op als de feature uitstaat, de dag niet vol is, of de melding al verstuurd is.
    """
    if not tenant.time_slots_enabled or not location.time_slots_enabled:
        return
    if pickup_date not in full_booked_dates(tenant, location, [pickup_date]):
        return
    _, created = SlotFullNotification.objects.get_or_create(
        tenant=tenant, location=location, date=pickup_date
    )
    if not created:
        return  # al gemeld voor deze (locatie, datum)

    preference = tenant.notification_preference
    if preference in ("inbox", "both"):
        _create_alert(tenant, location, pickup_date)
    if preference in ("email", "both"):
        _send_mail(tenant, location, pickup_date)


def _create_alert(tenant: Tenant, location: PickupLocation, pickup_date: date_type) -> None:
    short_label = date_format(pickup_date, "D j M").lower()  # bv. "zo 31 mei"
    AlertService.create(
        tenant=tenant,
        alert_type="slot_full",
        title=f"{location.name} zit vol op {short_label}",
        message=(
            "Voeg een tijdsblok toe of verhoog de capaciteit per blok om meer "
            "afhalingen op deze dag aan te kunnen."
        ),
        # Naar de instellingen-tab, direct bij deze locatie (anchor).
        link=f"/settings/tijdsblokken/#loc-{location.pk}",
        related_object_type="pickup_location",
        related_object_id=location.pk,
    )


def _send_mail(tenant: Tenant, location: PickupLocation, pickup_date: date_type) -> None:
    from branding.models import BrandKit
    from notifications.context._brand import _build_brand_context
    from notifications.services import send_email

    bakery_email = tenant.notification_email or settings.BAKERY_NOTIFICATION_EMAIL
    if not bakery_email:
        return
    label = date_format(pickup_date, "l j F Y")
    # Brandkit-tokens (kleuren/fonts) voor de mail-template, zonder order nodig.
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "location_name": location.name,
            "pickup_date": pickup_date,
            "date_label": label,
        }
    )
    send_email(
        template_name="emails/baker_slot_full.html",
        context=context,
        recipient_email=bakery_email,
        subject=f"Volgeboekt: {location.name} op {label}",
        tenant=tenant,
        email_type="baker_slot_full",
    )
