"""Tests voor de request-id rode draad (``core/request_id.py``).

Borgt: uuid response-header, contextvars gezet tijdens het request en netjes
gereset erna, geen-tenant = "unknown", twee tenants geisoleerd, client-header
genegeerd (geen log-injectie), Sentry-tags gezet, en de logging-filter die
request_id + tenant in een (geldige) JSON-logregel injecteert.
"""

from __future__ import annotations

import json
import logging
from typing import Any
from unittest.mock import patch

from django.core.management.base import CommandError
from django.http import HttpResponse
from django.test import RequestFactory
from pythonjsonlogger.json import JsonFormatter

from core.management.commands.run_cron import Command as RunCronCommand
from core.request_id import (
    RequestIdFilter,
    RequestIdMiddleware,
    _request_id_var,
    _tenant_var,
    correlation_scope,
)
from core.test_base import MadeFlowTestCase, TwoTenantTestCase

_UUID_RE = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"


def _ok(_request: Any) -> HttpResponse:
    return HttpResponse("ok")


class RequestIdMiddlewareTest(MadeFlowTestCase):
    factory: RequestFactory

    def setUp(self) -> None:
        super().setUp()
        self.factory = RequestFactory()

    def test_response_has_uuid_header(self) -> None:
        request = self.factory.get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        response = RequestIdMiddleware(_ok)(request)
        rid = response["X-Request-ID"]
        self.assertRegex(rid, _UUID_RE)
        self.assertEqual(request.request_id, rid)  # type: ignore[attr-defined]

    def test_client_header_is_ignored(self) -> None:
        request = self.factory.get("/", HTTP_X_REQUEST_ID="injected-by-client")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        response = RequestIdMiddleware(_ok)(request)
        self.assertNotEqual(response["X-Request-ID"], "injected-by-client")
        self.assertRegex(response["X-Request-ID"], _UUID_RE)

    def test_contextvars_set_during_request_and_reset_after(self) -> None:
        request = self.factory.get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        seen: dict[str, str] = {}

        def capture(_request: Any) -> HttpResponse:
            seen["request_id"] = _request_id_var.get()
            seen["tenant"] = _tenant_var.get()
            return HttpResponse("ok")

        response = RequestIdMiddleware(capture)(request)
        self.assertEqual(seen["request_id"], response["X-Request-ID"])
        self.assertEqual(seen["tenant"], self.tenant.slug)
        # Na afloop terug naar de defaults (geen lekkage naar volgend request).
        self.assertEqual(_request_id_var.get(), "-")
        self.assertEqual(_tenant_var.get(), "unknown")

    def test_no_tenant_is_unknown(self) -> None:
        request = self.factory.get("/")
        request.tenant = None  # type: ignore[attr-defined]
        seen: dict[str, str] = {}

        def capture(_request: Any) -> HttpResponse:
            seen["tenant"] = _tenant_var.get()
            return HttpResponse("ok")

        RequestIdMiddleware(capture)(request)
        self.assertEqual(seen["tenant"], "unknown")

    def test_sentry_tags_set(self) -> None:
        request = self.factory.get("/")
        request.tenant = self.tenant  # type: ignore[attr-defined]
        with patch("core.request_id.sentry_sdk.set_tag") as mock_set_tag:
            response = RequestIdMiddleware(_ok)(request)
        mock_set_tag.assert_any_call("request_id", response["X-Request-ID"])
        mock_set_tag.assert_any_call("tenant", self.tenant.slug)


class RequestIdTenantIsolationTest(TwoTenantTestCase):
    def test_two_tenants_keep_own_slug(self) -> None:
        factory = RequestFactory()
        seen: list[str] = []

        def capture(_request: Any) -> HttpResponse:
            seen.append(_tenant_var.get())
            return HttpResponse("ok")

        for tenant in (self.tenant, self.other_tenant):
            request = factory.get("/")
            request.tenant = tenant  # type: ignore[attr-defined]
            RequestIdMiddleware(capture)(request)

        self.assertEqual(seen, [self.tenant.slug, self.other_tenant.slug])
        self.assertNotEqual(self.tenant.slug, self.other_tenant.slug)


class RequestIdFilterTest(MadeFlowTestCase):
    @staticmethod
    def _record(msg: str) -> logging.LogRecord:
        return logging.LogRecord("test", logging.INFO, "p", 1, msg, None, None)

    def test_filter_injects_fields(self) -> None:
        token_r = _request_id_var.set("abc-123")
        token_t = _tenant_var.set("korenschoof")
        try:
            record = self._record("msg")
            self.assertTrue(RequestIdFilter().filter(record))
            self.assertEqual(record.request_id, "abc-123")  # type: ignore[attr-defined]
            self.assertEqual(record.tenant, "korenschoof")  # type: ignore[attr-defined]
        finally:
            _request_id_var.reset(token_r)
            _tenant_var.reset(token_t)

    def test_json_output_contains_fields(self) -> None:
        formatter = JsonFormatter(
            "%(asctime)s %(name)s %(levelname)s %(request_id)s %(tenant)s %(message)s"
        )
        token_r = _request_id_var.set("rid-9")
        token_t = _tenant_var.set("molenhoek")
        try:
            record = self._record("hallo")
            RequestIdFilter().filter(record)
            out = formatter.format(record)
        finally:
            _request_id_var.reset(token_r)
            _tenant_var.reset(token_t)
        data = json.loads(out)
        self.assertEqual(data["request_id"], "rid-9")
        self.assertEqual(data["tenant"], "molenhoek")

    def test_newline_in_message_stays_valid_json(self) -> None:
        formatter = JsonFormatter("%(message)s %(request_id)s %(tenant)s")
        record = self._record("regel1\nregel2 nep-injectie")
        RequestIdFilter().filter(record)
        # json.loads slaagt = de newline is geescaped, geen log-injectie.
        data = json.loads(formatter.format(record))
        self.assertIn("regel1", data["message"])


class CorrelationScopeTest(MadeFlowTestCase):
    def test_sets_prefixed_id_and_resets(self) -> None:
        self.assertEqual(_request_id_var.get(), "-")
        with correlation_scope("cron") as cid:
            self.assertTrue(cid.startswith("cron-"))
            self.assertEqual(_request_id_var.get(), cid)
        # Na de scope terug naar de default (geen lekkage naar volgende run).
        self.assertEqual(_request_id_var.get(), "-")

    def test_nested_inner_wins_outer_restored(self) -> None:
        with correlation_scope("cron") as outer:
            with correlation_scope("hook") as inner:
                self.assertNotEqual(inner, outer)
                self.assertEqual(_request_id_var.get(), inner)
            # Binnenste klaar -> buitenste hersteld.
            self.assertEqual(_request_id_var.get(), outer)

    def test_logregel_draagt_correlation_id(self) -> None:
        formatter = JsonFormatter("%(request_id)s %(tenant)s %(message)s")
        with correlation_scope("cron") as cid:
            record = logging.LogRecord("c", logging.INFO, "p", 1, "klaar", None, None)
            RequestIdFilter().filter(record)
            data = json.loads(formatter.format(record))
        self.assertEqual(data["request_id"], cid)
        self.assertEqual(data["tenant"], "unknown")


class RunCronCommandTest(MadeFlowTestCase):
    def test_requires_a_subcommand(self) -> None:
        with self.assertRaises(CommandError):
            RunCronCommand().run_from_argv(["manage.py", "run_cron"])

    def test_wraps_inner_in_cron_scope_and_forwards_argv(self) -> None:
        captured: dict[str, object] = {}

        def fake_exec(argv: list[str]) -> None:
            # Tijdens dispatch is de cron-scope actief.
            captured["request_id"] = _request_id_var.get()
            captured["argv"] = argv

        with patch("core.management.commands.run_cron.execute_from_command_line", fake_exec):
            RunCronCommand().run_from_argv(
                ["manage.py", "run_cron", "check_backup_freshness", "--max-age-hours", "2"]
            )

        self.assertTrue(str(captured["request_id"]).startswith("cron-"))
        # Het binnenste command + zijn opties worden 1-op-1 doorgegeven.
        self.assertEqual(
            captured["argv"], ["manage.py", "check_backup_freshness", "--max-age-hours", "2"]
        )
        # Scope is na afloop weer gereset.
        self.assertEqual(_request_id_var.get(), "-")
