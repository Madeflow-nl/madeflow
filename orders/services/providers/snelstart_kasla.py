"""SnelStart: contant uit een andere la als eigen kasboeking (PLAN_KASLADES COMMIT_4b).

SnelStart staat in een kasboeking geen regel toe op de kasrekening van een ander kasdagboek
(BOE-0075). Daarom (keuze eigenaar 1 dec 2026, 1a):
- een la zonder eigen kasdagboek in de inrichting telt als de standaardla: zijn contant gaat
  gewoon in de hoofdboeking (plan COMMIT_5);
- de hoofdboeking in het kasdagboek van de dagomzet zet contant uit een la met een eigen
  kasdagboek als betaling op de tussenrekening uit de inrichting (``kasla_tussen``), net als pin;
- per la volgt een eigen kasboeking in het kasdagboek van die la (``kasla_journals``): geld
  ontvangen in die kas, credit dezelfde tussenrekening. Boekstuk ``MF<bron>K<la>``.

Een regel is pas "gevonden" als de hoofdboeking en alle la-boekingen er staan; boeken plaatst
alleen wat nog ontbreekt. Zo boekt een onderbroken run nooit dubbel.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

from core.exceptions import AccountingSyncError

LA_JOURNALS_KEY = "kasla_journals"
TRANSIT_KEY = "kasla_tussen"
NEVEN_KEY = "_neven"  # niet naar SnelStart: de la-boekingen bij deze hoofdboeking
_ZERO = Decimal("0")


def eigen_journal(setup: dict[str, Any], la: str) -> str:
    """Het eigen kasdagboek van deze la, of leeg: dan telt de la als de standaardla (COMMIT_5)."""
    journal = str((setup.get(LA_JOURNALS_KEY) or {}).get(la) or "")
    return "" if journal == str(setup.get("revenue_journal") or "") else journal


def la_bedragen(content: dict[str, Any], setup: dict[str, Any]) -> dict[str, Decimal]:
    """Per la met een eigen kasdagboek het contant uit de boekingsregel."""
    from orders.services.providers.snelstart_setup import CASH_GROUP

    per: dict[str, Decimal] = defaultdict(Decimal)
    for pay in content.get("payments") or []:
        la = str(pay.get("kaslade") or "")
        if la and eigen_journal(setup, la) and str(pay["group"]) == CASH_GROUP:
            per[la] += Decimal(str(pay["amount"]))
    return {la: v for la, v in per.items() if v != 0}


def transit_account(setup: dict[str, Any]) -> str:
    account = str(setup.get(TRANSIT_KEY) or "")
    if not account:
        raise AccountingSyncError(
            "SnelStart dagomzet: kies in de inrichting de tussenrekening voor contant uit andere kassalades."
        )
    return account


def la_boekstuk(number: int, la: str) -> str:
    return f"MF{int(number)}K{la}"


def la_payloads(
    setup: dict[str, Any], number: int, datum: str, description: str, bedragen: dict[str, Decimal]
) -> list[dict[str, Any]]:
    """De kasboekingen per la met een eigen kasdagboek."""
    payloads = []
    for la, bedrag in sorted(bedragen.items()):
        journal = eigen_journal(setup, la)
        payloads.append(
            {
                "datum": datum,
                "boekstuk": la_boekstuk(number, la),
                "omschrijving": f"{description} (contant naar de kassalade)",
                "dagboek": {"id": journal},
                "grootboekBoekingsRegels": [
                    {
                        "omschrijving": description,
                        "grootboek": {"id": transit_account(setup)},
                        "btwSoort": "Geen",
                        **({"credit": float(bedrag)} if bedrag > 0 else {"debet": float(-bedrag)}),
                    }
                ],
                "btwBoekingsregels": [],
                "bedragOntvangen": float(bedrag) if bedrag > 0 else 0,
                "bedragUitgegeven": float(-bedrag) if bedrag < 0 else 0,
            }
        )
    return payloads
