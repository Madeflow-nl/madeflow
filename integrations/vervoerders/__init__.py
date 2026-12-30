"""Onzichtbare leiding naar een vervoerder (docs/features/verzendkoppeling.md).

De bakker en de klant zien alleen MadeFlow; MyParcel of een andere vervoerder is
een adapter achter het Protocol ``Vervoerder``. De ``NepAdapter`` doorloopt de hele
flow zonder account (tests en feature-server).
"""

from __future__ import annotations
