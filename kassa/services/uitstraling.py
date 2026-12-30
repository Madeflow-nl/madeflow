"""Uitstraling van de kassa per zaak (PLAN_KEUZELIJSTEN K5a, ADR-0025).

De zaak kiest een vaste kleurset (nooit een vrije kleur), of het bestaande logo in de kassa
staat, en tegels met foto of alleen tekst. ``uitstraling_voor`` is de fail-safe lezer voor het
kassascherm: een onbekende waarde in de database valt terug op de standaard.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from django.db import transaction

from core.services.activity_log import build_changes, log_activity
from kassa.models import KassaSettings

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

    Actor = AbstractBaseUser | AnonymousUser | None

KLEURSETS = tuple(waarde for waarde, _ in KassaSettings.KLEURSET_CHOICES)
TEGELS = tuple(waarde for waarde, _ in KassaSettings.TEGELS_CHOICES)
VELDEN = ("kleurset", "logo_tonen", "tegels")


@dataclass(frozen=True)
class Uitstraling:
    kleurset: str = "huisstijl"
    logo_tonen: bool = True
    tegels: str = "foto"

    @property
    def klassen(self) -> str:
        """Extra klassen voor <body>: de kleurset (niet bij huisstijl) en tekst-tegels."""
        uit = [] if self.kleurset == "huisstijl" else [f"k-set-{self.kleurset}"]
        if self.tegels == "tekst":
            uit.append("k-tegels-tekst")
        return " ".join(uit)


def uitstraling_voor(instellingen: KassaSettings | None) -> Uitstraling:
    """De uitstraling voor het kassascherm; onbekende waarden worden de standaard."""
    if instellingen is None:
        return Uitstraling()
    standaard = Uitstraling()
    return Uitstraling(
        kleurset=(
            instellingen.kleurset if instellingen.kleurset in KLEURSETS else standaard.kleurset
        ),
        logo_tonen=bool(instellingen.logo_tonen),
        tegels=instellingen.tegels if instellingen.tegels in TEGELS else standaard.tegels,
    )


def zet_uitstraling(
    *,
    tenant: Tenant,
    actor: Actor,
    kleurset: str,
    logo_tonen: bool,
    tegels: str,
    request: HttpRequest | None = None,
) -> KassaSettings:
    """Bewaar kleurset, logo en tegels van de zaak en log de wijziging."""
    if kleurset not in KLEURSETS:
        raise ValueError("Onbekende kleurset.")
    if tegels not in TEGELS:
        raise ValueError("Onbekende keuze voor de tegels.")
    with transaction.atomic():
        instellingen, _ = KassaSettings.objects.select_for_update().get_or_create(tenant=tenant)
        oud = {veld: getattr(instellingen, veld) for veld in VELDEN}
        instellingen.kleurset = kleurset
        instellingen.logo_tonen = logo_tonen
        instellingen.tegels = tegels
        instellingen.save(update_fields=[*VELDEN, "updated_at"])
        log_activity(
            tenant=tenant,
            actor=actor,
            action="kassa_uitstraling_gewijzigd",
            target_type="kassa_settings",
            target_id=instellingen.pk,
            target_label="Uitstraling van de kassa",
            changes=build_changes(oud, {veld: getattr(instellingen, veld) for veld in VELDEN}),
            request=request,
        )
    return instellingen
