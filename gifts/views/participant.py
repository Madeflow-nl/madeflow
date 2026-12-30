from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

from django.http import HttpRequest, HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import render
from django.utils.translation import gettext
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_safe
from django_ratelimit.decorators import ratelimit
from rest_framework.decorators import api_view, parser_classes, permission_classes
from rest_framework.parsers import FormParser, JSONParser
from rest_framework.permissions import AllowAny
from rest_framework.request import Request

from core.models import Tenant
from core.services.host_urls import host_url
from customers.services.newsletter_consent import NewsletterConsentError
from gifts.http_security import (
    client_key,
    enforce_gift_csrf,
    limit_mailbox,
    no_store,
    personal_tenant,
)
from gifts.models import GiftGrant
from gifts.serializers.referral import GiftReferralPreviewSerializer, GiftReferralSerializer
from gifts.serializers.signup import GiftConfirmSerializer
from gifts.services.credentials import InvalidGiftCredential, load_gift_token
from gifts.services.issuance import GiftIssuanceError
from gifts.services.links import gift_order_path
from gifts.services.mail_content import render_gift_preview
from gifts.services.referral import GiftReferralError, give_gift, record_share_attempt
from gifts.services.signup import GiftCampaignFullError, GiftSignupError, confirm_gift_signup

INVALID_TEMPLATE = "webshop/gifts/invalid.html"


@no_store
@ratelimit(key=client_key, rate="30/m", block=True)  # type: ignore[untyped-decorator]
@require_safe
def confirm(request: HttpRequest, token: str) -> HttpResponse:
    """Oude link "Bevestig en bekijk mijn cadeau": door naar de gewone bestelflow.

    GET muteert niets: alleen token lezen en een redirect met het cadeau in het
    fragment. Een linkscanner die de redirect volgt ziet het fragment wel, maar
    bevestigt niets; dat doet pas de POST uit een echte browser (confirm_click).
    """
    tenant = personal_tenant(request)
    try:
        grant = load_gift_token(tenant, token, purpose="confirm")
    except InvalidGiftCredential:
        return render(request, INVALID_TEMPLATE, status=404)
    path = gift_order_path(tenant, grant)
    if grant.source == GiftGrant.Source.SIGNUP:
        # Oude mails: de bevestiging reist mee; gift-link.js POST pas bij een echte handeling.
        path = f"{path}&{urlencode([('bevestig', token)])}"
    return HttpResponseRedirect(path)


@no_store
@ensure_csrf_cookie
@ratelimit(key=client_key, rate="20/m", block=True)  # type: ignore[untyped-decorator]
@require_safe
def signup_confirmed(request: HttpRequest) -> HttpResponse:
    """Bedankpagina uit de bevestigmail; de GET rendert alleen en muteert niets.

    Het token staat in het fragment en bereikt de server dus nooit via deze GET.
    gift-confirm-page.js bevestigt met één POST naar confirm_click.
    """
    personal_tenant(request)
    return render(request, "webshop/gifts/signup_confirmed.html")


@no_store
@ensure_csrf_cookie
@ratelimit(key=client_key, rate="20/m", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET", "POST"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
@parser_classes([JSONParser])  # type: ignore[untyped-decorator]
def confirm_click(request: Request) -> HttpResponse:
    """Bevestiging na de klik in de aanmeldmail, uitsluitend via POST uit de webshop-JS.

    GET zet alleen de CSRF-cookie (204) en muteert niets. POST: exacte origin plus
    CSRF, serializer, limiet per recht, dan de service (fail-closed, idempotent).
    Het antwoord noemt geen adres of code. Alleen "eerder afgemeld" (409) is apart,
    want het token bewijst dat de vrager de mailbox heeft.
    """
    tenant = personal_tenant(request._request)
    if request.method != "POST":
        return HttpResponse(status=204)
    enforce_gift_csrf(request._request, frozenset({host_url(tenant.get_shop_domain())}))
    serializer = GiftConfirmSerializer(data=request.data)
    if not serializer.is_valid():
        return JsonResponse({"detail": "Deze link is ongeldig."}, status=400)
    token = serializer.validated_data["token"]
    try:
        grant = load_gift_token(tenant, token, purpose="confirm")
        limit_mailbox(tenant, "confirm", str(grant.pk))
        confirmed = confirm_gift_signup(tenant, token)
    except GiftCampaignFullError:
        # Alleen bevestigde aanmeldingen tellen tegen de limiet (B9); vol bij de klik.
        return JsonResponse({"detail": "Het cadeau is op."}, status=410)
    except (InvalidGiftCredential, GiftSignupError, NewsletterConsentError):
        return JsonResponse({"detail": "Deze link is ongeldig of verlopen."}, status=400)
    if not confirmed:
        # Eerder afgemeld: niet stil opnieuw aanmelden. Het token bewijst de mailbox,
        # dus deze status mag de houder zien; de pagina zegt het eerlijk.
        return JsonResponse({"detail": "Eerder afgemeld."}, status=409)
    return HttpResponse(status=204)


@no_store
@ensure_csrf_cookie
@ratelimit(key=client_key, rate="20/m", block=True)  # type: ignore[untyped-decorator]
@api_view(["GET", "POST"])  # type: ignore[untyped-decorator]
@permission_classes([AllowAny])  # type: ignore[untyped-decorator]
@parser_classes([JSONParser, FormParser])  # type: ignore[untyped-decorator]
def share(request: Request, token: str, *, preview: bool = False) -> HttpResponse:
    tenant = personal_tenant(request._request)
    try:
        grant = load_gift_token(tenant, token, purpose="share")
    except InvalidGiftCredential:
        return render(request._request, INVALID_TEMPLATE, status=404)
    # Het share-token bewijst de mailbox: de eigen voornaam staat alvast als gevernaam.
    # Na een POST telt alleen wat er gestuurd is, ook een bewust leeg veld.
    context: dict[str, Any] = {
        "grant": grant,
        "token": token,
        "form_data": {"giver_name": grant.first_name},
    }
    context["used"] = GiftGrant.objects.filter(tenant=tenant, referred_by=grant).exists()
    status = 200
    if request.method == "POST":
        enforce_gift_csrf(request._request, frozenset({host_url(tenant.get_shop_domain())}))
        status = _share_post(request, tenant, grant, token, context, preview=preview)
    return render(request._request, "webshop/gifts/share.html", context, status=status)


def _share_post(
    request: Request,
    tenant: Tenant,
    grant: GiftGrant,
    token: str,
    context: dict[str, Any],
    *,
    preview: bool,
) -> int:
    """Verwerkt voorbeeld of verstuur; elke uitkomst laat een spoor na (record_share_attempt)."""
    data = request.data.copy()
    data["token"] = token
    serializer = (GiftReferralPreviewSerializer if preview else GiftReferralSerializer)(data=data)
    context["form_data"] = data
    if not serializer.is_valid():
        context["errors"] = serializer.errors
        record_share_attempt(
            tenant, grant, outcome="failed", reason="invoer_ongeldig", fields=serializer.errors
        )
        return 400
    valid = serializer.validated_data
    limit_mailbox(tenant, "preview" if preview else "share", str(grant.pk))
    if preview:
        context["preview_mail"] = render_gift_preview(
            tenant,
            grant.campaign_id,
            giver_name=valid["giver_name"],
            first_name=valid["first_name"],
        )
        record_share_attempt(tenant, grant, outcome="preview", recipient_email=valid["email"])
        return 200
    try:
        give_gift(tenant, **valid)
    except (GiftReferralError, GiftIssuanceError) as error:
        context["message"] = gettext(
            "Dit cadeau kan nu niet worden doorgegeven. Controleer je invoer of probeer het later nog eens."
        )
        record_share_attempt(
            tenant, grant, outcome="failed", reason=error.reason, recipient_email=valid["email"]
        )
        return 400
    # Alleen een vlag: de pagina toont bij used de kop "Je cadeautje is onderweg", niet deze tekst.
    context.update(message="Je cadeau is doorgegeven.", used=True)
    return 200
