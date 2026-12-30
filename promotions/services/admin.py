"""Beheer van actiecodes door de bakker (settings-tab "Actiecodes").

Elke mutatie logt met ``log_activity``, ook aan/uit. Datums zijn kalenderdagen in
de lokale tijd: geldig van ``starts_on`` 00:00 tot en met ``ends_on`` 23:59:59.
Verwijderen kan alleen zolang de code nog niet gebruikt is; daarna alleen uitzetten,
zodat de verzilveringen (en dus de orders) hun herkomst houden.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from django.db.models import Count, Q
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from core.models import Tenant
from core.services.activity_log import log_activity
from promotions.models import PromoCode

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    Actor = AbstractBaseUser | AnonymousUser | None

DUPLICATE_CODE = gettext_lazy("Deze code bestaat al bij jouw bakkerij.")
SATS_WITHOUT_BITCOIN = gettext_lazy(
    "Let op: bitcoin staat nog niet aan of BTCPay is niet ingesteld. Tot dat zo is kan geen "
    "klant deze sats-korting gebruiken."
)
IN_USE = gettext_lazy(
    "Deze code is al gebruikt en kan niet weg. Zet hem uit; de bestellingen houden hun cadeau."
)


@dataclass(frozen=True)
class PromoRow:
    """Eén regel in het overzicht."""

    promo: PromoCode
    starts_on: date
    ends_on: date
    used: int
    deletable: bool  # nooit verzilverd, ook niet vrijgegeven (zelfde regel als delete_promo_code)

    @property
    def reward_label(self) -> str:
        """Wat de code geeft: "Gratis: Tarwebloem (5 kg)", "€ 2,10 korting", "5% korting"."""
        return discount_label(self.promo)

    @property
    def used_label(self) -> str:
        """Teller in de lijst: "12 van 50" met een maximum, anders "12x"."""
        if self.promo.max_uses:
            return _("%(gebruikt)s van %(max)s") % {
                "gebruikt": self.used,
                "max": self.promo.max_uses,
            }
        return f"{self.used}x"


def _nl_number(value: Decimal) -> str:
    """5.00 -> "5", 2.50 -> "2,5": geen overbodige nullen, komma als decimaalteken."""
    text = f"{value.normalize():f}"
    return text.replace(".", ",")


def discount_label(promo: PromoCode) -> str:
    """Lijstlabel per soort (backoffice, in de taal van de bakker)."""
    if promo.kind == PromoCode.KIND_EUR and promo.discount_amount is not None:
        bedrag = f"{promo.discount_amount:.2f}".replace(".", ",")
        return _("€ %(bedrag)s korting") % {"bedrag": bedrag}
    if promo.kind == PromoCode.KIND_PCT and promo.discount_percentage is not None:
        return _("%(pct)s%% korting") % {"pct": _nl_number(promo.discount_percentage)}
    if promo.kind == PromoCode.KIND_SATS and promo.discount_sats is not None:
        return _("%(sats)s sats korting (bitcoin)") % {"sats": promo.discount_sats}
    product = promo.reward_product
    if product is None:
        return ""
    variant = f" ({product.variant_name})" if product.variant_name else ""
    aantal = f"{promo.reward_quantity}× " if promo.reward_quantity > 1 else ""
    return _("Gratis: %(naam)s") % {"naam": f"{aantal}{product.name}{variant}"}


def sats_warning(tenant: Tenant, promo: PromoCode) -> str:
    """Waarschuwing bij een sats-code zonder werkende bitcoin; leeg = in orde.

    Opslaan mag; inwisselen faalt dan fail-closed (geen bitcoin of geen koers).
    """
    from pricing.services import bitcoin_configured

    if promo.kind != PromoCode.KIND_SATS or bitcoin_configured(tenant):
        return ""
    return str(SATS_WITHOUT_BITCOIN)


def _str_or_none(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _start_of(day: date) -> datetime:
    return timezone.make_aware(datetime.combine(day, time.min))


def promo_dates(promo: PromoCode) -> tuple[date, date]:
    """Kalenderdagen voor het formulier: van ``starts_on`` tot en met ``ends_on``."""
    start = timezone.localtime(promo.starts_at).date()
    end = (timezone.localtime(promo.ends_at) - timedelta(microseconds=1)).date()
    return start, end


def promo_overview(tenant: Tenant) -> list[PromoRow]:
    """Alle codes van de bakkerij met de teller "Gebruikt: n x" of "n van N" (één query)."""
    # audit: geen gebruikersactie - readonly overzicht
    rows = []
    for promo in (
        PromoCode.objects.for_tenant(tenant)
        .select_related("reward_product")
        .annotate(
            used=Count("redemptions", filter=Q(redemptions__released_at__isnull=True)),
            ever_used=Count("redemptions"),
        )
    ):
        start, end = promo_dates(promo)
        rows.append(PromoRow(promo, start, end, promo.used, promo.ever_used == 0))
    return rows


def save_promo_code(
    *,
    tenant: Tenant,
    actor: Actor,
    data: dict[str, Any],
    promo: PromoCode | None = None,
    request: HttpRequest | None = None,
) -> PromoCode:
    """Maak of wijzig een code; ``ValueError`` bij een dubbele code (vangnet: model + DB)."""
    create = promo is None
    duplicate = PromoCode.objects.for_tenant(tenant).filter(code=data["code"])
    if not create:
        duplicate = duplicate.exclude(pk=promo.pk)  # type: ignore[union-attr]
    if duplicate.exists():
        raise ValueError(DUPLICATE_CODE)
    target = promo if promo is not None else PromoCode(tenant=tenant)
    target.code = data["code"]
    target.kind = data.get("kind") or PromoCode.KIND_PRODUCT
    # Alleen het veld van de soort; de rest leeg (het formulier leegt ze al, model bewaakt).
    target.reward_product = data.get("reward_product")
    target.reward_quantity = (
        data.get("reward_quantity") or 1 if target.kind == PromoCode.KIND_PRODUCT else 1
    )
    target.discount_amount = data.get("discount_amount")
    target.discount_percentage = data.get("discount_percentage")
    target.discount_sats = data.get("discount_sats")
    target.min_amount_incl = data["min_amount_incl"]
    target.starts_at = _start_of(data["starts_on"])
    target.ends_at = _start_of(data["ends_on"] + timedelta(days=1))
    target.is_active = bool(data.get("is_active"))
    target.max_uses = data.get("max_uses")
    target.allows_post = bool(data.get("allows_post", True))
    target.save()  # full_clean: tenant van het product, venster, codevorm
    log_activity(
        tenant=tenant,
        actor=actor,
        action="promo_code_created" if create else "promo_code_updated",
        target_type="promo_code",
        target_id=target.pk,
        target_label=target.code,
        changes={
            "kind": target.kind,
            "reward_product_id": target.reward_product_id,
            "reward_quantity": target.reward_quantity,
            "discount_amount": _str_or_none(target.discount_amount),
            "discount_percentage": _str_or_none(target.discount_percentage),
            "discount_sats": target.discount_sats,
            "min_amount_incl": str(target.min_amount_incl),
            "is_active": target.is_active,
            "max_uses": target.max_uses,
            "allows_post": target.allows_post,
        },
        request=request,
    )
    return target


def toggle_promo_code(
    *, tenant: Tenant, actor: Actor, promo: PromoCode, request: HttpRequest | None = None
) -> PromoCode:
    """Aan of uit; ook dit is een gebruikersactie en wordt gelogd."""
    promo.is_active = not promo.is_active
    PromoCode.objects.for_tenant(tenant).filter(pk=promo.pk).update(is_active=promo.is_active)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="promo_code_toggled",
        target_type="promo_code",
        target_id=promo.pk,
        target_label=promo.code,
        changes={"is_active": promo.is_active},
        request=request,
    )
    return promo


def delete_promo_code(
    *, tenant: Tenant, actor: Actor, promo: PromoCode, request: HttpRequest | None = None
) -> None:
    """Weg alleen zonder verzilveringen; anders ``ValueError`` met de uitleg."""
    if promo.redemptions.exists():
        raise ValueError(IN_USE)
    code, pk = promo.code, promo.pk
    promo.delete()
    log_activity(
        tenant=tenant,
        actor=actor,
        action="promo_code_deleted",
        target_type="promo_code",
        target_id=pk,
        target_label=code,
        request=request,
    )
