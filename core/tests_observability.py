"""Tests voor de observability-context-processor en de Sentry-SDK-partial.

Borgt fail-closed gedrag: zonder ``SENTRY_DSN`` of bij een demo-tenant komt er
geen config naar de template en rendert de partial niets. Met DSN bevat de config
release + environment en verschijnt de vendored bundle.
"""

from __future__ import annotations

from io import StringIO
from unittest.mock import patch

from django.core.management import call_command
from django.http import HttpRequest
from django.template.loader import render_to_string
from django.test import RequestFactory, override_settings

from core.context_processors import observability
from core.test_base import MadeFlowTestCase

_DSN = "https://pub@o123.ingest.de.sentry.io/456"
_BUNDLE = "sentry-8.55.2.replay.min.js"
_CONFIG = {"dsn": _DSN, "release": "v9.9.9", "environment": "staging"}

_PH_KEY = "phc_testkey123"
_PH_HOST = "https://eu.i.posthog.com"
_PH_BUNDLE = "posthog-1.386.6.array.full.no-external.min.js"
_PH_CONFIG = {"key": _PH_KEY, "host": _PH_HOST, "tenant": "testbakker"}


class ObservabilityContextProcessorTest(MadeFlowTestCase):
    """De ``observability`` context processor is fail-closed."""

    factory: RequestFactory

    def setUp(self) -> None:
        super().setUp()
        self.factory = RequestFactory()

    def _html_request(self) -> HttpRequest:
        request = self.factory.get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return request

    def _api_request(self) -> HttpRequest:
        request = self.factory.get("/api/products/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        return request

    @override_settings(SENTRY_DSN=_DSN, RELEASE_ID="v9.9.9", SENTRY_ENV="staging")
    def test_dsn_set_yields_config(self) -> None:
        result = observability(self._html_request())
        self.assertEqual(
            result["sentry_config"],
            {"dsn": _DSN, "release": "v9.9.9", "environment": "staging"},
        )

    @override_settings(SENTRY_DSN="")
    def test_no_dsn_yields_none(self) -> None:
        result = observability(self._html_request())
        self.assertIsNone(result["sentry_config"])

    @override_settings(SENTRY_DSN=_DSN)
    def test_demo_tenant_yields_none(self) -> None:
        self.tenant.is_demo = True
        result = observability(self._html_request())
        self.assertIsNone(result["sentry_config"])

    @override_settings(SENTRY_DSN=_DSN, RELEASE_ID="v9.9.9", SENTRY_ENV="staging")
    def test_api_request_yields_none(self) -> None:
        """API-requests renderen geen template: guard geeft dezelfde key, None."""
        result = observability(self._api_request())
        self.assertIsNone(result["sentry_config"])

    @override_settings(POSTHOG_KEY=_PH_KEY, POSTHOG_HOST=_PH_HOST)
    def test_posthog_key_set_yields_config(self) -> None:
        result = observability(self._html_request())
        self.assertEqual(
            result["posthog_config"],
            {"key": _PH_KEY, "host": _PH_HOST, "tenant": self.tenant.slug},
        )

    @override_settings(POSTHOG_KEY="")
    def test_no_posthog_key_yields_none(self) -> None:
        result = observability(self._html_request())
        self.assertIsNone(result["posthog_config"])

    @override_settings(POSTHOG_KEY=_PH_KEY)
    def test_posthog_demo_tenant_yields_none(self) -> None:
        self.tenant.is_demo = True
        result = observability(self._html_request())
        self.assertIsNone(result["posthog_config"])

    @override_settings(POSTHOG_KEY=_PH_KEY)
    def test_posthog_api_request_yields_none(self) -> None:
        result = observability(self._api_request())
        self.assertIsNone(result["posthog_config"])


class PosthogSnippetPartialRenderTest(MadeFlowTestCase):
    """De webshop-partial laadt de vendored bundle alleen met een config en is
    cookieloos/anoniem (geen identify, memory-persistence)."""

    def test_renders_bundle_with_config(self) -> None:
        html = render_to_string(
            "webshop/includes/_posthog_snippet.html", {"posthog_config": _PH_CONFIG}
        )
        self.assertIn(_PH_BUNDLE, html)
        self.assertIn("posthog-config", html)
        self.assertIn("posthog.init", html)
        # Anoniem, geen blijvende cookie: sessionStorage-persistence, autocapture aan.
        self.assertIn('persistence: "sessionStorage"', html)
        self.assertIn("autocapture: true", html)
        self.assertNotIn("identify", html)
        # Geheimen-scrub (spec 40): hele event via de gedeelde scrubber, fail-closed,
        # en geen /flags-call (die stuurt $initial_*-props buiten before_send om).
        self.assertIn("before_send", html)
        self.assertIn("window.MadeFlowScrub", html)
        self.assertIn("advanced_disable_flags: true", html)
        # Anonieme tenant-super-property voor per-bakkerij-funnels (geen identify).
        self.assertIn("posthog.register", html)
        self.assertIn("testbakker", html)  # de tenant-slug uit posthog_config

    def test_renders_nothing_without_config(self) -> None:
        html = render_to_string("webshop/includes/_posthog_snippet.html", {"posthog_config": None})
        self.assertNotIn(_PH_BUNDLE, html)
        self.assertNotIn("posthog.init", html)


class SentrySdkPartialRenderTest(MadeFlowTestCase):
    """De webshop-partial rendert de replay-bundle alleen met een config."""

    def test_renders_bundle_with_config(self) -> None:
        html = render_to_string("webshop/includes/_sentry_sdk.html", {"sentry_config": _CONFIG})
        self.assertIn(_BUNDLE, html)
        self.assertIn("sentry-config", html)
        self.assertIn("Sentry.init", html)
        # Session Replay errors-only: integratie aan, sessie-sampling uit.
        self.assertIn("replayIntegration", html)
        self.assertIn("replaysOnErrorSampleRate", html)

    def test_renders_nothing_without_config(self) -> None:
        html = render_to_string("webshop/includes/_sentry_sdk.html", {"sentry_config": None})
        self.assertNotIn(_BUNDLE, html)
        self.assertNotIn("Sentry.init", html)


class BackofficeSentrySdkPartialRenderTest(MadeFlowTestCase):
    """De backoffice-partial: zelfde fail-closed + de staff-gated obs_test-trigger."""

    factory: RequestFactory

    def setUp(self) -> None:
        super().setUp()
        self.factory = RequestFactory()

    def _render(self, *, sentry_config: object, staff_level: int, obs_test: str) -> str:
        request = self.factory.get(f"/?obs_test={obs_test}" if obs_test else "/")
        return render_to_string(
            "backoffice/includes/_sentry_sdk.html",
            {"sentry_config": sentry_config, "staff_level": staff_level, "request": request},
        )

    def test_renders_bundle_with_config(self) -> None:
        html = self._render(sentry_config=_CONFIG, staff_level=40, obs_test="")
        self.assertIn(_BUNDLE, html)
        self.assertIn("replaysOnErrorSampleRate", html)
        self.assertNotIn("OBS_FIRE_DRILL", html)

    def test_renders_nothing_without_config(self) -> None:
        html = self._render(sentry_config=None, staff_level=40, obs_test="1")
        self.assertNotIn(_BUNDLE, html)
        self.assertNotIn("OBS_FIRE_DRILL", html)

    def test_obs_test_trigger_for_staff(self) -> None:
        html = self._render(sentry_config=_CONFIG, staff_level=40, obs_test="1")
        self.assertIn("OBS_FIRE_DRILL", html)

    def test_obs_test_trigger_not_for_non_staff(self) -> None:
        html = self._render(sentry_config=_CONFIG, staff_level=0, obs_test="1")
        self.assertNotIn("OBS_FIRE_DRILL", html)


class ObsFireDrillCommandTest(MadeFlowTestCase):
    """``obs_fire_drill``: no-op zonder DSN, captured exception met DSN."""

    @override_settings(SENTRY_DSN="")
    def test_no_dsn_is_noop(self) -> None:
        out = StringIO()
        call_command("obs_fire_drill", stdout=out)
        self.assertIn("Geen SENTRY_DSN", out.getvalue())

    @override_settings(SENTRY_DSN=_DSN)
    @patch("core.management.commands.obs_fire_drill.sentry_sdk.flush")
    @patch("core.management.commands.obs_fire_drill.sentry_sdk.capture_exception")
    def test_with_dsn_captures(self, mock_capture: object, mock_flush: object) -> None:
        out = StringIO()
        call_command("obs_fire_drill", stdout=out)
        mock_capture.assert_called_once()  # type: ignore[attr-defined]
        mock_flush.assert_called_once()  # type: ignore[attr-defined]
        self.assertIn("OBS_FIRE_DRILL", out.getvalue())
