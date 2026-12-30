"""De Ruimte-kolom van de dag-quickview: hoeveel de webshop nog kan, en waarom.

Pure presentatie op de snapshot van de beschikbaarheids-engine
(``AvailabilityInfo`` van de bindende laag); geen eigen telling, zodat het getal
altijd gelijk is aan wat de webshop doet.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.utils.translation import gettext as _

if TYPE_CHECKING:
    from products.services.availability import AvailabilityInfo


def _laag_naam(kind: str | None) -> str:
    """Bindende laag ("day" | "week" | "period" | "pool" | "stock") als woord in de zin."""
    if kind == "day":
        return _("daglimiet")
    if kind == "week":
        return _("weeklimiet")
    if kind == "period":
        return _("periodelimiet")
    if kind == "pool":
        return _("deegpot")
    if kind == "stock":
        return _("voorraad")
    return _("limiet")


def ruimte_uitleg(info: AvailabilityInfo | None) -> tuple[int, str | None]:
    """Return ``(boven_limiet, uitleg)`` voor de Ruimte-badge en zijn ballonnetje.

    Contract:
    * ``boven_limiet`` = geclaimd (besteld + extra) min de bindende limiet, nooit
      negatief; 0 als er geen limiet is.
    * ``uitleg`` is een hele zin voor het ballonnetje, of None zonder limiet.
    * Pot en voorraad zijn fysieke lagen: daar heet het "op", niet "je limiet".
    """
    if info is None:
        return 0, None
    laag = _laag_naam(info.binding_kind)
    boven = max(0, info.ordered - info.capacity)
    fysiek = info.binding_kind in ("pool", "stock")
    if boven and fysiek:
        return (
            boven,
            _("Je %(laag)s is op: %(boven)s meer dan erin past. De webshop verkoopt niets meer.")
            % {"laag": laag, "boven": boven},
        )
    if boven:
        return boven, _(
            "Je bakt %(besteld)s en je %(laag)s is %(cap)s: "
            "%(boven)s boven je limiet. De webshop verkoopt niets meer."
        ) % {"besteld": info.ordered, "laag": laag, "cap": info.capacity, "boven": boven}
    if info.available == 0:
        return 0, _("Vol: je %(laag)s van %(cap)s is bereikt. De webshop verkoopt niets meer.") % {
            "laag": laag,
            "cap": info.capacity,
        }
    return 0, _("De webshop kan nog %(aantal)s verkopen; dat komt uit je %(laag)s.") % {
        "aantal": info.available,
        "laag": laag,
    }
