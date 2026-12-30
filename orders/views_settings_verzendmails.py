"""Kaart "Mails bij verzenden" van de bestelproces-tab (docs/features/verzendkoppeling.md).

Naast ``orders/views_settings.py`` (boven de 400-regelrichtlijn); de tab-view roept alleen
deze twee functies aan. De teksten en invulvelden zitten in
``notifications.services.verzendmail_tekst``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib import messages
from django.http import HttpRequest
from django.utils.translation import gettext, gettext_noop

from core.services.activity_log import log_activity
from notifications.forms import VerzendmailsForm
from notifications.models import Verzendmails
from notifications.services.verzendmail_tekst import (
    INGEPAKT,
    INVULVELDEN_PER_MAIL,
    ONDERWEG,
    STANDAARD,
    VOORBEELD_WAARDEN,
    effectieve_tekst,
    mail_waarden,
    vul_in_html,
    vul_in_tekst,
)

if TYPE_CHECKING:
    from core.models import Tenant

PREFIX = "vm"
# Na een fout redirect de tab altijd; de getypte tekst gaat één keer via de sessie mee terug.
_SESSIE_INVOER = "verzendmails_invoer"


def _laatste_postorder(tenant: Tenant) -> Any:
    from orders.models import Order

    return (
        Order.objects.for_tenant(tenant)
        .exclude(shipping_method="")
        .select_related("customer")
        .prefetch_related("lines__product")
        .order_by("-pk")
        .first()
    )


def _voorbeeld(
    instelling: Verzendmails | None, soort: str, waarden: dict[str, str]
) -> dict[str, Any]:
    return {
        "onderwerp": vul_in_tekst(effectieve_tekst(instelling, soort, "onderwerp"), waarden),
        "tekst": vul_in_html(effectieve_tekst(instelling, soort, "tekst"), waarden),
    }


_MAILS = (
    (INGEPAKT, gettext_noop("Ingepakt-mail"), gettext_noop('Gaat weg als je op "Ingepakt" klikt.')),
    (
        ONDERWEG,
        gettext_noop("Onderweg-mail"),
        gettext_noop(
            "Gaat weg bij de eerste scan van PostNL, of als je hem zelf als verzonden meldt."
        ),
    ),
)


def _mail_rij(
    form: VerzendmailsForm,
    instelling: Verzendmails | None,
    mail: tuple[str, str, str],
    waarden: dict[str, str],
) -> dict[str, Any]:
    soort, titel, uitleg = mail
    return {
        "soort": soort,
        "titel": gettext(titel),
        "uitleg": gettext(uitleg),
        "onderwerp_veld": f"{soort}_onderwerp",
        "tekst_veld": f"{soort}_tekst",
        "onderwerp": form[f"{soort}_onderwerp"].value() or "",
        "tekst": form[f"{soort}_tekst"].value() or "",
        "fout_onderwerp": " ".join(str(e) for e in form.errors.get(f"{soort}_onderwerp", [])),
        "fout_tekst": " ".join(str(e) for e in form.errors.get(f"{soort}_tekst", [])),
        "standaard": STANDAARD[soort],
        "invulvelden": ["{" + naam + "}" for naam in INVULVELDEN_PER_MAIL[soort]],
        "voorbeeld": _voorbeeld(instelling, soort, waarden),
    }


def verzendmails_context(tenant: Tenant, request: HttpRequest | None = None) -> dict[str, Any]:
    """Formulier en per mail de velden plus een voorbeeld met de laatste post-bestelling.

    Kwam er net een fout terug (zie ``handle_verzendmails_post``), dan staat de getypte
    tekst er weer in met de fout onder het veld.
    """
    instelling = Verzendmails.objects.for_tenant(tenant).first()
    order = _laatste_postorder(tenant)
    waarden = mail_waarden(order) if order else VOORBEELD_WAARDEN
    invoer = request.session.pop(_SESSIE_INVOER, None) if request is not None else None
    form = VerzendmailsForm(invoer, instance=instelling, tenant=tenant, prefix=PREFIX)
    if invoer is not None:
        form.is_valid()  # alleen om de fouten per veld te tonen; opslaan gebeurt hier nooit
    return {
        "vm_form": form,
        "vm_instelling": instelling,
        "vm_voorbeeld_order": order.order_number if order else "",
        "vm_mails": [_mail_rij(form, instelling, mail, waarden) for mail in _MAILS],
    }


def handle_verzendmails_post(request: HttpRequest, tenant: Tenant) -> bool:
    """Sla de kaart op als hij meeging; ``True`` als er een fout gemeld is (partial save)."""
    instelling = Verzendmails.objects.for_tenant(tenant).first()
    form = VerzendmailsForm(
        request.POST, request.FILES, instance=instelling, tenant=tenant, prefix=PREFIX
    )
    if not form.is_valid():
        if form["kaart"].value():
            request.session[_SESSIE_INVOER] = {
                sleutel: waarde
                for sleutel, waarde in request.POST.items()
                if sleutel.startswith(f"{PREFIX}-") and sleutel != f"{PREFIX}-foto"
            }
            messages.error(
                request,
                gettext(
                    "Mails bij verzenden zijn niet opgeslagen: kijk bij de kaart wat er mis is."
                ),
            )
            return True
        return False
    if not form.cleaned_data["kaart"]:
        return False
    opgeslagen = form.save()
    log_activity(
        tenant=tenant,
        actor=request.user,
        action="settings_updated",
        target_type="verzendmails",
        target_id=opgeslagen.pk,
        target_label="Mails bij verzenden",
        changes={veld: {"new": str(form.cleaned_data.get(veld, ""))} for veld in form.changed_data},
        request=request,
    )
    return False
