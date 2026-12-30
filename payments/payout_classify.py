"""Aansluit-berekening (Blok B, COMMIT_7): de vastgelegde drie-statussen-lat.

Per payout: pas 1 verklaart (buiten-periode-betalingen, refunds, chargebacks,
Mollie-kosten), pas 2 rekent het restverschil, en classificeert volgens de lat
(sluit / sluit met bijzonderheden / onverklaard; onderweg voor nog-niet-uitbetaalde
settlements). De nachtrun is de enige schrijver. Drempels: zie ``RECON_TOLERANCE``
en ``docs/features/reconciliatie.md``. Escalatie + digest volgen in COMMIT_7b.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING

from django.utils import timezone

from alerts.services import AlertService
from core.logging import get_logger
from payments.models import MolliePayout
from payments.payout_ack import acked_payout_keys, is_payout_acked

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)

# Centtolerantie: een restverschil binnen 0,02 telt als sluitend (afronding).
# Vastgelegde lat (akkoord 12 juni 2026); niet stilletjes wijzigen.
RECON_TOLERANCE = Decimal("0.02")

# Escalatie-drempels (vastgelegd): 2 payouts op rij onverklaard, OF cumulatief
# boven 25 euro onverklaard in het lopende kalenderjaar. Per tenant + kalenderjaar.
ESCALATION_CONSECUTIVE = 2
ESCALATION_YEAR_TOTAL = Decimal("25")

_RECON_FIELDS = [
    "reconciliation_status",
    "explained_lines",
    "unexplained_amount",
    "classified_at",
    "updated_at",
]


@dataclass(frozen=True)
class ClassifySummary:
    """Run-samenvatting van de aansluit-berekening voor een tenant."""

    tenant_id: int
    checked: int = 0
    sluit: int = 0
    bijzonderheden: int = 0
    onverklaard: int = 0
    onderweg: int = 0


def _recon_inputs(payout: MolliePayout) -> tuple[Decimal, Decimal, Decimal, Decimal, Decimal]:
    """Lees de aansluit-inputs die de ophaal-service opsloeg (gematcht, facturen, etc.)."""
    recon = (payout.periods or {}).get("reconciliation", {})
    return (
        Decimal(str(recon.get("matched_settlement", "0"))),
        Decimal(str(recon.get("matched_facturen", "0"))),
        Decimal(str(recon.get("buiten_periode", "0"))),
        Decimal(str(recon.get("refunds", "0"))),
        Decimal(str(recon.get("chargebacks", "0"))),
    )


def classify_payout(payout: MolliePayout) -> None:
    """Bereken de aansluit-status van één payout en sla 'm op (de lat)."""
    # Onderweg: nog niet uitbetaald -> neutraal, geen oordeel, geen alarm.
    if payout.status != MolliePayout.STATUS_PAIDOUT:
        payout.reconciliation_status = MolliePayout.RECON_ONDERWEG
        payout.explained_lines = {}
        payout.unexplained_amount = Decimal("0.00")
        payout.classified_at = timezone.now()
        payout.save(update_fields=_RECON_FIELDS)
        return

    matched, matched_facturen, buiten_periode, refunds, chargebacks = _recon_inputs(payout)
    # restverschil = netto op de bank - (gematcht + facturen + buiten-periode +
    # refunds + chargebacks - Mollie-kosten). Refunds/chargebacks zijn al negatief.
    # Facturen zaten vóór payout-match in buiten_periode; ze tellen hier identiek
    # mee (de relabel verandert de rekensom niet, alleen de status).
    toegewezen = (
        matched + matched_facturen + buiten_periode + refunds + chargebacks - payout.cost_amount
    )
    restverschil = payout.net_amount - toegewezen

    # Kosten én betaalde facturen staan in het detail (transparantie), maar tellen
    # niet als 'bijzonderheid' - die zijn normaal/herkend. Bijzonderheden = de écht
    # buiten-MadeFlow-regels (buiten-periode, refunds, chargebacks).
    explained: dict[str, str] = {}
    if matched_facturen != 0:
        explained["facturen"] = str(matched_facturen)
    if buiten_periode != 0:
        explained["buiten_periode"] = str(buiten_periode)
    if refunds != 0:
        explained["refunds"] = str(refunds)
    if chargebacks != 0:
        explained["chargebacks"] = str(chargebacks)
    if payout.cost_amount != 0:
        explained["kosten"] = str(payout.cost_amount)
    heeft_bijzonderheden = bool(buiten_periode or refunds or chargebacks)

    if abs(restverschil) > RECON_TOLERANCE:
        status = MolliePayout.RECON_ONVERKLAARD
        unexplained = restverschil
    elif heeft_bijzonderheden:
        status = MolliePayout.RECON_BIJZONDERHEDEN
        unexplained = Decimal("0.00")
    else:
        status = MolliePayout.RECON_SLUIT
        unexplained = Decimal("0.00")

    payout.reconciliation_status = status
    payout.explained_lines = explained
    payout.unexplained_amount = unexplained
    payout.classified_at = timezone.now()
    payout.save(update_fields=_RECON_FIELDS)


def _is_escalated(payouts: list[MolliePayout], acked: dict[str, Decimal]) -> bool:
    """Patroon-melding-drempel: 2 op rij onverklaard óf cumulatief >25 euro dit jaar.

    ``payouts`` is meest-recent-eerst (``Meta.ordering`` ``-settled_at, -created_at``)
    en al tot één tenant gescoped. Een door een ack gedempte onverklaarde payout telt
    niet mee (verklaard = geen oploop). Het kalenderjaar via ``settled_at.year`` zodat de
    teller nooit over jaren heen telt.
    """

    def _unexplained(p: MolliePayout) -> bool:
        return p.reconciliation_status == MolliePayout.RECON_ONVERKLAARD and not is_payout_acked(
            p, acked
        )

    recent = payouts[:ESCALATION_CONSECUTIVE]
    two_in_row = len(recent) == ESCALATION_CONSECUTIVE and all(_unexplained(p) for p in recent)
    year = timezone.localdate().year
    cumulative = sum(
        (
            abs(p.unexplained_amount)
            for p in payouts
            if _unexplained(p) and p.settled_at is not None and p.settled_at.year == year
        ),
        Decimal("0.00"),
    )
    return two_in_row or cumulative > ESCALATION_YEAR_TOTAL


def classify_payouts_for_tenant(tenant: Tenant) -> ClassifySummary:
    """Classificeer alle payouts van een tenant en werk de mismatch-alert bij.

    De nachtrun is de enige schrijver. Een onverklaard verschil blijft staan tot een
    her-run aantoonbaar sluit; de open alert volgt het count/sum-totaal en markeert
    een patroon (2 op rij / >25 euro per jaar) - de operator-digest (`_payout_statuses`)
    leest die alert.
    """
    acked = acked_payout_keys(tenant)
    counts = {
        MolliePayout.RECON_SLUIT: 0,
        MolliePayout.RECON_BIJZONDERHEDEN: 0,
        MolliePayout.RECON_ONVERKLAARD: 0,
        MolliePayout.RECON_ONDERWEG: 0,
    }
    # De alert telt alleen onverklaarde verschillen die NIET verklaard (gedempt) zijn;
    # counts[] houdt de rauwe classificatie (logging/summary), de status blijft eerlijk.
    alert_count = 0
    alert_total = Decimal("0.00")
    classified: list[MolliePayout] = []
    for payout in MolliePayout.objects.for_tenant(tenant):
        classify_payout(payout)
        counts[payout.reconciliation_status] += 1
        classified.append(payout)
        if payout.reconciliation_status == MolliePayout.RECON_ONVERKLAARD and not is_payout_acked(
            payout, acked
        ):
            alert_count += 1
            alert_total += abs(payout.unexplained_amount)

    AlertService.create_or_update_payout_mismatch_alert(
        tenant,
        count=alert_count,
        total=alert_total,
        escalated=_is_escalated(classified, acked),
    )

    summary = ClassifySummary(
        tenant_id=tenant.pk,
        checked=len(classified),
        sluit=counts[MolliePayout.RECON_SLUIT],
        bijzonderheden=counts[MolliePayout.RECON_BIJZONDERHEDEN],
        onverklaard=counts[MolliePayout.RECON_ONVERKLAARD],
        onderweg=counts[MolliePayout.RECON_ONDERWEG],
    )
    logger.info(
        "mollie_payout_classify",
        extra={
            "tenant": tenant.pk,
            "checked": summary.checked,
            "sluit": summary.sluit,
            "bijzonderheden": summary.bijzonderheden,
            "onverklaard": summary.onverklaard,
        },
    )
    return summary
