"""Bounce-classifier voor inkomende Mailgun failure-events (Laag 1).

Pure functie zonder Django/DB. Mapt een bounce naar een categorie, eigenaar,
reden-tekst en of de klant geflagd moet worden. De sender-block-detectie gaat
ALTIJD voor de SMTP-code-mapping: een 550 die in werkelijkheid een RBL-blokkade
is hoort niet bij "adres ongeldig" en de klant mag dan niet onterecht geflagd
worden (het Mirjam-geval uit de tracker).

Zie docs/features/mail-communicatiesysteem.md voor de drie lagen en de relatie
met de webhook (Laag 1 integratie in COMMIT_2) en de digest (Laag 3).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class BounceCategory(StrEnum):
    ADRES_ONGELDIG = "adres_ongeldig"
    VERZENDER_GEBLOKKEERD = "verzender_geblokkeerd"
    TIJDELIJK = "tijdelijk"
    ONBEKEND = "onbekend"


class BounceOwner(StrEnum):
    NIEMAND = "niemand"
    BAKKER = "bakker"
    MADEFLOW = "madeflow"


# Keyword-lijsten op een lowercase error_message. Matching gebeurt met een
# leidende woordgrens (re.search(r"\b" + keyword, msg)), zodat "listed" niet
# matcht in "greylisted" terwijl "blacklisted" wel matcht via prefix
# "blacklist". Multi-word phrases ("is in rbl", "no such user") werken
# identiek omdat \b alleen voor het eerste teken hoeft te staan.
SENDER_BLOCK_KEYWORDS: tuple[str, ...] = (
    "rbl",
    "spamcop",
    "spamhaus",
    "barracuda",
    "blocklist",
    "blacklist",
    "blocked",
    "is in rbl",
    "listed",
    "reputation",
    "policy",
    # Microsoft weigert een geblokkeerde verzender met "550 5.7.606 Access
    # denied, banned sending IP". Zonder dit woord valt zo'n bounce door naar de
    # type-mapping, eindigt hij als ADRES_ONGELDIG en zetten we een klant met een
    # prima adres op email_invalid. Kwam in beeld toen we de ruwe SMTP-respons
    # gingen lezen; de lijst was tot dan afgestemd op Mailgun-formuleringen.
    "banned",
)

ADDRESS_INVALID_KEYWORDS: tuple[str, ...] = (
    "not exist",
    "no such user",
    "user unknown",
    "invalid recipient",
    "recipient rejected",
    "unknown",
)

FULL_KEYWORDS: tuple[str, ...] = (
    "full",
    "over quota",
)

ADDRESS_INVALID_CODES: frozenset[str] = frozenset({"550", "551", "553"})
FULL_CODES: frozenset[str] = frozenset({"552"})


# Reden-teksten conform UI-anker States in PLAN_BOUNCE_CLASSIFICATIE.md.
_REASON_ADRES_ONGELDIG = "Het e-mailadres bestaat niet of is ongeldig."
_REASON_VERZENDER_GEBLOKKEERD = (
    "Deze mail kon nu niet bezorgd worden door een verzendprobleem aan onze "
    "kant (MadeFlow lost dit op). Het ligt niet aan het adres van de klant. "
    "Wil je de klant bereiken, doe dat dan even telefonisch."
)
_REASON_TIJDELIJK = (
    "Tijdelijk niet bezorgd (bijv. mailbox vol of server onbereikbaar). "
    "Het systeem probeert het opnieuw."
)
_REASON_ONBEKEND = "Kon niet bezorgd worden. Controleer eventueel het e-mailadres."


@dataclass(frozen=True)
class BounceClassification:
    """Resultaat van classify_bounce. Frozen, hashable, herbruikbaar."""

    category: BounceCategory
    owner: BounceOwner
    flags_customer: bool
    reason: str


# Pre-built resultaten: dataclasses zijn frozen, dus veilig te hergebruiken
# i.p.v. per call opnieuw te alloceren.
_RESULT_VERZENDER_GEBLOKKEERD = BounceClassification(
    BounceCategory.VERZENDER_GEBLOKKEERD,
    BounceOwner.MADEFLOW,
    False,
    _REASON_VERZENDER_GEBLOKKEERD,
)
_RESULT_ADRES_ONGELDIG = BounceClassification(
    BounceCategory.ADRES_ONGELDIG,
    BounceOwner.BAKKER,
    True,
    _REASON_ADRES_ONGELDIG,
)
_RESULT_TIJDELIJK = BounceClassification(
    BounceCategory.TIJDELIJK,
    BounceOwner.BAKKER,
    False,
    _REASON_TIJDELIJK,
)
_RESULT_ONBEKEND = BounceClassification(
    BounceCategory.ONBEKEND,
    BounceOwner.MADEFLOW,
    False,
    _REASON_ONBEKEND,
)


# Postmark levert een betrouwbaar gestructureerd bounce-`Type` (C7 slaat het op in
# error_code). Structured-first mapping: directer en betrouwbaarder dan
# keyword-matching op de vrije Description-tekst. Onbekende of niet-vermelde Types
# (Unknown, ManuallyDeactivated, ...) vallen door naar de keyword/severity-fallback
# — fail-closed, dus nooit ten onrechte de klant flaggen.
_POSTMARK_TYPE_MAP: dict[str, BounceClassification] = {
    "HardBounce": _RESULT_ADRES_ONGELDIG,
    "BadEmailAddress": _RESULT_ADRES_ONGELDIG,
    "SoftBounce": _RESULT_TIJDELIJK,
    "Transient": _RESULT_TIJDELIJK,
    "DnsError": _RESULT_TIJDELIJK,
    "Blocked": _RESULT_VERZENDER_GEBLOKKEERD,
    "DMARCPolicy": _RESULT_VERZENDER_GEBLOKKEERD,
}


def _matches_any(msg: str, keywords: tuple[str, ...]) -> bool:
    """True als een van de keywords aan een woordgrens in msg voorkomt.

    Leidende ``\\b`` voorkomt dat "listed" matcht in "greylisted", terwijl
    "blacklisted" wel matcht via prefix "blacklist".
    """
    for kw in keywords:
        if re.search(r"\b" + re.escape(kw), msg):
            return True
    return False


def _is_sender_block(msg: str) -> bool:
    return _matches_any(msg, SENDER_BLOCK_KEYWORDS)


def classify_bounce(
    error_code: str,
    error_message: str,
    severity: str,
    mta_response: str = "",
) -> BounceClassification:
    """Map een bounce naar categorie + eigenaar + reden + flag-besluit.

    Sender-block gaat ALTIJD eerst, en sinds deze versie ook echt. Voorheen
    returnde de gestructureerde Postmark-mapping ervoor, waardoor een
    ``SoftBounce`` blind op TIJDELIJK uitkwam terwijl de SMTP-respons letterlijk
    "blocked using bl.spamcop.net" zei. De bakker las dan dat het aan de mailbox
    van de klant lag en dat het systeem het opnieuw zou proberen, terwijl het aan
    onze verzendkant lag en er niets opnieuw geprobeerd werd.

    De keyword-check kijkt naar de ruwe SMTP-respons (``mta_response``, Postmark
    `Details`) plus de melding. Die eerste draagt de werkelijke reden; de tweede
    blijft meedoen voor het Mailgun-pad, dat geen aparte details-tekst kende.

    0. sender-block keyword in SMTP-respons of melding -> VERZENDER_GEBLOKKEERD
    1. bekend Postmark-Type in code -> directe gestructureerde mapping
    2. severity == "temporary" -> TIJDELIJK
    3. code 550/551/553 of adres-keyword -> ADRES_ONGELDIG (flagt de klant)
    4. code 552 of full-keyword -> TIJDELIJK
    5. anders -> ONBEKEND

    De volgorde is bewust fail-safe richting "het ligt aan ons": een klant ten
    onrechte op ``email_invalid`` zetten kost hem alle post, terwijl een gemiste
    adres-flag ons alleen een nutteloze verzendpoging kost.
    """
    code = (error_code or "").strip()
    sev = (severity or "").strip().lower()
    haystack = f"{mta_response or ''} {error_message or ''}".lower()

    if _is_sender_block(haystack):
        return _RESULT_VERZENDER_GEBLOKKEERD

    structured = _POSTMARK_TYPE_MAP.get(code)
    if structured is not None:
        return structured

    if sev == "temporary":
        return _RESULT_TIJDELIJK
    if code in ADDRESS_INVALID_CODES or _matches_any(haystack, ADDRESS_INVALID_KEYWORDS):
        return _RESULT_ADRES_ONGELDIG
    if code in FULL_CODES or _matches_any(haystack, FULL_KEYWORDS):
        return _RESULT_TIJDELIJK
    return _RESULT_ONBEKEND
