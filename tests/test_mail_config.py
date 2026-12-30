"""Tests voor resolve_mail_config: de dual-provider backend/credential-matrix.

Pure functie (geen Django-settings nodig). Borgt dat ANYMAIL de credentials van
elke geconfigureerde provider draagt -- zodat een per-tenant override (canary naar
Postmark of rollback naar Mailgun) tegen het juiste endpoint authenticeert, incl.
de EU-Mailgun-URL i.p.v. Anymail's US-default -- terwijl de default-backend de
EMAIL_PROVIDER + sleutel volgt (fail-closed naar console).
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

from django.core.mail import EmailMessage
from django.test import SimpleTestCase, override_settings

from bakery_backoffice.settings.mail_config import (
    DEFAULT_EMAIL_PROVIDER,
    resolve_mail_config,
)

_MAILGUN = "anymail.backends.mailgun.EmailBackend"
_POSTMARK = "anymail.backends.postmark.EmailBackend"
_CONSOLE = "django.core.mail.backends.console.EmailBackend"
_SMTP = "django.core.mail.backends.smtp.EmailBackend"

# EU-endpoint; Anymail's mailgun-default is het US-endpoint.
_EU = "https://api.eu.mailgun.net/v3"


def _resolve(**over: str) -> tuple[str, dict[str, Any]]:
    base = {
        "email_provider": "mailgun",
        "mailgun_api_key": "",
        "mailgun_sender_domain": "",
        "mailgun_api_url": "",
        "postmark_server_token": "",
        "postmark_api_url": "",
    }
    base.update(over)
    return resolve_mail_config(**base)


class ResolveMailConfigBackendTests(SimpleTestCase):
    def test_mailgun_default_with_key_uses_mailgun_backend(self) -> None:
        backend, _ = _resolve(email_provider="mailgun", mailgun_api_key="mg")
        self.assertEqual(backend, _MAILGUN)

    def test_postmark_default_with_token_uses_postmark_backend(self) -> None:
        backend, _ = _resolve(email_provider="postmark", postmark_server_token="pm")
        self.assertEqual(backend, _POSTMARK)

    def test_chosen_provider_without_key_is_console_fail_closed(self) -> None:
        # Postmark gekozen maar geen token -> console, nooit stil naar Mailgun.
        backend, _ = _resolve(email_provider="postmark", mailgun_api_key="mg")
        self.assertEqual(backend, _CONSOLE)

    def test_no_credentials_is_console(self) -> None:
        backend, anymail = _resolve()
        self.assertEqual(backend, _CONSOLE)
        self.assertEqual(anymail, {})


class ResolveMailConfigSmtpTests(SimpleTestCase):
    """Eigen installatie: lokale mailopvang via SMTP, alleen zonder providersleutel."""

    def test_smtp_host_zonder_providersleutel_kiest_smtp(self) -> None:
        backend, anymail = _resolve(email_provider="postmark", smtp_host="mailpit")
        self.assertEqual(backend, _SMTP)
        self.assertEqual(anymail, {})

    def test_providersleutel_wint_van_smtp_host(self) -> None:
        backend, _ = _resolve(
            email_provider="postmark", postmark_server_token="pm", smtp_host="mailpit"
        )
        self.assertEqual(backend, _POSTMARK)

    def test_zonder_smtp_host_blijft_console(self) -> None:
        backend, _ = _resolve(email_provider="postmark", smtp_host="")
        self.assertEqual(backend, _CONSOLE)


class ResolveMailConfigCredentialMatrixTests(SimpleTestCase):
    def test_canary_postmark_token_present_while_global_mailgun(self) -> None:
        # Globaal mailgun, maar Postmark-token aanwezig: ANYMAIL draagt 'm zodat een
        # per-tenant override naar Postmark authenticeert.
        backend, anymail = _resolve(
            email_provider="mailgun",
            mailgun_api_key="mg",
            mailgun_sender_domain="mg.madeflow.nl",
            mailgun_api_url=_EU,
            postmark_server_token="pm",
        )
        self.assertEqual(backend, _MAILGUN)
        self.assertEqual(anymail["POSTMARK_SERVER_TOKEN"], "pm")
        self.assertEqual(anymail["MAILGUN_API_KEY"], "mg")

    def test_rollback_mailgun_keeps_eu_url_while_global_postmark(self) -> None:
        # Globaal postmark, rollback-tenant naar mailgun: de EU-URL MOET in ANYMAIL,
        # anders pakt Anymail het US-endpoint en dead-lettert de mail stil.
        backend, anymail = _resolve(
            email_provider="postmark",
            postmark_server_token="pm",
            mailgun_api_key="mg",
            mailgun_sender_domain="mg.madeflow.nl",
            mailgun_api_url=_EU,
        )
        self.assertEqual(backend, _POSTMARK)
        self.assertEqual(anymail["MAILGUN_API_URL"], _EU)
        self.assertEqual(anymail["POSTMARK_SERVER_TOKEN"], "pm")

    def test_mailgun_url_omitted_when_not_configured(self) -> None:
        _, anymail = _resolve(email_provider="mailgun", mailgun_api_key="mg")
        self.assertNotIn("MAILGUN_API_URL", anymail)
        self.assertIn("MAILGUN_API_KEY", anymail)

    def test_postmark_api_url_carried_when_set(self) -> None:
        _, anymail = _resolve(
            email_provider="postmark",
            postmark_server_token="pm",
            postmark_api_url="https://api.postmarkapp.com",
        )
        self.assertEqual(anymail["POSTMARK_API_URL"], "https://api.postmarkapp.com")


class DefaultProviderTests(SimpleTestCase):
    """De default-provider wijst naar de provider die we echt gebruiken.

    Regressie: de default stond op "mailgun" na de Postmark-cutover. De
    feature-omgeving zette EMAIL_PROVIDER niet expliciet, viel dus terug op de
    ingetrokken Mailgun-key en kreeg op elke mail een 401. Dat faalde niet luid
    maar sluipend: alleen de dead-letter-tabel liep vol (65 rijen) en niemand
    merkte dat er weken geen mail meer aankwam.
    """

    def test_default_is_postmark(self) -> None:
        self.assertEqual(DEFAULT_EMAIL_PROVIDER, "postmark")

    def test_default_without_token_falls_back_to_console_not_mailgun(self) -> None:
        """Fail-closed: een omgeving met alleen een Mailgun-key mailt niet stil door."""
        backend, _ = _resolve(
            email_provider=DEFAULT_EMAIL_PROVIDER,
            mailgun_api_key="mg",
            mailgun_sender_domain="mg.madeflow.nl",
        )
        self.assertEqual(backend, _CONSOLE)

    def test_default_with_token_uses_postmark(self) -> None:
        backend, _ = _resolve(email_provider=DEFAULT_EMAIL_PROVIDER, postmark_server_token="pm")
        self.assertEqual(backend, _POSTMARK)


class PostmarkStreamTests(SimpleTestCase):
    """PLAN_KLANTENLAAG_SCHEIDING: de klantenlaag stuurt standaard op een eigen stream."""

    def test_zonder_stream_geen_send_defaults(self) -> None:
        _, anymail = _resolve(email_provider="postmark", postmark_server_token="pm")
        self.assertNotIn("POSTMARK_SEND_DEFAULTS", anymail)

    def test_stream_wordt_send_default(self) -> None:
        _, anymail = _resolve(
            email_provider="postmark",
            postmark_server_token="pm",
            postmark_message_stream="klanten-outbound",
        )
        self.assertEqual(
            anymail["POSTMARK_SEND_DEFAULTS"],
            {"esp_extra": {"MessageStream": "klanten-outbound"}},
        )

    def _payload(self, **extra: Any) -> dict[str, Any]:
        _, anymail = _resolve(
            email_provider="postmark",
            postmark_server_token="pm",
            postmark_message_stream="klanten-outbound",
        )
        antwoord = MagicMock(status_code=200)
        antwoord.json.return_value = {
            "To": "a@example.com",
            "MessageID": "x",
            "ErrorCode": 0,
            "Message": "OK",
        }
        with (
            override_settings(EMAIL_BACKEND=_POSTMARK, ANYMAIL=anymail),
            patch("requests.Session.request", return_value=antwoord) as verzoek,
        ):
            bericht = EmailMessage("o", "b", "van@example.com", ["a@example.com"])
            for sleutel, waarde in extra.items():
                setattr(bericht, sleutel, waarde)
            bericht.send()
        payload: dict[str, Any] = json.loads(verzoek.call_args.kwargs["data"])
        return payload

    def test_gewone_mail_gaat_op_de_standaardstream(self) -> None:
        self.assertEqual(self._payload()["MessageStream"], "klanten-outbound")

    def test_eigen_stream_van_een_nieuwsbrief_wint(self) -> None:
        payload = self._payload(esp_extra={"MessageStream": "klanten-berichten"})
        self.assertEqual(payload["MessageStream"], "klanten-berichten")
