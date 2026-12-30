"""
Sentry before_send filter: ruis droppen, echte fouten doorlaten.

Pure functie (dict-in/dict-uit, geen HTTP/model-toegang) zodat hij los te
unit-testen is zonder deploy-settings te laden. Gebruikt in
``bakery_backoffice/settings/deploy.py`` als ``before_send=`` van
``sentry_sdk.init``.

Fail-open: bij twijfel of een onverwachte event-structuur laat de filter het
event ALTIJD door. Liever een ruis-event te veel dan een echte fout verliezen.
Codes en tokens (cadeau spec 39) gaan er fail-closed uit: crasht die scrub, dan
verdwijnen de dragers (request, breadcrumbs, extra, frame-vars) en blijft de fout.

Zie ``docs/features/sentry-ruis-filter.md`` voor de filter-regel-tabel.
"""

from __future__ import annotations

import re
from typing import Any

from django.core.exceptions import SuspiciousOperation

# Exacte logger-naam, NIET de hele django.security-namespace: CSRF-fouten
# loggen onder django.security.csrf en die willen we juist kunnen zien.
_DISALLOWED_HOST_LOGGER = "django.security.DisallowedHost"

# URL-prefixes waarvan het pad een geldig login/afmeld-token bevat. Die mogen
# niet naar Sentry lekken (geraden/hergebruikt token = account-overname /
# ongewenste afmelding). Generiek lijstje zodat volgende magic-link-features
# automatisch geborgd zijn.
_TOKEN_URL_PREFIXES = (
    "/account/auto-login/",
    "/account/mail/afmelden/",
    "/account/herinnering/",
    "/account/wachtwoord-instellen/",
    "/vaste-bestelling/activeren/",
    # Cadeaulinks (broodje-als-cadeautje): persoonlijke bevestig-/doorgeeftoken.
    "/cadeau/bevestigen/",
    "/cadeau/doorgeven/",
    # Statuspagina van een bestelling: het volgtoken staat in het pad. "/api/orders/"
    # staat in _TEXT_ONLY_TOKEN_PREFIXES: wel redigeren, frame-vars houden.
    "/bestelling/",
    # Vervoerder-webhook (verzendkoppeling.md): het webhook-token staat in het pad.
    "/webhooks/vervoerder/",
    # Voorbeeldlink van een dichte winkel (winkel-dicht.md): het token staat in het pad.
    "/winkel-voorbeeld/",
    # BakteamROOD okt 2026 (BTR-2026-0103): routes met een geheim in het pad die nog
    # ontbraken. Login-/activatielinks, ondertekenen, demo-login, betaal- en
    # bevestigingspagina's (volgtoken verloopt nooit), incasso-bevestiging, de
    # open-order-link en de kassa-paden. Specifieke prefixes, zodat gewone pagina's
    # (bv. /betalingen/) leesbaar blijven.
    "/account/inloglink/",
    "/account/activeren/",
    "/account/aanmaken/",
    "/demo-login/",
    "/onderteken/",
    "/ophaalpunt/bedankt/",
    "/betaling/terug/",
    "/vandaag/reserveer/terug/",
    "/vandaag/reserveer/status/",
    "/betaling/mislukt/",
    "/betaling/opnieuw/",
    "/bevestiging/",
    "/betaal/f/",
    "/herhaling/bevestigen/",
    "/herhaling/bevestigd/",
    "/api/open-order/",
    "/wachtwoord-instellen/",
    "/betaald/",
    # Boekhoudwizard W9b: de link voor de boekhouder staat in het pad.
    "/orders/boekhouder/",
)
# Alleen uit tekst en URL's redigeren, niet als "geheim pad" behandelen: de status-
# en checkout-API van de webshop draagt het volgtoken in het pad, maar Sentry moet
# daar de frame-vars houden om checkoutfouten te zien. De statuspagina roept deze API
# zelf aan, dus zonder redactie stond het volgtoken (verloopt nooit) alsnog in de
# Caddy-log en in de browser-breadcrumbs (koude blik 22 okt 2026).
_TEXT_ONLY_TOKEN_PREFIXES = ("/api/orders/",)
# Alles wat uit tekst, URL's, logs en browser-telemetrie geredigeerd wordt.
REDACTED_TOKEN_PREFIXES = (*_TOKEN_URL_PREFIXES, *_TEXT_ONLY_TOKEN_PREFIXES)
# Checkouttoken van een cadeaulink zit in het fragment (/bestellen/#cadeau=...).
# De server ziet dat nooit, maar browser-telemetrie en de js-error-beacon wel.
_TOKEN_FRAGMENT = "#cadeau="
# Een prefix telt ook URL-gecodeerd (bv. ?next=%2Fcadeau%2Fbevestigen%2F...).
_ENCODED = {"/": r"(?:/|%(?:25)?2[Ff])", "#": r"(?:#|%(?:25)?23)", "=": r"(?:=|%(?:25)?3[Dd])"}


def _prefix_pattern(prefix: str) -> str:
    return "".join(_ENCODED.get(char, re.escape(char)) for char in prefix)


_TOKEN_TEXT = re.compile(
    "("
    + "|".join(_prefix_pattern(p) for p in (*REDACTED_TOKEN_PREFIXES, _TOKEN_FRAGMENT))
    + r")[^\s\"'<>]*"
)
# Querywaarden die een code of token dragen (een getypte cadeaucode, een token in een
# link). Alleen na een scheidingsteken, dus 'zipcode=' of 'csrfmiddlewaretoken=' niet.
SECRET_PARAMS = (
    "gift_code",
    "gift_token",
    "cadeau",
    "bevestig",
    "code",
    "token",
    "confirm_token",
    "share_token",
    "checkout_token",
)
_SECRET_QUERY = re.compile(
    r"((?:^|[?&;#]|%(?:25)?(?:3[Ff]|26|23))(?:"
    + "|".join(SECRET_PARAMS)
    + r")(?:=|%(?:25)?3[Dd]))(?:[^&#\s\"'<>%]|%(?!(?:25)?(?:26|23)))*"
)
# Cadeaucode zoals uitgegeven: ``<PREFIX>-XXXX-XXXX`` of ``XXXX-XXXX``, tekens uit
# gifts.services.credentials.CODE_ALPHABET (geen 0/1/I/L/O). Alleen hoofdletters en
# niet als deel van een langer streepjeswoord, zodat uuid's, datums en ordernummers
# (bevatten 0/1) blijven staan. Kleine letters bewust niet: productslugs als
# 'spelt-mega-hart' zouden dan vals raken.
_CODE_CHARS = "[2-9A-HJKMNP-Z]"
_GIFT_CODE = re.compile(
    rf"(?<![A-Za-z0-9-])(?:[A-Z0-9]{{1,12}}-)?{_CODE_CHARS}{{4}}-{_CODE_CHARS}{{4}}(?![A-Za-z0-9-])"
)
# django.core.signing.BadSignature noemt de handtekening van het token letterlijk.
_BAD_SIGNATURE = re.compile(r'Signature "[^"]*"')
# E-mailadressen in vrije tekst (logregel, exceptiontekst): een f-string-log met de
# exceptietekst kan het adres van een klant bevatten (BakteamROOD okt 2026, B4). Eén
# centrale scrub in plaats van elke logregel apart; ook toekomstige regels vallen eronder.
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


def scrub_token_text(text: str) -> str:
    """Token-URL's, geheime querywaarden en cadeaucodes uit vrije tekst (logregels, events)."""
    text = _TOKEN_TEXT.sub(r"\1[token]", text)
    text = _SECRET_QUERY.sub(r"\1[token]", text)
    text = _GIFT_CODE.sub("[code]", text)
    return _BAD_SIGNATURE.sub('Signature "[token]"', text)


def _scrub_token_url(url: str) -> str:
    """Vervang token + query door een placeholder, behoud scheme/host/prefix."""
    for prefix in (*REDACTED_TOKEN_PREFIXES, _TOKEN_FRAGMENT):
        idx = url.find(prefix)
        if idx != -1:
            return url[: idx + len(prefix)] + "[token]"
    return scrub_token_text(url)


# Herkenning van een interactieve manage.py shell / shell_plus. In Sentry staat
# het pad als '...management.commands.shell' (en '...commands.shell_plus', dat
# deze substring ook bevat). Cron-commands hebben hun eigen naam in het pad
# (...commands.generate_daily_revenue, ...batch_sync_accounting), dus die worden
# NIET geraakt - precies de bedoeling: cron-fouten blijven zichtbaar.
_SHELL_CULPRIT_MARKER = "commands.shell"

# PII-sleutels die nooit naar Sentry mogen lekken via log-extra of breadcrumbs.
# De request-body/cookies/headers worden apart gescrubd; dit dekt het pad waar
# code zelf PII in een log-record stopt (bv. logger.error(..., to=email)).
_PII_KEYS = frozenset(
    {"to", "cc", "bcc", "recipient", "recipient_email", "email", "e-mail", "phone", "telefoon"}
)
_REDACTED = "[redacted]"
# Parameternaam die we in Sentry laten staan; al het andere is mogelijk een waarde.
_QUERY_KEY = re.compile(r"[A-Za-z0-9_.\-\[\]]{1,40}")


def _scrub_pii_mapping(data: Any) -> None:
    """Vervang PII-waarden in een dict in-place door een placeholder (case-insensitive sleutel)."""
    if not isinstance(data, dict):
        return
    for key in list(data.keys()):
        if isinstance(key, str) and key.lower() in _PII_KEYS:
            data[key] = _REDACTED


# Sleutels waarvan de waarde een code of token is, waar ze ook staan (frame-vars,
# log-extra, breadcrumbdata, contexts). 'code' zelf niet: te algemeen (statuscodes),
# die vangt de codepatroon-scrub op de waarde.
# tracking_token, plain_token (checkout) en pay_token: het volg- en betaaltoken staan
# als lokale variabele in de status- en checkout-code, waar de frame-vars verder
# blijven. De repr van PlaceWebshopOrderResult verbergt het token zelf (koude blik 22 okt).
_SECRET_KEYS = frozenset(SECRET_PARAMS) - {"code"} | {
    "raw_code",
    "signed_value",
    "tracking_token",
    "plain_token",
    "pay_token",
}
_MAX_DEPTH = 20
# Een event dat een cadeaumodule of een tokenpad raakt verliest alle frame-vars:
# lokale variabelen (ook in django.core.signing) kunnen het ruwe token bevatten.
_SECRET_MODULE_ROOT = "gifts"
_SECRET_PATH_MARKERS = (*_TOKEN_URL_PREFIXES, "/cadeau/")


def _scrub_deep(value: Any, depth: int = 0) -> Any:
    """Scrub elke string in een geneste dict/list in-place; geheime sleutels geheel."""
    if isinstance(value, str):
        return _EMAIL.sub("[e-mail]", scrub_token_text(value))
    if depth > _MAX_DEPTH:
        return value
    if isinstance(value, dict):
        for key in list(value.keys()):
            if isinstance(key, str) and key.lower() in _SECRET_KEYS:
                value[key] = _REDACTED
            else:
                value[key] = _scrub_deep(value[key], depth + 1)
    elif isinstance(value, list):
        for index, item in enumerate(value):
            value[index] = _scrub_deep(item, depth + 1)
    return value


def _frames(event: dict[str, Any]) -> list[dict[str, Any]]:
    """Alle stackframes van exceptions en threads (Sentry: {'values': [...]} of lijst)."""
    frames: list[dict[str, Any]] = []
    for section in ("exception", "threads"):
        block = event.get(section)
        values = block.get("values") if isinstance(block, dict) else block
        for value in values if isinstance(values, list) else ():
            stack = value.get("stacktrace") if isinstance(value, dict) else None
            found = stack.get("frames") if isinstance(stack, dict) else None
            if isinstance(found, list):
                frames.extend(frame for frame in found if isinstance(frame, dict))
    return frames


def _in_secret_context(event: dict[str, Any], frames: list[dict[str, Any]]) -> bool:
    request = event.get("request")
    url = request.get("url") if isinstance(request, dict) else None
    if isinstance(url, str) and any(marker in url for marker in _SECRET_PATH_MARKERS):
        return True
    for frame in frames:
        module = frame.get("module")
        if isinstance(module, str) and module.split(".")[0] == _SECRET_MODULE_ROOT:
            return True
        path = frame.get("abs_path") or frame.get("filename")
        if isinstance(path, str) and f"/{_SECRET_MODULE_ROOT}/" in f"/{path}":
            return True
    return False


def _scrub_secrets(event: dict[str, Any]) -> None:
    """Codes en tokens uit het hele event: frame-vars, exceptionteksten, logentry, extra."""
    frames = _frames(event)
    if _in_secret_context(event, frames):
        for frame in frames:
            frame.pop("vars", None)
    _scrub_deep(event)


def _strip_on_failure(event: dict[str, Any]) -> dict[str, Any]:
    """Scrub zelf gecrasht: het event blijft (fout niet verliezen), de dragers van geheimen niet."""
    try:
        for key in ("request", "breadcrumbs", "extra", "logentry", "contexts"):
            event.pop(key, None)
        for frame in _frames(event):
            frame.pop("vars", None)
    except Exception:  # noqa: BLE001 - uiterste vangnet, event gaat ongewijzigd door
        pass
    return event


def _scrub_request(req: Any) -> None:
    """Nooit request-body, cookies of auth-headers; token-URL's in url en Referer."""
    if not isinstance(req, dict):
        return
    req.pop("data", None)
    req.pop("cookies", None)
    headers = req.get("headers")
    if isinstance(headers, dict):
        for k in ("authorization", "cookie", "set-cookie"):
            headers.pop(k, None)
            headers.pop(k.title(), None)
        for k in ("Referer", "referer"):
            if isinstance(headers.get(k), str):
                headers[k] = _scrub_token_url(headers[k])
    url = req.get("url")
    if isinstance(url, str):
        req["url"] = _scrub_token_url(url)
    _scrub_query_string(req)


def _scrub_query_string(req: dict[str, Any]) -> None:
    """Alleen de parameternamen blijven: een zoekterm (naam, e-mail) is klantdata."""
    query_string = req.get("query_string")
    if query_string is None:
        return
    if not isinstance(query_string, str):
        req.pop("query_string", None)
        return
    keys = [part.split("=", 1)[0] for part in query_string.split("&") if part]
    # Een kale waarde zonder "=" (``?jan%40x.nl``) staat op de plek van de naam.
    safe = [key if _QUERY_KEY.fullmatch(key) else _REDACTED for key in keys]
    req["query_string"] = "&".join(f"{key}={_REDACTED}" for key in safe)


def before_send(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    """Drop Sentry-ruis, laat de rest (na PII-scrub) door.

    Returnt ``None`` om een event te droppen, of het (gescrubde) event om het
    door te laten. Crasht nooit zelf: een fout in de ruisfilter laat het event
    door; een fout in de geheimenscrub haalt de dragers (request, breadcrumbs,
    extra, logentry, contexts, frame-vars) weg en laat de fout zelf door.
    """
    try:
        # Drop DisallowedHost + bredere scanner-familie (DisallowedRedirect,
        # SuspiciousFileOperation) via het exception-type uit de hint.
        exc_info = hint.get("exc_info") if isinstance(hint, dict) else None
        if exc_info:
            exc_type = exc_info[0]
            if isinstance(exc_type, type) and issubclass(exc_type, SuspiciousOperation):
                return None

        # Drop de DisallowedHost-logger-flood (komt ook binnen als ERROR-log,
        # niet alleen als unhandled exception). Exacte match.
        if event.get("logger", "") == _DISALLOWED_HOST_LOGGER:
            return None

        # Drop interactieve shell-crashes (onze eigen typefouten in
        # manage.py shell / shell_plus). Scherp op 'commands.shell' in
        # transaction of culprit zodat cron-commands NIET geraakt worden.
        for field in ("transaction", "culprit"):
            value = event.get(field)
            if isinstance(value, str) and _SHELL_CULPRIT_MARKER in value:
                return None

        # PII-scrub (1-op-1 verhuisd uit deploy.py): nooit request-body,
        # cookies of auth-headers naar Sentry sturen.
        _scrub_request(event.get("request"))

        # PII-scrub op log-extra en breadcrumbs: code kan zelf PII in een
        # log-record stoppen (bv. logger.error("...", to=email)). Die landen in
        # event['extra'] resp. de breadcrumb-data, niet in request.
        _scrub_pii_mapping(event.get("extra"))
        breadcrumbs = event.get("breadcrumbs")
        # Sentry levert breadcrumbs als {'values': [...]} of als kale lijst.
        crumb_list = breadcrumbs.get("values") if isinstance(breadcrumbs, dict) else breadcrumbs
        if isinstance(crumb_list, list):
            for crumb in crumb_list:
                if isinstance(crumb, dict):
                    _scrub_pii_mapping(crumb.get("data"))
    except Exception:
        # Fail-open: nooit een echte fout verliezen door een filter-crash.
        return event
    try:
        # Codes en tokens: fail-closed op de dragers, niet op het event.
        _scrub_secrets(event)
    except Exception:
        return _strip_on_failure(event)
    return event
