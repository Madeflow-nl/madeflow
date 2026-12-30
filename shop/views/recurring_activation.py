"""Activatiepagina van een vaste bestelling als gast (auth-ingang, besluit B5).

De klant komt hier via de knop in de mail na zijn eerste betaling. Het ondertekende
token is het bewijs dat hij de mailbox opende (R1); pas dan kiest hij een wachtwoord,
ontstaat zijn account en gaat de vaste bestelling aan. Na succes is hij ingelogd.

Alleen HTTP: token laden, Form binden, service aanroepen, inloggen, renderen. De
logica zit in ``recurring_orders.services.guest_activation``.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from typing import Any

from django.contrib.auth import login
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.functional import Promise
from django.utils.http import urlencode
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from accounts.forms import SignupActivateForm
from accounts.utils import account_for_customer
from recurring_orders.services.guest_activation import (
    RESULT_ACTIVATED,
    RESULT_ON_EXISTING_MANDATE,
    ROUTE_ADDRESS_ELSEWHERE,
    ROUTE_EXISTING_ACCOUNT,
    activate_guest_recurring,
    activate_new_guest,
    activation_route,
    refuse_address_elsewhere,
)
from recurring_orders.services.guest_activation_token import (
    LINK_ACTIVATED,
    LINK_EXPIRED,
    load_activation_link,
)
from shop.forms import GuestActivationConfirmForm
from shop.seo import build_meta_context

FORM_TEMPLATE = "shop/account/password_reset_confirm.html"
RESULT_TEMPLATE = "webshop/recurring_confirm_result.html"

#: Rem op GET en POST: het token staat in het pad, dus ook het laden is een gok-oppervlak.
ACTIVATION_RATE = "20/m"

#: Lui, zodat ze de taal van het verzoek volgen (61T025).
TITEL_ONGELDIG = gettext_lazy("Deze link werkt niet")
TEKST_ONGELDIG = gettext_lazy(
    "De link is niet (meer) geldig. Er is niets gestart en er wordt niets afgeschreven."
)
TITEL_VERLOPEN = gettext_lazy("Deze link is verlopen")
TEKST_VERLOPEN = gettext_lazy(
    "Je vaste bestelling is niet gestart en er wordt niets afgeschreven. Wil je toch een vaste "
    'bestelling? Bestel opnieuw en kies "Vaste bestelling".'
)
TITEL_AAN = gettext_lazy("Je vaste bestelling staat aan")
TITEL_BEVESTIG = gettext_lazy("Bevestig je vaste bestelling")
TEKST_BEVESTIG = gettext_lazy("Je bent ingelogd. Met één klik start je vaste bestelling.")
TITEL_ANDER_ACCOUNT = gettext_lazy("Je bent ingelogd met een ander account")
TEKST_ANDER_ACCOUNT = gettext_lazy(
    "Deze vaste bestelling hoort bij een ander account. Log uit en open de link uit de mail "
    "opnieuw. Er is niets gestart."
)
TITEL_ADRES_ELDERS = gettext_lazy("Dit e-mailadres heeft al een account")
TITEL_NIET_BESCHIKBAAR = gettext_lazy("Dit kunnen we niet online afronden")
TEKST_NIET_BESCHIKBAAR = gettext_lazy(
    "Je vaste bestelling is niet gestart en er wordt niets afgeschreven. Neem contact op met "
    "de bakkerij, dan regelen we het samen."
)


def _no_store(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store, no-cache, must-revalidate"
    return response


def _result(
    request: HttpRequest,
    *,
    titel: str | Promise,
    tekst: str | Promise,
    gelukt: bool = False,
    knop: tuple[str, str] | None = None,
    status: int = 200,
    extra: dict[str, Any] | None = None,
) -> HttpResponse:
    tenant = request.tenant  # type: ignore[attr-defined]
    meta = build_meta_context(
        request=request, tenant=tenant, title_suffix=_("Vaste bestelling"), noindex=True
    )
    context: dict[str, Any] = {
        **meta,
        "tenant": tenant,
        "gelukt": gelukt,
        "titel": titel,
        "tekst": tekst,
        "opnieuw_url": "",
        "knop_url": knop[0] if knop else "",
        "knop_tekst": knop[1] if knop else "",
        **(extra or {}),
    }
    return _no_store(render(request, RESULT_TEMPLATE, context, status=status))


def _aan_tekst(request: HttpRequest, intent: Any) -> str:
    from recurring_orders.services.activatie_ritme import ritme_start_zin

    schedule = intent.activated_schedule
    delen = []
    if schedule is not None:
        delen.append(ritme_start_zin(schedule))
    ingelogd = getattr(request.user, "is_authenticated", False)
    account = account_for_customer(intent.customer) if ingelogd else None
    if account is not None and account.user_id == request.user.pk:
        delen.append(_("Je bent ingelogd."))
    return " ".join(delen)


@require_http_methods(["GET", "POST"])
@ratelimit(key="ip", rate=ACTIVATION_RATE, method=["GET", "POST"], block=True)  # type: ignore[untyped-decorator]
def guest_recurring_activation(request: HttpRequest, token: str) -> HttpResponse:
    """Toon het accountformulier (GET) of maak account plus vaste bestelling (POST)."""
    tenant = getattr(request, "tenant", None)
    link = load_activation_link(token, tenant) if tenant is not None else None
    if link is None:
        return _result(request, titel=TITEL_ONGELDIG, tekst=TEKST_ONGELDIG, status=404)
    if link.state == LINK_ACTIVATED:
        return _result(
            request,
            titel=TITEL_AAN,
            tekst=_aan_tekst(request, link.intent),
            gelukt=True,
            knop=(reverse("shop-orders") + "#vaste-bestelling", _("Naar je vaste bestelling")),
        )
    if link.state == LINK_EXPIRED:
        return _result(
            request,
            titel=TITEL_VERLOPEN,
            tekst=TEKST_VERLOPEN,
            knop=(reverse("shop-home"), _("Naar het assortiment")),
        )
    route = activation_route(link.intent)
    if route == ROUTE_EXISTING_ACCOUNT:
        return _existing_account(request, link.intent)
    if route == ROUTE_ADDRESS_ELSEWHERE:
        refuse_address_elsewhere(link.intent)
        return _result(request, titel=TITEL_ADRES_ELDERS, tekst=_adres_elders_tekst(tenant))

    form = SignupActivateForm(request.POST if request.method == "POST" else None, tenant=tenant)
    if form.is_bound and form.is_valid():
        uitkomst, account = activate_new_guest(
            link.intent,
            first_name=form.cleaned_data["first_name"],
            last_name=form.cleaned_data["last_name"],
            password=form.cleaned_data["new_password1"],
        )
        if account is not None and uitkomst in (RESULT_ACTIVATED, RESULT_ON_EXISTING_MANDATE):
            login(request, account.user, backend="django.contrib.auth.backends.ModelBackend")
            return redirect(request.path)
        return _result(request, titel=TITEL_NIET_BESCHIKBAAR, tekst=TEKST_NIET_BESCHIKBAAR)
    return _no_store(render(request, FORM_TEMPLATE, _form_context(request, link.intent, form)))


def _existing_account(request: HttpRequest, intent: Any) -> HttpResponse:
    """Account bestaat al: eerst inloggen als precies die klant, dan één bevestigklik."""
    account = account_for_customer(intent.customer)
    if not getattr(request.user, "is_authenticated", False):
        # Wachtwoordlogin respecteert next (url_has_allowed_host_and_scheme in shop_login).
        return redirect(f"{reverse('shop-login')}?{urlencode({'next': request.path})}")
    if account is None or account.user_id != request.user.pk:
        return _result(request, titel=TITEL_ANDER_ACCOUNT, tekst=TEKST_ANDER_ACCOUNT)
    form = GuestActivationConfirmForm(request.POST if request.method == "POST" else None)
    if form.is_bound and form.is_valid():
        uitkomst = activate_guest_recurring(intent, account)
        if uitkomst in (RESULT_ACTIVATED, RESULT_ON_EXISTING_MANDATE):
            return redirect(request.path)
        return _result(request, titel=TITEL_NIET_BESCHIKBAAR, tekst=TEKST_NIET_BESCHIKBAAR)
    return _result(
        request,
        titel=TITEL_BEVESTIG,
        tekst=TEKST_BEVESTIG,
        gelukt=True,
        extra={
            "bevestig_form": GuestActivationConfirmForm(),
            "bevestig_tekst": _("Bevestig mijn vaste bestelling"),
        },
    )


def _adres_elders_tekst(tenant: Any) -> str:
    """Hele zin met of zonder telefoonnummer (61T025); geen gelijmd " via ..."-fragment."""
    telefoon = getattr(tenant, "company_phone", "")
    if telefoon:
        return _(
            "Daarom kunnen we je vaste bestelling niet online starten. We hebben de machtiging "
            "ingetrokken, er wordt niets afgeschreven. Je losse bestelling gaat gewoon door. "
            "Neem contact op met %(bakkerij)s via %(telefoon)s, dan regelen we het samen."
        ) % {"bakkerij": tenant.name, "telefoon": telefoon}
    return _(
        "Daarom kunnen we je vaste bestelling niet online starten. We hebben de machtiging "
        "ingetrokken, er wordt niets afgeschreven. Je losse bestelling gaat gewoon door. "
        "Neem contact op met %(bakkerij)s, dan regelen we het samen."
    ) % {"bakkerij": tenant.name}


def _form_context(request: HttpRequest, intent: Any, form: SignupActivateForm) -> dict[str, Any]:
    tenant = request.tenant  # type: ignore[attr-defined]
    fouten = [str(e) for e in form.non_field_errors()]
    fouten += [str(e) for veld in ("first_name",) for e in form.errors.get(veld, [])]
    return {
        "token_valid": True,
        "auth_title": _("Je account bij %(bakkerij)s") % {"bakkerij": tenant.name},
        "auth_intro": _("Hiermee maak je je account aan en start je vaste bestelling."),
        "form_action": request.path,
        "signup_names": True,
        "zonder_telefoon": True,
        "signup_email": intent.customer.email,
        "signup_first_name": form.data.get("first_name", "") if form.is_bound else "",
        "signup_last_name": form.data.get("last_name", "") if form.is_bound else "",
        "submit_label": _("Bevestig mijn vaste bestelling"),
        "error": " ".join(fouten),
    }
