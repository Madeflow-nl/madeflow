"""Unit-tests voor de Sentry before_send-filter (core/sentry_filter.py).

Kale TestCase: de filter is een pure dict-functie, geen tenant of DB nodig.
"""

from __future__ import annotations

from typing import Any, cast

from django.core.exceptions import DisallowedHost, SuspiciousOperation
from django.test import SimpleTestCase

from core.sentry_filter import before_send


class SentryFilterDropTests(SimpleTestCase):
    """Events die ruis zijn moeten gedropt worden (return None)."""

    def test_disallowed_host_via_exc_info_dropped(self) -> None:
        hint = {"exc_info": (DisallowedHost, DisallowedHost("bad host"), None)}
        self.assertIsNone(before_send({}, hint))

    def test_suspicious_operation_subclass_via_exc_info_dropped(self) -> None:
        # Bredere scanner-familie valt ook onder SuspiciousOperation.
        hint = {"exc_info": (SuspiciousOperation, SuspiciousOperation("x"), None)}
        self.assertIsNone(before_send({}, hint))

    def test_disallowed_host_logger_dropped(self) -> None:
        event = {"logger": "django.security.DisallowedHost", "message": "Invalid HTTP_HOST"}
        self.assertIsNone(before_send(event, {}))

    def test_shell_crash_via_transaction_dropped(self) -> None:
        event = {"transaction": "django.core.management.commands.shell in <module>"}
        self.assertIsNone(before_send(event, {}))

    def test_shell_plus_crash_via_culprit_dropped(self) -> None:
        event = {"culprit": "django_extensions.management.commands.shell_plus in <module>"}
        self.assertIsNone(before_send(event, {}))


class SentryFilterKeepTests(SimpleTestCase):
    """Echte fouten en signaal moeten doorkomen (event terug)."""

    def test_csrf_logger_kept(self) -> None:
        # django.security.csrf is GEEN ruis: CSRF-fouten willen we zien.
        event = {"logger": "django.security.csrf", "message": "CSRF verification failed"}
        self.assertIs(before_send(event, {}), event)

    def test_order_api_error_kept(self) -> None:
        event = {"logger": "orders.views.order_api", "message": "Unexpected 500"}
        self.assertIs(before_send(event, {}), event)

    def test_value_error_via_exc_info_kept(self) -> None:
        # OrderEditNotAllowed is een ValueError, geen SuspiciousOperation:
        # mag niet per ongeluk gedropt worden.
        hint = {"exc_info": (ValueError, ValueError("nog 0 beschikbaar"), None)}
        event = {"logger": "orders.views.order_api"}
        self.assertIs(before_send(event, hint), event)

    def test_cron_command_crash_kept(self) -> None:
        # Echte cron-taak (digest/backfill/generate_*) moet zichtbaar blijven:
        # heeft zijn eigen command-naam in het pad, niet 'commands.shell'.
        event = {
            "transaction": "orders.management.commands.generate_daily_revenue in handle",
            "culprit": "orders.management.commands.generate_daily_revenue in handle",
        }
        self.assertIs(before_send(event, {}), event)


class SentryFilterFailOpenTests(SimpleTestCase):
    """Bij kapotte/onverwachte input nooit crashen, altijd doorlaten."""

    def test_empty_event_and_hint(self) -> None:
        event: dict[str, Any] = {}
        self.assertIs(before_send(event, {}), event)

    def test_malformed_request_not_a_dict(self) -> None:
        event = {"request": "not-a-dict", "logger": "shop.views"}
        self.assertIs(before_send(event, {}), event)

    def test_non_string_transaction_does_not_crash(self) -> None:
        # transaction dat geen string is: geen crash, geen drop, event terug.
        event = {"transaction": 12345, "logger": "shop.views"}
        self.assertIs(before_send(event, {}), event)

    def test_malformed_exc_info_does_not_crash(self) -> None:
        # exc_info dat geen (type, exc, tb)-tuple is: geen crash, event terug.
        event = {"logger": "shop.views"}
        hint = {"exc_info": "garbage"}
        self.assertIs(before_send(event, hint), event)

    def test_none_input_does_not_crash(self) -> None:
        # Sentry stuurt dit nooit, maar de filter mag er niet op stuk gaan.
        self.assertIsNone(before_send(cast("dict[str, Any]", None), cast("dict[str, Any]", None)))


class SentryFilterPiiScrubTests(SimpleTestCase):
    """PII-scrub-regressie: gevoelige velden weg, rest intact."""

    def test_request_data_and_cookies_scrubbed(self) -> None:
        event = {
            "logger": "shop.views.checkout",
            "request": {
                "url": "https://example.com/checkout",
                "data": {"card": "secret"},
                "cookies": "sessionid=abc",
                "headers": {
                    "Authorization": "Bearer token",
                    "Cookie": "sessionid=abc",
                    "Set-Cookie": "sessionid=xyz",
                    "User-Agent": "Mozilla",
                },
            },
        }
        result = before_send(event, {})
        assert result is not None
        req = result["request"]
        self.assertNotIn("data", req)
        self.assertNotIn("cookies", req)
        self.assertNotIn("Authorization", req["headers"])
        self.assertNotIn("Cookie", req["headers"])
        self.assertNotIn("Set-Cookie", req["headers"])
        # Niet-gevoelige velden blijven intact.
        self.assertEqual(req["url"], "https://example.com/checkout")
        self.assertEqual(req["headers"]["User-Agent"], "Mozilla")

    def test_log_extra_pii_scrubbed(self) -> None:
        # Code stopt zelf PII in een log-record (bv. logger.error(..., to=email)).
        event = {
            "logger": "notifications.services",
            "extra": {
                "to": "klant@example.nl",
                "recipient_email": "klant@example.nl",
                "phone": "0612345678",
                "invoice_number": "2026-001",
            },
        }
        result = before_send(event, {})
        assert result is not None
        extra = result["extra"]
        self.assertEqual(extra["to"], "[redacted]")
        self.assertEqual(extra["recipient_email"], "[redacted]")
        self.assertEqual(extra["phone"], "[redacted]")
        # Niet-PII blijft staan: zonder dit is een fout niet meer te traceren.
        self.assertEqual(extra["invoice_number"], "2026-001")

    def test_breadcrumb_data_pii_scrubbed(self) -> None:
        # Breadcrumbs komen als {'values': [...]} binnen; PII in crumb-data scrubben.
        event = {
            "logger": "notifications.services",
            "breadcrumbs": {
                "values": [
                    {"message": "email_sent", "data": {"to": "klant@example.nl", "template": "x"}},
                ]
            },
        }
        result = before_send(event, {})
        assert result is not None
        crumb_data = result["breadcrumbs"]["values"][0]["data"]
        self.assertEqual(crumb_data["to"], "[redacted]")
        self.assertEqual(crumb_data["template"], "x")


class SentryFilterTokenUrlScrubTests(SimpleTestCase):
    """Token-URLs mogen niet naar Sentry lekken (account-overname / afmelding)."""

    def test_afmeld_token_url_scrubbed(self) -> None:
        token = "11111111-2222-3333-4444-555555555555"
        event = {
            "logger": "shop.views",
            "request": {"url": f"https://klant.nl/account/mail/afmelden/{token}/bak/?x=1"},
        }
        result = before_send(event, {})
        assert result is not None
        url = result["request"]["url"]
        self.assertNotIn(token, url)
        self.assertEqual(url, "https://klant.nl/account/mail/afmelden/[token]")

    def test_auto_login_token_url_scrubbed(self) -> None:
        event = {
            "logger": "shop.views",
            "request": {"url": "https://klant.nl/account/auto-login/SECRET.SIGNED.TOKEN/"},
        }
        result = before_send(event, {})
        assert result is not None
        self.assertNotIn("SECRET.SIGNED.TOKEN", result["request"]["url"])

    def test_password_set_token_url_scrubbed(self) -> None:
        # Wachtwoord-reset-link draagt het token in het pad; een gelekt token =
        # account-overname binnen het geldigheidsvenster.
        event = {
            "logger": "shop.views",
            "request": {"url": "https://klant.nl/account/wachtwoord-instellen/MQ/set-token/"},
        }
        result = before_send(event, {})
        assert result is not None
        url = result["request"]["url"]
        self.assertNotIn("set-token", url)
        self.assertEqual(url, "https://klant.nl/account/wachtwoord-instellen/[token]")

    def test_volg_en_webhook_token_scrubbed(self) -> None:
        # Volgtoken (statuspagina, status-API) en webhook-token staan in het pad.
        for url in (
            "https://klant.nl/bestelling/GEHEIM-TOKEN/",
            "https://madeflow.nl/webhooks/vervoerder/9b1c/GEHEIM-TOKEN/",
            "https://klant.nl/x/?next=%2Fbestelling%2FGEHEIM-TOKEN%2F",
        ):
            with self.subTest(url=url):
                result = before_send({"logger": "x", "request": {"url": url}}, {})
                assert result is not None
                self.assertNotIn("GEHEIM-TOKEN", result["request"]["url"])

    def test_non_token_url_untouched(self) -> None:
        event = {"logger": "shop.views", "request": {"url": "https://klant.nl/assortiment/"}}
        result = before_send(event, {})
        assert result is not None
        self.assertEqual(result["request"]["url"], "https://klant.nl/assortiment/")


class PosthogScrubPrefixTests(SimpleTestCase):
    """De PostHog-scrublijst (JS, niet in de test-runtime) moet dezelfde token-paden
    dekken als de Sentry-lijst; JS draait niet in de tests, dus we borgen het op
    template-bronniveau zodat het reset-pad niet stilletjes verdwijnt."""

    def test_posthog_snippet_scrubt_resetpad(self) -> None:
        from pathlib import Path

        # Sinds spec 40 staat de lijst in de gedeelde scrubber voor Sentry en PostHog.
        snippet = Path(__file__).resolve().parents[1] / "static" / "js" / "telemetry-scrub.js"
        self.assertIn("/account/wachtwoord-instellen/", snippet.read_text(encoding="utf-8"))


class TokenRoutesBakteamroodOkt2026Tests(SimpleTestCase):
    """BakteamROOD okt 2026 (BTR-2026-0103): routes met een geheim in het pad die
    niet geredigeerd werden. Elk voorbeeld moet het token kwijtraken; de
    pariteitstests (JS en Caddy) volgen dezelfde lijst."""

    ROUTES = (
        "/onderteken/GEHEIM123/",
        "/demo-login/GEHEIM123/",
        "/account/inloglink/GEHEIM123/",
        "/account/activeren/GEHEIM123/",
        "/account/aanmaken/GEHEIM123/",
        "/ophaalpunt/bedankt/GEHEIM123/",
        "/betaling/terug/GEHEIM123/",
        "/betaling/mislukt/GEHEIM123/",
        "/betaling/opnieuw/GEHEIM123/",
        "/bevestiging/GEHEIM123/agenda.ics",
        "/betaal/f/GEHEIM123/",
        "/herhaling/bevestigen/GEHEIM123/",
        "/herhaling/bevestigd/GEHEIM123/",
        "/api/open-order/GEHEIM123/aanpassen/",
        "/wachtwoord-instellen/MQ/GEHEIM123/",
        "/betaald/GEHEIM123/",
        # Koude blik 22 okt: wel redigeren, de frame-vars blijven (checkout).
        "/api/orders/GEHEIM123/status/",
    )

    def test_token_verdwijnt_uit_tekst(self) -> None:
        from core.sentry_filter import scrub_token_text

        for route in self.ROUTES:
            with self.subTest(route=route):
                self.assertNotIn("GEHEIM123", scrub_token_text(f"GET https://x.nl{route} 200"))

    def test_gewone_paginas_blijven_leesbaar(self) -> None:
        from core.sentry_filter import scrub_token_text

        for route in ("/orders/12/markeer-betaald/", "/betalingen/", "/assortiment/"):
            with self.subTest(route=route):
                self.assertEqual(scrub_token_text(route), route)
