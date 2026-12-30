"""De boekhoudwizard in de backoffice (PLAN_BOEKHOUDWIZARD, W7). Alleen de eigenaar.

Eén pagina met ``?step=N``. Een stap verder dan de eerste open stap stuurt terug naar die
stap. Koppelen gebruikt de bestaande routes van de pakketten; na het inloggen keert de
callback terug naar stap 2 (``RETURN_TO_ACCOUNTING_WIZARD``).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from core.exceptions import AccountingSyncError
from core.mixins import role_required
from core.models import TenantStaff
from core.services.oauth_state import RETURN_TO_ACCOUNTING_WIZARD
from orders.forms_accounting_setup import SnelStartActivateForm
from orders.forms_setup_wizard import (
    AccountantInviteForm,
    ApproveAdministrationForm,
    MoneySwitchForm,
    PackageForm,
    RightsRequestForm,
    StepForm,
    StepQueryForm,
)
from orders.services.accounting_oauth import (
    AccountingOAuthNotConfiguredError,
    build_accounting_authorize_url,
)
from orders.services.setup_wizard import geld
from orders.services.setup_wizard.approval import accountant_choosing, pending_approval
from orders.services.setup_wizard.contract import (
    STEP_ACCOUNTANT,
    STEP_ADMINISTRATION,
    STEP_CONNECT,
    STEP_INVOICES,
    STEP_JOURNALS,
    STEP_MONEY,
    STEP_PACKAGE,
    STEP_REVENUE_VAT,
    STEP_REVIEW,
    STEP_START_DATE,
    ChecklistPlug,
    PeriodPlug,
    RightsPlug,
    Step,
    TipPlug,
)
from orders.services.setup_wizard.draft import (
    START_DATE_KEY,
    DraftNotFound,
    DraftRefused,
    confirm_draft,
    current_answers,
    missing_required,
    plug_facts,
    save_answers,
)
from orders.services.setup_wizard.flow import WizardState, review, shared_accounts, wizard_state
from orders.services.setup_wizard.invite import (
    INVITABLE_STEPS,
    InviteRefused,
    active_invite,
    create_invite,
    finished_invite,
    format_code,
    guest_may_connect,
    revoke_invites,
)
from orders.services.setup_wizard.login_request import login_help
from orders.services.setup_wizard.registry import (
    CONNECT_ACTIVATION,
    CONNECT_OAUTH,
    info_for,
    packages,
    plug_for,
)
from orders.services.setup_wizard.rights_request import NothingToAsk, send_rights_request
from orders.services.snelstart_coupling import activation_url

# Stappen die gebouwd zijn.
_BUILT = (
    STEP_PACKAGE,
    STEP_CONNECT,
    STEP_ADMINISTRATION,
    STEP_START_DATE,
    STEP_JOURNALS,
    STEP_REVENUE_VAT,
    STEP_MONEY,
    STEP_INVOICES,
    STEP_ACCOUNTANT,
    STEP_REVIEW,
)
# Stappen met de vragen van de stekker (StepForm); pakket en koppelen zijn van de wizard.
_OWN = (STEP_PACKAGE, STEP_CONNECT, STEP_ACCOUNTANT, STEP_REVIEW)
STEP_LABELS = {
    "package": "Pakket",
    "connect": "Koppelen",
    "administration": "Administratie",
    "start_date": "Startdatum",
    "journals": "Dagboeken",
    "revenue_vat": "Omzet en btw",
    "money": "Geld, bitcoin en fooi",
    "invoices": "Facturen",
    "accountant": "Je boekhouder",
    "review": "Controleren",
}


def _url(number: int) -> str:
    return f"{reverse('orders:setup_wizard')}?step={number}"


def _reachable(state: WizardState) -> int:
    """De verste stap die de bakker mag openen: de eerste open stap, binnen wat gebouwd is."""
    built = max(n for n, step in enumerate(state.steps, 1) if step.kind in _BUILT)
    return min(state.first_open, built)


def _step_form(state: WizardState, step: Step, data: Any = None) -> StepForm:
    return StepForm(
        data, plug=plug_for(state.package), config=state.config, step=step, answers=state.answers
    )


def _render(
    request: HttpRequest,
    state: WizardState,
    number: int,
    form: PackageForm | None = None,
    step_form: StepForm | None = None,
    errors: list[str] | None = None,
    invite_form: AccountantInviteForm | None = None,
    switch_errors: list[str] | None = None,
) -> HttpResponse:
    step = state.steps[number - 1]
    if step_form is None and step.kind not in _OWN:
        step_form = _step_form(state, step)
    reachable = _reachable(state)
    stepper = [
        {
            "number": n,
            "label": STEP_LABELS[s.kind],
            "current": n == number,
            "done": state.is_done(s),
            "url": _url(n) if n <= reachable else "",
        }
        for n, s in enumerate(state.steps, 1)
    ]
    context: dict[str, Any] = {
        "state": state,
        "step": step,
        "number": number,
        "total": len(state.steps),
        "stepper": stepper,
        "next_url": _url(number + 1) if number < reachable else "",
        "info": info_for(state.package) if state.package else None,
        "other_info": info_for(state.other_package) if state.other_package in packages() else None,
        "connect_oauth": CONNECT_OAUTH,
        "connect_activation": CONNECT_ACTIVATION,
        "packages": [(name, info_for(name)) for name in packages()],
        "form": form or PackageForm(initial={"package": state.package, "route": state.route}),
        "activate_form": SnelStartActivateForm(),
        "step_form": step_form,
    }
    context.update(
        _extra_context(
            state,
            step.kind,
            errors=errors,
            invite_form=invite_form,
            switch_errors=switch_errors,
        )
    )
    return render(request, f"settings/wizard/step_{step.kind}.html", context)


def _money_context(state: WizardState, switch_errors: list[str] | None) -> dict[str, Any]:
    """Geldstap (W8): staan fooi en bitcoin aan, en kan de bakker ze aanzetten."""
    if state.config is None:
        return {}
    tenant = state.config.tenant
    return {
        "takes_tip": isinstance(plug_for(state.package), TipPlug),
        "live": _is_live(state),
        "tip_on": bool(plug_facts(tenant).setup.tip_category),
        "has_kassa": geld.has_kassa(tenant),
        "bitcoin_on": bool(tenant.bitcoin_enabled),
        "bitcoin_linked": geld.bitcoin_linked(tenant),
        "switch_errors": switch_errors or [],
    }


def _is_live(state: WizardState) -> bool:
    """De inrichting die er staat is compleet: aanzetten raakt dan de lopende boekingen."""
    if state.config is None or not state.connected:
        return False
    plug, tenant = plug_for(state.package), state.config.tenant
    answers = current_answers(plug, state.config)
    return not missing_required(plug, state.config, plug_facts(tenant), answers)


def _review_context(state: WizardState, errors: list[str] | None) -> dict[str, Any]:
    return {
        "review": [{"step": item, "label": STEP_LABELS[item.kind]} for item in review(state)],
        "errors": errors or [],
    }


def _extra_context(
    state: WizardState,
    kind: str,
    *,
    errors: list[str] | None,
    invite_form: AccountantInviteForm | None,
    switch_errors: list[str] | None,
) -> dict[str, Any]:
    """Wat een stap boven het gewone keuzescherm nodig heeft."""
    context: dict[str, Any] = {}
    if kind == STEP_CONNECT:
        context["pending_divisions"] = state.pending_divisions
        context["login_help"] = None if state.connected else login_help(state)
        context["accountant_choosing"] = bool(state.config) and accountant_choosing(
            state.config.tenant  # type: ignore[union-attr]
        )
    if kind in (STEP_CONNECT, STEP_REVIEW):
        context.update(_rights_context(state))
    if kind in (STEP_CONNECT, STEP_ACCOUNTANT, STEP_REVIEW):
        context.update(_invite_context(state, invite_form))
        tenant = state.config.tenant if state.config else None
        context["approval"] = pending_approval(tenant) if tenant else None
        context["approve_form"] = ApproveAdministrationForm()
    if kind in (STEP_MONEY, STEP_REVIEW):
        context["shared_accounts"] = shared_accounts(state)
    if kind == STEP_MONEY:
        context.update(_money_context(state, switch_errors))
    if kind == STEP_REVIEW:
        context.update(_review_context(state, errors))
    return context


def _invite_choices(state: WizardState) -> list[tuple[str, str]]:
    kinds = {step.kind for step in state.all_steps}
    return [(kind, STEP_LABELS[kind]) for kind in INVITABLE_STEPS if kind in kinds]


def _guest_connect(state: WizardState) -> bool:
    """De boekhouder kan dit pakket zelf koppelen (V6e); zie ``guest_may_connect``."""
    return guest_may_connect(state)


def _invite_context(state: WizardState, form: AccountantInviteForm | None) -> dict[str, Any]:
    """Laat je boekhouder dit invullen: de werkende link, of het formulier om er een te sturen.

    Nog niet gekoppeld: alleen als de boekhouder het pakket ook zelf kan koppelen.
    """
    guest = _guest_connect(state)
    if not state.connected and not guest:
        return {}
    tenant = state.config.tenant if state.config else None
    invite = active_invite(tenant) if tenant else None
    return {
        # Alleen met een koppeling: na ontkoppelen valt er niets na te kijken of te starten, ook
        # al rondde de boekhouder ooit af (proef op test 4 dec 2026).
        "accountant_done": finished_invite(tenant) if tenant and state.connected else None,
        "accountant_invite": invite,
        "invite_form": form or AccountantInviteForm(choices=_invite_choices(state)),
        "guest_connect": guest,
    }


def _rights_plug(state: WizardState) -> RightsPlug | None:
    """De stekker als hij rechten kan controleren en er een koppeling is; anders niets."""
    plug = plug_for(state.package) if state.package else None
    return plug if state.connected and isinstance(plug, RightsPlug) else None


def _rights_context(
    state: WizardState, ask_form: RightsRequestForm | None = None
) -> dict[str, Any]:
    """De laatste rechtencontrole, uit wat bewaard is (geen aanroep naar het pakket bij laden).

    ``rights_request_form``: het invulveld "Stuur je boekhouder de vraag", vooraf ingevuld met het
    adres van een lopende boekhouderlink.
    """
    plug = _rights_plug(state)
    invite = active_invite(state.config.tenant) if plug and state.config else None
    initial = {"email": invite.email} if invite else {}
    rights = plug.rights(state.config) if plug else None
    return {
        "can_check_rights": plug is not None,
        "rights": rights,
        "rights_help": plug.rights_help(rights) if plug and rights and rights.missing else None,
        "rights_request_form": ask_form or RightsRequestForm(initial=initial),
    }


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard(request: HttpRequest) -> HttpResponse:
    """Toon stap N, of bewaar stap N in het concept (stap 1 is het pakket)."""
    tenant = request.tenant  # type: ignore[attr-defined]
    query = StepQueryForm(request.GET)
    asked = query.cleaned_data["step"] if query.is_valid() else None
    if request.method == "POST" and asked and asked > 1:
        return _save_step(request, wizard_state(tenant), asked)
    if request.method == "POST":
        form = PackageForm(request.POST)
        if not form.is_valid():
            return _render(request, wizard_state(tenant), 1, form)
        save_answers(
            tenant,
            form.cleaned_data["package"],
            {},
            actor=request.user,
            # Niet meegestuurd (oud scherm): laat de keuze die er staat.
            route=form.cleaned_data["route"] or None,
        )
        return redirect(_url(2))
    state = wizard_state(tenant)
    asked = asked or state.first_open
    reachable = _reachable(state)
    if asked > reachable:
        return redirect(_url(reachable))
    return _render(request, state, asked)


def _save_step(request: HttpRequest, state: WizardState, number: int) -> HttpResponse:
    """Bewaar de keuzes van stap N in het concept; alleen gekoppeld en niet voorbij de open stap."""
    reachable = _reachable(state)
    if not state.connected or number > reachable:
        return redirect(_url(reachable))
    step = state.steps[number - 1]
    if step.kind in _OWN or step.notice:
        return redirect(_url(number))
    form = _step_form(state, step, request.POST)
    if not form.is_valid():
        return _render(request, state, number, step_form=form)
    save_answers(request.tenant, state.package, form.cleaned_data, actor=request.user)  # type: ignore[attr-defined]
    _warn_missing_year(request, state, step, form.cleaned_data)
    return redirect(_url(number + 1))


def _warn_missing_year(
    request: HttpRequest, state: WizardState, step: Step, answers: dict[str, Any]
) -> None:
    """Na de startdatum: zegt het pakket dat het boekjaar ontbreekt, dan een waarschuwing."""
    plug = plug_for(state.package)
    value = str(answers.get("books_from") or "")
    if step.kind != STEP_START_DATE or not value or not isinstance(plug, PeriodPlug):
        return
    warning = plug.year_missing(state.config, date.fromisoformat(value))
    if warning:
        messages.warning(request, warning)


def _connect_refused(request: HttpRequest, state: WizardState, way: str) -> HttpResponse | None:
    """Terug naar stap 2 als koppelen hier niet mag: geen pakket, andere koppelwijze, of al
    gekoppeld met een ander pakket (eerst ontkoppelen; de wizard koppelt er niet overheen)."""
    if not state.package:
        return redirect(_url(1))
    if info_for(state.package).connect != way or state.connected:
        return redirect(_url(2))
    if state.other_package:
        messages.error(request, "Je bent nog met een ander pakket gekoppeld. Ontkoppel dat eerst.")
        return redirect(_url(2))
    return None


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_oauth_start(request: HttpRequest) -> HttpResponse:
    """Naar de inlogpagina van het pakket; de callback keert terug naar stap 2."""
    tenant = request.tenant  # type: ignore[attr-defined]
    state = wizard_state(tenant)
    refused = _connect_refused(request, state, CONNECT_OAUTH)
    if refused is not None:
        return refused
    try:
        url = build_accounting_authorize_url(
            tenant, state.package, RETURN_TO_ACCOUNTING_WIZARD, user_id=request.user.pk
        )
    except AccountingOAuthNotConfiguredError as exc:
        messages.error(request, str(exc))
        return redirect(_url(2))
    return redirect(url)


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_activate(request: HttpRequest) -> HttpResponse:
    """Naar de activatielink van het pakket; daarna terug naar stap 2."""
    tenant = request.tenant  # type: ignore[attr-defined]
    state = wizard_state(tenant)
    refused = _connect_refused(request, state, CONNECT_ACTIVATION)
    if refused is not None:
        return refused
    form = SnelStartActivateForm(request.POST, tenant=tenant)
    try:
        url = activation_url(
            tenant,
            request.build_absolute_uri(_url(2)),
            scopes_akkoord=bool(form.is_valid() and form.cleaned_data["scopes_akkoord"]),
            actor=request.user,
            request=request,
        )
    except AccountingSyncError as exc:
        messages.error(request, str(exc))
        return redirect(_url(2))
    # Geen redirect(url): de CSP (form-action 'self') weigert een 302 na een formulier.
    return render(request, "settings/snelstart_doorsturen.html", {"activation_url": url})


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_rights(request: HttpRequest) -> HttpResponse:
    """Laat het pakket controleren welke rechten de gekoppelde gebruiker mist; terug naar stap 2."""
    state = wizard_state(request.tenant)  # type: ignore[attr-defined]
    plug = _rights_plug(state)
    if plug is not None:
        plug.check_rights(state.config)
    return redirect(_url(2))


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_confirm(request: HttpRequest) -> HttpResponse:
    """Opslaan en starten: het concept alles of niets via de stekker. Alleen de eigenaar."""
    tenant = request.tenant  # type: ignore[attr-defined]
    tab = reverse("core:settings_tab", kwargs={"tab": "boekhouding"})
    try:
        confirm_draft(tenant, actor=request.user, request=request)
    except DraftNotFound:
        messages.info(request, "De inrichting is al opgeslagen.")
        return redirect(tab)
    except (DraftRefused, AccountingSyncError) as exc:
        state = wizard_state(tenant)
        errors = exc.errors if isinstance(exc, DraftRefused) else [str(exc)]
        return _render(request, state, state.number_of(STEP_REVIEW), errors=errors)
    messages.success(request, "De inrichting van je boekhouding is opgeslagen.")
    return redirect(tab)


def _back_to(request: HttpRequest, state: WizardState) -> HttpResponse:
    """Terug naar de stap waar het venster stond (koppelen of controleren)."""
    query = StepQueryForm(request.GET)
    asked = query.cleaned_data["step"] if query.is_valid() else None
    return redirect(
        _url(asked or state.number_of(STEP_ACCOUNTANT) or state.number_of(STEP_CONNECT))
    )


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_invite(request: HttpRequest) -> HttpResponse:
    """Stuur de boekhouder een link naar de gekozen stappen. Alleen de eigenaar."""
    tenant = request.tenant  # type: ignore[attr-defined]
    state = wizard_state(tenant)
    form = AccountantInviteForm(request.POST, choices=_invite_choices(state))
    if not form.is_valid():
        number = StepQueryForm(request.GET)
        asked = number.cleaned_data["step"] if number.is_valid() else None
        return _render(request, state, asked or state.number_of(STEP_CONNECT), invite_form=form)
    try:
        issued = create_invite(
            tenant=tenant,
            email=form.cleaned_data["email"],
            steps=form.cleaned_data["steps"],
            actor=request.user,
            request=request,
            # Nog niet gekoppeld: de boekhouder koppelt zelf (alleen waar het pakket dat kan).
            may_connect=not state.connected,
        )
    except InviteRefused as exc:
        messages.error(request, str(exc))
        return _back_to(request, state)
    if issued.mail_sent:
        # De code staat alleen als hash in de database; de eigenaar ziet hem hier één keer,
        # voor als de boekhouder belt.
        messages.success(
            request,
            f"De code is verstuurd naar {issued.invite.email}. Code: "
            f"{format_code(issued.raw_token)} (handig als je boekhouder belt).",
            # De code komt niet terug: laat de melding staan tot de eigenaar hem wegklikt.
            extra_tags="blijft",
        )
    else:
        messages.error(
            request, "De code staat klaar, maar de mail is niet verstuurd. Probeer het opnieuw."
        )
    return _back_to(request, state)


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_rights_request(request: HttpRequest) -> HttpResponse:
    """Stuur de boekhouder de vraag om de ontbrekende rechten. Alleen de eigenaar."""
    tenant = request.tenant  # type: ignore[attr-defined]
    state = wizard_state(tenant)
    form = RightsRequestForm(request.POST)
    if not form.is_valid():
        for error in form.errors.get("email", []):
            messages.error(request, str(error))
        return _back_to(request, state)
    try:
        sent = send_rights_request(
            tenant=tenant, email=form.cleaned_data["email"], actor=request.user, request=request
        )
    except NothingToAsk as exc:
        messages.info(request, str(exc))
        return _back_to(request, state)
    if sent:
        messages.success(request, f"De vraag is verstuurd naar {form.cleaned_data['email']}.")
    else:
        messages.error(request, "De mail is niet verstuurd. Probeer het opnieuw.")
    return _back_to(request, state)


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_revoke(request: HttpRequest) -> HttpResponse:
    """Trek de link voor de boekhouder in. Alleen de eigenaar."""
    tenant = request.tenant  # type: ignore[attr-defined]
    if revoke_invites(tenant=tenant, actor=request.user, request=request):
        messages.success(request, "De code voor je boekhouder werkt niet meer.")
    return _back_to(request, wizard_state(tenant))


@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_checklist(request: HttpRequest) -> HttpResponse:
    """Afdrukbare inrichtlijst voor de boekhouder (W10a): de keuzes plus wie wat doet."""
    state = wizard_state(request.tenant)  # type: ignore[attr-defined]
    if not state.connected:
        return redirect(_url(state.first_open))
    plug = plug_for(state.package)
    context = {
        "info": info_for(state.package),
        "review": [{"step": item, "label": STEP_LABELS[item.kind]} for item in review(state)],
        "checklist": (
            plug.checklist(state.config, state.answers, _start_date(state))
            if isinstance(plug, ChecklistPlug)
            else []
        ),
        "shared_accounts": shared_accounts(state),
    }
    return render(request, "settings/wizard/inrichtlijst.html", context)


@require_POST
@login_required(login_url="/login/")
@role_required(TenantStaff.ROLE_OWNER)
def setup_wizard_money(request: HttpRequest) -> HttpResponse:
    """Geldstap (W8): fooi of bitcoin aan- of uitzetten; daarna vraagt de stap de rekening."""
    tenant = request.tenant  # type: ignore[attr-defined]
    state = wizard_state(tenant)
    number = state.number_of(STEP_MONEY)
    if not state.connected or not number:
        return redirect(_url(state.first_open))
    form = MoneySwitchForm(request.POST)
    refusal = _switch_refusal(state, form)
    if refusal:
        return _render(request, state, number, switch_errors=[refusal])
    try:
        _apply_switch(request, form.cleaned_data["switch"])
    except geld.MoneyRefused as exc:
        return _render(request, wizard_state(tenant), number, switch_errors=[str(exc)])
    return redirect(_url(number))


def _switch_refusal(state: WizardState, form: MoneySwitchForm) -> str:
    """Waarom de schakelaar nu niet mag; leeg = mag."""
    if not form.is_valid():
        errors = [str(e) for e in form.non_field_errors()]
        return errors[0] if errors else "Kies wat je wilt aan- of uitzetten."
    switch = form.cleaned_data["switch"]
    if switch == form.TIP_ON and not isinstance(plug_for(state.package), TipPlug):
        return "Fooi kan bij dit pakket nog niet via MadeFlow."
    turning_on = switch in (form.TIP_ON, form.BITCOIN_ON)
    if turning_on and _is_live(state) and not form.cleaned_data["confirm"]:
        return "Vink aan dat je het nu wilt aanzetten."
    return ""


def _apply_switch(request: HttpRequest, switch: str) -> None:
    args: dict[str, Any] = {
        "tenant": request.tenant,  # type: ignore[attr-defined]
        "actor": request.user,
        "request": request,
    }
    if switch == MoneySwitchForm.TIP_ON:
        geld.enable_tip(**args)
        messages.success(request, "Fooi staat aan: de knop Fooi op de kassa, zonder btw.")
    elif switch == MoneySwitchForm.TIP_OFF:
        geld.disable_tip(**args)
        messages.success(request, "Fooi staat uit.")
    elif switch == MoneySwitchForm.BITCOIN_ON:
        if not geld.enable_bitcoin(**args):
            messages.info(
                request, "Bitcoin staat aan. Koppel nu je wallet onder Instellingen > Betalingen."
            )
    else:
        geld.disable_bitcoin(**args)
        messages.success(request, "Bitcoin staat uit.")


def _start_date(state: WizardState) -> date | None:
    """De startdatum zoals de wizard hem nu heeft (concept gaat voor de koppeling)."""
    value = state.answers.get(START_DATE_KEY, "")
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None
