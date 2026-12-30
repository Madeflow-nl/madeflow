"""Pure mail-backend/credential-resolutie voor de dual-provider mail-laag.

Geen Django-imports: puur en standalone testbaar. ``base.py`` voedt de env-waarden
in; deze helper bepaalt de default ``EMAIL_BACKEND`` plus de ``ANYMAIL``-credential-
dict.

Kern: ``ANYMAIL`` draagt de credentials van ELKE geconfigureerde provider (los van
de default-keuze), zodat een per-tenant override (canary naar Postmark of rollback
naar Mailgun) altijd tegen het JUISTE endpoint authenticeert -- in het bijzonder de
EU-Mailgun-URL i.p.v. Anymail's US-default. Anders dead-lettert een override stil.
"""

from __future__ import annotations

from typing import Any

_CONSOLE_BACKEND = "django.core.mail.backends.console.EmailBackend"
_SMTP_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
_MAILGUN_BACKEND = "anymail.backends.mailgun.EmailBackend"
_POSTMARK_BACKEND = "anymail.backends.postmark.EmailBackend"

#: Provider voor een omgeving die ``EMAIL_PROVIDER`` niet expliciet zet.
#: Hier en niet als losse literal in ``base.py``, zodat de waarde testbaar is en
#: op één plek staat. Stond op "mailgun" en dat kostte ons de feature-omgeving:
#: die zette de variabele niet, viel terug op de ingetrokken Mailgun-key en
#: kreeg op elke mail een 401 die alleen in de dead-letter zichtbaar was.
DEFAULT_EMAIL_PROVIDER = "postmark"


def resolve_mail_config(
    *,
    email_provider: str,
    mailgun_api_key: str,
    mailgun_sender_domain: str,
    mailgun_api_url: str,
    postmark_server_token: str,
    postmark_api_url: str,
    smtp_host: str = "",
    postmark_message_stream: str = "",
) -> tuple[str, dict[str, Any]]:
    """Geef ``(EMAIL_BACKEND, ANYMAIL)`` voor de gegeven provider-config.

    - ``ANYMAIL`` krijgt de credentials van elke geconfigureerde provider, zodat een
      per-tenant override altijd authenticeert tegen het juiste endpoint (incl. de
      EU-Mailgun-URL).
    - ``EMAIL_BACKEND`` (de default-connection) volgt ``email_provider`` + de
      bijbehorende sleutel; gekozen provider zonder sleutel -> console (fail-closed:
      nooit stilzwijgend naar de andere provider terugvallen).
    - Zonder providersleutel maar met ``smtp_host`` (eigen installatie met een lokale
      mailopvang zoals Mailpit) -> Django's SMTP-backend. Een providersleutel wint altijd.
    - ``postmark_message_stream``: standaard-stream voor elke Postmark-mail van deze
      installatie (klantenlaag: ``klanten-outbound``, PLAN_KLANTENLAAG_SCHEIDING). Een
      mail met een eigen ``MessageStream`` in ``esp_extra`` (nieuwsbrief) houdt die.
      Leeg = Postmark-default ``outbound``.
    """
    anymail: dict[str, Any] = {}
    if mailgun_api_key:
        anymail["MAILGUN_API_KEY"] = mailgun_api_key
        anymail["MAILGUN_SENDER_DOMAIN"] = mailgun_sender_domain
        if mailgun_api_url:
            anymail["MAILGUN_API_URL"] = mailgun_api_url
    if postmark_server_token:
        anymail["POSTMARK_SERVER_TOKEN"] = postmark_server_token
        if postmark_api_url:
            anymail["POSTMARK_API_URL"] = postmark_api_url
        if postmark_message_stream:
            anymail["POSTMARK_SEND_DEFAULTS"] = {
                "esp_extra": {"MessageStream": postmark_message_stream}
            }

    if email_provider == "postmark" and postmark_server_token:
        backend = _POSTMARK_BACKEND
    elif email_provider == "mailgun" and mailgun_api_key:
        backend = _MAILGUN_BACKEND
    elif smtp_host:
        backend = _SMTP_BACKEND
    else:
        backend = _CONSOLE_BACKEND

    return backend, anymail
