"""Mijn bestellingen: een recept opnieuw laten mailen (docs/features/digitale-download.md)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.views.decorators.http import require_POST
from django_ratelimit.decorators import ratelimit

from accounts.utils import get_customer_account
from orders.services.recept_mail import mail_recept_opnieuw


@login_required(login_url="/account/login/")
@require_POST
@ratelimit(key="user", rate="20/h", method="POST", block=True)  # type: ignore[untyped-decorator]
def shop_recept_opnieuw(request: HttpRequest, regel_id: int) -> HttpResponse:
    """POST: mail het recept van deze orderregel opnieuw, terug naar Mijn bestellingen.

    Geen formulierinvoer: alleen de regel uit het pad; eigendom, tenant en daggrens
    toetst de service (fail-closed).
    """
    account = get_customer_account(request)
    if account is None:
        return redirect("shop-orders")
    gelukt, melding = mail_recept_opnieuw(
        tenant=request.tenant,  # type: ignore[attr-defined]
        customer=account.customer,
        regel_id=regel_id,
        actor=request.user,
    )
    (messages.success if gelukt else messages.error)(request, melding)
    return redirect("shop-orders")
