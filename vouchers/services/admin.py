"""Beheer van cadeaubonnen door de eigenaar: aanzetten, overzicht, blokkeren, overnemen.

Alles hier is een bewuste handeling van de eigenaar in de backoffice en wordt gelogd, nooit met
de code van een bon (alleen de laatste vier tekens).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Count, Prefetch, Q, Sum
from django.utils import timezone
from django.utils.translation import gettext, gettext_noop

from core.constants import GIFT_VOUCHER_LEDGER_CATEGORY
from core.services.activity_log import log_activity
from vouchers.forms import MAX_VALID_MONTHS, MIN_VALID_MONTHS
from vouchers.models import GiftVoucher, GiftVoucherMutation
from vouchers.services.codes import new_voucher_code, voucher_digest
from vouchers.services.issuance import package_books_vouchers
from vouchers.services.single_purpose import booking_ready, rate_label

if TYPE_CHECKING:
    from django.contrib.auth.models import AbstractBaseUser, AnonymousUser
    from django.http import HttpRequest

    from core.models import Tenant

PAGE_SIZE = 50
_ZERO = Decimal("0.00")

NO_PACKAGE = gettext_noop(
    "Cadeaubonnen kunnen nog niet met dit boekhoudpakket. Vraag MadeFlow wanneer dat kan."
)
BAD_MONTHS = gettext_noop("Een cadeaubon is minimaal 24 maanden geldig.")
NOT_ENABLED = gettext_noop("Zet cadeaubonnen eerst aan.")
BAD_AMOUNT = gettext_noop("Het saldo moet hoger zijn dan € 0.")
NOT_FOUND = gettext_noop("Cadeaubon niet gevonden.")

STATUS_ACTIVE, STATUS_EMPTY, STATUS_EXPIRED, STATUS_BLOCKED = (
    "actief",
    "leeg",
    "verlopen",
    "geblokkeerd",
)


class VoucherAdminError(ValueError):
    """Deze beheerhandeling kan niet; de tekst is voor de eigenaar."""

    def __init__(self, message: str) -> None:
        super().__init__(gettext(message))


@dataclass(frozen=True)
class VoucherRow:
    voucher: GiftVoucher
    status: str
    order_number: str
    mutations: list[GiftVoucherMutation]
    can_mail: bool  # verkocht buiten de kassa: de koper kreeg de code per mail
    tarief: str = ""  # enkelvoudige bon: "9%"; leeg voor een gewone bon


@dataclass(frozen=True)
class VoucherOverview:
    rows: list[VoucherRow]
    outstanding: Decimal  # saldo op gewone bonnen: wat de boekhouding als tegoed hoort te hebben
    usable: Decimal  # daarvan nu te besteden (niet verlopen, niet geblokkeerd)
    usable_count: int
    total_count: int
    page: int
    pages: int


def _status(voucher: GiftVoucher) -> str:
    if voucher.blocked_at is not None:
        return STATUS_BLOCKED
    if voucher.is_expired():
        return STATUS_EXPIRED
    return STATUS_ACTIVE if voucher.balance > 0 else STATUS_EMPTY


def voucher_overview(tenant: Tenant, page: int = 1) -> VoucherOverview:
    """De bonnen van deze bakkerij, nieuwste eerst, met wat er nog in omloop is.

    Drie query's ongeacht het aantal bonnen: de totalen, één pagina bonnen met hun orderregel
    en bestelling, en de mutaties van die pagina. Het saldo op alle bonnen samen hoort gelijk te
    zijn aan de rekening voor cadeaubonnen: ook een verlopen of geblokkeerde bon blijft tegoed
    tot de boekhouder hem afboekt. Daarnaast wat er nu echt mee betaald kan worden.
    """
    vandaag = timezone.localdate()
    bruikbaar = Q(blocked_at__isnull=True, balance__gt=0) & (
        Q(valid_until__isnull=True) | Q(valid_until__gte=vandaag)
    )
    totalen = GiftVoucher.objects.for_tenant(tenant).aggregate(
        # Tegoed: alleen gewone bonnen. Een enkelvoudige bon is al omzet (btw bij verkoop).
        saldo=Sum("balance", filter=Q(vat_rate__isnull=True)),
        te_besteden=Sum("balance", filter=bruikbaar),
        bruikbaar=Count("pk", filter=bruikbaar),
        alle=Count("pk"),
    )
    pages = max(1, -(-totalen["alle"] // PAGE_SIZE))
    page = min(max(page, 1), pages)
    start = (page - 1) * PAGE_SIZE
    bonnen = (
        GiftVoucher.objects.for_tenant(tenant)
        .select_related("order_line__order")
        .prefetch_related(
            Prefetch(
                "mutations",
                queryset=GiftVoucherMutation.objects.for_tenant(tenant)
                .select_related("order")
                .order_by("created_at", "pk"),
            )
        )
        .order_by("-created_at", "-pk")[start : start + PAGE_SIZE]
    )
    rows = [
        VoucherRow(
            voucher=bon,
            status=_status(bon),
            order_number=(bon.order_line.order.order_number or "") if bon.order_line else "",
            mutations=list(bon.mutations.all()),
            can_mail=bool(bon.order_line and bon.order_line.order.fulfilment_type != "counter"),
            tarief=rate_label(bon.vat_rate) if bon.vat_rate is not None else "",
        )
        for bon in bonnen
    ]
    return VoucherOverview(
        rows=rows,
        outstanding=totalen["saldo"] or _ZERO,
        usable=totalen["te_besteden"] or _ZERO,
        usable_count=totalen["bruikbaar"],
        total_count=totalen["alle"],
        page=page,
        pages=pages,
    )


def save_voucher_settings(
    *,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    enabled: bool,
    valid_months: int | None,
    request: HttpRequest | None = None,
    single_purpose_ids: list[int] | None = None,
) -> None:
    """Zet cadeaubonnen aan of uit en bewaar de geldigheid van nieuwe bonnen.

    Aanzetten weigert als het boekhoudpakket het tegoed niet kan boeken. Uitzetten mag altijd:
    bestaande bonnen blijven staan, maar verkopen en inwisselen stopt.

    Raises:
        VoucherAdminError: pakket kan het niet, of een geldigheid buiten 24 tot 120 maanden.
    """
    if valid_months is not None and not MIN_VALID_MONTHS <= valid_months <= MAX_VALID_MONTHS:
        raise VoucherAdminError(BAD_MONTHS)
    if enabled and not package_books_vouchers(tenant):
        raise VoucherAdminError(NO_PACKAGE)
    was = {
        "enabled": tenant.gift_vouchers_enabled,
        "valid_months": tenant.gift_voucher_valid_months,
    }
    tenant.gift_vouchers_enabled = enabled
    tenant.gift_vouchers_in_use = tenant.gift_vouchers_in_use or enabled
    tenant.gift_voucher_valid_months = valid_months
    tenant.save(
        update_fields=["gift_vouchers_enabled", "gift_vouchers_in_use", "gift_voucher_valid_months"]
    )
    if single_purpose_ids is not None and booking_ready():
        # Zolang de boeking bij inwisselen er niet is, blokkeert een vinkje hier elke verkoop
        # uit die categorie (kassa, webshop, vaste bestellingen); het scherm toont het dan niet.
        _save_single_purpose(tenant, single_purpose_ids)
    log_activity(
        tenant=tenant,
        actor=actor,
        action="gift_vouchers_settings",
        target_type="tenant",
        target_id=tenant.pk,
        target_label="Cadeaubonnen",
        changes={"was": was, "nu": {"enabled": enabled, "valid_months": valid_months}},
        request=request,
    )


def _save_single_purpose(tenant: Tenant, ids: list[int]) -> None:
    """Zet precies deze categorieën op enkelvoudige bon; nooit een categorie met tegoedbon."""
    from products.models import ProductCategory

    eigen = ProductCategory.objects.for_tenant(tenant)
    eigen.filter(single_purpose_voucher=True).exclude(pk__in=ids).update(
        single_purpose_voucher=False
    )
    eigen.filter(pk__in=ids).exclude(ledger_category=GIFT_VOUCHER_LEDGER_CATEGORY).update(
        single_purpose_voucher=True
    )


def _own(tenant: Tenant, voucher: GiftVoucher) -> GiftVoucher:
    if voucher.tenant_id != tenant.pk:
        raise VoucherAdminError(NOT_FOUND)
    return voucher


def _set_blocked(
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    voucher: GiftVoucher,
    blocked: bool,
    request: HttpRequest | None,
) -> None:
    voucher = _own(tenant, voucher)
    voucher.blocked_at = timezone.now() if blocked else None
    voucher.save(update_fields=["blocked_at"])
    log_activity(
        tenant=tenant,
        actor=actor,
        action="gift_voucher_blocked" if blocked else "gift_voucher_unblocked",
        target_type="gift_voucher",
        target_id=voucher.pk,
        target_label=str(voucher),
        changes={"balance": str(voucher.balance)},
        request=request,
    )


def block_voucher(
    *,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    voucher: GiftVoucher,
    request: HttpRequest | None = None,
) -> None:
    """Blokkeer een bon (kwijt, gestolen, fout verkocht): er kan niet meer mee betaald worden."""
    _set_blocked(tenant, actor, voucher, True, request)


def unblock_voucher(
    *,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    voucher: GiftVoucher,
    request: HttpRequest | None = None,
) -> None:
    """Maak een geblokkeerde bon weer bruikbaar; het saldo is ongewijzigd."""
    _set_blocked(tenant, actor, voucher, False, request)


@transaction.atomic
def import_voucher(
    *,
    tenant: Tenant,
    actor: AbstractBaseUser | AnonymousUser | None,
    amount: Decimal,
    valid_until: date | None,
    request: HttpRequest | None = None,
) -> tuple[GiftVoucher, str]:
    """Neem een bon uit de vorige kassa over: een nieuwe bon met dit saldo, zonder verkoop.

    Dit is beginsaldo, geen omzet en geen ontvangst: de boekhouder zet het bedrag als
    beginbalans op de rekening voor cadeaubonnen. Geeft de bon en zijn nieuwe code terug; de
    code wordt één keer aan de eigenaar getoond en niet gelogd.

    Raises:
        VoucherAdminError: cadeaubonnen staan uit, of het saldo is niet hoger dan nul.
    """
    if not tenant.gift_vouchers_enabled:
        raise VoucherAdminError(NOT_ENABLED)
    if amount <= 0:
        raise VoucherAdminError(BAD_AMOUNT)
    code = new_voucher_code(tenant)
    voucher = GiftVoucher.objects.create(
        tenant=tenant,
        code=code,
        code_digest=voucher_digest(tenant, code),
        code_tail=code[-4:],
        initial_amount=amount,
        balance=amount,
        valid_until=valid_until,
        origin=GiftVoucher.Origin.IMPORT,
    )
    GiftVoucherMutation.objects.create(
        tenant=tenant,
        voucher=voucher,
        kind=GiftVoucherMutation.Kind.IMPORT,
        amount=amount,
        actor=actor if isinstance(actor, User) else None,
    )
    log_activity(
        tenant=tenant,
        actor=actor,
        action="gift_voucher_imported",
        target_type="gift_voucher",
        target_id=voucher.pk,
        target_label=str(voucher),
        changes={"amount": str(amount), "valid_until": str(valid_until or "")},
        request=request,
    )
    return voucher, code
