"""Wat de kassa over de bonprinters moet laten zien (PLAN_BONPRINTERS C7, ADR-0024 Regel 6).

Printen breekt nooit een verkoop, dus een storing moet zichtbaar zijn op het scherm: een printer
zonder papier, een soort zonder printer, of geen printbrug die de bonnen ophaalt. Een zaak zonder
actieve printers krijgt niets te zien (de meeste bakkerijen) en kost één query.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING

from django.utils import timezone
from django.utils.translation import gettext as _

from kassa.models import KassaSettings, ProductieSoort
from kassa.models_bonprinter import BonPrinter, PrintBrug, PrintJob
from kassa.services.bonroute import printers_voor

if TYPE_CHECKING:
    from core.models import Tenant
    from kassa.models import KassaTrustedDevice

# De app vraagt elke paar seconden om opdrachten; twee minuten stil is echt weg.
BRUG_STIL_NA = timedelta(minutes=2)
# Een bon die zo lang wacht, komt niet uit de printer.
BON_TE_LANG_NA = timedelta(minutes=1)


@dataclass
class PrintStatus:
    actief: bool = False
    klantbon: str = "vragen"
    kan_la_open: bool = False
    meldingen: list[str] = field(default_factory=list)

    def als_dict(self) -> dict[str, object]:
        return {
            "actief": self.actief,
            "klantbon": self.klantbon,
            "kan_la_open": self.kan_la_open,
            "meldingen": self.meldingen,
        }


def _printer_meldingen(printers: list[BonPrinter]) -> list[str]:
    teksten = {
        "papier_op": _("%(naam)s: papier op"),
        "deksel_open": _("%(naam)s: deksel open"),
        "onbereikbaar": _("%(naam)s: niet bereikbaar"),
    }
    return [
        teksten[p.laatste_status] % {"naam": p.naam}
        for p in printers
        if p.laatste_status in teksten
    ]


def _zonder_printer(tenant: Tenant, apparaat: KassaTrustedDevice | None) -> list[str]:
    soorten: list[ProductieSoort | None] = [None, *ProductieSoort.objects.for_tenant(tenant)]
    return [
        _("Geen printer voor %(soort)s") % {"soort": s.naam if s else _("de klantbon")}
        for s in soorten
        if not printers_voor(tenant, s, apparaat)
    ]


def _brug_meldingen(tenant: Tenant) -> list[str]:
    nu = timezone.now()
    gezien = (
        PrintBrug.objects.for_tenant(tenant)
        .filter(revoked_at__isnull=True, laatst_gezien_at__gte=nu - BRUG_STIL_NA)
        .exists()
    )
    if not gezien:
        return [_("Geen printbrug gezien: start de kassa-app op het printtoestel.")]
    wachtend = (
        PrintJob.objects.for_tenant(tenant)
        .filter(status="wacht", created_at__lt=nu - BON_TE_LANG_NA)
        .count()
    )
    if wachtend:
        return [_("%(aantal)s bon(nen) wachten op de printer.") % {"aantal": wachtend}]
    return []


def voor_kassa(tenant: Tenant, apparaat: KassaTrustedDevice | None = None) -> PrintStatus:
    """De stand van het printen voor dit kassatoestel."""
    printers = list(BonPrinter.objects.for_tenant(tenant).filter(actief=True).order_by("naam"))
    if not printers:
        return PrintStatus()
    instellingen = KassaSettings.objects.filter(tenant=tenant).first()
    return PrintStatus(
        actief=True,
        klantbon=instellingen.klantbon_printen if instellingen else "vragen",
        kan_la_open=any(p.heeft_kassalade for p in printers),
        meldingen=[
            *_printer_meldingen(printers),
            *_zonder_printer(tenant, apparaat),
            *_brug_meldingen(tenant),
        ],
    )
