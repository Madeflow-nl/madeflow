"""De pagina voor de boekhouder (PLAN_BOEKHOUDWIZARD, W9b). Openbaar, alleen met de link.

Geen backoffice-sessie: de boekhouder logt niet in en ziet alleen de stappen uit zijn
uitnodiging, met de lijsten die MadeFlow al heeft (geen aanroep naar het pakket, niet
verversen, geen dagboek aanmaken). Hij kan tussendoor bewaren en "Klaar" zeggen; dan gaat de link
dood en krijgt de eigenaar bericht. Opslaan en starten kan hier niet (``confirm_draft`` wordt
nergens aangeroepen). CSRF zoals elk formulier, een limiet per IP, en no-store/noindex met
``Referrer-Policy: strict-origin`` zodat de link niet uitlekt.
"""

from __future__ import annotations

from typing import Any

from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from orders.forms_setup_wizard import (
    AccountantActionForm,
    AccountantChoiceForm,
    AccountantCodeForm,
    StepForm,
)
from orders.models import AccountantInvite
from orders.services.setup_wizard.accountant_connect import (
    COOKIE_NAME,
    pending_choices,
    refusal,
)
from orders.services.setup_wizard.contract import LoginHelpPlug, RightsPlug, Step
from orders.services.setup_wizard.draft import save_answers
from orders.services.setup_wizard.flow import WizardState, shared_accounts, wizard_state
from orders.services.setup_wizard.invite import (
    ACCOUNTANT_PATH,
    find_invite,
    finish_invite,
    normalize_code,
)
from orders.services.setup_wizard.registry import info_for, plug_for
from orders.views.setup_wizard import STEP_LABELS


def _private(response: HttpResponse) -> HttpResponse:
    response["Cache-Control"] = "no-store, private"
    # Alleen de origin, nooit het pad met de link; no-referrer zou de CSRF-Origin wissen.
    response["Referrer-Policy"] = "strict-origin"
    response["X-Robots-Tag"] = "noindex, nofollow"
    return response


def _dead(request: HttpRequest) -> HttpResponse:
    context = {"tenant": getattr(request, "tenant", None)}
    return _private(render(request, "settings/wizard/boekhouder/dead.html", context, status=404))


def _forms(state: WizardState, steps: list[Step], data: Any = None) -> list[StepForm]:
    plug = plug_for(state.package)
    return [
        StepForm(data, plug=plug, config=state.config, step=step, answers=state.answers)
        for step in steps
        if not step.notice
    ]


def _post(
    request: HttpRequest,
    tenant: Any,
    token: str,
    state: WizardState,
    steps: list[Step],
    blocked: list[Step],
) -> HttpResponse | tuple[list[StepForm], bool, bool]:
    """Bewaar de geldige stappen; bij Klaar alleen als alles kan en klopt (dan de bedankpagina)."""
    action = AccountantActionForm(request.POST)
    forms = _forms(state, steps, request.POST)
    valid = [form for form in forms if form.is_valid()]
    finishing = action.is_valid() and action.cleaned_data["action"] == action.FINISH
    refused = finishing and bool(blocked)
    if not valid or refused or (finishing and len(valid) != len(forms)):
        return forms, False, refused
    answers: dict[str, Any] = {}
    for form in valid:
        answers.update(form.cleaned_data)
    save_answers(tenant, state.package, answers, actor=None)
    if finishing and finish_invite(tenant=tenant, raw_token=token, request=request):
        return _private(render(request, "settings/wizard/boekhouder/done.html", {"tenant": tenant}))
    return forms, True, False


def _connect_page(
    request: HttpRequest, tenant: Any, token: str, invite: AccountantInvite
) -> HttpResponse:
    """Nog niet gekoppeld en de boekhouder mag het zelf (V6c)."""
    state = wizard_state(tenant)
    plug = plug_for(state.package) if state.package else None
    choices = pending_choices(invite, request.COOKIES.get(COOKIE_NAME, ""))
    context = {
        "tenant": tenant,
        "token": token,
        "choice_form": AccountantChoiceForm(choices=choices) if choices else None,
        "refusal": refusal(tenant, invite),
        "requirements": plug.login_help().requirements if isinstance(plug, LoginHelpPlug) else (),
        "info": info_for(state.package) if state.package else None,
    }
    return _private(render(request, "settings/wizard/boekhouder/connect.html", context))


@require_http_methods(["GET", "POST"])
@ratelimit(key="ip", rate="30/m", block=True)  # type: ignore[untyped-decorator]
def accountant_page(request: HttpRequest, token: str) -> HttpResponse:
    tenant = getattr(request, "tenant", None)
    invite = find_invite(tenant=tenant, raw_token=token)
    if tenant is None or invite is None:
        return _dead(request)
    state = wizard_state(tenant)
    if not state.connected:
        return (
            _connect_page(request, tenant, token, invite) if invite.may_connect else _dead(request)
        )
    steps = [step for step in state.all_steps if step.kind in invite.steps]
    # Een stap zonder lijsten (notice) kan de boekhouder niet invullen: zichtbaar, en Klaar weigert.
    blocked = [step for step in steps if step.notice]
    forms, saved, refused = _forms(state, steps), False, False
    if request.method == "POST":
        outcome = _post(request, tenant, token, state, steps, blocked)
        if isinstance(outcome, HttpResponse):
            return outcome
        forms, saved, refused = outcome
        state = wizard_state(tenant)
    plug = plug_for(state.package)
    rights = plug.rights(state.config) if isinstance(plug, RightsPlug) else None
    context = {
        "tenant": tenant,
        "sections": [{"form": f, "label": STEP_LABELS[f.step.kind]} for f in forms],
        "blocked": [{"label": STEP_LABELS[step.kind], "notice": step.notice} for step in blocked],
        "refused": refused,
        "saved": saved,
        "shared_accounts": shared_accounts(state),
        "expires_at": invite.expires_at,
        "rights": rights,
        "rights_help": (
            plug.rights_help(rights)
            if isinstance(plug, RightsPlug) and rights and rights.missing
            else None
        ),
        "can_check_rights": isinstance(plug, RightsPlug),
        "for_accountant": True,
        "pending_approval": bool(state.config and state.config.approval_pending),
    }
    return _private(render(request, "settings/wizard/boekhouder/page.html", context))


@require_http_methods(["GET", "POST"])
@ratelimit(key="ip", rate="10/m", block=True)  # type: ignore[untyped-decorator]
def accountant_code(request: HttpRequest) -> HttpResponse:
    """Het vaste adres: de boekhouder vult de code uit de mail in en komt op zijn pagina.

    Geen link in de mail (keuze eigenaar 2 dec 2026). De code komt in de POST, niet in het adres;
    een onbekende, verlopen of gebruikte code, of een van een andere bakkerij, geeft dezelfde
    melding. Een strengere limiet dan de pagina zelf, want hier wordt geraden.
    """
    tenant = getattr(request, "tenant", None)
    if tenant is None:
        return _dead(request)
    wrong = False
    if request.method == "POST":
        form = AccountantCodeForm(request.POST)
        code = normalize_code(form.cleaned_data["code"]) if form.is_valid() else ""
        if find_invite(tenant=tenant, raw_token=code) is not None:
            return _private(redirect(ACCOUNTANT_PATH.format(token=code)))
        wrong = True
    context = {"tenant": tenant, "wrong": wrong}
    return _private(render(request, "settings/wizard/boekhouder/code.html", context))
