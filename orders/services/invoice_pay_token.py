"""Publiek betaal-token voor facturen: generator + backfill.

Zelfde principe als ``invoice_pdf_naming.make_pdf_filename``: de betaalpagina
wordt zonder login geserveerd, dus het token is de enige horde en krijgt volle
128-bit entropie. Het token staat in de URL van de betaalpagina en op de
factuur-PDF; het is geen geheim dat roteert, maar wel onraadbaar.
"""

from __future__ import annotations

import uuid
from typing import Any

#: Aantal facturen dat de backfill per ronde in de DB schrijft.
BACKFILL_BATCH_SIZE = 500


def make_pay_token() -> str:
    """Bouw een onraadbaar 32-char hex token (128-bit) voor de betaalpagina.

    Waarheids-contract: elke aanroep levert een nieuw token; nooit afgeleid van
    factuurnummer, tenant of datum (anders is de URL te raden).
    """
    return uuid.uuid4().hex


def backfill_pay_tokens(invoice_model: Any, *, batch_size: int = BACKFILL_BATCH_SIZE) -> int:
    """Geef elke factuur zonder token er alsnog een; retourneert het aantal.

    ``invoice_model`` is bewust ``Any``: de datamigratie geeft het historische
    model uit ``apps.get_model()`` mee, dat geen relatie heeft met de huidige
    ``Invoice``-klasse. Systeem-breed bedoeld (alle tenants), idempotent
    (facturen mét token blijven ongemoeid) en batched zodat een grote tabel de
    migratie niet laat omvallen.
    """
    # tenant-unscoped: schema-migratie over alle tenants, geen request-context
    queryset = invoice_model.objects.filter(pay_token="").order_by("pk")
    total = 0
    while True:
        batch = list(queryset[:batch_size])
        if not batch:
            return total
        for invoice in batch:
            invoice.pay_token = make_pay_token()
        invoice_model.objects.bulk_update(batch, ["pay_token"])
        total += len(batch)
