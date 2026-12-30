"""Service-laag voor per-klant account-overrides + facturatie-instellingen.

`save_account_setting` en `reset_account_setting` zijn fail-closed: ze
weigeren onbekende `field_name`-waarden en cross-field-inconsistenties,
ook als ze direct worden aangeroepen (buiten de view-laag om).

Modelveld-mapping via `attr_name_for(key)`:
- override-velden (is_override=True): attribuut = `{key}_override`.
- facturatie-velden (is_override=False): attribuut = `{key}`.

Cross-field business rules: `auto_send_invoice=True` vereist
`allows_on_account=True` EN een e-mailadres op de klant. Wordt gecheckt bij
set van auto_send_invoice en bij clear van allows_on_account.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from django.core.exceptions import ValidationError
from django.utils.translation import gettext

from accounts.models import CustomerAccount

from .facturatie_mode import (
    FacturatieMode,
    auto_send_blocker,
    mode_to_fields,
    validate_facturatie_state,
)
from .overridable import ALLOWED_OVERRIDE_FIELDS, OVERRIDABLE_FIELDS, attr_name_for


class UnknownOverrideFieldError(ValueError):
    """Veld zit niet in `ALLOWED_OVERRIDE_FIELDS`. Fail-closed signal."""


def _check_field_name(field_name: str) -> None:
    if field_name not in ALLOWED_OVERRIDE_FIELDS:
        raise UnknownOverrideFieldError(
            f"Onbekend override-veld: {field_name!r}. Toegestaan: {sorted(ALLOWED_OVERRIDE_FIELDS)}"
        )


def _check_business_rules(account: CustomerAccount, field_name: str, value: Any) -> None:
    """Cross-field invarianten die ALTIJD moeten gelden, ook bij directe service-call.

    Per-veld single-field-validatie via `spec.validator`. Plus cross-field
    invarianten rond `auto_send_invoice`: een automatische factuur-mail
    veronderstelt dat de klant op rekening kan kopen EN een e-mailadres heeft.
    De e-mail-eis hoort op de buitendeur: zonder adres kan de factuur sowieso
    niet automatisch verstuurd worden (`should_auto_send` -> NO_EMAIL), dus de
    toggle mag dan niet aan te zetten zijn.
    """
    spec = OVERRIDABLE_FIELDS[field_name]
    try:
        spec.validator(value)
    except ValidationError:
        raise

    # Cross-field: auto_send_invoice mag alleen aan met op-rekening + e-mailadres.
    # Eén guard-bron (gedeeld met de combi-service en de UI-greyout), geen drift.
    if field_name == "auto_send_invoice" and value is True:
        has_email = bool((account.customer.email or "").strip())
        blocker = auto_send_blocker(account.allows_on_account, has_email)
        if blocker is not None:
            raise ValidationError(blocker)
    if field_name == "allows_on_account" and value is False and account.auto_send_invoice:
        raise ValidationError(
            gettext(
                "Kan 'Op rekening kopen' niet uitzetten zolang 'Factuur automatisch versturen' aan staat."
            )
        )


def save_account_setting(account: CustomerAccount, field_name: str, value: Any) -> CustomerAccount:
    """Schrijf een waarde naar het juiste CustomerAccount-attribuut.

    Override-velden: `update_fields=` voor scope-bewaring. Facturatie-velden:
    `model.save()` zonder update_fields zodat `CustomerAccount.save()`
    side-effects triggert (next_invoice_date herberekening bij
    invoice_frequency-wissel).
    """
    _check_field_name(field_name)
    _check_business_rules(account, field_name, value)

    spec = OVERRIDABLE_FIELDS[field_name]
    attr = attr_name_for(field_name)

    if spec.is_override:
        setattr(account, attr, value if value not in ("", None) else _empty_value_for(field_name))
        account.save(update_fields=[attr, "updated_at"])
    else:
        setattr(account, attr, value)
        account.save()
    if field_name == "allows_on_account" and value is True:
        # Nu is er een betaalweg (de factuur): een vaste bestelling die bewust zonder
        # betaalweg liep, verliest dat kenmerk (koude blik 3, keuze 1a).
        from recurring_orders.services.create import wis_kenmerk_bij_rekening

        wis_kenmerk_bij_rekening(account.customer)
    return account


def save_facturatie_mode(
    account: CustomerAccount,
    *,
    mode: FacturatieMode,
    frequency: str,
    next_date: date | None,
) -> CustomerAccount:
    """Sla de facturatie-stand (Handmatig/Concept/Automatisch) atomair op.

    Vertaalt de stand naar (``invoice_frequency``, ``auto_send_invoice``) en, bij
    een geplande stand, de ``next_invoice_date``. Fail-closed: valideert de
    volledige voorgestelde staat (ook bij directe service-call buiten de view om)
    vóór het schrijven. Doet exact één ``account.save()`` (zonder
    ``update_fields``) zodat het model-neveneffect klopt: de
    frequentie-wissel-herberekening loopt en een bewust gekozen toekomstige
    ``next_date`` blijft behouden.
    """
    # audit: geen gebruikersactie - de view (COMMIT_3) logt de instelling-wijziging
    # met actor/request; de service blijft laag-puur (geen HTTP), net als
    # save_account_setting. log_activity hoort op de buitendeur.
    has_email = bool((account.customer.email or "").strip())
    validate_facturatie_state(
        mode=mode,
        frequency=frequency,
        next_date=next_date,
        allows_on_account=account.allows_on_account,
        has_email=has_email,
    )
    freq_value, auto_value = mode_to_fields(mode, frequency)
    account.invoice_frequency = freq_value
    account.auto_send_invoice = auto_value
    if mode != FacturatieMode.HAND:
        account.next_invoice_date = next_date
    account.save()
    return account


def reset_account_setting(account: CustomerAccount, field_name: str) -> CustomerAccount:
    """Clear een override: zet het attribuut op de inherit-marker.

    Alleen toegestaan voor override-velden. Reset op een direct facturatie-veld
    is geen logische operatie (geen klantgroep-default om naar terug te vallen).
    """
    _check_field_name(field_name)
    spec = OVERRIDABLE_FIELDS[field_name]
    if not spec.is_override:
        raise UnknownOverrideFieldError(
            f"Veld {field_name!r} is een direct attribuut zonder klantgroep-default; "
            "reset is niet van toepassing."
        )

    attr = attr_name_for(field_name)
    setattr(account, attr, _empty_value_for(field_name))
    account.save(update_fields=[attr, "updated_at"])
    return account


def _empty_value_for(field_name: str) -> Any:
    """Geef de "inherit"-waarde voor een override-attribuut.

    `fulfilment_mode_override` is een CharField met default="" (model verbiedt None).
    De decimal-overrides zijn null=True, dus None is de juiste inherit-marker.
    """
    if field_name == "fulfilment_mode":
        return ""
    return None
