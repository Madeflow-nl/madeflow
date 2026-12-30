"""Settings tab view voor core: beveiliging (2FA-hoofdschakelaar + per-rol-plicht).

Alleen HTTP/binding/redirect: de Form valideert (buitendeur), de service muteert en
audit (fail-closed vangnet, zie ``core/services/totp_policy_service.py``). Auth is
owner-only via ``SettingsRouterView`` (geen auth-mixin op deze class).
"""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils.translation import gettext

from core.forms import BeveiligingForm
from core.models import TenantStaff, TenantStaffTotpPolicy
from core.services.totp_policy_service import set_role_policy, set_totp_master
from core.views_settings_base import SettingsTabView


class BeveiligingSettingsView(SettingsTabView):
    tab_slug = "beveiliging"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        required_by_role = {
            policy.role: policy.required
            for policy in TenantStaffTotpPolicy.objects.for_tenant(tenant)
        }
        return {
            "totp_active": tenant.totp_active,
            # Default True = secure by default; toont de stand zoals de seed 'm zet.
            "baker_required": required_by_role.get(TenantStaff.ROLE_BAKER, True),
            "employee_required": required_by_role.get(TenantStaff.ROLE_EMPLOYEE, True),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        tenant = request.tenant  # type: ignore[attr-defined]
        form = BeveiligingForm(request.POST, tenant=tenant)
        if not form.is_valid():
            for errors in form.errors.values():
                for err in errors:
                    messages.error(request, str(err))
            return "handled"

        data = form.cleaned_data
        try:
            set_totp_master(
                tenant=tenant,
                active=data["totp_active"],
                actor=request.user,  # type: ignore[arg-type]
                confirm=data["confirm_master_off"],
                request=request,
            )
            set_role_policy(
                tenant=tenant,
                role=TenantStaff.ROLE_BAKER,
                required=data["baker_required"],
                actor=request.user,  # type: ignore[arg-type]
                request=request,
            )
            set_role_policy(
                tenant=tenant,
                role=TenantStaff.ROLE_EMPLOYEE,
                required=data["employee_required"],
                actor=request.user,  # type: ignore[arg-type]
                request=request,
            )
            messages.success(request, gettext("Beveiligingsinstellingen opgeslagen."))
        except ValidationError as e:
            messages.error(request, str(e.message if hasattr(e, "message") else e))
        return "handled"
