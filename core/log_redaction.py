"""Logging-filter: token-URL's uit logregels, met dezelfde prefixes als de Sentry-filter.

Dekt ook regels die de URL zelf meenemen: ``django.request`` ("Not Found: <pad>"),
de gunicorn-accesslog en de ``page_url``/``document_uri`` van js-error- en
CSP-rapporten, en exceptionteksten in een traceback. Zelfde patronen als de Sentry-filter:
ook getypte cadeaucodes en geheime querywaarden. Hangt aan de handlers in
``bakery_backoffice/settings/deploy.py``.
Fail-open: een fout in de filter laat de logregel ongewijzigd door.
"""

from __future__ import annotations

import logging

from core.sentry_filter import scrub_token_text

_STANDARD_ATTRS = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
}
_PLAIN = logging.Formatter()


def _scrub_exception(record: logging.LogRecord) -> None:
    """Traceback-tekst (exceptionberichten) ook scrubben.

    De formatters (ook de JSON-formatter) nemen ``exc_text`` over als ``exc_info``
    leeg is; alleen bij een echte vondst wordt de traceback dus vooraf vastgezet.
    """
    if record.exc_info and not record.exc_text:
        text = _PLAIN.formatException(record.exc_info)
        scrubbed = scrub_token_text(text)
        if scrubbed != text:
            record.exc_info = None
            record.exc_text = scrubbed
    elif record.exc_text:
        record.exc_text = scrub_token_text(record.exc_text)


class TokenRedactionFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = scrub_token_text(record.getMessage())
            record.args = None
            for key, value in list(record.__dict__.items()):
                if key not in _STANDARD_ATTRS and isinstance(value, str):
                    setattr(record, key, scrub_token_text(value))
            _scrub_exception(record)
        except Exception:  # noqa: BLE001 - nooit een logregel verliezen door de filter
            pass
        return True
