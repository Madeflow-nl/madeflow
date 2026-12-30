"""Kanaal-onafhankelijke bon-renderservice voor kassa-verkopen.

De render (``build_receipt_context`` + ``render_receipt_html``) is losgekoppeld
van het verzenden (``send_receipt_email``), zodat een papieren printbon of de
Mollie-terminal-bon later een nieuw kanaal is dat dezelfde context/render
hergebruikt - geen herbouw. E-mail is de eerste consument (COMMIT_4).
"""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.template.loader import render_to_string
from django.utils import timezone

from orders.services.korting_weergave import korting_op_order

if TYPE_CHECKING:
    from orders.models import Order

_PAYMENT_LABELS = {
    "contant": "Contant",
    "pin": "Pin",
    "ccv": "Pin",
    "mollie": "Online",
    "bitcoin": "Bitcoin",
    "cod": "Bij afhalen",
    "cadeaubon": "Cadeaubon",
}


def _fmt(amount: Decimal | None) -> str:
    """Format een bedrag als Nederlandse string, bv. '12,50'."""
    return f"{amount or Decimal('0.00'):.2f}".replace(".", ",")


def _betaalnaam(order: Order, methode: str) -> str:
    """Naam van één betaalwijze; Mollie aan de kassa heet zoals Mollie hem meldt (iDEAL, ...)."""
    if methode == "mollie" and order.created_via == "kassa":
        from payments.methode_naam import online_betaalnaam

        return online_betaalnaam(order)
    return _PAYMENT_LABELS.get(methode, methode or "")


def _betaalwijze(order: Order) -> str:
    """De betaalwijze op de bon; in delen betaald noemt elk deel met zijn bedrag."""
    from orders.services.daily_revenue import verdeling_gemengd

    delen = verdeling_gemengd([order]).get(order.pk) or {}
    if len(delen) > 1:
        return ", ".join(f"{_betaalnaam(order, m)} {_fmt(b)}" for m, b in delen.items())
    return _betaalnaam(order, order.payment_method)


def _keuzes_op_klantbon(order: Order, regels: list[Any]) -> Callable[[Any, dict[str, Any]], bool]:
    """Welke gekozen keuzes op de klantbon mogen (koppeling ``op_klantbon``, ADR-0025).

    Eén query voor de hele bon. Een oude regel zonder ``lijst_id``, of een lijst die niet meer
    aan het product hangt, komt op de bon: verbergen is alleen een bewuste keuze.
    """
    from products.models import ProductKeuzelijst

    hoofd = {r.pk: (r.product.parent_id or r.product_id) for r in regels if r.product}
    if not any(o.get("lijst_id") for r in regels for o in (r.selected_options or [])):
        return lambda line, optie: True
    verborgen = set(
        ProductKeuzelijst.objects.filter(
            tenant_id=order.tenant_id, product_id__in=set(hoofd.values()), op_klantbon=False
        ).values_list("product_id", "lijst_id")
    )

    def mag(line: Any, optie: dict[str, Any]) -> bool:
        return (hoofd.get(line.pk), optie.get("lijst_id")) not in verborgen

    return mag


def _keuze_op_bon(optie: dict[str, Any]) -> dict[str, str]:
    """Naam (met "2x") en de meerprijs incl. btw zoals op de regel gerekend, of leeg bij 0."""
    from orders.utils import keuze_tekst

    aantal = int(optie.get("aantal") or 1)
    prijs = Decimal(str(optie.get("price_incl") or optie.get("price") or "0")) * aantal
    return {"tekst": keuze_tekst(optie), "bedrag": _fmt(prijs) if prijs else ""}


def build_receipt_context(order: Order) -> dict[str, Any]:
    """Bouw de kanaal-onafhankelijke bon-data voor een order.

    Bevat alleen wat een bon nodig heeft (regels, totalen, betaalmethode,
    bakkerij-naam). Geen marketing-chrome (CTA's, FAQ) - een bon is een bon.
    """
    tenant = order.tenant
    regels = list(order.lines.select_related("product").all())
    op_bon = _keuzes_op_klantbon(order, regels)
    lines = [
        {
            "name": line.product.name if line.product else (line.line_description or ""),
            "quantity": line.quantity,
            "keuzes": [_keuze_op_bon(o) for o in (line.selected_options or []) if op_bon(line, o)],
            "line_total": _fmt(
                (line.total_price or Decimal("0.00")) + (line.total_tax or Decimal("0.00"))
            ),
        }
        for line in regels
    ]
    korting = korting_op_order(
        order, sum((line.promo_discount or Decimal("0") for line in regels), Decimal("0"))
    )
    return {
        "subject": f"Bon - {tenant.name}" if tenant else "Bon",
        "bakkerij_naam": tenant.name if tenant else "",
        "order_number": order.order_number or "",
        "order_date": timezone.localtime(order.order_date) if order.order_date else None,
        "lines": lines,
        "subtotal_excl": _fmt(order.total_excl_vat),
        "vat": _fmt(order.vat_amount),
        "total_incl": _fmt(order.total_incl_vat),
        "payment_label": _betaalwijze(order),
        # Al verrekend in de regels; de bon toont alleen "waarvan" (PLAN_KASSA_ACTIECODES).
        "korting_label": korting.label if korting else "",
        "korting_bedrag": _fmt(korting.bedrag_incl) if korting else "",
    }


def build_receipt_mail_context(order: Order) -> dict[str, Any]:
    """De boncontext voor de bonmail: de bon plus de codes van in deze verkoop verkochte cadeaubonnen.

    Bewust niet in ``build_receipt_context``: die voedt ook de bedankpagina en de geprinte
    klantbon, en een boncode is geld. De koper krijgt hem per mail (en op de cadeaubon zelf).
    """
    context = build_receipt_context(order)
    context["cadeaubonnen"] = []
    if order.tenant.gift_vouchers_enabled:
        from vouchers.services.issuance import vouchers_for_order

        context["cadeaubonnen"] = [
            {
                "code": bon.code,
                "bedrag": _fmt(bon.initial_amount),
                "geldig_tot": bon.valid_until,
            }
            for bon in vouchers_for_order(order)
        ]
    return context


def render_receipt_html(order: Order) -> str:
    """Render de bon naar HTML (pure render; ook bruikbaar voor print/PDF later)."""
    return render_to_string("kassa/receipt_email.html", build_receipt_context(order))


def send_receipt_email(order: Order, to_email: str) -> bool:
    """Verstuur de bon per e-mail. Geen e-mail bekend -> niets doen (geen crash).

    Hergebruikt ``notifications.services.send_email`` (rendert template, maakt
    HTML+plain, past tenant-Mailgun-routing toe en verstuurt). Blijft bestaan
    als directe weg/fallback; de kassa-flows enqueuen via ``enqueue_receipt``.
    """
    if not to_email:
        return False
    from notifications.services import send_email

    return send_email(
        template_name="kassa/receipt_email.html",
        context=build_receipt_mail_context(order),
        recipient_email=to_email,
        tenant=order.tenant,
        order=order,
        email_type="kassa_receipt",
        order_id=order.pk,
    )


def enqueue_receipt(order: Order, to_email: str) -> bool:
    """Zet de bon in de email-queue (garantie + dead-letter). True = geaccepteerd.

    Returnt False bij een leeg adres (niets te versturen); anders enqueuet het na
    transactie-commit (`order-receipt:<id>`-key) en returnt True - "geaccepteerd,
    de klant ontvangt 'm in de mailbox". De caller weet zo synchroon dat de bon
    is aangenomen, zonder op de echte verzending te wachten (die loopt async).
    """
    if not to_email:
        return False

    from django.db import transaction

    from notifications.email_queue.enqueue import enqueue

    tenant_id = order.tenant_id
    order_id = order.pk

    transaction.on_commit(
        lambda: enqueue(
            tenant_id=tenant_id,
            mail_type="kassa_receipt",
            recipient=to_email,
            context_ids={"order_id": order_id},
            idempotency_key=f"receipt:{order_id}",
        )
    )
    return True
