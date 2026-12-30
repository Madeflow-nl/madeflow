"""Browsertelemetrie zonder cadeaucodes en -tokens (cadeau spec 40).

De snippets draaien met de echte static/js/telemetry-scrub.js in node; daarnaast
de pariteit met de serverscrub (zelfde lijsten, zelfde uitkomst) en de laadvolgorde
in de templates. De volle browserproef met de echte bundles en netwerkcapture staat
in tests-browser/unit/gift-privacy.spec.js.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path
from typing import Any

from django.conf import settings
from django.template.loader import render_to_string
from django.test import SimpleTestCase

from core.tests_gift_token_redaction import CODE, TOKEN, URLS, assert_no_secret

SCRUB_JS = Path(settings.BASE_DIR) / "static/js/telemetry-scrub.js"


def run_node(program: str) -> str:
    return subprocess.run(  # noqa: S603 - vaste node-aanroep met eigen testscript
        [shutil.which("node") or "node", "-e", program],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    ).stdout


@unittest.skipUnless(shutil.which("node"), "node ontbreekt")
class BrowserGiftTokenTests(SimpleTestCase):
    """Snippets met de echte scrubber in node; de volle browserproef met de echte
    bundles en netwerkcapture staat in tests-browser/unit/gift-privacy.spec.js."""

    STUB = """
var captured = {};
var cfg = {cfg};
var window = {addEventListener: function (e, f) { f(); }, location: {pathname: "{path}", hash: ""}};
var document = {getElementById: function () { return {textContent: JSON.stringify(cfg)}; }};
var Sentry = {
  init: function (o) { captured = o; },
  replayIntegration: function (o) { captured.replay = o; return {name: "Replay"}; },
  addEventProcessor: function (f) { captured.processor = f; }
};
window.Sentry = Sentry;
window.posthog = {init: function (k, o) { captured = o; }, register: function () {}};
{script}
"""

    def run_snippet(
        self, template: str, context: dict[str, Any], call: str, path: str = "/bestellen/"
    ) -> str:
        html = render_to_string(template, context)
        script = re.findall(r"<script>(.*?)</script>", html, re.S)[0]
        program = self.STUB.replace("{cfg}", json.dumps(next(iter(context.values()))))
        program = program.replace("{path}", path)
        program = program.replace("{script}", SCRUB_JS.read_text() + "\n" + script)
        return run_node(program + f"\nconsole.log(JSON.stringify({call}));")

    def test_sentry_browser_event_breadcrumbs_and_replay_event_are_scrubbed(self) -> None:
        crumb = {"message": URLS[0], "data": {"from": URLS[1], "to": URLS[2]}}
        event = {
            "request": {"url": URLS[2], "headers": {"Referer": URLS[1]}},
            "exception": {"values": [{"value": f"kapot bij {URLS[0]} met {CODE}"}]},
            "breadcrumbs": [crumb],
        }
        sentry = {"sentry_config": {"dsn": "https://k@example.invalid/1"}}
        for call in (
            f"captured.beforeSend({json.dumps(event)})",
            f"captured.processor({json.dumps({'type': 'replay_event', 'urls': URLS})})",
            f"captured.beforeBreadcrumb({json.dumps(crumb)})",
        ):
            with self.subTest(call=call[:30]):
                output = self.run_snippet("webshop/includes/_sentry_sdk.html", sentry, call)
                self.assertIn("[token]", output)
                assert_no_secret(self, output)

    def test_backoffice_starts_no_replay_on_a_customer_page(self) -> None:
        """B4: klantpagina's tonen mailto:/tel: in attributen; Replay maskeert die niet."""
        sentry = {"sentry_config": {"dsn": "https://k@example.invalid/1"}}
        template = "backoffice/includes/_sentry_sdk.html"
        for path in (
            "/customers/12/",
            "/customers/",
            "/klanten/accounts/3/",
            "/orders/mislukte-pogingen/",
        ):
            with self.subTest(path=path):
                output = self.run_snippet(template, sentry, "captured.integrations", path)
                self.assertEqual(json.loads(output), [])
        elders = self.run_snippet(template, sentry, "captured.integrations", "/orders/")
        self.assertEqual(json.loads(elders), [{"name": "Replay"}])

    def test_sentry_starts_no_replay_on_a_token_page(self) -> None:
        sentry = {"sentry_config": {"dsn": "https://k@example.invalid/1"}}
        for template in (
            "webshop/includes/_sentry_sdk.html",
            "backoffice/includes/_sentry_sdk.html",
        ):
            with self.subTest(template=template):
                on_token = self.run_snippet(
                    template, sentry, "captured.integrations", f"/cadeau/doorgeven/{TOKEN}/"
                )
                self.assertEqual(json.loads(on_token), [])
                normal = self.run_snippet(template, sentry, "captured.integrations")
                self.assertEqual(json.loads(normal), [{"name": "Replay"}])

    def test_posthog_whole_event_is_scrubbed_and_flags_call_is_off(self) -> None:
        event = {
            "event": "$autocapture",
            "properties": {
                "$current_url": URLS[2],
                "$elements_chain": f'a:href="/cadeau/doorgeven/{TOKEN}/"nth-child="1"',
                "$el_text": f"Je code {CODE}",
                "token": "phc_test",
            },
            "$set_once": {"$initial_referrer": URLS[1], "$initial_pathname": URLS[0]},
        }
        posthog = {"posthog_config": {"key": "phc_test", "host": "https://eu.i.posthog.com"}}
        output = self.run_snippet(
            "webshop/includes/_posthog_snippet.html",
            posthog,
            f"[captured.before_send({json.dumps(event)}), captured.advanced_disable_flags]",
        )
        self.assertIn("#cadeau=[token]", output)
        self.assertIn('"token":"phc_test"', output)
        self.assertTrue(json.loads(output)[1])
        assert_no_secret(self, output)


@unittest.skipUnless(shutil.which("node"), "node ontbreekt")
class ScrubParityTests(SimpleTestCase):
    """Browser en server scrubben identiek: zelfde lijsten, zelfde uitkomst."""

    SAMPLES = (
        *URLS,
        f"https://x.example/login/?next=%2Fcadeau%2Fbevestigen%2F{TOKEN}&y=1",
        f"/bestellen/start/%23cadeau%3D{TOKEN}%26bevestig%3Dabc",
        f"/cadeau/prijs/?gift_code={CODE}&lines=2",
        f"/x/?a=1&token={TOKEN}&code=abc&zipcode=1234AB",
        f"Je code {CODE} en ABCD-EFGH, niet 550E8400-E29B-4AD4-A716-446655440000",
        "ORD-2026-0001 spelt-mega-hart /assortiment/?q=brood",
        'Signature "CANARYsig" does not match',
        "/account/wachtwoord-instellen/MQ/set-token/ en /vaste-bestelling/activeren/abc/",
    )

    def test_same_prefixes_params_and_output(self) -> None:
        from core.sentry_filter import REDACTED_TOKEN_PREFIXES, SECRET_PARAMS, scrub_token_text

        program = (
            "var window = {};\n"
            + SCRUB_JS.read_text()
            + "\nvar S = window.MadeFlowScrub;"
            + f"\nconsole.log(JSON.stringify([S.PREFIXES, S.PARAMS, {json.dumps(self.SAMPLES)}"
            + ".map(S.text)]));"
        )
        prefixes, params, outputs = json.loads(run_node(program))
        self.assertEqual(prefixes, [*REDACTED_TOKEN_PREFIXES, "#cadeau="])
        self.assertEqual(params, list(SECRET_PARAMS))
        self.assertEqual(outputs, [scrub_token_text(sample) for sample in self.SAMPLES])
        for output in outputs:
            assert_no_secret(self, output)
        self.assertIn("spelt-mega-hart", outputs[-3])
        self.assertIn("550E8400-E29B-4AD4-A716-446655440000", outputs[-4])


class TelemetryLoadOrderTests(SimpleTestCase):
    """gift-link.js wist het fragment vóór beacon en telemetrie; de scrubber laadt vóór de snippets."""

    def test_webshop_base_order(self) -> None:
        base = (Path(settings.BASE_DIR) / "templates/webshop/base.html").read_text()
        order = [
            base.index("js/webshop/gift-link.js"),
            # De beacon zelf staat sinds 71ea640a1 in een eigen include (ook voor het
            # thema); de volgorde die deze test bewaakt is die van de include-regel.
            base.index('include "webshop/includes/_js_error_beacon.html"'),
            base.index("js/telemetry-scrub.js"),
            base.index('include "webshop/includes/_sentry_sdk.html"'),
            base.index('include "webshop/includes/_posthog_snippet.html"'),
        ]
        self.assertEqual(order, sorted(order))

    def test_backoffice_snippet_loads_scrubber_before_the_bundle(self) -> None:
        snippet = (
            Path(settings.BASE_DIR) / "templates/backoffice/includes/_sentry_sdk.html"
        ).read_text()
        self.assertLess(snippet.index("js/telemetry-scrub.js"), snippet.index("vendor/sentry-"))
