"""Taal richting de betaalprovider: alleen aantoonbaar ondersteunde waarden (COMMIT_79).

Mollie create-payment (`POST /v2/payments`) kent een optioneel veld `locale` voor de
betaalpagina; zonder dat veld kiest Mollie de browsertaal. Bron: docs.mollie.com,
reference/create-payment (geraadpleegd 2026-11-09), waarden `nl_NL`, `en_GB`, `de_DE`,
`fr_FR` staan daar in de lijst. De lokale SDK (mollie-api-python 3.9.1) geeft de body
ongewijzigd door en kent `Payment.locale`.

Mollie payment links (`POST /v2/payment-links`) hebben geen `locale`-veld (zelfde bron,
reference/create-payment-link); daar sturen we dus nooit een taal mee. De terminal
(point-of-sale) toont geen betaalpagina aan de klant en valt buiten deze adapter.

Let op bij overschrijving: Mollie gebruikt de locale ook om het rekeningnummer te kiezen
waarop de klant overmaakt (NL, BE of DE). Daarom stuurt create-payment de ordertaal altijd
mee, ook NL als `nl_NL` (besluit 2026-11-09, COMMIT_80C001): een NL-klant krijgt
het Nederlandse rekeningnummer, een buitenlandse klant de betaalpagina in eigen taal.
Bedragen, methodes, redirect- en webhook-URL's blijven ongewijzigd; alleen het veld
`locale` komt erbij.
"""

from __future__ import annotations

from typing import Literal

Endpoint = Literal["payments", "payment_links"]

# Taal van MadeFlow naar Mollie-locale. Engels als en_GB: Europese datum- en getalnotatie.
MOLLIE_PAYMENT_LOCALES: dict[str, str] = {
    "nl": "nl_NL",
    "en": "en_GB",
    "de": "de_DE",
    "fr": "fr_FR",
}

# Welke Mollie-endpoints een taal accepteren. Een nieuw endpoint staat hier pas na een
# aantoonbare bron; onbekend weigert.
ENDPOINT_ACCEPTS_LOCALE: dict[str, bool] = {
    "payments": True,
    "payment_links": False,
}


class ProviderLocaleError(ValueError):
    """Taal of endpoint is niet aantoonbaar ondersteund; er gaat niets naar de provider."""


def mollie_locale(language: str) -> str:
    """Mollie-locale voor een ondersteunde MadeFlow-taal; onbekend weigert (fail-closed)."""
    locale = MOLLIE_PAYMENT_LOCALES.get(language)
    if locale is None:
        raise ProviderLocaleError(f"Geen ondersteunde betaaltaal: {language!r}")
    return locale


def mollie_locale_fields(endpoint: Endpoint, language: str) -> dict[str, str]:
    """De extra body-velden voor dit endpoint: `{"locale": ...}` of leeg.

    Waarheids-contract: alleen het veld `locale`, alleen voor een endpoint dat het
    aantoonbaar accepteert, en alleen voor nl/en/de/fr. Een onbekend endpoint of een
    onbekende taal weigert, ook als het endpoint geen taal kent, zodat een fout in de
    ordertaal niet stil verdwijnt.
    """
    accepts = ENDPOINT_ACCEPTS_LOCALE.get(endpoint)
    if accepts is None:
        raise ProviderLocaleError(f"Onbekend betaalendpoint: {endpoint!r}")
    locale = mollie_locale(language)
    return {"locale": locale} if accepts else {}
