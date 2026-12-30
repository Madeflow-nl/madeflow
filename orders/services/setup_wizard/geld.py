"""Bitcoin en fooi aanzetten vanuit de geldstap (PLAN_BOEKHOUDWIZARD, W8; besluiten 7 en 8).

"Ja, fooi" maakt de fooiknop op de kassa: een vrije-verkoopregel "Fooi" op 0% btw met een eigen
rubriek, precies wat ``kassa/services/tafelplan.py`` ``add_tip_to_table`` en
``accounting_setup_facts`` als fooi herkennen. Daarna vraagt de geldstap vanzelf de rekening.
"Ja, bitcoin" zet ``Tenant.bitcoin_enabled`` aan; zonder BTCPay-koppeling wijst de stap naar de
koppelkaart onder Betalingen (de eigen wallet-stap is W8b). Alleen de eigenaar; de boekhouder
kiest alleen rekeningen voor wat al aan staat.
"""

from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from django.db import transaction

from core.services.activity_log import log_activity

if TYPE_CHECKING:
    from django.contrib.auth.base_user import AbstractBaseUser
    from django.contrib.auth.models import AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant
    from orders.models import FreeLinePreset

    Actor = AbstractBaseUser | AnonymousUser | None

TIP_NAME = "Fooi"
TIP_LEDGER = "fooi"


class MoneyRefused(Exception):
    """Aanzetten kan niet; de tekst zegt waarom. Er is niets aangemaakt of gewijzigd."""


def has_kassa(tenant: Tenant) -> bool:
    """Fooi hoort bij de kassa: minstens één vertrouwd, niet ingetrokken kassatoestel."""
    from kassa.models import KassaTrustedDevice

    return KassaTrustedDevice.objects.filter(tenant=tenant, revoked_at__isnull=True).exists()


def tip_preset(tenant: Tenant) -> FreeLinePreset | None:
    from orders.services.accounting_setup_facts import _tip_preset

    return _tip_preset(tenant)


@transaction.atomic
def enable_tip(
    *, tenant: Tenant, actor: Actor, request: HttpRequest | None = None
) -> FreeLinePreset:
    """Maak de fooiknop (of geef de bestaande terug als die al goed staat)."""
    from core.models import Tenant as TenantModel
    from orders.models import FreeLinePreset
    from products.models import ProductCategory, VatCategory

    if not has_kassa(tenant):
        raise MoneyRefused("Fooi gaat via de kassa, en deze bakkerij heeft nog geen kassatoestel.")
    # Rij-slot op de bakkerij: twee keer klikken maakt één knop (koude blik 2 dec).
    TenantModel.objects.select_for_update().filter(pk=tenant.pk).first()
    existing = tip_preset(tenant)
    if existing is not None:
        if existing.vat_category.rate != Decimal("0"):
            raise MoneyRefused(
                f"Er is al een knop '{existing.name}' met btw. Zet die onder Kassa > Vrije "
                "verkoop op 0%; fooi is geen omzet."
            )
        return existing
    own = FreeLinePreset.objects.for_tenant(tenant).filter(
        name=TIP_NAME, ledger_category=TIP_LEDGER, is_active=False, vat_category__rate=0
    )
    shared = ProductCategory.objects.filter(tenant=tenant, ledger_category=TIP_LEDGER).exists() or (
        FreeLinePreset.objects.for_tenant(tenant)
        .filter(ledger_category=TIP_LEDGER)
        .exclude(pk__in=own.values("pk"))
        .exists()
    )
    if shared:
        raise MoneyRefused(
            f"De rubriek '{TIP_LEDGER}' wordt al voor iets anders gebruikt; fooi moet een eigen "
            "rubriek hebben, anders landt hij als omzet."
        )
    preset: FreeLinePreset | None = own.first()
    if preset is not None:  # fooi stond eerder aan: dezelfde knop weer aan
        preset.is_active = True
        preset.save(update_fields=["is_active", "updated_at"])
    else:
        zero = VatCategory.objects.for_tenant(tenant).filter(rate=Decimal("0")).first()
        if zero is None:
            zero, _ = VatCategory.objects.get_or_create(
                tenant=tenant, slug="geen-btw", defaults={"name": "Geen btw", "rate": Decimal("0")}
            )
        preset = FreeLinePreset.objects.create(
            tenant=tenant,
            name=TIP_NAME,
            vat_category=zero,
            ledger_category=TIP_LEDGER,
            sort_order=999,
        )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="tip_enabled",
        target_type="free_line_preset",
        target_id=preset.pk,
        target_label="Boekhoudwizard: fooiknop op de kassa aangezet",
        request=request,
    )
    return preset


@transaction.atomic
def disable_tip(*, tenant: Tenant, actor: Actor, request: HttpRequest | None = None) -> bool:
    """Zet de fooiknop uit (niet verwijderen: oude bonnen verwijzen ernaar)."""
    preset = tip_preset(tenant)
    if preset is None:
        return False
    preset.is_active = False
    preset.save(update_fields=["is_active", "updated_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="tip_disabled",
        target_type="free_line_preset",
        target_id=preset.pk,
        target_label="Boekhoudwizard: fooiknop op de kassa uitgezet",
        request=request,
    )
    return True


def bitcoin_linked(tenant: Tenant) -> bool:
    from payments.models import TenantPaymentSettings

    settings = TenantPaymentSettings.objects.filter(tenant=tenant).first()
    return bool(settings and settings.btcpay_configured)


def _set_bitcoin(tenant: Tenant, on: bool, actor: Actor, request: HttpRequest | None) -> None:
    tenant.bitcoin_enabled = on
    tenant.save(update_fields=["bitcoin_enabled"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="bitcoin_enabled" if on else "bitcoin_disabled",
        target_type="tenant",
        target_id=tenant.pk,
        target_label=f"Boekhoudwizard: bitcoin {'aangezet' if on else 'uitgezet'}",
        request=request,
    )


def enable_bitcoin(*, tenant: Tenant, actor: Actor, request: HttpRequest | None = None) -> bool:
    """Zet bitcoin aan; ``True`` als de wallet (BTCPay) al gekoppeld is."""
    _set_bitcoin(tenant, True, actor, request)
    return bitcoin_linked(tenant)


def disable_bitcoin(*, tenant: Tenant, actor: Actor, request: HttpRequest | None = None) -> None:
    _set_bitcoin(tenant, False, actor, request)
