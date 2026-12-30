"""Bereidingsdagen volgen het weekschema van de deegpotten.

Een bakkerij met deegpotten heeft al vastgelegd op welke dag ze deeg maakt en
welke afhaaldagen daaruit komen (``DoughPool.bake_schedule``). Die dagen worden
hier overgenomen in de bereidingsgroepen, zodat de bakker ze niet twee keer
invult. Alleen het vastlegmoment en de bodem blijven van de winkelpot zelf.
Zie ``docs/features/winkelpot.md``.
"""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext

from core.services.activity_log import log_activity
from production.models import BereidingsGroep, BereidingsVerkoopdag
from products.models import DoughPool

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant


def _bakdagen(schedule: object) -> dict[int, set[int]]:
    """Lees een weekschema (keys "1".."7") als bakdag -> afhaaldagen, maandag = 0."""
    uit: dict[int, set[int]] = {}
    if not isinstance(schedule, dict):
        return uit
    for sleutel, dag in schedule.items():
        if not isinstance(dag, dict) or not dag.get("bakes"):
            continue
        try:
            bakdag = int(sleutel) - 1
            afhaaldagen = {int(d) - 1 for d in dag.get("serves") or []}
        except (TypeError, ValueError):
            continue
        geldig = {d for d in afhaaldagen if 0 <= d <= 6}
        if 0 <= bakdag <= 6 and geldig:
            uit.setdefault(bakdag, set()).update(geldig)
    return uit


def deegpot_schema(tenant: Tenant) -> dict[int, set[int]] | None:
    """Geef bereidingsweekdag -> verkoopweekdagen uit de actieve deegpotten.

    ``None`` betekent: deze bakkerij heeft geen deegpotten met een weekschema,
    dus de bereidingsdagen blijven met de hand ingesteld.

    Bedienen twee bakdagen dezelfde afhaaldag (vrijdag voor zaterdag en zondag,
    zaterdag een bijbak voor zondag), dan hoort die dag bij de bak met de meeste
    afhaaldagen: daar is het deeg voor gemaakt. Bij gelijke stand wint de bak
    die het verst voor de afhaaldag ligt.
    """
    if not tenant.dough_pool_enabled:
        return None
    per_bakdag: dict[int, set[int]] = {}
    schemas = DoughPool.objects.filter(tenant=tenant, is_active=True).values_list(
        "bake_schedule", flat=True
    )
    for schedule in schemas:
        for bakdag, afhaaldagen in _bakdagen(schedule).items():
            per_bakdag.setdefault(bakdag, set()).update(afhaaldagen)
    if not per_bakdag:
        return None
    schema: dict[int, set[int]] = {}
    for verkoopdag in sorted(set().union(*per_bakdag.values())):
        kandidaten = [b for b, dagen in per_bakdag.items() if verkoopdag in dagen]
        bakdag = max(kandidaten, key=lambda b: (len(per_bakdag[b]), (verkoopdag - b) % 7))
        schema.setdefault(bakdag, set()).add(verkoopdag)
    return schema


@transaction.atomic
def volg_deegpotten(tenant: Tenant) -> bool:
    """Maak de bereidingsgroepen gelijk aan het deegpot-schema; True bij een wijziging.

    Zonder deegpot-schema gebeurt er niets. Een groep waarvan de bakdag uit het
    schema verdwijnt, houdt haar vastleggingen maar verliest haar verkoopdagen,
    zodat ze niet meer meetelt. Het vastlegmoment van een groep blijft staan.
    """
    # audit: geen gebruikersactie - afgeleid van het weekschema van de deegpotten
    schema = deegpot_schema(tenant)
    if schema is None:
        return False
    gewijzigd = False
    groepen = {
        groep.bereidingsweekdag: groep
        for groep in BereidingsGroep.objects.select_for_update().filter(tenant=tenant)
    }
    verkoopdagen = BereidingsVerkoopdag.objects.filter(tenant=tenant).select_related("groep")
    for verkoopdag in verkoopdagen:
        if verkoopdag.weekdag not in schema.get(verkoopdag.groep.bereidingsweekdag, set()):
            verkoopdag.delete()
            gewijzigd = True
    for bakdag, dagen in schema.items():
        groep = groepen.get(bakdag)
        if groep is None:
            groep = BereidingsGroep.objects.create(tenant=tenant, bereidingsweekdag=bakdag)
            gewijzigd = True
        bestaand = set(
            BereidingsVerkoopdag.objects.filter(tenant=tenant, groep=groep).values_list(
                "weekdag", flat=True
            )
        )
        nieuw = [
            BereidingsVerkoopdag(tenant=tenant, groep=groep, weekdag=dag)
            for dag in sorted(dagen - bestaand)
        ]
        if nieuw:
            BereidingsVerkoopdag.objects.bulk_create(nieuw)
            gewijzigd = True
    return gewijzigd


@transaction.atomic
def zet_vastlegtijd(
    tenant: Tenant,
    bereidingsweekdag: int,
    vastlegtijd: time,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> BereidingsGroep:
    """Zet het vastlegmoment van een bereidingsdag die uit de deegpotten komt."""
    volg_deegpotten(tenant)
    groep: BereidingsGroep | None = (
        BereidingsGroep.objects.select_for_update()
        .filter(tenant=tenant, bereidingsweekdag=bereidingsweekdag, verkoopdagen__isnull=False)
        .first()
    )
    if groep is None:
        raise ValidationError(gettext("Op deze dag maak je volgens je deegpotten geen deeg."))
    oud = groep.vastlegtijd
    groep.vastlegtijd = vastlegtijd
    groep.save(update_fields=["vastlegtijd", "updated_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="settings_updated",
        target_type="tenant",
        target_id=tenant.pk,
        target_label=f"Bereidingsdag {groep.get_bereidingsweekdag_display()}",
        changes={"vastlegtijd": [oud.strftime("%H:%M"), vastlegtijd.strftime("%H:%M")]},
        request=request,
    )
    return groep
