"""SnelStart: een kastelling als kasboeking in het kasdagboek van de la (PLAN_KASLADES 6d).

Per telling één kasboeking, boekstuk ``MFT<telling>``:
- de afdracht naar de bank: geld uit de kas, debet kruisposten;
- een tekort: geld uit de kas, debet kasverschillen; een overschot: geld in de kas, credit
  kasverschillen.
Het kasdagboek is dat van de la (``kasla_journals``), of anders dat van de dagomzet. Opzoeken en
boeken gaan via dezelfde aanroepen als de dagomzet (``/kasboekingen``).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers import snelstart_kasla as kasla
from orders.services.providers import snelstart_setup as ss
from orders.services.providers.contract import (
    DeliveryNotSent,
    DeliveryRefused,
    FoundBooking,
    ListBooking,
)

KASVERSCHIL_KEY = "kasverschil_account"
KRUISPOSTEN_KEY = "kruisposten_account"
_ZERO = Decimal("0")


def kastelling_boekstuk(number: int) -> str:
    return f"MFT{int(number)}"


def setup_missing(config: Any) -> list[str]:
    """Wat er aan de inrichting ontbreekt om tellingen te boeken; de dagomzet hangt er niet van af."""
    setup = ss.current_setup(config)
    accounts = {a["id"]: a for a in ss._lists(config)["accounts"]}
    errors = []
    for key, label in ((KRUISPOSTEN_KEY, "kruisposten"), (KASVERSCHIL_KEY, "kasverschillen")):
        account = accounts.get(str(setup.get(key) or ""))
        if account is None or not ss._usable(account) or not ss._knows(account, ss.NO_VAT):
            errors.append(f"Kies in de inrichting de rekening voor {label} (zonder btw).")
    return errors


def build(config: Any, entry: Any) -> ListBooking:
    """De kasboeking voor deze telling. Puur: geen aanroep naar SnelStart."""
    from orders.services.providers.snelstart_daily_revenue import _guid, _line, amounts_of

    if entry.tenant_id != config.tenant_id:
        raise AccountingSyncError("SnelStart kastelling: de regel is van een andere bakkerij.")
    setup = ss.current_setup(config)
    content = entry.content or {}
    la = str(content.get("kaslade") or "")
    journal = _guid(kasla.eigen_journal(setup, la) or setup.get("revenue_journal"), "kasdagboek")
    afdracht = Decimal(str(content.get("afdracht") or "0"))
    verschil = Decimal(str(content.get("verschil") or "0"))
    description = f"Kastelling MadeFlow {entry.booking_date.isoformat()}"
    lines = []
    if afdracht:
        lines.append(
            _line(description, str(setup[KRUISPOSTEN_KEY]), afdracht, ss.NO_VAT, revenue=False)
        )
    if verschil:
        # Overschot (positief) staat credit, tekort (negatief) debet.
        lines.append(
            _line(description, str(setup[KASVERSCHIL_KEY]), verschil, ss.NO_VAT, revenue=True)
        )
    uit = afdracht - verschil
    payload = {
        "datum": f"{entry.booking_date.isoformat()}T00:00:00",
        "boekstuk": kastelling_boekstuk(entry.source),
        "omschrijving": description,
        "dagboek": {"id": journal},
        "grootboekBoekingsRegels": lines,
        "btwBoekingsregels": [],
        "bedragOntvangen": float(-uit) if uit < 0 else 0,
        "bedragUitgegeven": float(uit) if uit > 0 else 0,
    }
    return ListBooking(
        administration=str((config.credentials or {}).get("selected_admin_id") or ""),
        journal=journal,
        number=int(entry.source),
        booking_date=entry.booking_date,
        amounts=amounts_of(payload),
        payload=payload,
        label=kastelling_boekstuk(entry.source),
    )


def find(config: Any, booking: ListBooking) -> FoundBooking | None:
    from orders.services.providers import snelstart_daily_revenue as rev

    rows = rev._rows(config, kastelling_boekstuk(booking.number), booking.journal)
    if not rows:
        return None
    if len(rows) > 1:
        raise DeliveryRefused(
            f"Boekstuk {kastelling_boekstuk(booking.number)} staat {len(rows)} keer in SnelStart; "
            "haal de dubbele boeking daar weg."
        )
    reference = str(rows[0].get("id") or "")
    if not rev._GUID.match(reference):
        raise AccountingSyncError("SnelStart gaf een kasboeking zonder leesbaar id terug")
    row = rev._read_one(config, reference)
    try:
        day = date.fromisoformat(str(row.get("datum") or "")[:10])
    except ValueError:
        day = date.min
    return FoundBooking(reference=reference, booking_date=day, amounts=rev.amounts_of(row))


def post(config: Any, booking: ListBooking) -> str:
    from orders.services.providers import snelstart_daily_revenue as rev

    if booking.administration != str((config.credentials or {}).get("selected_admin_id") or ""):
        raise DeliveryNotSent("SnelStart: de administratie is gewisseld")
    return rev._post(config, booking.payload)
