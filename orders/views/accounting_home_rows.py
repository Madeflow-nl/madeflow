"""Rijen voor de lijst "Zonder boeking": de tellingen in de taal van de eigenaar.

Zet de uitkomst van ``accounting_home_check.due_findings`` om in groepen met een
kop, een aanwijzing en klikbare rijen. Leest alleen. Zie
docs/features/afrekenkeuze-bij-afronden.md.
"""

from __future__ import annotations

from typing import Any

from django.urls import reverse
from django.utils.translation import gettext_lazy as _

from orders.services.accounting_home_check import Finding, dagomzet_vandaag, due_findings
from orders.views.order_settlement import OPEN_PARAM

MAX_ROWS = 200

# Per telling: kop en wat de eigenaar ermee doet.
TEXTS = {
    "paid_without_home": (
        _("Betaald, maar niet geboekt"),
        _("Het geld is binnen, maar de omzet staat in geen dagomzet en op geen factuur."),
    ),
    "completed_without_settlement": (
        _("Afgerond zonder afrekening"),
        _("Open de bestelling en kies hoe hij is afgerekend."),
    ),
    "split_child_with_invoice": (
        _("Deel van een betaalde splitsing met een eigen factuur"),
        _("Deze omzet staat dubbel: bij de hoofdbestelling en op een factuur."),
    ),
    "invoice_not_booked": (
        _("Factuur niet in de boekhouding"),
        _("Deze factuur is betaald of verstuurd, maar staat niet in het boekhoudpakket."),
    ),
    "minus_without_plus": (
        _("Uit de dagomzet gehaald, factuur niet geboekt"),
        _("De bestelling is uit de dagomzet gehaald voor een factuur die niet geboekt is."),
    ),
}


def _order_row(order: Any, *, open_choice: bool = False) -> dict[str, Any]:
    url = reverse("orders:detail", kwargs={"order_id": order.pk})
    return {
        "label": order.order_number or str(order.pk),
        "who": order.billing_name or "",
        "date": order.completed_at or order.order_date,
        "amount": order.total,
        "url": f"{url}?{OPEN_PARAM}=1" if open_choice else url,
    }


def _rows(finding: Finding) -> list[dict[str, Any]]:
    # Oudste eerst: wat het langst ligt, staat bovenaan.
    order_field = {"invoice_not_booked": "invoice_date", "minus_without_plus": "date"}.get(
        finding.key, "completed_at"
    )
    rows = finding.rows.order_by(order_field, "pk")[:MAX_ROWS]
    if finding.key == "invoice_not_booked":
        return [
            {
                "label": invoice.invoice_number,
                "who": "",
                "date": invoice.invoice_date,
                "amount": invoice.total_incl_vat,
                "url": reverse("orders:invoice_detail", kwargs={"invoice_id": invoice.pk}),
            }
            for invoice in rows
        ]
    if finding.key == "minus_without_plus":
        return [
            _order_row(c.correction_order) | {"date": c.date, "amount": c.total_incl_vat}
            for c in rows
        ]
    return [
        _order_row(order, open_choice=finding.key == "completed_without_settlement")
        for order in rows
    ]


def home_groups(tenant: Any) -> list[dict[str, Any]]:
    """De gevulde tellingen van vandaag, klaar voor de lijst."""
    groups = []
    for finding in due_findings(tenant, dagomzet_vandaag()):
        count = finding.count()
        if not count:
            continue
        title, hint = TEXTS[finding.key]
        groups.append(
            {
                "key": finding.key,
                "title": title,
                "hint": hint,
                "count": count,
                "total": finding.total(),
                "rows": _rows(finding),
                "more": max(count - MAX_ROWS, 0),
            }
        )
    return groups
