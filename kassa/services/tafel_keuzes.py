"""Keuzes van een tafelregel wijzigen (PLAN_KEUZELIJSTEN COMMIT_28, ADR-0025).

Eigen module zodat ``tafelplan.py`` (1000 regels) niet groeit. Een regel met andere keuzes is een
andere regel (eigen prijs en momentopname): de nieuwe regel komt erbij via de tafel-bijbestelling
(``add_lines_to_table``, met de keuzeregels) en daarna gaat de oude eraf (``edit_table_lines``).
Alles in één transactie: weigert de server de nieuwe keuzes, dan blijft de oude regel staan.

Fail-closed: alleen een regel van de lopende bestelling van deze tafel, en niet als hij al naar
de keuken of bar is gegaan (dan staat hij al op een productiebon; zet een nieuwe regel bij).
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.db import transaction
from django.utils.translation import gettext as _

from kassa.models import Table
from kassa.services.tafelplan import TableError, add_lines_to_table, edit_table_lines
from orders.utils import keuze_tekst
from products.models import PriceCategory
from products.services.keuzes import keuzelijsten_json, keuzes_voor

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from core.models import Tenant
    from orders.models import Order


def wijzig_tafelregel_keuzes(
    *,
    tenant: Tenant,
    actor: User,
    table_id: int,
    line_id: int,
    keuzes: list[dict[str, int]],
    idempotency_key: UUID,
) -> dict[str, Any]:
    """Vervang de keuzes van één tafelregel; geeft het antwoord van de tafel terug."""
    # audit: geen gebruikersactie - beide stappen loggen zelf (bijbestelling en tafel corrigeren)
    with transaction.atomic():
        table = Table.objects.for_tenant(tenant).select_for_update().filter(pk=table_id).first()
        order = table.current_order if table else None
        if order is None:
            raise TableError(_("Deze tafel heeft geen lopende bestelling."))
        regel = order.lines.filter(pk=line_id, product__isnull=False).first()
        if regel is None:
            raise TableError(_("Deze regel hoort niet bij deze tafel."))
        if regel.productie_verstuurd_aantal:
            raise TableError(_("Deze regel is al naar de keuken of bar. Zet een nieuwe regel bij."))
        oud = sorted(
            (int(o["id"]), int(o.get("aantal") or 1)) for o in regel.selected_options or []
        )
        if oud == sorted((int(k["keuze_id"]), int(k.get("aantal", 1))) for k in keuzes):
            raise TableError(_("Er is niets gewijzigd."))
        uit = add_lines_to_table(
            tenant=tenant,
            actor=actor,
            table_id=table_id,
            lines=[{"product_id": regel.product_id, "quantity": regel.quantity, "keuzes": keuzes}],
            idempotency_key=idempotency_key,
        )
        # Opnieuw lezen: de nieuwe regel kan bij een gelijke regel zijn opgeteld.
        blijven = [
            {"line_id": r.pk, "quantity": r.quantity} for r in order.lines.exclude(pk=regel.pk)
        ]
        uit = edit_table_lines(tenant=tenant, actor=actor, table_id=table_id, lines=blijven)
    return uit


def keuzedata_per_regel(order: Order) -> dict[int, dict[str, Any]]:
    """Per regel-id: de lijsten voor het keuzeblad, de gekozen keuzes en de keuzetekst.

    Voor het tafelpaneel (tik op een regel opent het keuzeblad). Alleen regels van een product met
    keuzelijsten; de meerprijs volgt de standaardcategorie van de zaak, net als de kassa.
    Vaste queries: regels met product, de standaardcategorie, en ``keuzes_voor`` (drie).
    """
    regels = list(
        order.lines.filter(product__isnull=False).select_related(
            "product__parent", "product__vat_category"
        )
    )
    if not regels:
        return {}
    categorie = PriceCategory.objects.filter(tenant_id=order.tenant_id, is_default=True).first()
    per_product = keuzes_voor([r.product for r in regels if r.product], categorie)
    uit: dict[int, dict[str, Any]] = {}
    for regel in regels:
        lijsten = per_product.get(int(regel.product_id or 0)) or []
        product = regel.product
        if not lijsten or product is None:
            continue
        rate = product.vat_category.rate if product.vat_category else Decimal("0")
        gekozen = [o for o in regel.selected_options or [] if o.get("lijst_id")]
        uit[regel.pk] = {
            "keuzelijsten": keuzelijsten_json(lijsten, rate),
            "keuzes": [
                {"keuze_id": int(o["id"]), "aantal": int(o.get("aantal") or 1)} for o in gekozen
            ],
            "keuze_tekst": ", ".join(keuze_tekst(o) for o in gekozen),
            "bewerkbaar": not regel.productie_verstuurd_aantal,
        }
    return uit


def verrijk_tafelbon(*, tenant: Tenant, table_id: int, bon: dict[str, Any]) -> dict[str, Any]:
    """Zet de keuzedata bij de regels van een tafelbon (``table_receipt``), voor het tafelpaneel."""
    table = Table.objects.for_tenant(tenant).filter(pk=table_id).first()
    order = table.current_order if table else None
    if order is None:
        return bon
    keuzedata = keuzedata_per_regel(order)
    for regel in bon.get("regels", []):
        regel.update(keuzedata.get(regel.get("line_id") or 0, {}))
    return bon
