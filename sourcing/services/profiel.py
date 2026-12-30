"""Openbaar leveranciersprofiel als één bron voor pagina, markup en feed.

Zie docs/features/winkelpaginas.md, "Herkomst en leverancier". Fail-closed: geen
leverancier, niet openbaar of inactief betekent geen profiel.
"""

from __future__ import annotations

from typing import Any

from sourcing.models import Supplier


def openbaar_profiel(supplier: Supplier | None) -> dict[str, Any] | None:
    """Wat de productpagina over de leverancier mag tonen, of None."""
    if supplier is None or not supplier.openbaar or not supplier.is_active:
        return None
    foto_tonen = bool(supplier.foto) and bool(supplier.foto_maker.strip())
    return {
        "naam": supplier.publieke_naam,
        "plaats": supplier.plaats,
        "tekst": supplier.korte_tekst,
        "bron_url": supplier.bron_url,
        "foto_url": supplier.foto.url if foto_tonen else None,
        "foto_maker": supplier.foto_maker if foto_tonen else "",
        "feiten": [
            {"sleutel": f.sleutel, "waarde": f.waarde, "bron_url": f.bron_url}
            for f in supplier.feiten.all()
        ],
    }
