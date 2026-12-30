"""Mandje-regel (payload-dict) naar :class:`OrderLineInput`: één gedeelde bron.

Alle toonbank-kanalen (contant, pin, QR aan de kassa, self-service-ophaalpunt)
sturen dezelfde regel-vorm de engine in. Die omzetting hoort op één plek: liep
ze uiteen, dan accepteerde de buitendeur een regel die het pad erachter niet
aankon. Precies zo ontstond de QR-storing van 25 juli 2026: de kassa-serializer
liet een vrije regel door, maar het QR-pad greep rechtstreeks naar
``line["product_id"]`` en gooide een ``KeyError``.

Waarheids-contract:

- Een regel is OF een **productregel** (``product_id``) OF een **vrije regel**
  (``free_amount`` plus een tarief-bron), nooit beide. Deze mapper kiest op
  ``free_amount``; de XOR zelf wordt fail-closed afgedwongen door
  ``orders.services.order_create._validate_lines``.
- Een vrije regel is aan de toonbank altijd **inclusief btw** (B2C) en draagt het
  ``amount_cap``-plafond mee. Het plafond wordt niet hier afgedwongen maar in
  ``orders.services.free_line`` (single source), zodat elke caller dezelfde
  grens krijgt.
- ``amount_cap=None`` betekent "geen plafond meegegeven". Kanalen met een vrij
  bedrag horen er altijd één door te geven; de kassa haalt 'm uit
  ``kassa.services.checkout.effective_free_amount_cap``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from orders.services.order_create import OrderLineInput

if TYPE_CHECKING:
    from decimal import Decimal


def line_input_from_payload(
    line: dict[str, Any], *, amount_cap: Decimal | None = None, momentopname: bool = False
) -> OrderLineInput:
    """Map één mandje-regel naar een ``OrderLineInput`` (product OF vrij bedrag).

    Zie de module-docstring voor het contract. ``amount_cap`` geldt alleen voor
    een vrije regel en wordt door ``free_line`` gehandhaafd.

    ``keuzes`` (``[{keuze_id, aantal}]``, ADR-0025) gaat voor ``selected_option_ids``. Met
    ``momentopname`` (offline afgerekend, nagestuurd) gelden de keuzeregels niet: een verkoop
    die al betaald is, wordt nooit geweigerd.
    """
    if line.get("free_amount") is not None:
        return OrderLineInput(
            free_amount=line["free_amount"],
            quantity=line.get("quantity", 1),  # bedrag is PER STUK; aantal bv. 4x statiegeld
            incl_vat=True,  # toonbank = B2C: het ingetikte bedrag is INCL
            preset_id=line.get("preset_id"),
            vat_category_id=line.get("vat_category_id"),
            description=line.get("description", ""),
            amount_cap=amount_cap,
        )
    keuzes = line.get("keuzes")
    return OrderLineInput(
        product_id=line["product_id"],
        quantity=line.get("quantity", 1),
        selected_option_ids=list(line.get("selected_option_ids", [])),
        keuzes=(
            None
            if keuzes is None
            else [(int(k["keuze_id"]), int(k.get("aantal", 1))) for k in keuzes]
        ),
        keuzes_regels=not momentopname,
        custom_text=line.get("custom_text"),
    )
