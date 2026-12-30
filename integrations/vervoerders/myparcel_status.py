"""MyParcel-statuscode naar MadeFlow-zendingstatus (docs/features/verzendkoppeling.md).

Bron: developer.myparcel.nl/api-reference/04.data-types.html, "Shipment status"
(nagelopen 5 okt 2026). Codes die hier ontbreken (1 concept, 10/11 retour, 12-18
printed/credited/expired/cancelled, 30/31 inactive concept) vertalen we niet: de
zending blijft staan waar hij staat.
"""

from __future__ import annotations

from integrations.vervoerders.base import BEZORGD, LABEL_GEMAAKT, ONDERWEG

MYPARCEL_STATUS: dict[int, str] = {
    2: LABEL_GEMAAKT,  # pending - registered (label gemaakt)
    3: ONDERWEG,  # enroute - handed to carrier (eerste scan)
    4: ONDERWEG,  # enroute - sorting
    5: ONDERWEG,  # enroute - distribution
    6: ONDERWEG,  # enroute - customs
    7: BEZORGD,  # delivered - at recipient
    8: BEZORGD,  # delivered - ready for pickup
    9: BEZORGD,  # delivered - package picked up
    19: BEZORGD,  # delivered - at agreed location
    32: ONDERWEG,  # inactive - enroute handed to carrier
    33: ONDERWEG,  # inactive - sorting
    34: ONDERWEG,  # inactive - distribution
    35: ONDERWEG,  # inactive - customs
    36: BEZORGD,  # inactive - at recipient
    37: BEZORGD,  # inactive - ready for pickup
    38: BEZORGD,  # inactive - package picked up
}


def vertaal_myparcel_status(code: int) -> str | None:
    """MadeFlow-status voor een MyParcel-code, of ``None`` als we hem niet vertalen."""
    return MYPARCEL_STATUS.get(code)
