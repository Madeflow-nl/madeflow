"""Getoonde producttekst controleren vóór een webshoporder ontstaat (COMMIT_49C001).

De browser stuurt per gekozen optie alleen de taal en vertaalversie mee die de catalogus
hem gaf (`shown_options`), nooit tekst. Vóór order, betaling of mail vergelijkt de server
dat per regel met wat hij nu zou tonen, via de ene snapshotmaker uit COMMIT_48. Wijkt iets
af, dan weigert de checkout met de betrokken regels, zodat de klant de actuele tekst
opnieuw ziet en bevestigt. Zonder `shown_options` geldt het oude protocol alleen zolang
de bakkerij haar talenpakket niet heeft vrijgegeven; daarna moet een regel met opties zijn
getoonde versie meesturen, anders volgt dezelfde herbevestiging (COMMIT_49C002).
"""

from __future__ import annotations

from collections.abc import Sequence

from core.language_policy import allowed_languages
from core.models import Tenant
from orders.models.language_snapshot import TextSnapshotError
from orders.services.line_text_snapshot import build_line_text_snapshot
from orders.services.order_create import OrderLineInput
from products.models import Product
from products.services.keuzes import keuzes_op_ids


class ShownTextChanged(Exception):
    """De getoonde tekst klopt niet meer; `lines` zijn de indexen van de betrokken regels."""

    def __init__(self, lines: list[int]) -> None:
        super().__init__("shown_text_changed")
        self.lines = lines


def controleer_getoonde_tekst(
    *, tenant: Tenant, language: str, lines: Sequence[OrderLineInput]
) -> None:
    """Weiger als een meegestuurde getoonde versie niet meer klopt; schrijft niets.

    Waarheids-contract: regels met `shown_options` worden gecontroleerd; na vrijgave van het
    talenpakket telt een regel met opties zonder `shown_options` als gewijzigd. Product en
    opties altijd binnen deze tenant. Een vreemde tenant, een optie van een ander product of
    een afwijkende taal of versie telt als gewijzigd; alle betrokken regels worden genoemd.
    """
    # audit: geen gebruikersactie - controleert alleen vóór het aanmaken.
    vrijgegeven = len(allowed_languages(tenant)) > 1
    gewijzigd = []
    for index, line in enumerate(lines):
        if line.shown_options is None:
            if vrijgegeven and line.selected_option_ids:
                gewijzigd.append(index)
            continue
        if line.product_id is None:
            continue
        product = Product.objects.for_tenant(tenant).filter(pk=line.product_id).first()
        options = (
            sorted(
                keuzes_op_ids(tenant, product, line.selected_option_ids, alleen_actief=False),
                key=lambda o: o.pk,
            )
            if product is not None
            else []
        )
        try:
            if product is None or len(options) != len(set(line.selected_option_ids)):
                raise TextSnapshotError("option_mismatch")
            build_line_text_snapshot(
                tenant=tenant,
                order_language=language,
                product=product,
                options=options,
                shown_options=line.shown_options,
            )
        except TextSnapshotError:
            gewijzigd.append(index)
    if gewijzigd:
        raise ShownTextChanged(gewijzigd)
