"""De mail "Je vaste bestelling is aangepast" klaarzetten na een wijziging.

Eén mail per opslag (beslissing 2a, checkplan 2 okt 2026), door de klant zelf of
door de bakkerij. De renderer kan het verschil achteraf niet meer uitrekenen (de
oude stand is weg), dus gaat het mee in `context_ids`: alleen ids, aantallen,
datums en namen van afhaalpunten, geen klantgegevens of persoonlijke tekst.
Mockup: docs/mockups/herhaling-bakker-wijzigen-2026-10-02/mail-vaste-bestelling-aangepast_RENDER.png
"""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any

from django.db import transaction

if TYPE_CHECKING:
    from recurring_orders.services.vaste_bestelling_wijzig import Verandering, WijzigUitkomst

MAIL_TYPE = "recurring_schedule_changed"


def plan_wijzig_mail(uitkomst: WijzigUitkomst, *, door_bakkerij: bool) -> bool:
    """Zet de mail na de commit in de wachtrij; True als er een mail gepland is.

    Contract:
        - Niets veranderd of geen e-mailadres bij de klant: geen mail (fail-safe).
        - Idempotency per actie (`actie_id` uit de ActivityLog): een herhaalde taak
          geeft één mail, een tweede opslag een nieuwe (beslissing 2a).
        - Via `transaction.on_commit`: rolt de wijziging terug, dan gaat er niets.
    """
    from notifications.email_queue.enqueue import enqueue

    schedule = uitkomst.schedule
    ontvanger = (schedule.customer.email or "").strip() if schedule.customer else ""
    if not uitkomst.veranderingen or not ontvanger or uitkomst.actie_id is None:
        return False
    context_ids = wijzig_mail_context_ids(uitkomst, door_bakkerij=door_bakkerij)
    sleutel = f"recurring-schedule-changed:{schedule.pk}:{uitkomst.actie_id}"

    def _na_commit() -> None:
        from notifications.services.communication_context import context_voor_queue

        # Taal van de vaste bestelling zelf, niet van wie hem wijzigt (COMMIT_78).
        context = context_voor_queue(
            tenant=schedule.tenant,
            event_key=sleutel,
            recipient=ontvanger,
            schedule=schedule,
            customer=schedule.customer,
        )
        enqueue(
            tenant_id=schedule.tenant_id,
            mail_type=MAIL_TYPE,
            recipient=ontvanger,
            context_ids=context_ids,
            idempotency_key=sleutel,
            communication_context=context,
        )

    transaction.on_commit(_na_commit)
    return True


def wijzig_mail_context_ids(uitkomst: WijzigUitkomst, *, door_bakkerij: bool) -> dict[str, Any]:
    """Het verschil als JSON voor de renderer (`notifications/context/recurring_schedule_changed.py`)."""
    klaar = uitkomst.klaarstaande
    if uitkomst.vanaf is not None:
        # "Deze en alle volgende": de vanaf-zinnen zeggen wat er geraakt is; de gewone
        # klaarstaande-zin ("geldt vanaf de keer erna") klopt dan niet (bevinding 5).
        return {
            "schedule_id": uitkomst.schedule.pk,
            "door": "bakkerij" if door_bakkerij else "klant",
            "veranderingen": [_als_json(v) for v in uitkomst.veranderingen],
            "klaarstaande": None,
            "verhuisd_id": None,
            "blijft_staan_id": None,
            "doorgaand_ids": [],
            "vanaf": uitkomst.vanaf,
        }
    return {
        "schedule_id": uitkomst.schedule.pk,
        "door": "bakkerij" if door_bakkerij else "klant",
        "veranderingen": [_als_json(v) for v in uitkomst.veranderingen],
        "klaarstaande": (
            {
                "order_id": klaar.order.pk,
                "datum": klaar.datum.isoformat(),
                "toegepast": klaar.toegepast,
            }
            if klaar is not None
            else _vastliggende(uitkomst)
        ),
        "verhuisd_id": uitkomst.verhuisd.pk if uitkomst.verhuisd is not None else None,
        "blijft_staan_id": uitkomst.blijft_staan.pk if uitkomst.blijft_staan is not None else None,
        "doorgaand_ids": _doorgaand(uitkomst),
    }


def _doorgaand(uitkomst: WijzigUitkomst) -> list[int]:
    """Bij een ritmewissel: de bestellingen die al klaarstaan en gewoon doorgaan (keuze 3a).

    Allemaal, op leverdag (`levering.klaarstaande_links`): het nieuwe ritme begint
    pas na de laatste (koude blik ronde 4, bevinding 6). Alleen als de wijziging ze
    verder niet raakte (geen regels of afhaalpunt); anders zegt `klaarstaande` al
    wat er gebeurde.
    """
    from recurring_orders.services.levering import klaarstaande_links

    if "ritme" not in uitkomst.onderdelen or uitkomst.klaarstaande is not None:
        return []
    return [link.order_id for link in klaarstaande_links(uitkomst.schedule)]


def _vastliggende(uitkomst: WijzigUitkomst) -> dict[str, Any] | None:
    """Regels of afhaalpunt veranderd terwijl de klaarstaande bestelling al vastligt.

    Dan raakt de wijziging hem niet (`pas_regels_toe_op_klaarstaande` gaf None) en
    zegt de mail dat hij blijft zoals hij was; zonder klaarstaande bestelling None.
    """
    from recurring_orders.services.levering import eerstvolgende_levering

    if not {"regels", "afhaalpunt"} & set(uitkomst.onderdelen):
        return None
    levering = eerstvolgende_levering(uitkomst.schedule)
    if levering.order is None:
        return None
    return {"order_id": levering.order.pk, "datum": levering.datum.isoformat(), "toegepast": False}


def _als_json(verandering: Verandering) -> dict[str, Any]:
    return {
        "onderdeel": verandering.onderdeel,
        "oud": _waarde(verandering.onderdeel, verandering.oud),
        "nieuw": _waarde(verandering.onderdeel, verandering.nieuw),
    }


def _waarde(onderdeel: str, waarde: Any) -> Any:
    if isinstance(waarde, date):
        return waarde.isoformat()
    if onderdeel == "ritme":
        return {
            "frequency": waarde.frequency,
            "weekday_mask": list(waarde.weekday_mask),
            "interval_days": waarde.interval_days,
        }
    if onderdeel == "regels":
        # Zonder persoonlijke tekst: die hoort niet in de wachtrij en de mail noemt hem niet.
        return [
            {
                "product_id": r["product_id"],
                "quantity": r["quantity"],
                "option_ids": list(r.get("option_ids") or []),
            }
            for r in waarde
        ]
    return waarde
