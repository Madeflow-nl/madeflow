"""Moneybird provider — facturen, creditfacturen en contacten pushen.

API docs: https://developer.moneybird.com/
Base URL: https://moneybird.com/api/v2/{administration_id}/
Rate limit: 150 requests / 5 min. Bij 429: wacht Retry-After, retry eenmaal.
"""

from __future__ import annotations

import logging
import time
from decimal import Decimal, InvalidOperation
from typing import Any

import requests

from core.constants import COUNTER_PAYMENT_METHODS
from core.exceptions import AccountingSyncError
from orders.services.accounting_ledger_options import BITCOIN_LEDGER_KEY
from orders.services.accounting_lines import (
    DEFAULT_LEDGER_CATEGORY,
    AccountingLine,
    LedgerGroup,
    build_accounting_lines,
    canonical_from_vat_breakdown,
    revenue_account_for,
)
from orders.services.accounting_oauth import get_valid_token
from orders.services.providers._escape import query_param
from orders.services.providers._recipient import parse_recipient_snapshot
from orders.services.providers._tax import (
    VAT_RATE_TOLERANCE,
    is_zero_vat_rate,
    normalize_vat_rate_to_pct,
)

logger = logging.getLogger(__name__)

MONEYBIRD_API_BASE = "https://moneybird.com/api/v2"


def _get_headers(config: Any) -> dict[str, str]:
    """Build auth headers for Moneybird API."""
    token = get_valid_token(config)
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }


def _get_admin_id(config: Any) -> str:
    """Get administration_id from config credentials."""
    admin_id = (config.credentials or {}).get("administration_id", "")
    if not admin_id:
        raise AccountingSyncError("Moneybird administration_id niet geconfigureerd")
    return str(admin_id)


def _api_url(config: Any, path: str) -> str:
    """Build full Moneybird API URL."""
    return f"{MONEYBIRD_API_BASE}/{_get_admin_id(config)}/{path}"


# Read-after-write: een net aangemaakte factuur kan bij een GET-by-id kort 404'en
# omdat Moneybird's leeskant achterloopt op de schrijf. Oplopende backoff (seconden)
# tussen de herkansingen; alleen callers die net zelf een record aanmaakten opt-in.
RAW_404_RETRY_BACKOFF = (1, 2, 4)


def _request_with_retry(
    method: str,
    url: str,
    headers: dict[str, str],
    json_data: dict[str, Any] | None = None,
    *,
    retry_on_404: bool = False,
) -> requests.Response:
    """Execute request with single retry on 429, optioneel meerdere op 404.

    ``retry_on_404`` (opt-in) herkanst een 404 een paar keer met oplopende backoff:
    voor een GET-by-id direct na een create vangt dat de read-after-write-vertraging
    van Moneybird op. Standaard uit, zodat een legitieme 404 elders meteen faalt
    (bv. de drift-teruglees die een 404 juist als 'verdwenen' wil zien).
    """
    resp = requests.request(method, url, headers=headers, json=json_data, timeout=30)

    if resp.status_code == 429:
        wait = int(resp.headers.get("Retry-After", "2"))
        logger.info("moneybird_rate_limit", extra={"wait_seconds": wait})
        time.sleep(min(wait, 10))
        resp = requests.request(method, url, headers=headers, json=json_data, timeout=30)
        if resp.status_code == 429:
            raise AccountingSyncError("Moneybird rate limit na retry (429). Probeer later opnieuw.")

    if retry_on_404:
        for backoff in RAW_404_RETRY_BACKOFF:
            if resp.status_code != 404:
                break
            logger.info("moneybird_read_after_write_retry", extra={"wait_seconds": backoff})
            time.sleep(backoff)
            resp = requests.request(method, url, headers=headers, json=json_data, timeout=30)

    return resp


def _find_contact_by_email(config: Any, email: str) -> str | None:
    """Zoek bestaand contact op email. Returns contact_id of None.

    Een Moneybird-contact draagt het adres in ``email`` en ``send_invoices_to_email``
    (er is geen ``emails``-lijst); ``push_contact`` vult alleen het laatste.
    """
    headers = _get_headers(config)
    url = _api_url(config, f"contacts.json?query={query_param(email)}")
    resp = _request_with_retry("GET", url, headers)
    if resp.status_code != 200:
        return None
    wanted = email.strip().lower()
    for c in resp.json():
        for field in ("email", "send_invoices_to_email"):
            if (c.get(field) or "").strip().lower() == wanted:
                return str(c["id"])
    return None


def _find_contact_by_name(config: Any, parsed: Any) -> str | None:
    """Zoek een contact zonder e-mail op naam. Alleen precies één exacte match telt.

    Voor klanten die alleen een naam hebben (vriend, losse klant aan de toonbank).
    Twee contacten met dezelfde naam zijn niet uit elkaar te houden; dan maken we
    liever een nieuw contact dan dat we op de verkeerde boeken.
    """
    company = parsed["company_name"].strip().lower()
    person = f"{parsed['firstname']} {parsed['lastname']}".strip().lower()
    url = _api_url(config, f"contacts.json?query={query_param(parsed['name'])}")
    resp = _request_with_retry("GET", url, _get_headers(config))
    if resp.status_code != 200:
        return None
    hits = []
    for c in resp.json():
        naam = f"{c.get('firstname') or ''} {c.get('lastname') or ''}".strip().lower()
        bedrijf = (c.get("company_name") or "").strip().lower()
        if (company and bedrijf == company) or (not company and not bedrijf and naam == person):
            hits.append(str(c["id"]))
    return hits[0] if len(hits) == 1 else None


def _map_tax_rate_id(config: Any, rate_decimal: str) -> str | None:
    """Map een BTW-tarief naar Moneybird tax_rate_id via de gecachte mapping.

    Normaliseert zowel de query als de mapping-sleutels naar percentage en matcht
    met kleine tolerantie, zodat het breuk-formaat uit de export ("0.0900") matcht
    op een percentage-sleutel ("9.0"). Returnt het id of ``None`` bij geen match.
    """
    tax_rates: dict[str, str] = (config.credentials or {}).get("tax_rates", {})
    target = normalize_vat_rate_to_pct(rate_decimal)
    if target is None:
        return None
    for key, tax_id in tax_rates.items():
        key_pct = normalize_vat_rate_to_pct(key)
        if key_pct is not None and abs(key_pct - target) < VAT_RATE_TOLERANCE:
            return str(tax_id)
    return None


def _require_tax_rate_id(config: Any, rate_str: str) -> str | None:
    """Moneybird ``tax_rate_id`` voor een tarief; fail-closed behalve bij 0%.

    Een non-zero tarief zonder mapping-match laat de sync falen
    (`AccountingSyncError`) i.p.v. het `tax_rate_id` stilletjes weg te laten -
    dat liet Moneybird voorheen zijn administratie-default (21%) toepassen. Een
    0%-regel zonder mapping mag wel door (Moneybird 0% is veilig): dan ``None``.
    """
    tax_rate_id = _map_tax_rate_id(config, rate_str)
    if tax_rate_id:
        return tax_rate_id
    if not is_zero_vat_rate(rate_str):
        raise AccountingSyncError(
            f"Geen Moneybird btw-tarief gevonden voor tarief {rate_str!r}; sync gestopt "
            "om een factuur met verkeerd btw-percentage te voorkomen."
        )
    return None


def _build_vat_detail(config: Any, vat: dict[str, Any]) -> dict[str, Any]:
    """Bouw één Moneybird detail-regel per btw-tarief uit de ``vat_breakdown``.

    Stuurt het INCL-bedrag per tarief (grondslag + het centrale btw-bedrag), in
    combinatie met ``prices_are_incl_tax=true`` op factuurniveau. Moneybird haalt
    de btw dan uit het incl-bedrag (``incl x tarief/(1+tarief)``) en krijgt exact
    ons centrale per-tarief-bedrag terug - voor B2C (incl-prijzen) en B2B
    (excl-prijzen) gelijk. Eén regel per tarief i.p.v. per product, zodat
    Moneybird niet per regel herrekent en het totaal tot op de cent sluit.
    """
    incl = Decimal(str(vat.get("base", "0"))) + Decimal(str(vat.get("amount", "0")))
    detail: dict[str, Any] = {
        "description": f"Omzet {vat.get('rate_display', '')}".strip(),
        "amount": "1",
        "price": str(incl),
    }
    tax_rate_id = _require_tax_rate_id(config, str(vat.get("rate", "")))
    if tax_rate_id:
        detail["tax_rate_id"] = tax_rate_id
    return detail


def _line_rate(value: Any) -> Decimal:
    """Tarief uit een snapshot-regel als breuk (``"9.00"`` en ``"0.09"`` -> 0.09)."""
    rate = Decimal(str(value))
    return rate / 100 if rate >= 1 else rate


def ledger_lines(
    mapping: dict[str, Any],
    entries: list[tuple[str, Decimal, Decimal]],
    vat_breakdown: list[dict[str, Any]],
) -> list[AccountingLine]:
    """De regels per btw-tarief x Moneybird-rekening zoals MadeFlow ze verstuurt.

    Eén bron voor de push (``_build_ledger_details``) en de eindtoets
    (``accounting_vat_check``), zodat die precies narekent wat er naar Moneybird ging.
    Fail-closed: een ontbrekende rekening of tarief-mismatch geeft ``AccountingSyncError``.
    """
    try:
        groups = [
            LedgerGroup(
                ledger_category=revenue_account_for(mapping, code, rate), rate=rate, base=base
            )
            for code, rate, base in entries
        ]
        return build_accounting_lines(groups, canonical_from_vat_breakdown(vat_breakdown))
    except (ValueError, InvalidOperation) as exc:
        raise AccountingSyncError(
            f"Moneybird-sync gestopt: {exc} Ga naar Instellingen > Boekhouding "
            "om de grootboekrekeningen te koppelen."
        ) from exc


def invoice_entries(export_dict: dict[str, Any]) -> list[tuple[str, Decimal, Decimal]]:
    """``(grootboekcode, tarief, grondslag)`` per factuurregel; ``order_header`` telt niet."""
    try:
        return [
            (
                str(item.get("ledger_category") or DEFAULT_LEDGER_CATEGORY),
                _line_rate(item.get("tax_rate", "0")),
                Decimal(str(item.get("line_total", "0"))),
            )
            for item in export_dict.get("line_items", [])
            if item.get("type") != "order_header"
        ]
    except InvalidOperation as exc:
        raise AccountingSyncError(
            f"Moneybird factuur-sync gestopt: onleesbare factuurregel ({exc})."
        ) from exc


def _build_ledger_details(
    config: Any,
    mapping: dict[str, Any],
    entries: list[tuple[str, Decimal, Decimal]],
    vat_breakdown: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Detailregels per btw-tarief x Moneybird-omzetrekening, met ``ledger_account_id``.

    ``entries`` zijn ``(grootboekcode, tarief, grondslag)``. Ze worden gegroepeerd op de
    Moneybird-rekening (per tarief of per categorie, zie
    ``accounting_lines.revenue_account_for``), zodat codes die naar dezelfde rekening
    wijzen één regel worden. Grondslag en btw per tarief sluiten exact op
    ``vat_breakdown`` (``build_accounting_lines``). Gedeeld door de factuur-push en de
    dagomzet als externe factuur. Fail-closed: een ontbrekende rekening of een
    tarief-mismatch geeft ``AccountingSyncError``.
    """
    lines = ledger_lines(mapping, entries, vat_breakdown)

    details: list[dict[str, Any]] = []
    for line in lines:
        detail: dict[str, Any] = {
            "description": f"Omzet {(line.rate * 100).normalize():f}%",
            "amount": "1",
            "price": str(line.incl),
            "ledger_account_id": line.ledger_category,
        }
        tax_rate_id = _require_tax_rate_id(config, str(line.rate))
        if tax_rate_id:
            detail["tax_rate_id"] = tax_rate_id
        details.append(detail)
    return details


def _build_ledger_detail_lines(
    config: Any, export_dict: dict[str, Any], mapping: dict[str, Any]
) -> list[dict[str, Any]]:
    """Factuur/creditnota: regels per tarief x omzetrekening uit de ``line_items``.

    Oude snapshots zonder ``ledger_category`` vallen terug op ``0000``;
    ``order_header``-items tellen niet mee.
    """
    return _build_ledger_details(
        config, mapping, invoice_entries(export_dict), export_dict.get("vat_breakdown", [])
    )


def _build_detail_lines(config: Any, export_dict: dict[str, Any]) -> list[dict[str, Any]]:
    """Bouw de Moneybird detail-regels van een factuur of creditnota.

    Zonder ``ledger_accounts_mapping``: één regel per btw-tarief zonder grootboek
    (het oude gedrag). Met mapping: regels per tarief x omzetrekening, elk met
    ``ledger_account_id``, zodat de omzet niet op "Ongecategoriseerde inkomsten"
    landt. De vat_breakdown bevat geen ``order_header``-regels.
    """
    mapping = (config.credentials or {}).get("ledger_accounts_mapping") or {}
    if mapping:
        return _build_ledger_detail_lines(config, export_dict, mapping)
    return [_build_vat_detail(config, vat) for vat in export_dict.get("vat_breakdown", [])]


def push_contact(config: Any, recipient_data: dict[str, Any]) -> str:
    """Create-or-update contact in Moneybird. Returns contact_id."""
    parsed = parse_recipient_snapshot(recipient_data)
    email = parsed["email"]
    if not email and not parsed["name"]:
        raise AccountingSyncError("Geen e-mail en geen naam in klantgegevens")

    if email:
        existing_id = _find_contact_by_email(config, email)
    else:
        existing_id = _find_contact_by_name(config, parsed)
    if existing_id:
        return existing_id

    headers = _get_headers(config)
    payload = {
        "contact": {
            "company_name": parsed["company_name"],
            "firstname": parsed["firstname"],
            "lastname": parsed["lastname"],
            "address1": parsed["address1"],
            "zipcode": parsed["zipcode"],
            "city": parsed["city"],
            "country": parsed["country"],
            "send_invoices_to_email": email,
        }
    }
    resp = _request_with_retry("POST", _api_url(config, "contacts.json"), headers, payload)
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"Moneybird contact aanmaken mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json()["id"])


def push_invoice(config: Any, export_dict: dict[str, Any]) -> str:
    """Push factuur naar Moneybird. Returns Moneybird invoice_id.

    Stuurt MadeFlow factuurnummer mee als `reference` (idempotentie).
    """
    headers = _get_headers(config)

    # Regels eerst: faalt de grootboek- of btw-koppeling, dan gaat er nog niets naar
    # Moneybird (ook geen contact-aanmaak).
    details = _build_detail_lines(config, export_dict)

    # Contact zoeken/aanmaken
    contact_id = push_contact(config, export_dict.get("recipient", {}))

    payload = {
        "sales_invoice": {
            "contact_id": contact_id,
            "reference": export_dict.get("invoice_number", ""),
            "invoice_date": export_dict.get("invoice_date", ""),
            "due_date": export_dict.get("due_date", ""),
            "currency": export_dict.get("currency", "EUR"),
            # De per-tarief-regels sturen het incl-bedrag; Moneybird haalt de btw
            # eruit en matcht zo ons centrale per-tarief-bedrag (B2C en B2B).
            "prices_are_incl_tax": True,
            "details_attributes": details,
        }
    }

    resp = _request_with_retry("POST", _api_url(config, "sales_invoices.json"), headers, payload)
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"Moneybird factuur aanmaken mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json()["id"])


def push_credit_note(config: Any, export_dict: dict[str, Any], original_external_id: str) -> str:
    """Push creditfactuur naar Moneybird, gekoppeld aan origineel."""
    if not original_external_id:
        raise AccountingSyncError(
            "Originele factuur niet gesyncet — creditfactuur kan niet gekoppeld worden"
        )

    headers = _get_headers(config)
    details = _build_detail_lines(config, export_dict)
    contact_id = push_contact(config, export_dict.get("recipient", {}))

    payload = {
        "sales_invoice": {
            "contact_id": contact_id,
            "reference": export_dict.get("invoice_number", ""),
            "original_sales_invoice_id": original_external_id,
            "invoice_date": export_dict.get("invoice_date", ""),
            "currency": export_dict.get("currency", "EUR"),
            "prices_are_incl_tax": True,
            "details_attributes": details,
        }
    }

    resp = _request_with_retry("POST", _api_url(config, "sales_invoices.json"), headers, payload)
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"Moneybird creditfactuur aanmaken mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json()["id"])


def push_payment(
    config: Any,
    external_invoice_id: str,
    transaction_identifier: str,
    price: str,
    payment_date: str,
    financial_account_id: str = "",
    ledger_account_id: str = "",
) -> str:
    """Registreer een betaling op een bestaande Moneybird-factuur. Returns payment_id.

    Stuurt het Mollie `transaction_identifier` mee zodat Moneybird de betaling
    automatisch koppelt aan de Mollie-payout die via de bank binnenkomt.
    Endpoint: POST sales_invoices/{id}/payments.json.

    ``financial_account_id`` is optioneel en blijft leeg op het Mollie-pad (daar
    doet de bank-afletting het werk). Bij een bitcoin-betaling is er geen
    bankuitbetaling om tegen af te letteren, dus wordt de tegenboeking op een
    gekozen rekening geboekt zodat de debiteur echt sluit. Leeg = Moneybird
    registreert de betaling zonder rekening, en de boekhouder wijst hem later
    toe.
    """
    headers = _get_headers(config)
    payment: dict[str, str] = {
        "price": price,
        "payment_date": payment_date,
        "transaction_identifier": transaction_identifier,
    }
    if ledger_account_id:
        # Voorrang: een grootboek boekt direct (zie ledger_for_financial_account).
        payment["ledger_account_id"] = ledger_account_id
    elif financial_account_id:
        payment["financial_account_id"] = financial_account_id
    payload = {"payment": payment}
    resp = _request_with_retry(
        "POST",
        _api_url(config, f"sales_invoices/{external_invoice_id}/payments.json"),
        headers,
        payload,
    )
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"Moneybird betaling registreren mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json()["id"])


def ensure_invoice_open(config: Any, external_invoice_id: str) -> None:
    """Zet een concept-factuur (state "draft") naar "open" zonder e-mail.

    Boekt administratief via send_invoice met delivery_method "Manual", zodat er
    later een betaling op geregistreerd of afgeletterd kan worden. Idempotent: een
    al-open (of verdere) factuur wordt niet opnieuw verstuurd. Fail-closed: lukt het
    ophalen van de state of de send niet (non-2xx) -> AccountingSyncError, geen
    stille "open"-aanname.
    """
    headers = _get_headers(config)

    get_resp = _request_with_retry(
        "GET",
        _api_url(config, f"sales_invoices/{external_invoice_id}.json"),
        headers,
        # Net aangemaakte factuur: tolereer de read-after-write-vertraging van Moneybird
        # (404 kort na create) i.p.v. de open-boeking permanent te laten falen.
        retry_on_404=True,
    )
    if get_resp.status_code != 200:
        raise AccountingSyncError(
            f"Moneybird factuur-state ophalen mislukt: {get_resp.status_code} {get_resp.text[:200]}"
        )
    if get_resp.json().get("state") != "draft":
        return

    payload = {"sales_invoice_sending": {"delivery_method": "Manual"}}
    send_resp = _request_with_retry(
        "PATCH",
        _api_url(config, f"sales_invoices/{external_invoice_id}/send_invoice.json"),
        headers,
        payload,
    )
    if send_resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"Moneybird factuur openen mislukt: {send_resp.status_code} {send_resp.text[:200]}"
        )


def _debet_account_for_method(method: str, mapping: dict[str, Any]) -> str:
    """Bepaal de debet-tegenrekening voor een betaalmethode.

    Aan de balie voldaan (``contant``/``pin``) -> kasboek (``kas``); bitcoin -> de
    eigen bitcoin-rekening (``bitcoin``); Mollie en overige -> Tussenrekening
    Mollie (``1300``) / debiteuren. Lege string = niet gemapt (caller faalt
    fail-closed).

    ``cod`` hoort hier NIET bij de kas. Dat is een besteloptie ("afrekenen bij
    afhalen"), geen betaalinstrument: zulke orders worden in de praktijk vaak
    alsnog via een betaallink voldaan, en dan komt het geld bij Mollie binnen.
    De dagomzet leest de werkelijke methode daarom uit de betaalde Payment
    (zie ``_boekmethode`` in daily_revenue.py); blijft er toch ``cod`` staan, dan
    is er geen balie-betaling vastgelegd en hoort het bedrag op de tussenrekening.

    Bitcoin heeft bewust een eigen rol en valt NIET terug op 1300. Op 1300 hoort
    een Mollie-uitbetaling tegenover te staan die op de bank binnenkomt; bij
    bitcoin komt die nooit, dus elke bitcoin-order zou daar een bedrag achterlaten
    dat niet af te letteren is en de tussenrekening stil laten oplopen.

    LET OP: dit is een grootboekrekening (``ledger_accounts_mapping``), een andere
    ID-ruimte dan de ``bitcoin_financial_account_id`` die het factuur-spoor
    gebruikt (``financial_accounts``, zie accounting_payment_sync.py). Die twee
    zijn niet uitwisselbaar: een general journal document wil een
    ledger_account_id.
    """
    if method in COUNTER_PAYMENT_METHODS:
        return str(mapping.get("kas", ""))
    if method == "bitcoin":
        return str(mapping.get(BITCOIN_LEDGER_KEY, ""))
    return str(mapping.get("1300", mapping.get("debiteuren", "")))


def _daily_revenue_reference(export_dict: dict[str, Any]) -> str:
    """Bouw de Moneybird-referentie voor een dagomzet-boeking: ``DO<datum>-<locatie>``.

    Correcties krijgen een uniek ``-C<id>``-suffix zodat de idempotentie-lookup ze
    niet met de originele boeking verwart; de niet-correctie-referentie blijft
    ongewijzigd (bestaande prod-boekingen blijven matchen). Eén bron, zodat de push
    (idempotentie) en de drift-teruglees (COMMIT_1 reconciliatie) gegarandeerd
    exact dezelfde referentie gebruiken — anders mist de teruglees-terugval stil.
    """
    date_iso = export_dict.get("date", "")
    location = export_dict.get("location", "Overig")
    ref = f"DO{date_iso.replace('-', '')}-{location[:10]}"
    if export_dict.get("is_correction"):
        ref = f"{ref}-C{export_dict.get('id', '')}"
    return ref


def _find_general_journal_document_by_reference(
    config: Any, date_iso: str, reference: str
) -> str | None:
    """Zoek een bestaand general-journal-document op (boekdatum, exacte referentie).

    Idempotentie-vangnet: na een timeout NA een geslaagde POST staat de boeking al
    in Moneybird zonder dat wij het id hebben; zonder deze check zou de retry dubbel
    boeken. Returns het document-id bij een exacte referentie-match, anders None.

    Fail-closed: een non-200 of een onverwachte respons-vorm raised
    ``AccountingSyncError``, zodat de caller NIET blind post. Het periode-filter
    beperkt alleen de result-set; de correctheid zit in de client-side exacte-
    referentie-match. De administration-id in de URL houdt de lookup binnen de
    tenant-administratie.
    """
    headers = _get_headers(config)
    day = date_iso.replace("-", "")
    resp = _request_with_retry(
        "GET",
        _api_url(config, f"documents/general_journal_documents.json?filter=period:{day}..{day}"),
        headers,
    )
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"Moneybird dagomzet-lookup mislukt: {resp.status_code} {resp.text[:200]}"
        )
    documents = resp.json()
    if not isinstance(documents, list):
        raise AccountingSyncError("Moneybird dagomzet-lookup: onverwachte respons-vorm")
    for doc in documents:
        if isinstance(doc, dict) and doc.get("reference") == reference:
            return str(doc["id"])
    return None


def push_daily_revenue(config: Any, export_dict: dict[str, Any]) -> str:
    """Push dagomzet als general journal document naar Moneybird.

    Endpoint: POST /api/v2/{admin_id}/documents/general_journal_documents.json
    Vereist: ledger_accounts_mapping in credentials.
    """
    headers = _get_headers(config)
    mapping = config.credentials.get("ledger_accounts_mapping", {})
    if not mapping:
        raise AccountingSyncError(
            "Moneybird dagomzet-sync niet mogelijk: geen grootboekrekening mapping geconfigureerd. "
            "Ga naar Instellingen > Facturatie om de mapping in te stellen."
        )

    entries = []
    # Debetregels per betaalmethode: Mollie -> Tussenrekening (1300), contant -> kas.
    # De som sluit op total_incl_vat (regel-gebaseerde split, zie daily_revenue.py).
    for pay in export_dict.get("payment_breakdown", []):
        amount = float(pay.get("amount", 0))
        if amount == 0:
            continue
        method = str(pay.get("method", ""))
        account_id = _debet_account_for_method(method, mapping)
        if not account_id:
            raise AccountingSyncError(
                f"Moneybird dagomzet-sync: geen tegenrekening voor betaalmethode '{method}'. "
                "Ga naar Instellingen > Facturatie om de mapping "
                "(1300/kas/bitcoin) in te stellen."
            )
        if amount >= 0:
            entries.append(
                {"ledger_account_id": str(account_id), "debit": str(abs(amount)), "credit": "0"}
            )
        else:
            entries.append(
                {"ledger_account_id": str(account_id), "debit": "0", "credit": str(abs(amount))}
            )

    # Creditregels: per categorie (omzet) + BTW
    for cat in export_dict.get("category_breakdown", []):
        ledger_cat = cat.get("ledger_category", "0000")
        account_id = mapping.get(ledger_cat, "")
        if not account_id:
            raise AccountingSyncError(
                f"Moneybird dagomzet-sync: geen mapping voor grootboekrekening {ledger_cat}. "
                "Ga naar Instellingen > Facturatie om de mapping in te stellen."
            )
        excl_vat = float(cat.get("excl_vat", 0))
        if excl_vat >= 0:
            entries.append(
                {"ledger_account_id": str(account_id), "debit": "0", "credit": str(abs(excl_vat))}
            )
        else:
            entries.append(
                {"ledger_account_id": str(account_id), "debit": str(abs(excl_vat)), "credit": "0"}
            )

    # BTW-regels
    for vat in export_dict.get("vat_breakdown", []):
        amount = float(vat.get("amount", 0))
        if amount == 0:
            continue
        btw_account_id = mapping.get("1600", mapping.get("btw", ""))
        if btw_account_id:
            if amount >= 0:
                entries.append(
                    {
                        "ledger_account_id": str(btw_account_id),
                        "debit": "0",
                        "credit": str(abs(amount)),
                    }
                )
            else:
                entries.append(
                    {
                        "ledger_account_id": str(btw_account_id),
                        "debit": str(abs(amount)),
                        "credit": "0",
                    }
                )

    # Referentie via de gedeelde helper (zie _daily_revenue_reference): één bron met
    # de drift-teruglees, zodat de idempotentie-lookup en de teruglees nooit divergeren.
    date_iso = export_dict.get("date", "")
    ref = _daily_revenue_reference(export_dict)

    # Idempotentie: staat de boeking er al (timeout-na-POST)? Adopteer het id, geen 2e POST.
    existing_id = _find_general_journal_document_by_reference(config, date_iso, ref)
    if existing_id is not None:
        return existing_id

    payload = {
        "general_journal_document": {
            "date": date_iso,
            "reference": ref,
            "general_journal_document_entries_attributes": entries,
        }
    }

    resp = _request_with_retry(
        "POST",
        _api_url(config, "documents/general_journal_documents.json"),
        headers,
        payload,
    )
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"Moneybird dagomzet-boeking aanmaken mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json()["id"])


def _get_general_journal_document(config: Any, document_id: str) -> dict[str, Any] | None:
    """GET één general-journal-document op id. ``None`` bij 404 (boeking verdwenen).

    Fail-closed: een andere non-200 of een niet-dict-respons raised
    ``AccountingSyncError`` zodat de drift-caller het record als 'niet gecheckt'
    markeert i.p.v. vals 'ok'.
    """
    headers = _get_headers(config)
    resp = _request_with_retry(
        "GET",
        _api_url(config, f"documents/general_journal_documents/{document_id}.json"),
        headers,
    )
    if resp.status_code == 404:
        return None
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"Moneybird dagomzet-teruglees mislukt: {resp.status_code} {resp.text[:200]}"
        )
    doc = resp.json()
    if not isinstance(doc, dict):
        raise AccountingSyncError("Moneybird dagomzet-teruglees: onverwachte respons-vorm")
    return doc


def _booked_total_from_document(doc: dict[str, Any]) -> Decimal:
    """Tel de debet-zijde van een general-journal-document op.

    De debet-som is gelijk aan ``abs(total_incl_vat)`` van de dagomzet, voor zowel
    een normale (positieve) dag als een negatieve correctie (zie
    ``docs/features/reconciliatie.md`` voor de teken-afleiding). Fail-closed: een
    onverwachte respons-vorm (regels ontbreken of geen lijst) raised
    ``AccountingSyncError`` i.p.v. stilletjes 0 terug te geven.
    """
    entries = doc.get("general_journal_document_entries")
    if not isinstance(entries, list):
        raise AccountingSyncError("Moneybird dagomzet-teruglees: boekingsregels ontbreken")
    total = Decimal("0")
    for entry in entries:
        if isinstance(entry, dict):
            total += Decimal(str(entry.get("debit") or "0"))
    return total


def fetch_daily_revenue_booked_total(
    config: Any, export_dict: dict[str, Any], *, external_id: str
) -> tuple[Decimal | None, int]:
    """Lees de geboekte dagomzet terug en geef het geboekte totaal (debet-som).

    Returns ``(totaal, n_calls)``: ``totaal`` is het geboekte bedrag, of ``None``
    als de boeking niet meer bestaat (verdwenen). Eerst GET op ``external_id``; bij
    404 of een leeg id terugval op de referentie-lookup (zelfde period-filter).
    ``n_calls`` telt de gedane API-calls zodat de drift-service binnen zijn
    run-plafond blijft. Read-only; schrijft niets. Fail-closed: een onverwachte
    respons of andere non-200 raised ``AccountingSyncError``.
    """
    calls = 0
    doc: dict[str, Any] | None = None
    if external_id:
        doc = _get_general_journal_document(config, external_id)
        calls += 1
    if doc is None:
        date_iso = export_dict.get("date", "")
        reference = _daily_revenue_reference(export_dict)
        fallback_id = _find_general_journal_document_by_reference(config, date_iso, reference)
        calls += 1
        if fallback_id is None:
            return None, calls
        doc = _get_general_journal_document(config, fallback_id)
        calls += 1
        if doc is None:
            return None, calls
    return _booked_total_from_document(doc), calls


def fetch_invoice_booked_total(config: Any, *, external_id: str) -> tuple[Decimal | None, int]:
    """Lees een gesyncte verkoopfactuur terug en geef het geboekte totaal incl. btw.

    Returns ``(totaal, n_calls)``: ``totaal`` is ``total_price_incl_tax`` van de
    Moneybird-factuur, of ``None`` als de factuur niet meer bestaat (404). Eén GET
    op ``sales_invoices/{external_id}.json`` (``n_calls`` altijd 1 voor het gedeelde
    run-plafond). Read-only. Fail-closed: een onverwachte respons-vorm of andere
    non-200 raised ``AccountingSyncError`` (caller markeert 'niet gecheckt').
    """
    headers = _get_headers(config)
    resp = _request_with_retry(
        "GET", _api_url(config, f"sales_invoices/{external_id}.json"), headers
    )
    if resp.status_code == 404:
        return None, 1
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"Moneybird factuur-teruglees mislukt: {resp.status_code} {resp.text[:200]}"
        )
    doc = resp.json()
    if not isinstance(doc, dict) or "total_price_incl_tax" not in doc:
        raise AccountingSyncError("Moneybird factuur-teruglees: onverwachte respons-vorm")
    return Decimal(str(doc["total_price_incl_tax"])), 1


def fetch_ledger_accounts(config: Any) -> list[dict[str, str]]:
    """Haal de grootboekrekeningen op uit Moneybird en cache ze in ``credentials``.

    Schrijft de genormaliseerde lijst (``{id, account_id, name}``) naar
    ``config.credentials["ledger_accounts"]`` en retourneert die. Raakt
    ``ledger_accounts_mapping`` NIET aan en doet GEEN ``config.save()`` (de caller
    saved). Fail-closed: een mislukte token-refresh of een non-200-respons raised
    ``AccountingSyncError`` zodat er nooit een halve cache geschreven wordt.

    GEEN empty-guard: een lege provider-respons overschrijft de cache met ``[]``,
    byte-voor-byte gelijk aan de huidige OAuth-connect-fetch. De guard die een
    hapering niet de dropdown laat wissen zit in de refresh-service (COMMIT_2).
    """
    headers = _get_headers(config)
    resp = _request_with_retry("GET", _api_url(config, "ledger_accounts.json"), headers)
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"Moneybird grootboeken ophalen mislukt: {resp.status_code} {resp.text[:200]}"
        )
    accounts = [
        {
            "id": str(la["id"]),
            "account_id": str(la.get("account_id", "")),
            "name": la.get("name", ""),
            # Bij een kasboek of bank: het rekening-id waar dit grootboek bij hoort.
            # Nodig om contant op het kasgrootboek te boeken (daily_revenue_payment_sync).
            "financial_account_id": str(la.get("financial_account_id") or ""),
        }
        for la in resp.json()
    ]
    creds = config.credentials or {}
    creds["ledger_accounts"] = accounts
    config.credentials = creds
    return accounts


def fetch_financial_accounts(config: Any) -> list[dict[str, str]]:
    """Haal de rekeningen (financial accounts) op en cache ze in ``credentials``.

    Zelfde vorm als ``fetch_ledger_accounts``: schrijft de genormaliseerde lijst
    naar ``config.credentials["financial_accounts"]``, doet GEEN ``config.save()``
    (de caller saved), en raised ``AccountingSyncError`` bij een non-200 zodat er
    nooit een halve cache wordt weggeschreven.

    Dit zijn de rekeningen waarop een betaling geboekt kan worden (bank, privé,
    een zakelijke bitcoin-rekening zoals Strike). Moneybird geeft alleen actieve
    rekeningen terug; gearchiveerde vallen er dus vanzelf uit.
    """
    headers = _get_headers(config)
    resp = _request_with_retry("GET", _api_url(config, "financial_accounts.json"), headers)
    if resp.status_code != 200:
        raise AccountingSyncError(
            f"Moneybird rekeningen ophalen mislukt: {resp.status_code} {resp.text[:200]}"
        )
    accounts = [
        {
            "id": str(fa["id"]),
            "name": fa.get("name", ""),
            "type": fa.get("type", ""),
            "identifier": fa.get("identifier", ""),
        }
        for fa in resp.json()
    ]
    creds = config.credentials or {}
    creds["financial_accounts"] = accounts
    config.credentials = creds
    return accounts


def ledger_for_financial_account(config: Any, financial_account_id: str) -> str:
    """Het grootboek dat bij een rekening hoort (kasboek, bitcoin-wallet), of "".

    Een betaling op een kasboek-*rekening* (``financial_account_id``) zet Moneybird op
    "Te rubriceren ontvangen betalingen": het wacht op een kasmutatie die er nooit komt.
    bij een bakkerij stonden zo vanaf 29-09-2026 de contante dagomzet en een
    bitcoin-betaling daar in plaats van in de kas of de wallet. Rechtstreeks op het
    grootboek boeken sluit de factuur én zet het geld op de juiste rekening.
    Moneybird geeft bij elk grootboek mee bij welke rekening het hoort; een cache van
    vóór die koppeling wordt één keer ververst (en opgeslagen).
    """
    if not financial_account_id:
        return ""

    def zoek(ledgers: list[dict[str, Any]]) -> str:
        return next(
            (
                str(la["id"])
                for la in ledgers
                if str(la.get("financial_account_id") or "") == financial_account_id
            ),
            "",
        )

    ledger = zoek((config.credentials or {}).get("ledger_accounts", []))
    if not ledger:
        ledger = zoek(fetch_ledger_accounts(config))
        config.save(update_fields=["credentials"])
    return ledger


def test_connection(config: Any) -> bool:
    """Test of Moneybird credentials geldig zijn en de administratie bereikbaar is.

    `administrations.json` is een account-niveau endpoint (zonder administration-id
    in het pad). We checken bovendien dat de geconfigureerde administration_id in de
    teruggegeven lijst zit, zodat de test echt toegang tot díe administratie bevestigt.
    """
    try:
        headers = _get_headers(config)
        admin_id = _get_admin_id(config)
        resp = _request_with_retry("GET", f"{MONEYBIRD_API_BASE}/administrations.json", headers)
        if resp.status_code != 200:
            return False
        return any(str(a.get("id")) == admin_id for a in resp.json())
    except (AccountingSyncError, Exception):
        return False
