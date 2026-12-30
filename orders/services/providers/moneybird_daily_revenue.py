"""Dagomzet als Moneybird externe verkoopfactuur (ADR-0014).

Vanaf de cutover (1 okt 2026) gaat de dagomzet per dag per locatie als
``external_sales_invoice`` naar Moneybird in plaats van als memoriaal: regels per
btw-tarief x omzetrekening met btw-code, zodat de btw in het btw-rapport komt.

Contract:
- Gegarandeerd: de regels sluiten per tarief exact op ``vat_breakdown`` (dus het
  factuurtotaal op ``total_incl_vat``); elke regel heeft een ``ledger_account_id`` en,
  behalve bij 0%, een ``tax_rate_id``; een retry na een timeout boekt nooit dubbel
  (lookup op referentie vóór de POST).
- Fail-closed (``AccountingSyncError``, niets geboekt): geen mapping, een ontbrekende
  rekening of btw-code, een lege ``ledger_vat_breakdown`` bij omzet, een mislukte lookup
  of contact-aanmaak.
- Correcties (COMMIT_9): een eigen externe factuur met referentie ``...-C<pk>``, negatief
  of positief; Moneybird accepteert negatieve regels en betalingen (spike c).
- Veldnamen volgen de spike van 27 sep 2026 (plan-tripwires): de factuur is direct
  ``open``, zonder ``due_date``; zoeken kan alleen op periode, de referentie wordt
  client-side exact gematcht.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from core.exceptions import AccountingSyncError
from orders.services.providers.moneybird import (
    _api_url,
    _build_ledger_details,
    _daily_revenue_reference,
    _get_headers,
    _line_rate,
    _request_with_retry,
)

DAILY_REVENUE_CONTACT_NAME = "Dagomzet"
_CONTACT_ID_KEY = "daily_revenue_contact_id"


def ensure_daily_revenue_contact(config: Any) -> str:
    """Het vaste Moneybird-contact "Dagomzet" van deze administratie (zonder e-mail).

    Volgorde: id uit ``config.credentials``; anders zoeken op exacte naam; anders
    aanmaken met alleen ``company_name``. Een gevonden of nieuw id wordt in de
    credentials van déze config bewaard. Geen e-mail, dus nooit mail naar dit contact.
    """
    credentials = config.credentials or {}
    existing = str(credentials.get(_CONTACT_ID_KEY) or "")
    if existing:
        return existing

    headers = _get_headers(config)
    resp = _request_with_retry(
        "GET", _api_url(config, f"contacts.json?query={DAILY_REVENUE_CONTACT_NAME}"), headers
    )
    if resp.status_code != 200 or not isinstance(resp.json(), list):
        raise AccountingSyncError(
            f"Moneybird contact zoeken mislukt: {resp.status_code} {resp.text[:200]}"
        )
    contact_id = next(
        (
            str(c["id"])
            for c in resp.json()
            if isinstance(c, dict) and c.get("company_name") == DAILY_REVENUE_CONTACT_NAME
        ),
        "",
    )
    if not contact_id:
        payload = {"contact": {"company_name": DAILY_REVENUE_CONTACT_NAME}}
        create = _request_with_retry("POST", _api_url(config, "contacts.json"), headers, payload)
        if create.status_code not in (200, 201):
            raise AccountingSyncError(
                f"Moneybird contact Dagomzet aanmaken mislukt: {create.status_code} {create.text[:200]}"
            )
        contact_id = str(create.json()["id"])

    config.credentials = {**credentials, _CONTACT_ID_KEY: contact_id}
    config.save(update_fields=["credentials", "updated_at"])
    return contact_id


def find_external_invoice_by_reference(
    config: Any, date_iso: str, reference: str
) -> dict[str, Any] | None:
    """Zoek een externe factuur op (boekdatum, exacte referentie); ``None`` als die er niet is.

    Moneybird filtert alleen op periode; de exacte referentie-match gebeurt hier.
    Fail-closed: een non-200 of een onverwachte vorm raised, zodat de caller nooit blind
    post. Returnt het hele document (met ``payments``), zodat betalingen idempotent kunnen.
    """
    day = date_iso.replace("-", "")
    resp = _request_with_retry(
        "GET",
        _api_url(config, f"external_sales_invoices.json?filter=period:{day}..{day}"),
        _get_headers(config),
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
            return doc
    return None


def build_daily_revenue_details(config: Any, export_dict: dict[str, Any]) -> list[dict[str, Any]]:
    """Detailregels uit ``ledger_vat_breakdown``: per btw-tarief x Moneybird-omzetrekening."""
    mapping = (config.credentials or {}).get("ledger_accounts_mapping") or {}
    if not mapping:
        raise AccountingSyncError(
            "Moneybird dagomzet-sync niet mogelijk: geen grootboekrekening-mapping. "
            "Ga naar Instellingen > Boekhouding om de mapping in te stellen."
        )
    rows = export_dict.get("ledger_vat_breakdown") or []
    if not rows and Decimal(str(export_dict.get("total_incl_vat", "0"))) != 0:
        raise AccountingSyncError(
            "Moneybird dagomzet-sync gestopt: de uitsplitsing per grootboek ontbreekt voor deze dag. "
            "Er is niets geboekt."
        )
    return _build_ledger_details(
        config, mapping, daily_revenue_entries(export_dict), export_dict.get("vat_breakdown", [])
    )


def daily_revenue_entries(export_dict: dict[str, Any]) -> list[tuple[str, Decimal, Decimal]]:
    """``(grootboekcode, tarief, grondslag)`` uit de ``ledger_vat_breakdown`` van een record."""
    try:
        return [
            (str(row["ledger_category"]), _line_rate(row["rate"]), Decimal(str(row["base"])))
            for row in export_dict.get("ledger_vat_breakdown") or []
        ]
    except (KeyError, InvalidOperation) as exc:
        raise AccountingSyncError(
            f"Moneybird dagomzet-sync gestopt: onleesbare uitsplitsing ({exc})."
        ) from exc


def push_daily_revenue_external(config: Any, export_dict: dict[str, Any]) -> str:
    """Push één dagomzet-record (ook een correctie) als externe verkoopfactuur; returnt het id.

    Bedragen blijven getekend: een annulering wordt een negatieve factuur. Volgorde: regels bouwen (faalt dicht vóór enige call), lookup op referentie (bestaat
    hij al na een timeout, dan dat id), contact, dan POST.
    """
    details = build_daily_revenue_details(config, export_dict)
    date_iso = str(export_dict.get("date", ""))
    reference = _daily_revenue_reference(export_dict)

    existing = find_external_invoice_by_reference(config, date_iso, reference)
    if existing is not None:
        return str(existing["id"])

    payload = {
        "external_sales_invoice": {
            "contact_id": ensure_daily_revenue_contact(config),
            "reference": reference,
            "date": date_iso,
            "source": "MadeFlow",
            "prices_are_incl_tax": True,
            "details_attributes": details,
        }
    }
    resp = _request_with_retry(
        "POST", _api_url(config, "external_sales_invoices.json"), _get_headers(config), payload
    )
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"Moneybird dagomzet-factuur aanmaken mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json()["id"])


def get_external_invoice_payments(config: Any, invoice_id: str) -> dict[str, str]:
    """Bestaande betalingen op een externe factuur: ``{transaction_identifier: betaling-id}``.

    Spike 27 sep: de factuur-GET bevat ``payments`` met hun ``transaction_identifier``.
    Zo kan een retry een betaling overnemen die na een timeout wel is aangekomen.
    Fail-closed bij een non-200 of een onverwachte vorm.
    """
    resp = _request_with_retry(
        "GET",
        _api_url(config, f"external_sales_invoices/{invoice_id}.json"),
        _get_headers(config),
        retry_on_404=True,
    )
    if resp.status_code != 200 or not isinstance(resp.json(), dict):
        raise AccountingSyncError(
            f"Moneybird dagomzet-factuur lezen mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return {
        str(p["transaction_identifier"]): str(p["id"])
        for p in resp.json().get("payments") or []
        if isinstance(p, dict) and p.get("transaction_identifier")
    }


def post_external_invoice_payment(
    config: Any,
    invoice_id: str,
    *,
    price: str,
    payment_date: str,
    transaction_identifier: str,
    financial_account_id: str = "",
    ledger_account_id: str = "",
) -> str:
    """Registreer één betaling op een externe factuur; returnt het betaling-id.

    Precies één van de twee rekeningen: ``financial_account_id`` (kasboek, bitcoin-wallet)
    of ``ledger_account_id`` (Tussenrekening Mollie, route ii uit de spike). Nooit een
    grootboek-id in ``financial_account_id``: dat zijn aparte ID-ruimtes.
    """
    if bool(financial_account_id) == bool(ledger_account_id):
        raise AccountingSyncError("Dagomzet-betaling: precies één tegenrekening vereist.")
    payment: dict[str, str] = {
        "price": price,
        "payment_date": payment_date,
        "transaction_identifier": transaction_identifier,
    }
    if financial_account_id:
        payment["financial_account_id"] = financial_account_id
    else:
        payment["ledger_account_id"] = ledger_account_id
    resp = _request_with_retry(
        "POST",
        _api_url(config, f"external_sales_invoices/{invoice_id}/payments.json"),
        _get_headers(config),
        {"payment": payment},
    )
    if resp.status_code not in (200, 201):
        raise AccountingSyncError(
            f"Moneybird dagomzet-betaling registreren mislukt: {resp.status_code} {resp.text[:200]}"
        )
    return str(resp.json()["id"])


def fetch_external_invoice_booked_total(
    config: Any, export_dict: dict[str, Any], *, external_id: str
) -> tuple[Decimal | None, int]:
    """Lees een externe dagomzet-factuur terug: ``(total_price_incl_tax, n_calls)``.

    Getekend (een correctie is negatief), anders dan de debet-som van een memoriaal.
    Eerst GET op ``external_id``; bij 404 of leeg id terugval op de referentie-lookup.
    ``None`` = verdwenen. Read-only. Fail-closed: andere non-200 of onverwachte vorm
    raised ``AccountingSyncError``.
    """
    calls = 0
    doc: dict[str, Any] | None = None
    if external_id:
        resp = _request_with_retry(
            "GET",
            _api_url(config, f"external_sales_invoices/{external_id}.json"),
            _get_headers(config),
        )
        calls += 1
        if resp.status_code == 200 and isinstance(resp.json(), dict):
            doc = resp.json()
        elif resp.status_code != 404:
            raise AccountingSyncError(
                f"Moneybird dagomzet-teruglees mislukt: {resp.status_code} {resp.text[:200]}"
            )
    if doc is None:
        doc = find_external_invoice_by_reference(
            config, str(export_dict.get("date", "")), _daily_revenue_reference(export_dict)
        )
        calls += 1
        if doc is None:
            return None, calls
    if "total_price_incl_tax" not in doc:
        raise AccountingSyncError("Moneybird dagomzet-teruglees: onverwachte respons-vorm")
    return Decimal(str(doc["total_price_incl_tax"])), calls
