"""Integriteitscontroles voor de boekhoudketen.

Draait 13 checks per tenant en slaat resultaten op in IntegrityCheckResult.
Aanroepbaar via management command (verify_integrity) en via dashboard view.
"""

from __future__ import annotations

import inspect
import logging
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Count, Q, Sum

from core.constants import REVENUE_STATUSES
from orders.services.revenue_selection import completion_day_q, online_q, with_paid_flag

if TYPE_CHECKING:
    from core.models import Tenant

logger = logging.getLogger(__name__)

# Standaard BTW-tarieven in Nederland
_STANDARD_RATES = {Decimal("0"), Decimal("0.0900"), Decimal("0.2100"), None}

# Alle checks in volgorde
_CHECKS = [
    "_check_tax_rate_missing",
    "_check_tax_calc_mismatch",
    "_check_order_total_mismatch",
    "_check_orphan_order",
    "_check_dr_total_mismatch",
    "_check_dr_duplicate",
    "_check_tax_rate_unexpected",
    "_check_invoice_total_mismatch",
    "_check_pending_orders",
    "_check_not_paid_orphan",
    "_check_cancel_hook",
    "_check_tenant_isolation",
    "_check_shipping_no_vat",
]


def run_checks_for_tenant(tenant: Tenant) -> list[Any]:
    """Draai alle integriteitscontroles voor een tenant. Returns lijst van resultaten."""
    from django.utils import timezone as tz

    from orders.models import IntegrityCheckResult, IntegrityCheckRun

    results = []
    for check_name in _CHECKS:
        fn = globals()[check_name]
        result = fn(tenant)
        obj, _created = IntegrityCheckResult.objects.update_or_create(
            tenant=tenant,
            check_id=result["check_id"],
            defaults={
                "status": result["status"],
                "label": result["label"],
                "message": result["message"],
                "detail_count": result.get("detail_count", 0),
                "details_json": result.get("details", [])[:20],
            },
        )
        results.append(obj)

    # Snapshot opslaan in historie
    ok = sum(1 for r in results if r.status == "ok")
    warn = sum(1 for r in results if r.status == "warn")
    fail = sum(1 for r in results if r.status == "fail")
    info = sum(1 for r in results if r.status == "info")
    total = len(results)
    passing = ok + info
    score = round(passing / total * 100) if total > 0 else 0

    IntegrityCheckRun.objects.create(
        tenant=tenant,
        ok_count=ok,
        warn_count=warn,
        fail_count=fail,
        info_count=info,
        score=score,
        results_json=[
            {
                "check_id": r.check_id,
                "status": r.status,
                "label": r.label,
                "message": r.message,
                "detail_count": r.detail_count,
            }
            for r in results
        ],
    )

    # Bewaar max 90 dagen
    from datetime import timedelta

    cutoff = tz.now() - timedelta(days=90)
    IntegrityCheckRun.objects.filter(tenant=tenant, started_at__lt=cutoff).delete()

    return results


def run_fixes_for_tenant(tenant: Tenant) -> list[dict[str, Any]]:
    """Fix automatisch fixbare problemen. Returns lijst van fix-resultaten."""
    fixes = []
    fixes.extend(_fix_tax_rate_missing(tenant))
    fixes.extend(_fix_order_total_mismatch(tenant))
    fixes.extend(_fix_dr_total_mismatch(tenant))
    fixes.extend(_fix_tax_rate_unexpected(tenant))
    return fixes


# ============================================================
# 13 checks
# ============================================================


def _check_tax_rate_missing(tenant: Tenant) -> dict[str, Any]:
    from orders.models import OrderLine

    count = OrderLine.objects.filter(order__tenant=tenant, tax_rate__isnull=True).count()
    return {
        "check_id": "TAX_RATE_MISSING",
        "label": "BTW-tarief ontbreekt",
        "status": "fail" if count > 0 else "ok",
        "message": (
            f"{count} orderlines missen BTW-tarief."
            if count
            else "Alle orderlines hebben een BTW-tarief."
        ),
        "detail_count": count,
    }


def _check_tax_calc_mismatch(tenant: Tenant) -> dict[str, Any]:
    from orders.models import OrderLine

    lines = OrderLine.objects.filter(
        order__tenant=tenant,
        tax_rate__isnull=False,
        total_tax__isnull=False,
    ).select_related("order")

    native_mismatches = 0
    import_mismatches = 0
    details: list[dict[str, Any]] = []

    for ol in lines.iterator():
        expected = ol.total_price * (ol.tax_rate or Decimal("0"))
        if abs((ol.total_tax or Decimal("0")) - expected) > Decimal("0.02"):
            is_import = bool(ol.order.import_reference)
            if is_import:
                import_mismatches += 1
            else:
                native_mismatches += 1
                details.append({"orderline_id": ol.id, "order": str(ol.order_id), "type": "native"})

    total = native_mismatches + import_mismatches
    if native_mismatches > 0:
        status = "fail"
        msg = f"{native_mismatches} native BTW-berekening mismatches."
    elif import_mismatches > 0:
        status = "info"
        msg = f"{import_mismatches} van {total} mismatches zijn WooCommerce imports (bekende afrondingsverschillen)."
    else:
        status = "ok"
        msg = "Alle BTW-berekeningen kloppen."

    return {
        "check_id": "TAX_CALC_MISMATCH",
        "label": "BTW-berekening klopt niet",
        "status": status,
        "message": msg,
        "detail_count": total,
        "details": details,
    }


def _check_order_total_mismatch(tenant: Tenant) -> dict[str, Any]:
    from orders.models import Order
    from orders.services.order_vat import compute_order_totals

    orders = (
        Order.objects.filter(tenant=tenant)
        # Split parents hebben stale totals (lines → kinderen, total ongewijzigd).
        # Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
        .exclude(is_split_parent=True).select_related("customer__price_category")
    )

    native_mismatches = 0
    import_mismatches = 0
    details: list[dict[str, Any]] = []

    # Verwacht totaal per tarief via de centrale module (zelfde methode als
    # order/factuur), zodat de check niet tegen de per-tarief-afronding invecht.
    # Per-order 1 query voor de regels (audit, geen hot path).
    for o in orders.iterator():
        _, _, expected_incl = compute_order_totals(o)
        if expected_incl == Decimal("0.00") and o.total != Decimal("0.00"):
            # Order zonder (telbare) regels: niet flaggen op de afrondmethode.
            continue
        if abs(o.total - expected_incl) > Decimal("0.02"):
            is_import = bool(o.import_reference)
            if is_import:
                import_mismatches += 1
            else:
                native_mismatches += 1
                details.append({"order_id": o.id, "order_number": o.order_number, "type": "native"})

    total = native_mismatches + import_mismatches
    if native_mismatches > 0:
        status = "fail"
        msg = f"{native_mismatches} ordertotalen wijken af."
    elif import_mismatches > 0:
        status = "info"
        msg = f"{import_mismatches} van {total} mismatches zijn WooCommerce imports (bekende afrondingsverschillen)."
    else:
        status = "ok"
        msg = "Alle ordertotalen kloppen."

    return {
        "check_id": "ORDER_TOTAL_MISMATCH",
        "label": "Ordertotaal wijkt af",
        "status": status,
        "message": msg,
        "detail_count": total,
        "details": details,
    }


def _check_orphan_order(tenant: Tenant) -> dict[str, Any]:
    from django.utils import timezone as tz

    from orders.models import Order

    today = tz.now().date()
    orphans = (
        with_paid_flag(
            Order.objects.filter(
                Q(invoice__isnull=True) | Q(invoice__via_dagomzet=True),
                tenant=tenant,
                daily_revenue__isnull=True,
            )
        )
        # Dezelfde regels als de dagomzet-selectie (orders/services/revenue_selection.py):
        # online telt vanaf de besteldag, balie en achteraf betaald pas vanaf de
        # voltooid-dag. Een wachtende contant-order (nog niet 'completed') is dus
        # GEEN orphan.
        .filter(
            online_q(order_date__date__lt=today) | completion_day_q(completed_at__date__lt=today)
        )
        .exclude(import_reference__isnull=False)
        .exclude(import_reference="")
        # Spiegelt de revenue-carve-out (COMMIT_4): de betaalde split-parent is
        # de omzet-drager en HOORT dagomzet te hebben; de paid_via_split_parent-
        # kinderen niet. Sluit dus de kinderen uit i.p.v. de parent, exact gelijk
        # aan generate_daily_revenue. Zie docs/reference/ORDER_SPLIT_INVARIANTS.md
        .exclude(paid_via_split_parent=True)
        # Legacy inverse-split (pre-COMMIT_5): een split-parent zonder eigen dagomzet
        # waarvan de KINDEREN de omzet al dragen (DR op een kind) is geen wees - het
        # geld staat precies 1x geboekt, alleen aan de kind-kant. Nieuwe splits doen
        # dit niet meer (parent draagt + kinderen krijgen de vlag).
        .exclude(is_split_parent=True, split_children__daily_revenue__isnull=False)
        # Interne bestellingen voor eigen verkooppunten zijn nooit omzet; de dagomzet
        # en de nakomers sluiten ze ook uit. Zie docs/features/eigen-verkooppunten.md.
        .exclude(created_via="intern")
    )
    count = orphans.count()
    details = [{"order_id": o.id, "order_number": o.order_number} for o in orphans[:20]]

    return {
        "check_id": "ORPHAN_ORDER",
        "label": "Bestellingen niet verantwoord",
        "status": "fail" if count > 0 else "ok",
        "message": (
            f"{count} orders in omzetstatus zonder dagomzet of factuur."
            if count
            else "Alle orders verantwoord."
        ),
        "detail_count": count,
        "details": details,
    }


def _check_dr_total_mismatch(tenant: Tenant) -> dict[str, Any]:
    from orders.models import DailyRevenue, Order

    drs = DailyRevenue.objects.filter(tenant=tenant, is_correction=False)
    mismatches = 0
    details: list[dict[str, Any]] = []

    for dr in drs.iterator():
        # tenant-unscoped: gescoopt via tenant-gefilterde DailyRevenue
        orders_qs = Order.objects.filter(daily_revenue=dr)
        actual_count = orders_qs.count()
        order_ids = list(orders_qs.values_list("id", flat=True))
        agg = orders_qs.aggregate(
            total_excl=Sum("lines__total_price"),
        )
        actual_total = agg["total_excl"] or Decimal("0")

        # Correctie-aware: een upsell/bijbetaling na boeking (regel toegevoegd of
        # later betaald) leeft als is_correction-DR die naar de order wijst, op een
        # andere dag dan de primaire DR. De grondslag van die order staat dan deels
        # in de primaire DR en deels in correctie-DR's. Tel beide op, anders flagt
        # de check het deel-/cross-day-bedrag vals (zie docs/features/dagomzet-robuust.md).
        corr_excl = DailyRevenue.objects.filter(
            tenant=tenant, is_correction=True, correction_order_id__in=order_ids
        ).aggregate(s=Sum("lines_excl_vat"))["s"] or Decimal("0")
        # Regelsom, niet total_excl_vat: die ligt in de incl-stand afrondingscenten
        # naast de regels (grondslag = betaald min btw, PLAN_DAGOMZET_CENT).
        booked = dr.lines_excl_vat + corr_excl

        # Tolerantie schaalt met het aantal orders: per-tarief-afronding kan per
        # order ~1 cent schelen. Een echt gat (euro's) blijft ruim buiten de marge.
        tolerance = max(Decimal("0.02"), Decimal("0.01") * actual_count)

        count_ok = actual_count == dr.order_count
        total_ok = abs(actual_total - booked) <= tolerance

        if not count_ok or not total_ok:
            mismatches += 1
            details.append(
                {
                    "dr_id": dr.id,
                    "date": str(dr.date),
                    "expected_count": dr.order_count,
                    "actual_count": actual_count,
                }
            )

    return {
        "check_id": "DR_TOTAL_MISMATCH",
        "label": "Dagomzet totaal wijkt af",
        "status": "warn" if mismatches > 0 else "ok",
        "message": (
            f"{mismatches} dagomzetten wijken af." if mismatches else "Alle dagomzetten kloppen."
        ),
        "detail_count": mismatches,
        "details": details,
    }


def _check_dr_duplicate(tenant: Tenant) -> dict[str, Any]:
    from orders.models import DailyRevenue

    dupes = (
        DailyRevenue.objects.filter(tenant=tenant, is_correction=False)
        .values("tenant", "date", "location")
        .annotate(cnt=Count("id"))
        .filter(cnt__gt=1)
    )
    count = dupes.count()
    details = [{"date": str(d["date"]), "location": d.get("location", "")} for d in dupes[:20]]

    return {
        "check_id": "DR_DUPLICATE",
        "label": "Dubbele dagomzet",
        "status": "fail" if count > 0 else "ok",
        "message": (
            f"{count} dubbele dagomzet-combinaties gevonden."
            if count
            else "Geen dubbele dagomzetten."
        ),
        "detail_count": count,
        "details": details,
    }


def _check_tax_rate_unexpected(tenant: Tenant) -> dict[str, Any]:
    from orders.models import OrderLine

    base = OrderLine.objects.filter(order__tenant=tenant, tax_rate__isnull=False).exclude(
        tax_rate__in=[Decimal("0"), Decimal("0.0900"), Decimal("0.2100")]
    )
    # Imports (WooCommerce e.d.) leiden hun effectieve tarief af uit geimporteerde
    # totalen; per-regel-afronding geeft tarieven als 0,0903 i.p.v. 0,0900. Dat is
    # bekende ruis, geen datafout - zelfde carve-out als TAX_CALC_MISMATCH en
    # ORDER_TOTAL_MISMATCH: native blijft 'warn', puur-import zakt naar 'info'.
    native = base.filter(Q(order__import_reference__isnull=True) | Q(order__import_reference=""))
    native_rates = sorted(
        r for r in set(native.values_list("tax_rate", flat=True)) if r is not None
    )
    all_rates = sorted(r for r in set(base.values_list("tax_rate", flat=True)) if r is not None)

    if native_rates:
        status = "warn"
        msg = f"Onverwachte tarieven: {', '.join(str(r) for r in native_rates)}"
        shown = native_rates
    elif all_rates:
        status = "info"
        msg = (
            f"{len(all_rates)} onverwachte tarieven, allemaal WooCommerce imports "
            "(bekende afrondingsverschillen)."
        )
        shown = all_rates
    else:
        status = "ok"
        msg = "Alleen standaard BTW-tarieven."
        shown = []

    return {
        "check_id": "TAX_RATE_UNEXPECTED",
        "label": "Onverwacht BTW-tarief",
        "status": status,
        "message": msg,
        "detail_count": len(shown),
        "details": [{"rate": str(r)} for r in shown],
    }


def _check_invoice_total_mismatch(tenant: Tenant) -> dict[str, Any]:
    from orders.models import Invoice

    invoices = Invoice.objects.filter(tenant=tenant)
    mismatches = 0
    details: list[dict[str, Any]] = []

    for inv in invoices.iterator():
        line_items = inv.line_items or []
        line_sum = sum(
            Decimal(item.get("line_total", "0"))
            for item in line_items
            if item.get("type") != "order_header"
        )
        if abs(inv.total_excl_vat - line_sum) > Decimal("0.02"):
            mismatches += 1
            details.append(
                {"invoice_number": inv.invoice_number, "diff": str(inv.total_excl_vat - line_sum)}
            )

    return {
        "check_id": "INVOICE_TOTAL_MISMATCH",
        "label": "Factuurtotaal wijkt af",
        "status": "warn" if mismatches > 0 else "ok",
        "message": (
            f"{mismatches} factuurtotalen wijken af."
            if mismatches
            else "Alle factuurtotalen kloppen."
        ),
        "detail_count": mismatches,
        "details": details,
    }


def _check_pending_orders(tenant: Tenant) -> dict[str, Any]:
    from orders.models import Order

    if tenant.is_demo:
        return {
            "check_id": "PENDING_ORDERS",
            "label": "Pending bestellingen",
            "status": "info",
            "message": "Demo-tenant — pending orders overgeslagen.",
        }

    count = Order.objects.filter(tenant=tenant, status="pending").count()
    return {
        "check_id": "PENDING_ORDERS",
        "label": "Pending bestellingen",
        "status": "warn" if count > 0 else "ok",
        "message": (
            f"{count} bestellingen met status 'pending'." if count else "Geen pending bestellingen."
        ),
        "detail_count": count,
    }


def _check_not_paid_orphan(tenant: Tenant) -> dict[str, Any]:
    from orders.models import Order

    count = (
        Order.objects.filter(
            Q(invoice__isnull=True) | Q(invoice__via_dagomzet=True),
            tenant=tenant,
            status__in=REVENUE_STATUSES,
            payment_method="not_paid",
            daily_revenue__isnull=True,
        )
        # Een paid_via_split_parent-kind is voldaan via de moeder, geen onbetaalde
        # wees. Defensief: zo'n kind erft een betaalde methode (niet 'not_paid'),
        # maar de exclude borgt fail-closed dat het nooit als orphan telt.
        .exclude(paid_via_split_parent=True).count()
    )

    return {
        "check_id": "NOT_PAID_ORPHAN",
        "label": '"Niet betaald" orders',
        "status": "info",
        "message": (
            f'{count} orders met "niet betaald" zonder DR/factuur.'
            if count
            else 'Geen "niet betaald" orphans.'
        ),
        "detail_count": count,
    }


def _check_cancel_hook(tenant: Tenant) -> dict[str, Any]:
    try:
        from orders.services.order_status import OrderStatusService

        source = inspect.getsource(OrderStatusService._trigger_side_effects)
        has_cancelled = "cancelled" in source
    except Exception:
        has_cancelled = False

    return {
        "check_id": "CANCEL_HOOK",
        "label": "Annuleringshook aangesloten",
        "status": "ok" if has_cancelled else "warn",
        "message": (
            "Annuleringshook actief in _trigger_side_effects."
            if has_cancelled
            else "Annuleringshook niet gevonden in _trigger_side_effects."
        ),
    }


def _check_tenant_isolation(tenant: Tenant) -> dict[str, Any]:
    from orders.models import DailyRevenue

    drs = DailyRevenue.objects.filter(tenant=tenant).order_by("-date")[:100]
    violations = 0
    details: list[dict[str, Any]] = []

    for dr in drs:
        bad = dr.orders.exclude(tenant=tenant).count()
        if bad > 0:
            violations += 1
            details.append({"dr_id": dr.id, "date": str(dr.date), "cross_tenant_orders": bad})

    return {
        "check_id": "TENANT_ISOLATION",
        "label": "Tenant isolatie dagomzet",
        "status": "fail" if violations > 0 else "ok",
        "message": (
            f"{violations} dagomzetten met cross-tenant orders."
            if violations
            else "Tenant-isolatie OK."
        ),
        "detail_count": violations,
        "details": details,
    }


def _check_shipping_no_vat(tenant: Tenant) -> dict[str, Any]:
    from products.models import Product

    count = Product.objects.filter(
        tenant=tenant,
        is_shipping_fee=True,
        vat_category__isnull=True,
    ).count()

    return {
        "check_id": "SHIPPING_NO_VAT",
        "label": "Verzendkosten zonder BTW",
        "status": "warn" if count > 0 else "ok",
        "message": (
            f"{count} verzendkostenproducten zonder BTW-categorie."
            if count
            else "Alle verzendkosten hebben BTW."
        ),
        "detail_count": count,
    }


# ============================================================
# Fix helpers
# ============================================================


def _fix_tax_rate_missing(tenant: Tenant) -> list[dict[str, Any]]:
    """Bereken tax_rate uit total_tax/total_price en sla op."""
    from orders.models import OrderLine

    fixes = []
    lines = OrderLine.objects.filter(order__tenant=tenant, tax_rate__isnull=True).select_related(
        "product__vat_category"
    )
    for ol in lines:
        if ol.total_price and ol.total_tax:
            rate = (ol.total_tax / ol.total_price).quantize(Decimal("0.0001"))
            ol.tax_rate = rate
            ol.save(update_fields=["tax_rate"])
            fixes.append(
                {"check_id": "TAX_RATE_MISSING", "orderline_id": ol.id, "fixed_rate": str(rate)}
            )
        elif ol.product and ol.product.vat_category:
            ol.tax_rate = ol.product.vat_category.rate
            ol.save(update_fields=["tax_rate"])
            fixes.append(
                {
                    "check_id": "TAX_RATE_MISSING",
                    "orderline_id": ol.id,
                    "fixed_rate": str(ol.tax_rate),
                }
            )
    return fixes


def _fix_order_total_mismatch(tenant: Tenant) -> list[dict[str, Any]]:
    """Herbereken order.total + order.total_tax per tarief via de centrale module.

    Zelfde methode als ``order.recalculate_totals`` / de factuur, zodat de fix
    niet tegen de per-tarief-afronding invecht. Split parents worden overgeslagen
    (stale totals by design, zie ORDER_SPLIT_INVARIANTS) - consistent met de check.
    """
    from orders.models import Order
    from orders.services.order_vat import compute_order_totals

    cents = Decimal("0.01")
    fixes = []
    orders = (
        Order.objects.filter(tenant=tenant)
        .exclude(is_split_parent=True)
        .select_related("customer__price_category")
    )
    for o in orders.iterator():
        _, total_vat, expected_incl = compute_order_totals(o)
        if expected_incl == Decimal("0.00") and o.total != Decimal("0.00"):
            continue
        if abs(o.total - expected_incl) > Decimal("0.02"):
            old_total = o.total
            o.total = expected_incl.quantize(cents)
            o.total_tax = total_vat.quantize(cents)
            o.save(update_fields=["total", "total_tax", "updated_at"])
            fixes.append(
                {
                    "check_id": "ORDER_TOTAL_MISMATCH",
                    "order_id": o.id,
                    "old": str(old_total),
                    "new": str(o.total),
                }
            )
    return fixes


def _fix_dr_total_mismatch(tenant: Tenant) -> list[dict[str, Any]]:
    """Regenereer dagomzet voor mismatched records."""
    from orders.models import DailyRevenue, Order
    from orders.services.daily_revenue import generate_daily_revenue

    fixes = []
    drs = DailyRevenue.objects.filter(tenant=tenant, is_correction=False)
    for dr in drs:
        # tenant-unscoped: gescoopt via tenant-gefilterde DailyRevenue
        orders_qs = Order.objects.filter(daily_revenue=dr)
        actual_count = orders_qs.count()
        if actual_count != dr.order_count:
            generate_daily_revenue(tenant, dr.date)
            fixes.append({"check_id": "DR_TOTAL_MISMATCH", "dr_id": dr.id, "date": str(dr.date)})
    return fixes


def _fix_tax_rate_unexpected(tenant: Tenant) -> list[dict[str, Any]]:
    """Normaliseer naar dichtstbijzijnde standaard rate."""
    from orders.models import OrderLine

    standard = [Decimal("0"), Decimal("0.0900"), Decimal("0.2100")]
    fixes = []
    lines = OrderLine.objects.filter(order__tenant=tenant, tax_rate__isnull=False).exclude(
        tax_rate__in=standard
    )
    for ol in lines:
        closest = min(standard, key=lambda s: abs(s - (ol.tax_rate or Decimal(0))))
        old_rate = ol.tax_rate
        ol.tax_rate = closest
        ol.save(update_fields=["tax_rate"])
        fixes.append(
            {
                "check_id": "TAX_RATE_UNEXPECTED",
                "orderline_id": ol.id,
                "old": str(old_rate),
                "new": str(closest),
            }
        )
    return fixes
