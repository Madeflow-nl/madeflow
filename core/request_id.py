"""Request-id + tenant-slug als rode draad door logs, Sentry-events en response.

``RequestIdMiddleware`` zet per HTTP-request een uuid4 op ``request.request_id``,
in twee ContextVars (zodat ook code zonder request-object - services - de velden
via de logging-filter meekrijgt), als Sentry-tags en als ``X-Request-ID``
response-header. ``RequestIdFilter`` injecteert beide velden in elke logregel.

NB: niet te verwarren met de payload-level ``request_id`` in orders (idempotency
bij order-edits, ``orders/views/order_api.py`` e.a.) - ander concept, zelfde
naam. Dit hier is een transport-level correlatie-id per HTTP-request.
"""

from __future__ import annotations

import contextlib
import logging
import uuid
from collections.abc import Callable, Iterator
from contextvars import ContextVar

import sentry_sdk
from django.http import HttpRequest, HttpResponse

# Defaults zodat logregels buiten een request (cron, shell) en requests zonder
# tenant (landing, healthz) geen KeyError of crash geven.
_request_id_var: ContextVar[str] = ContextVar("request_id", default="-")
_tenant_var: ContextVar[str] = ContextVar("tenant", default="unknown")

_RESPONSE_HEADER = "X-Request-ID"


class RequestIdFilter(logging.Filter):
    """Injecteer request_id + tenant uit de ContextVars in elke LogRecord."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = _request_id_var.get()
        record.tenant = _tenant_var.get()
        return True


class RequestIdMiddleware:
    """Genereer per request een uuid en zet hem als rode draad.

    Plaats DIRECT na ``TenantRoutingMiddleware``: die zet ``request.tenant``, dat
    we hier als tag en contextvar gebruiken.
    """

    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        # Eigen uuid; een door de client meegestuurde X-Request-ID negeren we
        # bewust (geen log-injectie via untrusted client-input).
        request_id = str(uuid.uuid4())
        request.request_id = request_id  # type: ignore[attr-defined]

        tenant = getattr(request, "tenant", None)
        tenant_slug = tenant.slug if tenant else "unknown"

        rid_token = _request_id_var.set(request_id)
        tenant_token = _tenant_var.set(tenant_slug)
        sentry_sdk.set_tag("request_id", request_id)
        sentry_sdk.set_tag("tenant", tenant_slug)
        try:
            response = self.get_response(request)
        finally:
            _request_id_var.reset(rid_token)
            _tenant_var.reset(tenant_token)

        response[_RESPONSE_HEADER] = request_id
        return response


@contextlib.contextmanager
def correlation_scope(prefix: str) -> Iterator[str]:
    """Geef werk BUITEN een HTTP-request een correlation-id in de logregels.

    Vult de request_id-contextvar met ``<prefix>-<uuid>`` (bv. ``cron-<uuid>``) en
    zet hem als Sentry-tag, zodat een cron-run of losse verwerking als keten terug
    te volgen is. Reset de contextvar bij exit (geneste scopes: de binnenste wint,
    de buitenste wordt hersteld). De tenant blijft op de bestaande waarde - een
    cron-run loopt vaak over meerdere tenants.
    """
    correlation_id = f"{prefix}-{uuid.uuid4()}"
    token = _request_id_var.set(correlation_id)
    sentry_sdk.set_tag("request_id", correlation_id)
    try:
        yield correlation_id
    finally:
        _request_id_var.reset(token)
