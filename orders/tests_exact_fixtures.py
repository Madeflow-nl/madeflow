"""Opgenomen responsvormen van Exact Online voor provider-tests.

Herkomst: proef tegen een eigen testadministratie (21 nov 2026). Alle GUID's, het
divisienummer en namen zijn vervangen door verzonnen waarden; velden als Creator en
Modifier zijn weggelaten. De VORM is echt en daar gaat het om: zie de valkuilen in
docs/features/exact-koppeling.md.
"""

from __future__ import annotations

import copy
import json
from datetime import date
from typing import Any

DIVISION = "100200"
BASE = f"https://start.exactonline.nl/api/v1/{DIVISION}"
GUID_A = "11111111-aaaa-4bbb-8ccc-000000000001"
GUID_B = "11111111-aaaa-4bbb-8ccc-000000000002"

RATE_HEADERS = {
    "X-RateLimit-Limit": "5000",
    "X-RateLimit-Remaining": "4990",
    "X-RateLimit-Reset": "1778112000000",
    "X-RateLimit-Minutely-Limit": "60",
    "X-RateLimit-Minutely-Remaining": "57",
    "X-RateLimit-Minutely-Reset": "1778061630000",
}


class FakeResponse:
    """Minimale stand-in voor requests.Response: status, body, kopregels."""

    def __init__(
        self, status_code: int, body: Any = None, headers: dict[str, str] | None = None
    ) -> None:
        self.status_code = status_code
        self._body = body
        self.headers = dict(RATE_HEADERS if headers is None else headers)
        self.text = "" if body is None else json.dumps(body)

    def json(self) -> Any:
        if self._body is None:
            raise ValueError("lege body")
        return self._body


def _meta(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "__metadata": {"uri": f"{BASE}/x(guid'{GUID_A}')", "type": "Exact.Web.Api.Models.X"}
    } | row


def _vat(code: str, name: str, kind: str, pct: float, **extra: Any) -> dict[str, Any]:
    row = {"Code": code, "Description": name, "Type": kind, "Percentage": pct}
    return row | {"VATTransactionType": "B", "Charged": False, "IsBlocked": False} | extra


VAT_CODES: list[dict[str, Any]] = [
    _vat("0  ", "Geen BTW", "N", 0),
    _vat("1  ", "BTW laag tarief, exclusief", "E", 0.09),
    _vat("2  ", "BTW hoog tarief, exclusief", "E", 0.21),
    _vat("3  ", "BTW laag tarief, inclusief", "I", 0.09),
    _vat("4  ", "BTW hoog tarief, inclusief", "I", 0.21),
    _vat("5  ", "BTW verlegd, inclusief", "I", 0.09, Charged=True),
    _vat("13 ", "BTW laag inkoop, inclusief", "I", 0.09, VATTransactionType="P"),
    _vat("20 ", "BTW 0% (alleen grondslag)", "B", 0),
    _vat("12 ", "BTW overige tarieven", "E", 0.12, IsBlocked=True),
]
GL = {
    "1000": "22222222-aaaa-4bbb-8ccc-000000001000",
    "1290": "22222222-aaaa-4bbb-8ccc-000000001290",
    "1295": "22222222-aaaa-4bbb-8ccc-000000001295",
    "1296": "22222222-aaaa-4bbb-8ccc-000000001296",
    "1300": "22222222-aaaa-4bbb-8ccc-000000001300",
    "8000": "22222222-aaaa-4bbb-8ccc-000000008000",
    "8010": "22222222-aaaa-4bbb-8ccc-000000008010",
    "8020": "22222222-aaaa-4bbb-8ccc-000000008020",
}
# Een kasboek heeft een eigen rekening (de kas); daar staat het contante geld. Kasboek 10 van de
# testadministratie heeft AllowVAT uit, en boeken met btw werkt toch (proef 7 dec 2026).
JOURNALS = [
    {
        "Code": "10",
        "Description": "Kasboek",
        "Type": 10,
        "AllowVAT": False,
        "GLAccount": GL["1000"],
    },
    {"Code": "70", "Description": "Verkoopboek", "Type": 20, "AllowVAT": False, "GLAccount": None},
    {"Code": "90", "Description": "Memoriaal", "Type": 90, "AllowVAT": False, "GLAccount": None},
]
GL_ACCOUNTS = [
    {"ID": GL["1000"], "Code": "1000", "Description": "Kas", "Type": 10},
    {"ID": GL["1290"], "Code": "1290", "Description": "Kassalade", "Type": 90},
    {"ID": GL["1295"], "Code": "1295", "Description": "Tussenrekening betaalaanbieder", "Type": 90},
    {"ID": GL["1296"], "Code": "1296", "Description": "Tussenrekening pin", "Type": 90},
    {"ID": GL["1300"], "Code": "1300", "Description": "Debiteuren", "Type": 20},
    {"ID": GL["8000"], "Code": "8000", "Description": "Omzet hoog tarief", "Type": 110},
    {"ID": GL["8010"], "Code": "8010", "Description": "Omzet laag tarief", "Type": 110},
    {"ID": GL["8020"], "Code": "8020", "Description": "Omzet nultarief", "Type": 110},
]
SETUP: dict[str, Any] = {
    "revenue_journal": "10",
    "sales_journal": "70",
    "vat": {
        "0.0900": {"vat_code": "3", "revenue_account": GL["8010"]},
        "0.2100": {"vat_code": "4", "revenue_account": GL["8000"]},
    },
    "payment_accounts": {"pin": GL["1296"], "mollie": GL["1295"]},
}


def rows_as_results(rows: list[dict[str, Any]], next_url: str = "") -> FakeResponse:
    """Zonder $top: ``d`` is een object met ``results`` (en soms ``__next``)."""
    d: dict[str, Any] = {"results": [_meta(r) for r in rows]}
    if next_url:
        d["__next"] = next_url
    return FakeResponse(200, {"d": d})


def rows_as_list(rows: list[dict[str, Any]]) -> FakeResponse:
    """Met $top: ``d`` is een kale lijst, zonder ``results``."""
    return FakeResponse(200, {"d": [_meta(r) for r in rows]})


def created(entry_id: str = GUID_A) -> FakeResponse:
    """Geslaagde POST: alleen het id is betrouwbaar, de rest komt vaak leeg terug."""
    return FakeResponse(201, {"d": _meta({"ID": entry_id, "Code": None, "Name": None})})


def validation_error(text: str = "Verplicht: Dagboek") -> FakeResponse:
    """Exact meldt invoerfouten als HTTP 500 met een Nederlandse tekst."""
    return FakeResponse(500, {"error": {"code": "", "message": {"lang": "", "value": text}}})


def rate_limited(reset_ms: int, daily_remaining: str = "4000") -> FakeResponse:
    """429: lege body, geen Retry-After; het wachtmoment staat in de kopregel."""
    headers = RATE_HEADERS | {
        "X-RateLimit-Remaining": daily_remaining,
        "X-RateLimit-Minutely-Remaining": "0",
        "X-RateLimit-Minutely-Reset": str(reset_ms),
    }
    return FakeResponse(429, None, headers)


def token_not_expired() -> FakeResponse:
    """Te vroeg verversen (voor 570 s): 400, geen verbroken koppeling."""
    return FakeResponse(
        400,
        {
            "error": "access_denied",
            "error_description": "Rate limit exceeded: access_token not expired",
        },
        {},
    )


def attach_token_chain(config: Any, exact_user_id: str = "nep-exact-gebruiker") -> Any:
    """Geef een test-koppeling een verse tokenketen (herkenbaar nep, 0 seconden oud)."""
    from orders.services.exact_token_chain import store_from_authorization

    store_from_authorization(config, "nep-token", "nep-refresh", exact_user_id)
    return config.exact_token_chain


def invoices_on() -> Any:
    """Zet voor een test of testklasse het boeken van facturen aan.

    Voor Exact staat dat uit tot de factuurvorm een eigen proef heeft gehad; de tests van het
    wachten en inhalen toetsen het mechanisme dat daarna weer geldt.
    """
    from dataclasses import replace
    from unittest.mock import patch

    from orders.services.providers.exact_provider import ExactProvider

    return patch.object(
        ExactProvider, "capabilities", replace(ExactProvider.capabilities, invoices=True)
    )


def with_setup(config: Any) -> Any:
    """Geef een test-koppeling de keuzelijsten en een volledige, geldige inrichting."""
    from orders.services.providers import exact_setup

    creds = config.credentials or {}
    creds[exact_setup.JOURNALS_KEY] = [
        {
            "code": j["Code"],
            "name": j["Description"],
            "type": j["Type"],
            "allow_vat": j["AllowVAT"],
            "gl_account": j["GLAccount"] or "",
        }
        for j in JOURNALS
    ]
    creds[exact_setup.VAT_CODES_KEY] = [
        {
            "code": v["Code"].strip(),
            "name": v["Description"],
            "type": v["Type"],
            "rate": f"{v['Percentage']:.4f}",
            "sales": v["VATTransactionType"] != "P" and not v["Charged"],
        }
        for v in VAT_CODES
        if not v["IsBlocked"]
    ]
    creds[exact_setup.ACCOUNTS_KEY] = [
        {"id": a["ID"], "code": a["Code"], "name": a["Description"], "type": a["Type"]}
        for a in GL_ACCOUNTS
    ]
    # Een kopie: een test die de inrichting wijzigt, mag de volgende test niet raken.
    creds[exact_setup.SETUP_KEY] = copy.deepcopy(SETUP)
    config.credentials = creds
    config.books_from = date(2026, 1, 1)
    config.save(update_fields=["credentials", "books_from", "updated_at"])
    return config
