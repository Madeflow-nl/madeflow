"""Lades beheren in Instellingen > Kassa (PLAN_KASLADES COMMIT_3b, mockup PLAN_KASLADES_MOCKUP).

Een la toevoegen, toestellen en afhaallocaties aan een la koppelen, en een la uitzetten. Uitzetten
mag niet bij de standaardla, en niet zolang er volgens MadeFlow nog geld in de la zit dat niet
naar de bank is (het restbedrag van de laatste telling plus het contant sindsdien).
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from core.services.activity_log import log_activity
from kassa.models import KassaTrustedDevice
from kassa.models_kaslade import Kaslade, KasladeLocatie, standaard_la

if TYPE_CHECKING:
    from core.models import Tenant


class KasladeFout(ValueError):
    """Een la kan zo niet worden aangepast; de melding zegt waarom."""


def maak_la(tenant: Tenant, naam: str, actor: Any = None) -> Kaslade:
    """Voeg een la toe. De standaardla bestaat daarna ook (de eerste la is nooit alleen)."""
    naam = naam.strip()
    if not naam:
        raise KasladeFout(_("Geef de kassalade een naam."))
    standaard_la(tenant)
    la = Kaslade.objects.create(tenant=tenant, naam=naam)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="kaslade_toegevoegd",
        target_type="kaslade",
        target_id=la.pk,
        target_label=la.naam,
    )
    return la


def _la_of_none(tenant: Tenant, la_id: int | None) -> Kaslade | None:
    if not la_id:
        return None
    la = Kaslade.objects.filter(tenant=tenant, actief=True, pk=la_id).first()
    if la is None:
        raise KasladeFout(_("Die kassalade bestaat niet (meer)."))
    return la


def koppel(
    tenant: Tenant,
    toestellen: dict[int, int | None],
    locaties: dict[int, int | None],
    actor: Any = None,
) -> int:
    """Koppel toestellen en locaties aan een la (None = de standaardla). Geeft het aantal wijzigingen."""
    from orders.models import PickupLocation

    gewijzigd = 0
    with transaction.atomic():
        for toestel_id, la_id in toestellen.items():
            toestel = KassaTrustedDevice.objects.filter(tenant=tenant, pk=toestel_id).first()
            if toestel is None:
                continue
            la = _la_of_none(tenant, la_id)
            if toestel.kaslade_id != (la.pk if la else None):
                toestel.kaslade = la
                toestel.save(update_fields=["kaslade"])
                gewijzigd += 1
        for locatie_id, la_id in locaties.items():
            locatie = PickupLocation.objects.filter(tenant=tenant, pk=locatie_id).first()
            if locatie is None:
                continue
            la = _la_of_none(tenant, la_id)
            bestaand = KasladeLocatie.objects.filter(tenant=tenant, location=locatie).first()
            if la is None and bestaand is not None:
                bestaand.delete()
                gewijzigd += 1
            elif la is not None and (bestaand is None or bestaand.kaslade_id != la.pk):
                KasladeLocatie.objects.update_or_create(
                    tenant=tenant, location=locatie, defaults={"kaslade": la}
                )
                gewijzigd += 1
    if gewijzigd:
        log_activity(
            tenant=tenant,
            actor=actor,
            action="kaslades_gekoppeld",
            target_type="kaslade",
            target_id=None,
            target_label=_("Kaslades"),
            changes={"gewijzigd": gewijzigd},
        )
    return gewijzigd


def geld_in_la(la: Kaslade) -> Decimal:
    """Wat er volgens MadeFlow nu in de la zit: restbedrag laatste telling plus contant sindsdien."""
    from kassa.services.kastelling import systeem_kasgeld, volgende_telling

    vanaf, rest = volgende_telling(la.tenant, la)
    if vanaf is None:
        return Decimal("0.00")
    return (rest or Decimal("0")) + systeem_kasgeld(la.tenant, vanaf, timezone.now(), la)


def zet_uit(la: Kaslade, actor: Any = None) -> None:
    """Zet een la uit. Niet de standaardla, en niet met geld erin dat niet afgedragen is."""
    if la.standaard:
        raise KasladeFout(_("De standaardkassalade kan niet uit."))
    geld = geld_in_la(la)
    if geld != 0:
        raise KasladeFout(
            _(
                "In %(la)s zit volgens MadeFlow nog %(bedrag)s. Tel de kassalade en draag het af voordat je hem uitzet."
            )
            % {"la": la.naam, "bedrag": f"€ {geld:.2f}".replace(".", ",")}
        )
    with transaction.atomic():
        KassaTrustedDevice.objects.filter(tenant=la.tenant, kaslade=la).update(kaslade=None)
        KasladeLocatie.objects.filter(tenant=la.tenant, kaslade=la).delete()
        la.actief = False
        la.save(update_fields=["actief"])
    log_activity(
        tenant=la.tenant,
        actor=actor,
        action="kaslade_uitgezet",
        target_type="kaslade",
        target_id=la.pk,
        target_label=la.naam,
    )
