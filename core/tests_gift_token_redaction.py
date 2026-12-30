"""Cadeautokens (pad en #cadeau=-fragment) verschijnen niet in logs of telemetrie.

Per mechanisme wordt de echte uitvoer gecontroleerd met een canarytoken: de
Sentry-filter en de logging-filter via de echte deploy-LOGGING (django.request en
gunicorn-accesslog). De browserkant staat in core.tests_telemetry_scrub en
tests-browser/unit/gift-privacy.spec.js.
"""

from __future__ import annotations

import ast
import io
import json
import logging
import logging.config
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase

from core.sentry_filter import before_send

TOKEN = "CANARYtok3n:1sX9aB:abcDEF"
# Geldig codeformaat (gifts.services.credentials): prefix plus 2x4 uit CODE_ALPHABET.
CODE = "KRS-CANA-RYXZ"


def assert_no_secret(case: SimpleTestCase, output: object) -> None:
    """Canarytoken en canarycode (ook in kleine letters) ontbreken in de uitvoer."""
    text = output if isinstance(output, str) else json.dumps(output)
    case.assertNotIn("CANARY", text)
    case.assertNotIn("CANA-RYXZ", text.upper())


URLS = (
    f"https://shop.example/cadeau/bevestigen/{TOKEN}/",
    f"https://shop.example/cadeau/doorgeven/{TOKEN}/voorbeeld/",
    f"https://shop.example/bestellen/#cadeau={TOKEN}",
)


class SentryGiftTokenTests(SimpleTestCase):
    def test_url_referer_breadcrumbs_and_logentry_are_scrubbed(self) -> None:
        event: dict[str, Any] = {
            "request": {"url": URLS[0], "headers": {"Referer": URLS[1]}},
            "breadcrumbs": {
                "values": [
                    {"message": f"Not Found: /cadeau/doorgeven/{TOKEN}/", "data": {}},
                    {"data": {"url": URLS[2], "from": URLS[0], "to": URLS[1]}},
                ]
            },
            "logentry": {"message": f"fout op {URLS[0]} klaar", "formatted": URLS[2]},
        }
        result = json.dumps(before_send(event, {}))
        self.assertNotIn("CANARY", result)
        self.assertIn("/cadeau/bevestigen/[token]", result)
        self.assertIn("klaar", result)


def _frame(module: str, **local_vars: Any) -> dict[str, Any]:
    return {"module": module, "filename": module.replace(".", "/") + ".py", "vars": local_vars}


def _exception_event(frames: list[dict[str, Any]], value: str, url: str) -> dict[str, Any]:
    return {
        "request": {"url": url, "query_string": f"gift_code={CODE}&x=1"},
        "exception": {
            "values": [{"type": "ValueError", "value": value, "stacktrace": {"frames": frames}}]
        },
        "logentry": {"message": "Mislukt: %s", "params": [f"/cadeau/bevestigen/{TOKEN}/"]},
        "extra": {"note": f"code {CODE}"},
        "contexts": {"gift": {"gift_token": TOKEN}},
    }


class SentryGiftSecretTests(SimpleTestCase):
    """Frame-vars, exceptionteksten, getypte codes en querywaarden (spec 39)."""

    def test_gift_frames_lose_all_vars_including_django_signing(self) -> None:
        frames = [
            _frame("django.core.signing", s=TOKEN, salt="hlw-gift-mail-v1.share"),
            _frame("gifts.services.credentials", token=TOKEN, data={"g": 1}),
        ]
        event = _exception_event(frames, "boom", "https://shop.example/api/orders/")
        result = before_send(event, {})
        assert result is not None
        assert_no_secret(self, result)
        self.assertTrue(all("vars" not in frame for frame in frames))
        self.assertEqual(result["exception"]["values"][0]["value"], "boom")

    def test_token_path_request_loses_frame_vars_even_outside_gifts(self) -> None:
        frames = [_frame("accounts.views", value=TOKEN)]
        event = _exception_event(frames, "x", f"https://shop.example/account/auto-login/{TOKEN}/")
        assert_no_secret(self, before_send(event, {}))

    def test_ordinary_frames_keep_vars_but_not_typed_codes_or_secret_keys(self) -> None:
        frames = [
            _frame(
                "shop.services.checkout",
                data={"gift_code": "krs-cana-ryxz", "lines": 2},
                note=f"code {CODE} ingevoerd",
                status_code=400,
            )
        ]
        value = f"Ongeldig: {CODE} op /x/?next=%2Fcadeau%2Fdoorgeven%2F{TOKEN}%2F"
        event = _exception_event(frames, value, "https://shop.example/api/orders/")
        result = before_send(event, {})
        assert result is not None
        assert_no_secret(self, result)
        local_vars = frames[0]["vars"]
        self.assertEqual(local_vars["data"], {"gift_code": "[redacted]", "lines": 2})
        self.assertEqual(local_vars["status_code"], 400)
        # Sinds okt 2026 is elke querywaarde geredigeerd, niet alleen geheime params.
        self.assertEqual(result["request"]["query_string"], "gift_code=[token]&x=[redacted]")
        self.assertIn("Ongeldig: [code]", result["exception"]["values"][0]["value"])

    def test_bad_signature_text_and_encoded_referrer(self) -> None:
        event = {
            "message": 'BadSignature: Signature "CANARYsig" does not match',
            "request": {
                "url": "https://shop.example/login/",
                "headers": {
                    "Referer": f"https://x.example/l/?next=%2Fcadeau%2Fbevestigen%2F{TOKEN}"
                },
            },
        }
        assert_no_secret(self, before_send(event, {}))

    def test_scrub_crash_strips_carriers_but_keeps_the_error(self) -> None:
        frames = [_frame("shop.views", secret=TOKEN)]
        event = _exception_event(frames, "boom", f"https://shop.example/cadeau/bevestigen/{TOKEN}/")
        with mock.patch("core.sentry_filter._scrub_deep", side_effect=RuntimeError):
            result = before_send(event, {})
        assert result is not None
        assert_no_secret(self, result)
        self.assertEqual(result["exception"]["values"][0]["type"], "ValueError")


class LoggingGiftTokenTests(SimpleTestCase):
    def tearDown(self) -> None:
        logging.config.dictConfig(settings.LOGGING)

    def test_deploy_logging_redacts_request_and_gunicorn_access_lines(self) -> None:
        source = (Path(settings.BASE_DIR) / "bakery_backoffice/settings/deploy.py").read_text()
        tree = ast.parse(source)
        config = next(
            ast.literal_eval(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id == "LOGGING" for t in node.targets)
        )
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            logging.config.dictConfig(config)
            # Prod logt django.request vanaf ERROR (404-regels vallen al weg).
            logging.getLogger("django.request").error(
                "Internal Server Error: %s", f"/cadeau/bevestigen/{TOKEN}/"
            )
            logging.getLogger("api.views").warning("js_error", extra={"page_url": URLS[2]})
            logging.getLogger("gunicorn.access").info(
                '%(h)s "%(r)s" %(s)s "%(f)s"',
                {
                    "h": "10.0.0.1",
                    "r": f"GET /cadeau/doorgeven/{TOKEN}/ HTTP/1.1",
                    "s": "200",
                    "f": URLS[0],
                },
            )
            try:
                raise ValueError(f"code {CODE} en /cadeau/doorgeven/{TOKEN}/")
            except ValueError:
                logging.getLogger("shop.views").exception("Bestelling mislukt")
            try:
                raise KeyError("gewone-fout")
            except KeyError:
                logging.getLogger("shop.views").exception("Andere fout")
        output = stdout.getvalue() + stderr.getvalue()
        self.assertIn("Traceback", output)
        self.assertIn("gewone-fout", output)
        self.assertIn("code [code] en /cadeau/doorgeven/[token]", output)
        self.assertIn("/cadeau/doorgeven/[token]", output)
        self.assertIn("#cadeau=[token]", output)
        self.assertIn("Internal Server Error: /cadeau/bevestigen/[token]", output)
        assert_no_secret(self, output)
