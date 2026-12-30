"""TypedDicts for production API responses."""

from __future__ import annotations

from typing import TypedDict


class DagPuntDict(TypedDict):
    """Interne aantallen voor één eigen verkooppunt."""

    naam: str
    aantal: int


class DagProductDict(TypedDict):
    """Single product within a day-API response."""

    product_id: int
    name: str
    # Besteld door klanten; interne bestellingen staan los in ``intern``.
    besteld: int
    extra: int
    # Totaal voor eigen verkooppunten, en per punt (op naam gesorteerd).
    intern: int
    punten: list[DagPuntDict]
    # besteld + extra + intern.
    totaal: int
    # Ligt het deeg vast: zoveel is er besteld boven het deeg (zelf erbij bakken).
    buiten_deeg: int
    capacity: int | None
    capacity_source: str | None
    available: int | None
    # De echte dag-laag (override of vaste daglimiet; 0 blijft 0, None = geen
    # dag-laag), los van welke laag bindt. Voedt het matrix-invoerveld.
    day_capacity: int | None
    # Welke laag bindt ("day" | "week" | "period"); None = geen enkele cap.
    binding_layer: str | None
    # True als de dag-instelling voor deze dag boven een planningslaag uitkomt
    # (override-waarde > weeklimiet of > een dekkende periodelimiet). Voedt het
    # matrix-icoontje "je zit met deze dag boven je weekplan". Op een override-dag
    # kan geen andere laag meer binden (die wint immers), dus binding_layer zegt
    # dit niet meer; dit veld wel.
    over_plan: bool
    # Geclaimd (besteld + extra) boven de bindende limiet, nooit negatief; voedt de
    # rode rand van de Ruimte-badge in de quickview.
    boven_limiet: int
    # Hele zin voor het ballonnetje bij de Ruimte-badge; None zonder limiet.
    ruimte_uitleg: str | None


class DagCategorieDict(TypedDict):
    """Category grouping within a day-API response."""

    categorie_id: int
    name: str
    products: list[DagProductDict]


class DagResponseDict(TypedDict):
    """Top-level response for the dag-API endpoint."""

    date: str
    categories: list[DagCategorieDict]
