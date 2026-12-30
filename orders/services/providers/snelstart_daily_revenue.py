"""Dagomzet in SnelStart vanaf de boekingenlijst: één kasboeking per boekingsregel.

Boekvorm (proeven 24 nov 2026, zie docs/plans/PLAN_SNELSTART_LIJST.md):
- per omzetrekening en btw-soort de grondslag (credit, bij een min-saldo debet);
- per tarief een btw-regel ``AfTeDragenBtwType`` met het btw-bedrag uit de regel. SnelStart neemt
  dat bedrag ongewijzigd over; MadeFlow is hier leidend;
- niet-contante boekgroepen debet op hun tussenrekening; contant is ``bedragOntvangen`` (of
  ``bedragUitgegeven`` bij een min-saldo), nooit allebei;
- het boekstuk is ``MF`` + het id van de dagomzet. SnelStart weigert een dubbel boekstuk niet:
  opzoeken op boekstuk vóór boeken is de rem.

Dit bestand rondt niets af: de bedragen komen uit de boekingsregel.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

import requests

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from core.exceptions import AccountingSyncError
from orders.services.providers import snelstart_kasla as kasla
from orders.services.providers.contract import (
    DeliveryNoAnswer,
    DeliveryNotSent,
    DeliveryRefused,
    FoundBooking,
    ListBooking,
)
from orders.services.providers.exact_setup import rate_key
from orders.services.providers.snelstart_setup import (
    CASH_GROUP,
    NO_VAT,
    ROLE_FOR_METHOD,
    TIP_KEY,
    VAT_KIND_FOR_RATE,
    VOUCHER_ROLE,
    current_setup,
)

ENTRIES = "kasboekingen"
MAX_NUMBER = 99_999_999
VAT_TYPE = "AfTeDragenBtwType"
CASH_KEY = "kas"
_ZERO = Decimal("0")
_GUID = re.compile(r"^[0-9a-fA-F-]{36}$")


def boekstuk(number: int) -> str:
    return f"MF{int(number)}"


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _dec(value: Any) -> Decimal:
    try:
        return Decimal(str(value if value is not None else "0"))
    except InvalidOperation as exc:
        raise AccountingSyncError(f"SnelStart: onleesbaar bedrag {value!r}") from exc


def _guid(value: Any, what: str) -> str:
    text = str(value or "")
    if not _GUID.match(text):
        raise AccountingSyncError(f"SnelStart dagomzet: geen geldig {what} ingesteld.")
    return text


def _checked_number(config: Any, entry: Any) -> int:
    if entry.tenant_id != config.tenant_id:
        raise AccountingSyncError("SnelStart dagomzet: de regel is van een andere bakkerij.")
    number = int(entry.source)
    if number <= 0 or number > MAX_NUMBER:
        raise AccountingSyncError("SnelStart dagomzet: geen geldig boekstuknummer.")
    return number


def _revenue(
    content: dict[str, Any], setup: dict[str, Any]
) -> tuple[dict[tuple[str, str], Decimal], dict[str, Decimal]]:
    """Per (omzetrekening, btw-soort) de grondslag en per btw-soort het btw-bedrag."""
    vat_setup = setup.get("vat") or {}
    tip = setup.get(TIP_KEY) or {}
    bases: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    vats: dict[str, Decimal] = defaultdict(Decimal)
    for line in content.get("lines") or []:
        key = rate_key(line["rate"])
        kind = VAT_KIND_FOR_RATE.get(key)
        if kind is None:
            raise AccountingSyncError(
                f"SnelStart dagomzet: tarief {Decimal(key) * 100:.0f}% wordt niet ondersteund."
            )
        base, vat = _dec(line["base"]), _dec(line["vat"])
        if kind == NO_VAT and vat != 0:
            raise AccountingSyncError("SnelStart dagomzet: btw-bedrag op een regel van 0%.")
        if str(line["ledger_category"]) == GIFT_VOUCHER_LEDGER_CATEGORY:
            # Verkochte cadeaubon: tegoed op de bonrekening, zonder btw (COMMIT_22).
            bases[(_voucher_account(setup), NO_VAT)] += base
            continue
        is_tip = (
            bool(tip.get("account"))
            and kind == NO_VAT
            and str(line["ledger_category"]) == str(tip.get("category") or "")
        )
        account = (
            str(tip["account"])
            if is_tip
            else str((vat_setup.get(key) or {}).get("revenue_account") or "")
        )
        if not account:
            raise AccountingSyncError(
                f"SnelStart dagomzet: geen omzetrekening ingesteld voor {Decimal(key) * 100:.0f}%."
            )
        bases[(account, kind)] += base
        if kind != NO_VAT:
            vats[kind] += vat
    return bases, vats


def _voucher_account(setup: dict[str, Any]) -> str:
    """De rekening voor nog te leveren tegoedbonnen; fail-closed als hij niet is ingericht."""
    account = str((setup.get("payment_accounts") or {}).get(VOUCHER_ROLE) or "")
    if not account:
        raise AccountingSyncError(
            "SnelStart dagomzet: geen rekening ingesteld voor cadeaubonnen (nog te leveren tegoed)."
        )
    return account


def _payments(content: dict[str, Any], setup: dict[str, Any]) -> tuple[dict[str, Decimal], Decimal]:
    """Per tussenrekening het bedrag, en apart het contante bedrag."""
    accounts = setup.get("payment_accounts") or {}
    totals: dict[str, Decimal] = defaultdict(Decimal)
    cash = _ZERO
    for pay in content.get("payments") or []:
        amount = _dec(pay["amount"])
        group = str(pay["group"])
        if group == CASH_GROUP and kasla.eigen_journal(setup, str(pay.get("kaslade") or "")):
            # Contant uit een andere la: via de tussenrekening, de la boekt het zelf (kasla).
            totals[kasla.transit_account(setup)] += amount
            continue
        if group == CASH_GROUP:
            cash += amount
            continue
        account = accounts.get(ROLE_FOR_METHOD.get(group, group))
        if not account:
            raise AccountingSyncError(
                f"SnelStart dagomzet: geen rekening ingesteld voor betaalwijze '{group}'."
            )
        totals[str(account)] += amount
    return totals, cash


def _line(
    description: str, account: str, amount: Decimal, kind: str, *, revenue: bool
) -> dict[str, Any]:
    """Eén grootboekregel; omzet staat credit, betalingen debet. Per regel één kant (BOE-0076)."""
    side_credit = (amount > 0) if revenue else (amount < 0)
    value = float(abs(amount))
    return {
        "omschrijving": description,
        "grootboek": {"id": account},
        "btwSoort": kind,
        **({"credit": value} if side_credit else {"debet": value}),
    }


def amounts_of(payload: dict[str, Any]) -> dict[str, Decimal]:
    """De vergelijkbare vorm van een kasboeking: per rekening en soort, per btw-tarief, de kas.

    Credit telt negatief, debet positief. Werkt op wat wij sturen en op wat SnelStart teruggeeft.
    """
    amounts: dict[str, Decimal] = defaultdict(Decimal)
    for line in payload.get("grootboekBoekingsRegels") or []:
        account = str((line.get("grootboek") or {}).get("id") or "")
        key = f"gb|{account}|{line.get('btwSoort') or ''}"
        amounts[key] += _dec(line.get("debet") or 0) - _dec(line.get("credit") or 0)
    for line in payload.get("btwBoekingsregels") or []:
        key = f"btw|{line.get('type') or ''}|{line.get('tarief') or ''}"
        amounts[key] += _dec(line.get("debet") or 0) - _dec(line.get("credit") or 0)
    amounts[CASH_KEY] += _dec(payload.get("bedragOntvangen") or 0) - _dec(
        payload.get("bedragUitgegeven") or 0
    )
    # Geen afronding (btw-bewaker): 46.1 uit JSON en 46.10 uit de regel zijn als Decimal gelijk.
    return {k: v for k, v in amounts.items() if v != 0}


def build_list_booking(config: Any, entry: Any) -> ListBooking:
    """De kasboeking voor deze boekingsregel. Puur: geen aanroep naar SnelStart."""
    number = _checked_number(config, entry)
    setup = current_setup(config)
    journal = _guid(setup.get("revenue_journal"), "kasdagboek")
    content = entry.content or {}
    bases, vats = _revenue(content, setup)
    paid, cash = _payments(content, setup)
    revenue_total = sum(bases.values(), _ZERO) + sum(vats.values(), _ZERO)
    if sum(paid.values(), _ZERO) + cash != revenue_total:
        raise AccountingSyncError(
            f"SnelStart dagomzet sluit niet: betaald {_money(sum(paid.values(), _ZERO) + cash)}, "
            f"omzet inclusief btw {_money(revenue_total)}."
        )
    label = "Correctie dagomzet" if entry.kind == "correction" else "Dagomzet"
    description = f"{label} MadeFlow {entry.revenue_date.isoformat()}"
    lines = [
        _line(description, account, base, kind, revenue=True)
        for (account, kind), base in sorted(bases.items())
        if base != 0
    ] + [
        _line(description, account, amount, NO_VAT, revenue=False)
        for account, amount in sorted(paid.items())
        if amount != 0
    ]
    vat_lines = [
        {
            "type": VAT_TYPE,
            "tarief": kind,
            **({"credit": float(v)} if v > 0 else {"debet": float(-v)}),
        }
        for kind, v in sorted(vats.items())
        if v != 0
    ]
    payload = {
        "datum": f"{entry.booking_date.isoformat()}T00:00:00",
        "boekstuk": boekstuk(number),
        "omschrijving": description,
        "dagboek": {"id": journal},
        "grootboekBoekingsRegels": lines,
        "btwBoekingsregels": vat_lines,
        "bedragOntvangen": float(cash) if cash > 0 else 0,
        "bedragUitgegeven": float(-cash) if cash < 0 else 0,
    }
    la_bedragen = kasla.la_bedragen(content, setup)
    if la_bedragen:
        payload[kasla.NEVEN_KEY] = kasla.la_payloads(
            setup, number, f"{entry.booking_date.isoformat()}T00:00:00", description, la_bedragen
        )
    admin = str((config.credentials or {}).get("selected_admin_id") or "")
    return ListBooking(
        administration=admin,
        journal=journal,
        number=number,
        booking_date=entry.booking_date,
        amounts=amounts_of(payload),
        payload=payload,
        label=boekstuk(number),
    )


def _limited(resp: requests.Response) -> bool:
    """Te veel aanroepen: 429 (snelheid), of 403 "Out of call volume quota" (quotum per periode,
    leesproef 24 nov 2026). Allebei zijn een limiet, geen geweigerde toegang."""
    if resp.status_code == 429:
        return True
    return resp.status_code == 403 and "quota" in (resp.text or "").lower()


def _limit_error(resp: requests.Response) -> DeliveryNotSent:
    wait = str(resp.headers.get("Retry-After") or "") if hasattr(resp, "headers") else ""
    hint = f"; opnieuw over {wait} s" if wait.isdigit() else ""
    return DeliveryNotSent(f"SnelStart: te veel aanroepen{hint}", rate_limited=True)


def _refused_for(resp: requests.Response) -> DeliveryRefused:
    text = resp.text[:300]
    return DeliveryRefused(
        f"SnelStart weigerde ({resp.status_code}): {text}",
        access_denied=resp.status_code in (401, 403),
    )


def _call(config: Any, method: str, path: str, **kwargs: Any) -> requests.Response:
    """Eén aanroep. Een fout vóór het versturen (token, verbinding) is ``DeliveryNotSent``."""
    from orders.services.providers.snelstart import (
        SNELSTART_API_BASE,
        _get_headers,
        _request_with_retry,
    )

    try:
        headers = _get_headers(config)
    except AccountingSyncError as exc:
        raise DeliveryNotSent(str(exc)) from exc
    try:
        return _request_with_retry(
            method, f"{SNELSTART_API_BASE}/{path}", headers, config, **kwargs
        )
    except AccountingSyncError as exc:
        if getattr(exc, "status_code", None) == 401:
            raise DeliveryRefused(str(exc), access_denied=True) from exc
        raise DeliveryNotSent(str(exc)) from exc


def find_list_booking(config: Any, booking: ListBooking) -> FoundBooking | None:
    """Zoek de kasboeking op boekstuk en dagboek. ``None``: hij staat er aantoonbaar niet.

    SnelStart geeft zonder leesrecht een 403, geen lege lijst: leeg is dus echt leeg.
    """
    journal = _guid(booking.journal, "kasdagboek")
    rows = _rows(config, boekstuk(booking.number), journal)
    if not rows:
        return None
    for neven in booking.payload.get(kasla.NEVEN_KEY) or []:
        if not _rows(config, neven["boekstuk"], neven["dagboek"]["id"]):
            return None  # een la-boeking ontbreekt: boeken vult hem aan
    if len(rows) > 1:
        raise DeliveryRefused(
            f"Boekstuk {boekstuk(booking.number)} staat {len(rows)} keer in SnelStart; "
            "haal de dubbele boeking daar weg."
        )
    reference = str(rows[0].get("id") or "")
    if not _GUID.match(reference):
        raise AccountingSyncError("SnelStart gaf een kasboeking zonder leesbaar id terug")
    row = _read_one(config, reference)
    try:
        day = date.fromisoformat(str(row.get("datum") or "")[:10])
    except ValueError:
        day = date.min
    return FoundBooking(reference=reference, booking_date=day, amounts=amounts_of(row))


def _rows(config: Any, number: str, journal: str) -> list[dict[str, Any]]:
    """De kasboekingen met dit boekstuk in dit dagboek (leeg: aantoonbaar niet)."""
    try:
        resp = _call(
            config, "GET", ENTRIES, params={"$filter": f"Boekstuk eq '{number}'"}, timeout=30
        )
    except requests.RequestException as exc:
        raise DeliveryNotSent(f"SnelStart opzoeken mislukt: {exc}") from exc
    if _limited(resp):
        raise _limit_error(resp)
    if resp.status_code in (401, 403):
        raise _refused_for(resp)
    if resp.status_code != 200:
        raise DeliveryNotSent(f"SnelStart opzoeken mislukt: {resp.status_code}")
    try:
        return [r for r in resp.json() if str((r.get("dagboek") or {}).get("id")) == journal]
    except (ValueError, TypeError, AttributeError) as exc:
        raise DeliveryNotSent("SnelStart gaf bij opzoeken geen leesbare lijst") from exc


def _read_one(config: Any, reference: str) -> dict[str, Any]:
    """Eén kasboeking volledig. De lijst geeft btw-soort en btw-type niet goed terug
    (leesproef 24 nov 2026: btwSoort leeg, type TeVorderen); de losse boeking wel."""
    try:
        resp = _call(config, "GET", f"{ENTRIES}/{reference}", timeout=30)
    except requests.RequestException as exc:
        raise DeliveryNotSent(f"SnelStart teruglezen mislukt: {exc}") from exc
    if _limited(resp):
        raise _limit_error(resp)
    if resp.status_code in (401, 403):
        raise _refused_for(resp)
    if resp.status_code != 200:
        raise DeliveryNotSent(f"SnelStart teruglezen mislukt: {resp.status_code}")
    try:
        row = resp.json()
    except ValueError as exc:
        raise DeliveryNotSent("SnelStart gaf de kasboeking niet leesbaar terug") from exc
    if not isinstance(row, dict) or str(row.get("id") or "") != reference:
        raise DeliveryNotSent("SnelStart gaf een andere kasboeking terug")
    return row


def post_list_booking(config: Any, booking: ListBooking) -> str:
    """Boek en geef het id in SnelStart terug. Elke fout zegt of er iets verstuurd kan zijn.

    Met la-boekingen (kasla): alleen wat nog ontbreekt, de hoofdboeking eerst.
    """
    if booking.administration != str((config.credentials or {}).get("selected_admin_id") or ""):
        raise DeliveryNotSent("SnelStart: de administratie is gewisseld")
    neven = booking.payload.get(kasla.NEVEN_KEY) or []
    if not neven:
        return _post(config, booking.payload)
    hoofd = {k: v for k, v in booking.payload.items() if k != kasla.NEVEN_KEY}
    bestaand = _rows(config, boekstuk(booking.number), booking.journal)
    reference = str(bestaand[0].get("id") or "") if bestaand else _post(config, hoofd)
    for la_payload in neven:
        if not _rows(config, la_payload["boekstuk"], la_payload["dagboek"]["id"]):
            _post(config, la_payload)
    return reference


def _post(config: Any, payload: dict[str, Any]) -> str:
    """Eén kasboeking plaatsen; geeft het id."""
    try:
        resp = _call(config, "POST", ENTRIES, json=payload, timeout=30)
    except requests.ConnectTimeout as exc:
        raise DeliveryNotSent(f"SnelStart niet bereikbaar: {exc}") from exc
    except requests.RequestException as exc:
        raise DeliveryNoAnswer(f"SnelStart gaf geen antwoord: {exc}") from exc
    if _limited(resp):
        raise _limit_error(resp)
    if 400 <= resp.status_code < 500:
        raise _refused_for(resp)
    if resp.status_code >= 500:
        raise DeliveryNoAnswer(f"SnelStart serverfout {resp.status_code}")
    try:
        reference = str(resp.json().get("id") or "")
    except (ValueError, AttributeError) as exc:
        raise DeliveryNoAnswer("SnelStart gaf na boeken geen leesbaar antwoord") from exc
    if not _GUID.match(reference):
        raise DeliveryNoAnswer("SnelStart gaf na boeken geen id terug")
    return reference
