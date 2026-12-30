"""Bereidingsgroep: welke verkoopdagen bakken uit het deeg van een bereidingsdag.

Pure leesfuncties. Zie ``docs/features/winkelpot.md`` voor de begrippen.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from django.utils import timezone

from production.models import BereidingsGroep, BereidingsVerkoopdag

if TYPE_CHECKING:
    from core.models import Tenant


@dataclass(frozen=True)
class Bereiding:
    """De bereiding waar een verkoopdatum uit bakt."""

    groep: BereidingsGroep
    bereidingsdatum: date
    verkoopdatums: tuple[date, ...]
    vastlegmoment: datetime

    def ligt_vast(self, nu: datetime | None = None) -> bool:
        """True zodra het vastlegmoment van deze bereiding is bereikt."""
        return (nu or timezone.now()) >= self.vastlegmoment

    def eerdere_verkoopdatums(self, verkoopdatum: date) -> tuple[date, ...]:
        """Verkoopdatums van deze bereiding die voor ``verkoopdatum`` liggen."""
        return tuple(d for d in self.verkoopdatums if d < verkoopdatum)


def _dagen_na_bereiding(bereidingsweekdag: int, verkoopweekdag: int) -> int:
    return (verkoopweekdag - bereidingsweekdag) % 7


def groep_voor(tenant: Tenant, verkoopdatum: date) -> Bereiding | None:
    """Geef de bereiding waar ``verkoopdatum`` uit bakt, of ``None``.

    ``None`` betekent: geen actieve groep voor deze weekdag, dus bestaand
    gedrag. De verkoopdag ligt altijd nul tot zes dagen na de bereidingsdag.

    De bakkerij-schakelaar ``Tenant.bereiding_actief`` gaat voor: staat die uit,
    dan kost deze functie geen query. Ze zit op het leespad van de webshop.
    """
    if not tenant.bereiding_actief:
        return None
    verkoopdag = (
        BereidingsVerkoopdag.objects.filter(
            tenant=tenant,
            weekdag=verkoopdatum.weekday(),
            groep__actief=True,
            groep__tenant=tenant,
        )
        .select_related("groep")
        .first()
    )
    if verkoopdag is None:
        return None
    groep = verkoopdag.groep
    bereidingsdatum = verkoopdatum - timedelta(
        days=_dagen_na_bereiding(groep.bereidingsweekdag, verkoopdatum.weekday())
    )
    weekdagen = BereidingsVerkoopdag.objects.filter(tenant=tenant, groep=groep).values_list(
        "weekdag", flat=True
    )
    verkoopdatums = tuple(
        sorted(
            bereidingsdatum + timedelta(days=_dagen_na_bereiding(groep.bereidingsweekdag, w))
            for w in weekdagen
        )
    )
    vastlegmoment = timezone.make_aware(
        datetime.combine(bereidingsdatum, groep.vastlegtijd),
        timezone.get_default_timezone(),
    )
    return Bereiding(
        groep=groep,
        bereidingsdatum=bereidingsdatum,
        verkoopdatums=verkoopdatums,
        vastlegmoment=vastlegmoment,
    )


def verkoopdatums_rond(groep: BereidingsGroep, vandaag: date) -> list[date]:
    """Een verkoopdatum per bereiding van ``groep`` die rond ``vandaag`` speelt.

    Geeft voor de bereiding van deze week en die van vorige week elk de eerste
    verkoopdatum, zodat een aanroeper beide bereidingen kan nalopen.
    """
    weekdagen = sorted(
        BereidingsVerkoopdag.objects.filter(tenant=groep.tenant, groep=groep).values_list(
            "weekdag", flat=True
        ),
        key=lambda w: _dagen_na_bereiding(groep.bereidingsweekdag, w),
    )
    if not weekdagen:
        return []
    terug = (vandaag.weekday() - groep.bereidingsweekdag) % 7
    laatste_bereiding = vandaag - timedelta(days=terug)
    eerste = _dagen_na_bereiding(groep.bereidingsweekdag, weekdagen[0])
    return [
        laatste_bereiding - timedelta(days=7) + timedelta(days=eerste),
        laatste_bereiding + timedelta(days=eerste),
    ]
