"""Sentry krijgt geen klantgegevens uit frames of logtekst (BakteamROOD okt 2026, B4)."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, cast

from django.test import SimpleTestCase

from core.sentry_filter import before_send

DEPLOY = Path(__file__).resolve().parent.parent / "bakery_backoffice" / "settings" / "deploy.py"


class SentryInitTests(SimpleTestCase):
    def test_geen_lokale_variabelen(self) -> None:
        tree = ast.parse(DEPLOY.read_text(encoding="utf-8"))
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "init"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "sentry_sdk"
        ]
        self.assertEqual(len(calls), 1)
        kwargs = {kw.arg: kw.value for kw in calls[0].keywords}
        value = kwargs.get("include_local_variables")
        self.assertIsInstance(value, ast.Constant)
        self.assertIs(cast(ast.Constant, value).value, False)


class EmailInLogtekstTests(SimpleTestCase):
    def test_email_uit_logregel_en_exceptie(self) -> None:
        event: dict[str, Any] = {
            "logentry": {
                "message": "Mail naar jan.de.vries@example.nl mislukt",
                "formatted": "Mail naar jan.de.vries@example.nl mislukt",
            },
            "exception": {
                "values": [
                    {"type": "SMTPRecipientsRefused", "value": "{'piet@voorbeeld.com': 550}"}
                ]
            },
            "extra": {"detail": "klant: kees+test@bakkerij.nl"},
        }

        result = before_send(cast(Any, event), {})

        assert result is not None
        tekst = str(result)
        for adres in ("jan.de.vries@example.nl", "piet@voorbeeld.com", "kees+test@bakkerij.nl"):
            self.assertNotIn(adres, tekst)
        self.assertIn("Mail naar [e-mail] mislukt", tekst)
        self.assertIn("SMTPRecipientsRefused", tekst)


class QueryStringTests(SimpleTestCase):
    """Zoektermen in de query string gaan niet naar Sentry (koude blik golf A, should)."""

    def _request(self, query_string: Any) -> dict[str, Any]:
        event: dict[str, Any] = {
            "request": {"url": "https://x/klanten/", "query_string": query_string}
        }
        result = before_send(cast(Any, event), {})
        assert result is not None
        return cast(dict[str, Any], result["request"])

    def test_waarden_geredigeerd_sleutels_blijven(self) -> None:
        request = self._request("q=jan%40example.nl&naam=Jan+de+Vries&page=2")
        qs = request["query_string"]
        for geheim in ("jan%40example.nl", "Jan+de+Vries", "Jan de Vries", "example"):
            self.assertNotIn(geheim, qs)
        self.assertEqual(qs, "q=[redacted]&naam=[redacted]&page=[redacted]")

    def test_kale_waarde_zonder_naam(self) -> None:
        request = self._request("jan%40example.nl&page=2")
        self.assertEqual(request["query_string"], "[redacted]=[redacted]&page=[redacted]")

    def test_geen_tekst_gaat_weg(self) -> None:
        request = self._request([["q", "jan@example.nl"]])
        self.assertNotIn("query_string", request)
