"""Uitbetalingen-scherm (Blok B, COMMIT_8): per Mollie-payout sluit/sluit-niet.

Read-only backoffice-view (owner-only) onder Rapportage. Leest uitsluitend de
opgeslagen classificatie van de nachtrun - geen herberekening, geen Mollie-call.
Opbouw exact naar ``docs/plans/PLAN_FASE5_RECONCILIATIE_MOCKUP.html`` (v2 groen).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import pgettext

from core.mixins import role_required
from core.models import TenantStaff
from payments.forms import PayoutAckForm, PayoutListForm
from payments.models import MolliePayout
from payments.mollie_oauth import is_mollie_connected
from payments.payout_ack import acked_payout_keys, acknowledge_payout, is_payout_acked

_PER_PAGE = 25
_TOLERANCE = Decimal("0.02")

_BADGE_CLASS = {
    MolliePayout.RECON_SLUIT: "badge--success",
    MolliePayout.RECON_BIJZONDERHEDEN: "badge--success",
    MolliePayout.RECON_ONVERKLAARD: "badge--danger",
    MolliePayout.RECON_ONDERWEG: "badge--neutral",
}


def _status_label(payout: MolliePayout) -> str:
    """Weergave van de aansluitstatus in de taal van het scherm (de waarde zelf blijft de sleutel)."""
    status = payout.reconciliation_status
    if status == MolliePayout.RECON_ONDERWEG:
        return pgettext("uitbetaling", "Onderweg")
    if status == MolliePayout.RECON_SLUIT:
        return pgettext("uitbetaling", "Sluit")
    if status == MolliePayout.RECON_BIJZONDERHEDEN:
        return _("Sluit met bijzonderheden")
    if status == MolliePayout.RECON_ONVERKLAARD:
        return _("Onverklaard verschil")
    return str(payout.get_reconciliation_status_display())


def _dec(value: Any) -> Decimal:
    return Decimal(str(value or "0"))


def _day_rows(payout: MolliePayout) -> list[dict[str, Any]]:
    """Per-dag-regels voor het detail: MadeFlow-omzet vs wat in de uitbetaling zit."""
    matched: dict[str, Any] = (payout.periods or {}).get("matched_days", {})
    rows: list[dict[str, Any]] = []
    for date_iso in sorted(matched):
        day = matched[date_iso]
        local = _dec(day.get("amount"))
        settlement = _dec(day.get("settlement"))
        rows.append(
            {
                "date": date.fromisoformat(date_iso),
                "local": local,
                "settlement": settlement,
                "afwijkend": abs(local - settlement) > _TOLERANCE,
            }
        )
    return rows


def _verschil_dag(day_rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """De afwijkende dag met het grootste verschil ('het verschil zit op X')."""
    afwijkend = [r for r in day_rows if r["afwijkend"]]
    if not afwijkend:
        return None
    return max(afwijkend, key=lambda r: abs(r["local"] - r["settlement"]))


def _to_view(payout: MolliePayout, acked: dict[str, Decimal]) -> dict[str, Any]:
    """Map een MolliePayout naar de template-context (geen herberekening).

    Een verklaard (gedempt) onverklaard-verschil oogt afgehandeld: verzachte badge,
    label "Verklaard", geen rode bedrag-/conclusie-weergave en geen "Dit klopt"-knop.
    ``reconciliation_status`` blijft ongewijzigd (de ack is de demper, niet de status).
    """
    days = _day_rows(payout)
    explained: dict[str, Any] = payout.explained_lines or {}
    status = payout.reconciliation_status
    is_verklaard = is_payout_acked(payout, acked)
    is_onverklaard_open = status == MolliePayout.RECON_ONVERKLAARD and not is_verklaard
    return {
        "id": payout.pk,
        "settlement_id": payout.settlement_id,
        "settled_at": payout.settled_at,
        "periode_first": days[0]["date"] if days else None,
        "periode_last": days[-1]["date"] if days else None,
        "days_total_local": sum((d["local"] for d in days), Decimal("0.00")),
        "days_total_settlement": sum((d["settlement"] for d in days), Decimal("0.00")),
        "gross": payout.gross_amount,
        "cost": payout.cost_amount,
        "net": payout.net_amount,
        "status_label": _("Verklaard") if is_verklaard else _status_label(payout),
        "badge_class": (
            "badge--success" if is_verklaard else _BADGE_CLASS.get(status, "badge--neutral")
        ),
        "is_onderweg": status == MolliePayout.RECON_ONDERWEG,
        "is_onverklaard": is_onverklaard_open,
        "is_verklaard": is_verklaard,
        "is_bijzonderheden": status == MolliePayout.RECON_BIJZONDERHEDEN,
        "unexplained": abs(payout.unexplained_amount),
        "days": days,
        "verschil_dag": _verschil_dag(days) if is_onverklaard_open else None,
        "facturen": _facturen(payout),
        "deductions": _deductions(payout.cost_amount, explained),
        "buiten_periode": _dec(explained.get("buiten_periode")),
    }


def _facturen(payout: MolliePayout) -> list[dict[str, Any]]:
    """Per betaalde factuur in deze payout een regel (uit de opgeslagen recon-data).

    Leest de per-stuk-lijst die de nachtsync wegschreef (``reconciliation.facturen``)
    - staat al op het record, dus geen extra view-query.
    """
    recon: dict[str, Any] = (payout.periods or {}).get("reconciliation", {})
    return [
        {
            "label": _("Factuur %(nummer)s") % {"nummer": f["nummer"]},
            "bedrag": _dec(f.get("bedrag")),
        }
        for f in recon.get("facturen", [])
    ]


def _deductions(cost: Decimal, explained: dict[str, Any]) -> list[dict[str, Any]]:
    """Aftrekposten 'ingehouden door Mollie' als positieve bedragen (template zet '-')."""
    lines: list[dict[str, Any]] = []
    if cost:
        lines.append({"label": _("Transactiekosten"), "amount": cost})
    refunds = _dec(explained.get("refunds"))
    if refunds:
        lines.append({"label": _("Terugbetaling"), "amount": abs(refunds)})
    chargebacks = _dec(explained.get("chargebacks"))
    if chargebacks:
        lines.append({"label": _("Chargeback"), "amount": abs(chargebacks)})
    return lines


def _cumulatief_onverklaard(tenant: Any, year: int, acked: dict[str, Decimal]) -> Decimal:
    """Som van de onverklaarde verschillen (magnitude) in het lopende kalenderjaar.

    Sluit verklaarde-onveranderde verschillen uit (consistent met de alert-telling): een
    verschil telt niet als er een ack is met ``accepted_value`` gelijk aan het bedrag.
    """
    rows = (
        MolliePayout.objects.for_tenant(tenant)
        .filter(
            reconciliation_status=MolliePayout.RECON_ONVERKLAARD,
            settled_at__year=year,
        )
        .values_list("settlement_id", "unexplained_amount")
    )
    return sum(
        (abs(amount) for sid, amount in rows if acked.get(sid) != amount),
        Decimal("0.00"),
    )


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def uitbetalingen(request: HttpRequest) -> HttpResponse:
    """Uitbetalingen-overzicht: per Mollie-payout het sluit/sluit-niet-oordeel.

    POST verklaart een onverklaard verschil via ``PayoutAckForm`` -> ``acknowledge_payout``
    -> PRG (geen ``next``-param, dus geen open-redirect-oppervlak).
    """
    tenant = request.tenant  # type: ignore[attr-defined]

    if request.method == "POST":
        form = PayoutAckForm(request.POST, tenant=tenant)
        if form.is_valid():
            acknowledge_payout(
                tenant,
                form.cleaned_data["settlement_id"],
                user=request.user,
                request=request,
            )
        return redirect("orders:payout_uitbetalingen")

    acked = acked_payout_keys(tenant)
    paginator = Paginator(MolliePayout.objects.for_tenant(tenant), _PER_PAGE)
    page_obj = paginator.get_page(PayoutListForm(request.GET).page_number)
    year = timezone.localdate().year

    context = {
        "coupled": is_mollie_connected(tenant),
        # Alleen een ja/nee-vlag: de sleutel zelf gaat nooit naar de template.
        "mollie_key_set": bool(tenant.mollie_api_key),
        "rows": [_to_view(p, acked) for p in page_obj],
        "page_obj": page_obj,
        "total_count": paginator.count,
        "cumulatief": _cumulatief_onverklaard(tenant, year, acked),
    }
    return render(request, "payments/uitbetalingen.html", context)
