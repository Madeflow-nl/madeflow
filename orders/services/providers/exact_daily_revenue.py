"""Dagomzet in Exact Online vanaf de boekingenlijst: één kasboeking per boekingsregel.

Boekvorm (PLAN_EXACT_KASBOEK, proef 7 dec 2026 in kasboek 10 van de testadministratie):
- de dag komt in het kasboek van de klant. De kas is de rekening van dat kasboek: contant krijgt
  geen eigen regel en blijft dus in de kas;
- een positief bedrag is geld de kas in, een negatief bedrag geld de kas uit. Omzet per tarief
  staat er positief als bedrag inclusief btw met een inclusief-code (Exact rekent de btw zelf);
  elke niet-contante boekgroep (pin, online, cadeaubon) gaat negatief naar haar eigen rekening;
- het boekstuknummer kiest Exact. Een eigen nummer schuift de nummering van de boekhouder op, en
  zijn volgende handboeking botst dan met de onze (proef 7 dec). MadeFlow vindt de boeking terug
  op een afgesloten kenmerk in de omschrijving van elke regel, ``[MF <id>]``;
- Exact weigert een dubbele kasboeking niet: opzoeken op kenmerk vóór boeken is de rem;
- Exact geeft een kasboekregel terug als bedrag exclusief met het btw-bedrag ernaast
  (``AmountFC`` plus ``AmountVATFC``): vergelijken gaat per rekening en btw-code op het bedrag
  inclusief.

Dit bestand rondt niets af: de bedragen komen uit de boekingsregel.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from django.core.cache import cache

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from core.exceptions import AccountingSyncError
from orders.models.invoice_receipt import CASH_COUNT_NUMBER_BASE, RECEIPT_NUMBER_BASE
from orders.services.providers import exact_client as client
from orders.services.providers.contract import (
    DeliveryNoAnswer,
    DeliveryNotSent,
    DeliveryRefused,
    FoundBooking,
    ListBooking,
)
from orders.services.providers.exact_setup import (
    ROLE_FOR_METHOD,
    TIP_KEY,
    VOUCHER_ROLE,
    current_setup,
    rate_key,
)

JOURNALS = "financial/Journals"
# De kassadag in het kasboek (PLAN_EXACT_KASBOEK).
CASH_ENTRIES = "financialtransaction/CashEntries"
CASH_LINES = "financialtransaction/CashEntryLines"
# Kenmerk per soort boeking: dagomzet, kastelling, ontvangst op een factuur.
MARK_REVENUE = "MF"
MARK_CASH_COUNT = "MFK"
MARK_RECEIPT = "MFO"
READ_PROOF_SECONDS = 900
READ_PROOF_KEY = "exact_read_ok:"
# Btw-code "geen btw" (soort N) voor een verkochte cadeaubon; Exact maakt er geen btw-regel bij.
NO_VAT_CODE = "0"
_ZERO = Decimal("0")
_JOURNAL = re.compile(r"^[A-Za-z0-9]{1,20}$")
_GUID = re.compile(r"^[0-9a-fA-F-]{36}$")
_MARK = re.compile(r"^\[MF[KO]? [1-9][0-9]{0,11}\]$")
CASH_ROLE = "contant"
_EXACT_DATE = re.compile(r"/Date\((-?\d+)\)/")


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def _key(account: str, vat_code: str) -> str:
    return f"{account}|{vat_code}"


def marker(kind: str, number: int) -> str:
    """Het kenmerk in de omschrijving. Afgesloten met ], zodat [MF 12] niet [MF 123] vindt."""
    mark = f"[{kind} {int(number)}]"
    if not _MARK.match(mark):
        raise AccountingSyncError("Exact Online: geen geldig kenmerk.")
    return mark


def kas_account(config: Any, journal: str) -> str:
    """De rekening van het kasboek uit de lijsten van de koppeling; leeg als hij onbekend is."""
    from orders.services.providers.exact_setup import JOURNALS_KEY

    for row in (config.credentials or {}).get(JOURNALS_KEY) or []:
        if str(row.get("code") or "") == journal:
            return str(row.get("gl_account") or "")
    return ""


def _journal(code: Any) -> str:
    journal = str(code or "")
    if not _JOURNAL.match(journal):
        raise AccountingSyncError("Exact Online dagomzet: geen geldig dagboek ingesteld.")
    return journal


def no_vat_code(config: Any) -> str:
    """Btw-code 0 "geen btw" uit de lijsten van de koppeling; leeg als die er niet is.

    Een verkochte cadeaubon is een meervoudige bon: zonder btw, en in Exact hoort daar code 0
    "geen btw" bij, niet een 0%-code (Remco, mail 7 dec 2026). Zonder code 0 in de lijst blijft
    de regel zonder btw-code, zoals eerder.
    """
    from orders.services.providers.exact_setup import VAT_CODES_KEY

    for row in (config.credentials or {}).get(VAT_CODES_KEY) or []:
        if str(row.get("code") or "").strip() == NO_VAT_CODE and str(row.get("type") or "") == "N":
            return NO_VAT_CODE
    return ""


def _credit(
    content: dict[str, Any], setup: dict[str, Any], voucher_code: str = ""
) -> dict[tuple[str, str], Decimal]:
    """Per omzetrekening en btw-code het bedrag inclusief btw."""
    vat = setup.get("vat") or {}
    tip = setup.get(TIP_KEY) or {}
    totals: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for line in content.get("lines") or []:
        incl = Decimal(str(line["incl"]))
        if incl == 0:
            continue
        if str(line["ledger_category"]) == GIFT_VOUCHER_LEDGER_CATEGORY:
            # Verkochte cadeaubon: tegoed op de bonrekening met btw-code 0 "geen btw".
            totals[(_voucher_account(setup, "Exact Online"), voucher_code)] += incl
            continue
        key = rate_key(line["rate"])
        is_tip = (
            bool(tip.get("account"))
            and Decimal(key) == 0
            and str(line["ledger_category"]) == str(tip.get("category") or "")
        )
        if is_tip:
            totals[(str(tip["account"]), str(tip.get("vat_code") or ""))] += incl
            continue
        choice = vat.get(key)
        if not choice or not choice.get("revenue_account"):
            raise AccountingSyncError(
                f"Exact Online dagomzet: geen btw-code en omzetrekening ingesteld voor "
                f"{Decimal(key) * 100:.0f}%."
            )
        totals[(str(choice["revenue_account"]), str(choice.get("vat_code") or ""))] += incl
    return totals


def _voucher_account(setup: dict[str, Any], pakket: str) -> str:
    """De rekening voor nog te leveren tegoedbonnen; fail-closed als hij niet is ingericht."""
    account = str((setup.get("payment_accounts") or {}).get(VOUCHER_ROLE) or "")
    if not account:
        raise AccountingSyncError(
            f"{pakket} dagomzet: geen rekening ingesteld voor cadeaubonnen (nog te leveren tegoed)."
        )
    return account


def _debit(content: dict[str, Any], setup: dict[str, Any]) -> dict[str, Decimal]:
    """Per betaalrekening het bedrag; contant (uit elke la) blijft in de kas en telt onder ``""``."""
    accounts = setup.get("payment_accounts") or {}
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for pay in content.get("payments") or []:
        amount = Decimal(str(pay["amount"]))
        if amount == 0:
            continue
        group = str(pay["group"])
        if ROLE_FOR_METHOD.get(group, group) == CASH_ROLE:
            # Eén kasboek voor alle lades (keuze 7 dec 2026, open punt 2): het contante geld
            # staat op de rekening van het kasboek, dus het krijgt geen regel.
            totals[""] += amount
            continue
        account = accounts.get(ROLE_FOR_METHOD.get(group, group))
        if not account:
            raise AccountingSyncError(
                f"Exact Online dagomzet: geen rekening ingesteld voor betaalwijze '{group}'."
            )
        totals[str(account)] += amount
    return totals


def _checked_number(config: Any, entry: Any) -> int:
    if entry.tenant_id != config.tenant_id:
        raise AccountingSyncError("Exact Online dagomzet: de regel is van een andere bakkerij.")
    number = int(entry.source)
    # Vanaf RECEIPT_NUMBER_BASE nummert MadeFlow de ontvangsten in hetzelfde dagboek (12b).
    if number <= 0 or number >= min(RECEIPT_NUMBER_BASE, CASH_COUNT_NUMBER_BASE):
        raise AccountingSyncError("Exact Online dagomzet: geen geldig boekstuknummer.")
    return number


def build_list_booking(config: Any, entry: Any) -> ListBooking:
    """De kasboeking voor deze boekingsregel. Puur: geen aanroep naar Exact, geen afronding."""
    number = _checked_number(config, entry)
    setup = current_setup(config)
    journal = _journal(setup.get("revenue_journal"))
    content = entry.content or {}
    credit = {k: v for k, v in _credit(content, setup, no_vat_code(config)).items() if v != 0}
    debit = {k: v for k, v in _debit(content, setup).items() if v != 0}
    paid, revenue = sum(debit.values(), _ZERO), sum(credit.values(), _ZERO)
    if paid != revenue:
        raise AccountingSyncError(
            f"Exact Online dagomzet sluit niet: betaald {_money(paid)}, "
            f"omzet inclusief btw {_money(revenue)}."
        )
    debit.pop("", None)  # contant: blijft in de kas
    day = f"{entry.booking_date.isoformat()}T00:00:00"
    label = "Correctie dagomzet" if entry.kind == "correction" else "Dagomzet"
    mark = marker(MARK_REVENUE, number)
    description = f"{label} MadeFlow {entry.revenue_date.isoformat()} {mark}"
    # Kasboek: positief is geld de kas in. Omzet komt erin, de andere betaalwijzen gaan eruit.
    amounts: dict[str, Decimal] = defaultdict(Decimal)
    for account, amount in debit.items():
        amounts[_key(account, "")] -= amount
    for (account, code), incl in credit.items():
        amounts[_key(account, code)] += incl
    amounts = {k: v for k, v in amounts.items() if v != 0}
    return ListBooking(
        administration=client.get_division(config),
        journal=journal,
        number=number,
        booking_date=entry.booking_date,
        amounts=amounts,
        payload=cash_entry(config, journal, amounts, day, description),
        vat_codes={
            rate: str(choice.get("vat_code") or "")
            for rate, choice in sorted((setup.get("vat") or {}).items())
        },
        label=mark,
    )


def cash_entry(
    config: Any, journal: str, amounts: dict[str, Decimal], day: str, description: str
) -> dict[str, Any]:
    """De kasboeking zelf: één regel per rekening en btw-code, zonder nummer en zonder saldi.

    Exact rijgt begin- en eindsaldo zelf aan elkaar, ook met handboekingen ertussen (proef 7
    dec). Een regel op de kasrekening zelf zou de kas dubbel tellen: die weigert MadeFlow.
    """
    kas = kas_account(config, journal)
    lines: list[dict[str, Any]] = []
    for key, amount in sorted(amounts.items()):
        account, _, code = key.partition("|")
        if kas and account == kas:
            raise AccountingSyncError(
                "Exact Online: een regel op de rekening van het kasboek zelf kan niet; kies in "
                "de inrichting een andere rekening."
            )
        line = {
            "GLAccount": account,
            "Date": day,
            "AmountFC": _money(amount),
            "Description": description,
        }
        if code:
            line["VATCode"] = code
        lines.append(line)
    # Zonder regels is de boeking leeg; de verzenddeur verstuurt die niet (``ListBooking.empty``).
    return {"JournalCode": journal, "CashEntryLines": lines}


def _refused(exc: client.ExactRejected) -> DeliveryRefused:
    return DeliveryRefused(str(exc), access_denied=exc.status_code in (401, 403))


def _prove_read_access(config: Any, journal: str) -> None:
    """Een lege uitkomst telt pas als "staat er niet" wanneer lezen aantoonbaar werkt.

    Exact geeft zonder leesrecht ook een lege lijst. Bewijs: er staat een boeking in de
    administratie, of (in een administratie zonder kasboekingen) het eigen dagboek is te
    lezen. Blijft ook dat leeg, dan is er geen toegang. Als tweede slot weigert Exact zelf een
    dubbel nummer niet: het opzoeken is de enige rem.
    """
    proof = f"{READ_PROOF_KEY}{client.get_division(config)}"
    if cache.get(proof):
        return
    if not client.get_rows(
        config, f"{CASH_ENTRIES}?$select=EntryID&$top=1"
    ) and not client.get_rows(config, f"{JOURNALS}?$select=Code&$filter=Code eq '{journal}'"):
        raise DeliveryRefused(
            "Exact Online geeft niets terug; controleer de rechten van de koppeling",
            access_denied=True,
        )
    cache.set(proof, True, READ_PROOF_SECONDS)


def _line_date(value: Any) -> date | None:
    match = _EXACT_DATE.search(str(value or ""))
    return datetime.fromtimestamp(int(match.group(1)) / 1000, tz=UTC).date() if match else None


def _found(entry_id: str, lines: list[dict[str, Any]]) -> FoundBooking:
    amounts: dict[str, Decimal] = defaultdict(Decimal)
    for line in lines:
        key = _key(str(line.get("GLAccount") or ""), str(line.get("VATCode") or "").strip())
        # Exact geeft het bedrag als getal; de tekstvorm ervan is het bedrag zelf, zonder afronden.
        # Een kasboekregel met btw-code komt terug als exclusief plus het btw-bedrag (proef 7 dec).
        amounts[key] += Decimal(str(line.get("AmountFC") or "0")) + Decimal(
            str(line.get("AmountVATFC") or "0")
        )
    dates = {d for d in (_line_date(line.get("Date")) for line in lines) if d}
    # Regels op meer dan één datum: geen boeking van MadeFlow, dus nooit "dezelfde".
    return FoundBooking(
        reference=entry_id,
        booking_date=dates.pop() if len(dates) == 1 else date.min,
        amounts={k: v for k, v in amounts.items() if v != 0},
    )


class MarkerConflict(AccountingSyncError):
    """Het kenmerk wijst niet naar precies één MadeFlow-boeking in dit kasboek.

    Een probleem van die ene boeking, geen storing: het teruglezen slaat hem over en gaat door
    met de rest (koude blik 7 dec 2026).
    """


def find_by_marker(config: Any, journal: str, mark: str) -> FoundBooking | None:
    """Zoek een kasboeking op haar kenmerk. ``None``: hij staat er aantoonbaar niet.

    Vindt het kenmerk regels van meer dan één boeking, of een boeking in een ander dagboek, dan
    is dat geen boeking van MadeFlow om over te nemen: fout, de bakker kijkt met de hand.
    """
    journal = _journal(journal)
    if not _MARK.match(mark):
        raise AccountingSyncError("Exact Online: geen geldig kenmerk.")
    try:
        lines = client.get_rows(
            config,
            f"{CASH_LINES}?$select=EntryID,GLAccount,AmountFC,AmountVATFC,VATCode,Date,Description"
            f"&$filter=substringof('{mark}',Description) eq true",
        )
        if not lines:
            _prove_read_access(config, journal)
            return None
        ids = {str(line.get("EntryID") or "").lower() for line in lines}
        if len(ids) != 1:
            raise MarkerConflict(
                f"Exact Online: kenmerk {mark} staat in {len(ids)} kasboekingen; controleer met de "
                "hand welke van MadeFlow is."
            )
        entry_id = ids.pop()
        if not _GUID.match(entry_id):
            raise AccountingSyncError("Exact Online gaf een boeking zonder leesbaar id terug")
        head = client.get_rows(
            config,
            f"{CASH_ENTRIES}?$select=EntryID,JournalCode&$filter=EntryID eq guid'{entry_id}'",
        )
    except client.ExactRejected as exc:
        raise _refused(exc) from exc
    if not head or str(head[0].get("JournalCode") or "").strip() != journal:
        raise MarkerConflict(
            f"Exact Online: kenmerk {mark} staat in een ander dagboek dan {journal}."
        )
    return _found(entry_id, lines)


def find_list_booking(config: Any, booking: ListBooking) -> FoundBooking | None:
    """Zoek de dagomzet op zijn kenmerk. ``None``: hij staat er aantoonbaar niet."""
    return find_by_marker(config, booking.journal, marker(MARK_REVENUE, booking.number))


def post_list_booking(config: Any, booking: ListBooking) -> str:
    """Boek en geef het id in Exact terug. Elke fout zegt of er iets verstuurd kan zijn."""
    try:
        if booking.administration != client.get_division(config):
            raise AccountingSyncError("Exact Online: de administratie is gewisseld")
        return client.post(config, CASH_ENTRIES, booking.payload, id_field="EntryID")
    except client.ExactUnreadable as exc:
        raise DeliveryNoAnswer(str(exc)) from exc
    except client.ExactRejected as exc:
        raise _refused(exc) from exc
    except client.ExactNoAnswer as exc:
        raise DeliveryNoAnswer(str(exc)) from exc
    except AccountingSyncError as exc:
        # Onderhoud, geen verbinding, de limiet of de token: er is aantoonbaar niets verstuurd.
        raise DeliveryNotSent(str(exc)) from exc
