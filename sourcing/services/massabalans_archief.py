"""Service: bevries de massabalans voor een periode als onveranderlijk archief.

Eén bron, aangeroepen door zowel de cron (C3) als de handmatige "archiveer nu"-knop (C4):
bevriest ``compute_massabalans`` -> JSON (Decimal-veilig) + gerenderde PDF -> ``MassabalansArchief``.

Twee harde invarianten:
- **Reproduceerbaarheid is het hele punt.** Het archief pint de cijfers op exportmoment; latere
  ordermutaties mogen het niet meer raken. Lees daarom bij weergave uit het opgeslagen ``data``-veld
  (``json_naar_regels``) en herbereken nooit.
- **Append-only + fail-closed.** Maakt altijd een nieuwe rij (overschrijft/verwijdert nooit); een
  lege/niet-bio massabalans levert géén archief op (``None``), zodat er geen lege bestanden ontstaan.

Decimals reizen als string door JSON (Decimal-veilig, nooit float -> precisieverlies), spiegelt de
"bedragen als string" van ``orders/models/invoice.py``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.core.files.base import ContentFile
from django.utils import timezone

from core.models import Tenant
from orders.services.invoice_pdf_naming import make_pdf_filename
from sourcing.models import MassabalansArchief
from sourcing.pdf.massabalans_pdf import build_massabalans_pdf
from sourcing.services.massabalans import MassabalansRegel, compute_massabalans
from sourcing.services.massabalans_periode import periode_label, periode_titel
from sourcing.services.versiefouten import verzamel_versiefouten


def regels_naar_json(regels: list[MassabalansRegel]) -> list[dict[str, Any]]:
    """Serialiseer de bevroren regels naar JSON-veilige dicts; Decimals als string."""
    return [
        {
            "ingredient_id": r.ingredient_id,
            "naam": r.naam,
            "ingekocht_g": str(r.ingekocht_g),
            "verbruikt_g": str(r.verbruikt_g),
            "verwacht_g": None if r.verwacht_g is None else str(r.verwacht_g),
            "geteld_g": None if r.geteld_g is None else str(r.geteld_g),
            "drift_g": None if r.drift_g is None else str(r.drift_g),
            "meetbaar": r.meetbaar,
            "drift_status": r.drift_status,
            "begin_g": None if r.begin_g is None else str(r.begin_g),
            "begin_bron": None if r.begin_bron is None else r.begin_bron.isoformat(),
            "drift_sinds": None if r.drift_sinds is None else r.drift_sinds.isoformat(),
        }
        for r in regels
    ]


def json_naar_regels(data: list[dict[str, Any]]) -> list[MassabalansRegel]:
    """Lees de bevroren regels terug uit het ``data``-veld; strings terug naar Decimal."""
    return [
        MassabalansRegel(
            ingredient_id=d["ingredient_id"],
            naam=d["naam"],
            ingekocht_g=Decimal(d["ingekocht_g"]),
            verbruikt_g=Decimal(d["verbruikt_g"]),
            verwacht_g=None if d["verwacht_g"] is None else Decimal(d["verwacht_g"]),
            geteld_g=None if d["geteld_g"] is None else Decimal(d["geteld_g"]),
            drift_g=None if d["drift_g"] is None else Decimal(d["drift_g"]),
            meetbaar=d["meetbaar"],
            drift_status=d["drift_status"],
            # Archieven van vóór 23 nov 2026 hebben geen begin: dan onbekend (append-only, nooit
            # herschrijven).
            begin_g=None if d.get("begin_g") is None else Decimal(d["begin_g"]),
            begin_bron=None if d.get("begin_bron") is None else date.fromisoformat(d["begin_bron"]),
            drift_sinds=(
                None if d.get("drift_sinds") is None else date.fromisoformat(d["drift_sinds"])
            ),
        )
        for d in data
    ]


def archiveer_massabalans(tenant: Tenant, start: date, end: date) -> MassabalansArchief | None:
    """Bevries de massabalans voor ``[start, end]`` als onveranderlijk ``MassabalansArchief``.

    Fail-closed: een lege/niet-bio massabalans levert geen archief op (``None``, niets opgeslagen).
    Append-only: maakt altijd een nieuwe rij, overschrijft/verwijdert nooit. De ``gegenereerd_at``-
    stempel komt via ``timezone.now()`` in de service (determinisme: tests met ``FrozenTimeMixin``).
    """
    # audit: geen gebruikersactie - gedeelde bouwsteen voor cron (systeem) en de
    # "archiveer nu"-knop; de gebruikersactie wordt op het C4-endpoint gelogd.
    with verzamel_versiefouten() as versiefouten:
        regels = compute_massabalans(tenant, start, end)
    if not regels:
        return None

    gegenereerd = timezone.now()
    gegenereerd_tekst = timezone.localtime(gegenereerd).strftime("%d-%m-%Y %H:%M")
    pdf_bytes = build_massabalans_pdf(
        regels,
        bakkerij=tenant.name,
        periode_label=periode_titel(start, end),
        gegenereerd=gegenereerd_tekst,
        versiefouten=versiefouten,
    )

    archief = MassabalansArchief(
        tenant=tenant,
        periode_start=start,
        periode_end=end,
        periode_label=periode_label(start, end),
        gegenereerd_at=gegenereerd,
        data=regels_naar_json(regels),
    )
    bestandsnaam = make_pdf_filename(f"{start.isoformat()}-{end.isoformat()}", prefix="massabalans")
    archief.pdf_file.save(bestandsnaam, ContentFile(pdf_bytes), save=False)
    archief.save()
    return archief
