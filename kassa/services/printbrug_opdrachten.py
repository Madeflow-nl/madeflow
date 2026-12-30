"""Opdrachten uitlenen aan een printbrug en het resultaat verwerken (PLAN_BONPRINTERS C5b, ADR-0024).

Een brug vraagt elke paar seconden om werk. Hij krijgt de wachtende opdrachten met een lease van
``LEASE``: zolang die loopt, krijgt geen andere brug dezelfde opdracht. Meldt hij niets terug, dan
verloopt de lease en pakt de volgende vraag (van welke brug ook) hem op; zo is een tweede brug
vanzelf de reserve. Na ``MAX_POGINGEN`` mislukte pogingen staat de opdracht op ``fout`` en meldt
de kassa het (ADR-0024 Regel 6). Geen gebruikersacties: de brug is een machine.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from kassa.models_bonprinter import BonPrinter, PrintBrug, PrintJob

if TYPE_CHECKING:
    from core.models import Tenant

LEASE = timedelta(seconds=30)
MAX_POGINGEN = 5
# Een la die pas later openspringt wil niemand (productowner 30 nov): een la-puls gaat er alleen kort
# na de tik uit en wordt niet opnieuw geprobeerd.
LA_GELDIG = timedelta(seconds=20)
# Een cadeaubon draagt een geldige code: die mag niet uren later uit een printer komen waar
# niemand bij staat (koude blik trein 5 dec 2026). Daarna staat hij op fout, de kassa meldt het
# en "opnieuw printen" (Geschiedenis, ``CODE_TONEN_UREN``) maakt een nieuwe opdracht.
CADEAUBON_GELDIG = timedelta(minutes=10)
LA = "La"
CADEAUBON = "Cadeaubon"  # zelfde naam als kassa.services.printopdracht.CADEAUBON
MAX_PER_KEER = 10


def haal_opdrachten(*, tenant: Tenant, brug: PrintBrug, app_versie: str = "") -> list[PrintJob]:
    """Leen de oudste wachtende opdrachten uit aan deze brug (hooguit ``MAX_PER_KEER``)."""
    # audit: geen gebruikersactie - machine-poll van de printbrug, elke paar seconden
    nu = timezone.now()
    with transaction.atomic():
        PrintJob.objects.for_tenant(tenant).filter(
            soort=LA, status__in=("wacht", "geleased"), created_at__lt=nu - LA_GELDIG
        ).update(status="fout", foutmelding="te laat", lease_tot=None)
        PrintJob.objects.for_tenant(tenant).filter(
            soort=CADEAUBON,
            status__in=("wacht", "geleased"),
            created_at__lt=nu - CADEAUBON_GELDIG,
        ).update(status="fout", foutmelding="te laat", lease_tot=None, inhoud=b"")
        jobs = list(
            PrintJob.objects.for_tenant(tenant)
            .select_for_update(skip_locked=True, of=("self",))
            .filter(Q(status="wacht") | Q(status="geleased", lease_tot__lt=nu))
            .filter(printer__actief=True, printer__tenant=tenant)
            .select_related("printer")
            .order_by("created_at", "id")[:MAX_PER_KEER]
        )
        for job in jobs:
            job.status = "geleased"
            job.lease_tot = nu + LEASE
            job.brug = brug
            job.pogingen += 1
            job.save(update_fields=["status", "lease_tot", "brug", "pogingen"])
        velden: dict[str, object] = {"laatst_gezien_at": nu}
        if app_versie:
            velden["app_versie"] = app_versie[:40]
        PrintBrug.objects.for_tenant(tenant).filter(pk=brug.pk).update(**velden)
    return jobs


def meld_resultaat(
    *,
    tenant: Tenant,
    brug: PrintBrug,
    job_id: int,
    geprint: bool,
    printerstatus: str = "ok",
    melding: str = "",
) -> PrintJob | None:
    """Verwerk wat de brug meldt. ``None`` als deze brug de opdracht niet (meer) heeft.

    Geprint is een eindpunt. Mislukt gaat terug naar ``wacht`` voor een nieuwe poging, tot
    ``MAX_POGINGEN``; dan ``fout``. De printerstatus komt op de printer (papier op, deksel open).
    """
    # audit: geen gebruikersactie - terugmelding van de printbrug
    nu = timezone.now()
    with transaction.atomic():
        job: PrintJob | None = (
            PrintJob.objects.for_tenant(tenant)
            .select_for_update()
            .filter(pk=job_id, brug=brug, status="geleased")
            .first()
        )
        if job is None:
            return None
        if geprint:
            job.status, job.geprint_at, job.foutmelding = "geprint", nu, ""
        elif job.pogingen >= MAX_POGINGEN or job.soort == LA:
            job.status, job.foutmelding = "fout", melding[:200]
        else:
            job.status, job.foutmelding = "wacht", melding[:200]
        job.lease_tot = None
        if job.soort == CADEAUBON and job.status in ("geprint", "fout"):
            # De bytes van een cadeaubon bevatten de code (geld): niet bewaren na het eindpunt.
            job.inhoud = b""
        job.save(update_fields=["status", "geprint_at", "foutmelding", "lease_tot", "inhoud"])
        BonPrinter.objects.for_tenant(tenant).filter(pk=job.printer_id).update(
            laatste_status=printerstatus, laatst_gezien_at=nu
        )
    return job
