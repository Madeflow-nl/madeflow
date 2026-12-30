"""Bereidingsgroepen en winkelbodems opslaan.

Schrijfkant van ``production/services/bereiding.py``. De formulieren zijn de
buitendeur; deze functies herhalen de regels als fail-closed vangnet.
"""

from __future__ import annotations

from datetime import time
from typing import TYPE_CHECKING

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils.translation import gettext

from core.services.activity_log import log_activity
from production.models import BereidingsGroep, BereidingsVerkoopdag, Weekdag, WinkelBodem
from production.weekdag_namen import weekdag_naam

if TYPE_CHECKING:
    from collections.abc import Iterable

    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant
    from products.models import Product

_GELDIGE_WEEKDAGEN = set(Weekdag.values)


def _controleer_weekdag(weekdag: int) -> None:
    if weekdag not in _GELDIGE_WEEKDAGEN:
        raise ValidationError(gettext("Onbekende weekdag."))


@transaction.atomic
def sla_groep_op(
    tenant: Tenant,
    *,
    groep_id: int | None,
    bereidingsweekdag: int,
    vastlegtijd: time,
    verkoopweekdagen: Iterable[int],
    actief: bool,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> BereidingsGroep:
    """Maak een bereidingsgroep aan of werk haar bij, met haar verkoopdagen."""
    dagen = sorted(set(verkoopweekdagen))
    _controleer_weekdag(bereidingsweekdag)
    for dag in dagen:
        _controleer_weekdag(dag)
    if not dagen:
        raise ValidationError(gettext("Kies minstens een verkoopdag."))

    if groep_id is None:
        groep = BereidingsGroep(tenant=tenant)
    else:
        gevonden = (
            BereidingsGroep.objects.select_for_update().filter(tenant=tenant, pk=groep_id).first()
        )
        if gevonden is None:
            raise ValidationError(gettext("Deze bereidingsdag bestaat niet."))
        groep = gevonden

    dubbel = BereidingsGroep.objects.filter(tenant=tenant, bereidingsweekdag=bereidingsweekdag)
    if groep.pk:
        dubbel = dubbel.exclude(pk=groep.pk)
    if dubbel.exists():
        raise ValidationError(gettext("Voor deze bereidingsdag bestaat al een groep."))

    bezet = BereidingsVerkoopdag.objects.filter(tenant=tenant, weekdag__in=dagen)
    if groep.pk:
        bezet = bezet.exclude(groep=groep)
    if bezet.exists():
        namen = ", ".join(weekdag_naam(d.weekdag) for d in bezet)
        raise ValidationError(
            gettext("Deze verkoopdag hoort al bij een andere bereidingsdag: %(namen)s.")
            % {"namen": namen}
        )

    groep.bereidingsweekdag = bereidingsweekdag
    groep.vastlegtijd = vastlegtijd
    groep.actief = actief
    groep.save()

    BereidingsVerkoopdag.objects.filter(tenant=tenant, groep=groep).exclude(
        weekdag__in=dagen
    ).delete()
    bestaand = set(
        BereidingsVerkoopdag.objects.filter(tenant=tenant, groep=groep).values_list(
            "weekdag", flat=True
        )
    )
    BereidingsVerkoopdag.objects.bulk_create(
        BereidingsVerkoopdag(tenant=tenant, groep=groep, weekdag=dag)
        for dag in dagen
        if dag not in bestaand
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="settings_updated",
        target_type="tenant",
        target_id=tenant.pk,
        target_label=f"Bereidingsdag {groep.get_bereidingsweekdag_display()}",
        changes={"verkoopweekdagen": dagen, "actief": actief},
        request=request,
    )
    return groep


def verwijder_groep(
    tenant: Tenant,
    groep_id: int,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> None:
    """Verwijder een bereidingsgroep van deze bakkerij, met haar verkoopdagen."""
    verwijderd, _ = BereidingsGroep.objects.filter(tenant=tenant, pk=groep_id).delete()
    if not verwijderd:
        raise ValidationError(gettext("Deze bereidingsdag bestaat niet."))
    log_activity(
        tenant=tenant,
        actor=actor,
        action="settings_updated",
        target_type="tenant",
        target_id=tenant.pk,
        target_label="Bereidingsdag verwijderd",
        request=request,
    )


def zet_bodem(
    tenant: Tenant,
    product: Product,
    minimum: int | None,
    *,
    actor: AbstractBaseUser | AnonymousUser | None = None,
    request: HttpRequest | None = None,
) -> WinkelBodem | None:
    """Zet de winkelbodem van een product; ``None`` haalt de bodem weg."""
    if product.tenant_id != tenant.pk:
        raise ValidationError(gettext("Het product hoort bij een andere bakkerij."))
    if minimum is None:
        WinkelBodem.objects.filter(tenant=tenant, product=product).delete()
        log_activity(
            tenant=tenant,
            actor=actor,
            action="settings_updated",
            target_type="tenant",
            target_id=tenant.pk,
            target_label=f"Winkelbodem {product.name} weggehaald",
            request=request,
        )
        return None
    if minimum < 0:
        raise ValidationError(gettext("De bodem kan niet onder nul liggen."))
    bodem, _ = WinkelBodem.objects.update_or_create(
        tenant=tenant, product=product, defaults={"minimum": minimum}
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="settings_updated",
        target_type="tenant",
        target_id=tenant.pk,
        target_label=f"Winkelbodem {product.name}",
        changes={"minimum": minimum},
        request=request,
    )
    return bodem
