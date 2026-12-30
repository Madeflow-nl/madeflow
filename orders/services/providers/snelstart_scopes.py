"""Welke scope SnelStart per aanroep eist (B2B-API v2, ontwikkelaarsportaal, nagelezen 1 dec 2026).

Bron: per operatie de regel "Voor deze operatie zijn de volgende scopes benodigd" op
b2bapi-developer.snelstart.nl. De testtegel heeft alle scopes, dus een proef op de
testadministratie bewijst niets over rechten: alleen deze tabel doet dat.

Elke aanroep die MadeFlow naar SnelStart doet, staat hier met zijn scopes. ``SCOPES`` in
``snelstart_coupling.py`` (wat de klant ziet en waar hij akkoord op geeft) moet precies de
vereniging hiervan zijn; ``orders/tests_snelstart_scopes.py`` bewaakt dat en vindt aanroepen in
de code die hier ontbreken. Komt er een aanroep bij: eerst de scope in het portaal nalezen.
"""

from __future__ import annotations

# (methode, eerste padsegment na /v2/) -> vereiste scopes
CALLS: dict[tuple[str, str], tuple[str, ...]] = {
    ("GET", "companyInfo"): ("settings:read",),
    ("GET", "btwtarieven"): ("settings:read",),
    ("GET", "dagboeken"): ("boekhouden:read",),
    ("GET", "grootboeken"): ("boekhouden:read",),
    ("GET", "grootboekmutaties"): ("boekhouden:read",),
    ("POST", "verkoopboekingen"): ("boekhouden:write",),
    ("GET", "documenten"): ("documenten:read",),
    ("POST", "documenten"): ("boekhouden:write", "documenten:write"),
    ("GET", "kasboekingen"): ("kas:read",),
    ("POST", "kasboekingen"): ("kas:write",),
    ("GET", "relaties"): ("relaties:read",),
    ("POST", "relaties"): ("relaties:write",),
    ("GET", "verkoopfacturen"): ("orders:read",),
    ("POST", "memoriaalboekingen"): ("memoriaal:write",),
    ("GET", "echo"): (),
}


def required_scopes() -> set[str]:
    return {scope for scopes in CALLS.values() for scope in scopes}
