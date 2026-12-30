"""Settings-tab "Cadeaubonnen": alleen HTTP; regels en logging in vouchers.services.admin."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.http import HttpRequest
from django.utils.translation import gettext as _

from core.views_settings_base import SettingsTabView
from vouchers.forms import (
    MAX_IMPORT_AMOUNT,
    VoucherActionForm,
    VoucherImportForm,
    VoucherPageForm,
    VoucherSettingsForm,
    single_purpose_choices,
)
from vouchers.models import GiftVoucher
from vouchers.services.admin import (
    VoucherAdminError,
    block_voucher,
    import_voucher,
    save_voucher_settings,
    unblock_voucher,
    voucher_overview,
)
from vouchers.services.issuance import package_books_vouchers
from vouchers.services.mail import resend_voucher_mail
from vouchers.services.single_purpose import booking_ready

NEW_CODE_KEY = "voucher_import_code"


def _report_errors(request: HttpRequest, form: Any) -> None:
    for errs in form.errors.values():
        for err in errs:
            messages.error(request, str(err))


class VoucherSettingsView(SettingsTabView):
    tab_slug = "cadeaubonnen"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        page = VoucherPageForm(request.GET, tenant=tenant).page()
        return {
            "voucher_new_code": request.session.pop(NEW_CODE_KEY, ""),
            "voucher_overview": voucher_overview(tenant, page),
            "voucher_package_ok": package_books_vouchers(tenant),
            "voucher_max_import": MAX_IMPORT_AMOUNT,
            # Verborgen zolang de boeking bij inwisselen er niet is (zie ``booking_ready``).
            "voucher_single_purpose_choices": (
                single_purpose_choices(tenant) if booking_ready() else []
            ),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        action = request.POST.get("action", "")
        if action == "settings":
            self._settings(request)
        elif action == "import":
            self._import(request)
        elif action in ("block", "unblock"):
            self._block(request, blocked=action == "block")
        elif action == "mail":
            self._mail(request)
        return "handled"

    def _settings(self, request: HttpRequest) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = VoucherSettingsForm(request.POST, tenant=tenant)
        if not form.is_valid():
            _report_errors(request, form)
            return
        try:
            save_voucher_settings(
                tenant=tenant,
                actor=request.user,
                enabled=form.cleaned_data["enabled"],
                valid_months=form.cleaned_data["valid_months"],
                request=request,
                single_purpose_ids=[c.pk for c in form.cleaned_data["single_purpose"]],
            )
        except VoucherAdminError as exc:
            messages.error(request, str(exc))
            return
        if form.cleaned_data["enabled"]:
            messages.success(request, _("Cadeaubonnen staan aan."))
        else:
            messages.success(request, _("Cadeaubonnen staan uit."))

    def _import(self, request: HttpRequest) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = VoucherImportForm(request.POST, tenant=tenant)
        if not form.is_valid():
            _report_errors(request, form)
            return
        try:
            _voucher, code = import_voucher(
                tenant=tenant,
                actor=request.user,
                amount=form.cleaned_data["amount"],
                valid_until=form.cleaned_data["valid_until"],
                request=request,
            )
        except VoucherAdminError as exc:
            messages.error(request, str(exc))
            return
        # De enige keer dat de code in de backoffice staat: één keer op de pagina (geen toast, die
        # verdwijnt), daarna uit de sessie. De eigenaar schrijft hem op de bon.
        request.session[NEW_CODE_KEY] = code
        messages.success(request, _("Bon overgenomen."))

    def _find(self, request: HttpRequest) -> GiftVoucher | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = VoucherActionForm(request.POST, tenant=tenant)
        voucher: GiftVoucher | None = None
        if form.is_valid():
            voucher = (
                GiftVoucher.objects.for_tenant(tenant)
                .select_related("order_line__order__customer")
                .filter(pk=form.cleaned_data["item_id"])
                .first()
            )
        if voucher is None:
            messages.error(request, _("Cadeaubon niet gevonden."))
        return voucher

    def _mail(self, request: HttpRequest) -> None:
        """De bonmail van een webshopbestelling opnieuw sturen (mail kwijt, adres hersteld)."""
        voucher = self._find(request)
        if voucher is None:
            return
        order = voucher.order_line.order if voucher.order_line else None
        if order is not None and resend_voucher_mail(order, actor=request.user):
            messages.success(request, _("De bonmail is opnieuw verstuurd."))
        else:
            messages.error(request, _("Bij deze bon hoort geen bestelling met een e-mailadres."))

    def _block(self, request: HttpRequest, *, blocked: bool) -> None:
        tenant = request.tenant  # type: ignore[attr-defined]
        voucher = self._find(request)
        if voucher is None:
            return
        if blocked:
            block_voucher(tenant=tenant, actor=request.user, voucher=voucher, request=request)
            messages.success(
                request, _("Bon ...%(bon)s is geblokkeerd.") % {"bon": voucher.code_tail}
            )
        else:
            unblock_voucher(tenant=tenant, actor=request.user, voucher=voucher, request=request)
            messages.success(
                request, _("Bon ...%(bon)s kan weer gebruikt worden.") % {"bon": voucher.code_tail}
            )
