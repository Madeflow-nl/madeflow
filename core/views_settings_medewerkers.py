"""Settings tab view for core: medewerkers."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import HttpRequest
from django.utils.translation import gettext

from core.forms import (
    MedewerkerDeactivateForm,
    MedewerkerInviteForm,
    MedewerkerPinResetForm,
    MedewerkerResendForm,
    MedewerkerRoleForm,
    MedewerkerTotpResetForm,
)
from core.models import TenantStaff
from core.role_labels import role_choices, role_label
from core.views_settings_base import SettingsTabView


class MedewerkersSettingsView(SettingsTabView):
    tab_slug = "medewerkers"

    def get_tab_context(self, request: HttpRequest) -> dict[str, Any]:
        tenant = request.tenant  # type: ignore[attr-defined]
        return {
            "staff_members": (
                TenantStaff.objects.filter(tenant=tenant)
                .select_related("user", "invited_by")
                .order_by("-is_active", "role", "user__first_name")
            ),
            "role_choices": role_choices(),
        }

    def handle_post(self, request: HttpRequest) -> str | None:
        """Dunne dispatcher: één handler per actie (houdt elke tak onder de radon-grens)."""
        tenant = request.tenant  # type: ignore[attr-defined]
        action = request.POST.get("action", "")
        handlers = {
            "invite": self._handle_invite,
            "change_role": self._handle_change_role,
            "deactivate": self._handle_deactivate,
            "resend": self._handle_resend,
            "reset_pin": self._handle_reset_pin,
            "reset_2fa": self._handle_reset_2fa,
        }
        handler = handlers.get(action)
        if handler is None:
            return None
        return handler(request, tenant)

    def _form_errors(self, request: HttpRequest, form: Any) -> None:
        for _field, errs in form.errors.items():
            for err in errs:
                messages.error(request, str(err))

    def _handle_invite(self, request: HttpRequest, tenant: Any) -> str:
        from core.services.staff_service import invite_staff

        form = MedewerkerInviteForm(request.POST, tenant=tenant)
        if not form.is_valid():
            self._form_errors(request, form)
            return "handled"

        d = form.cleaned_data
        try:
            staff = invite_staff(
                tenant=tenant,
                invited_by=request.user,  # type: ignore[arg-type]
                email=d["email"],
                name=d["name"],
                role=d["role"],
                request=request,
            )
            if getattr(staff, "mail_sent", True):
                messages.success(
                    request,
                    gettext("%(naam)s uitgenodigd als %(rol)s.")
                    % {
                        "naam": staff.user.get_full_name() or d["email"],
                        "rol": role_label(staff.role),
                    },
                )
            elif getattr(staff, "was_reactivated", False):
                messages.warning(
                    request, gettext("Heractiveerd, maar de mail kon niet verstuurd worden.")
                )
            else:
                messages.warning(
                    request, gettext("Uitgenodigd, maar de mail kon niet verstuurd worden.")
                )
        except ValidationError as e:
            messages.error(request, str(e.message if hasattr(e, "message") else e))
        return "handled"

    def _handle_change_role(self, request: HttpRequest, tenant: Any) -> str:
        from core.services.staff_service import change_role, zet_kassa_rechten

        role_form = MedewerkerRoleForm(request.POST, tenant=tenant)
        if not role_form.is_valid():
            self._form_errors(request, role_form)
            return "handled"

        d = role_form.cleaned_data
        try:
            staff = TenantStaff.objects.get(pk=d["staff_id"], tenant=tenant)
            change_role(
                staff=staff, new_role=d["role"], changed_by=request.user, request=request  # type: ignore[arg-type]
            )
            zet_kassa_rechten(
                staff=staff,
                rechten={
                    v: d.get(v, False) for v in ("mag_derving", "mag_kastelling", "mag_dagrapport")
                },
                changed_by=request.user,  # type: ignore[arg-type]
                request=request,
            )
            messages.success(
                request, gettext("Rol gewijzigd naar %(rol)s.") % {"rol": role_label(staff.role)}
            )
        except TenantStaff.DoesNotExist:
            messages.error(request, gettext("Medewerker niet gevonden."))
        except ValidationError as e:
            messages.error(request, str(e.message if hasattr(e, "message") else e))
        return "handled"

    def _handle_deactivate(self, request: HttpRequest, tenant: Any) -> str:
        from core.services.staff_service import deactivate_staff

        deact_form = MedewerkerDeactivateForm(request.POST, tenant=tenant)
        if not deact_form.is_valid():
            messages.error(request, gettext("Medewerker niet gevonden."))
            return "handled"

        d = deact_form.cleaned_data
        try:
            staff = TenantStaff.objects.get(pk=d["staff_id"], tenant=tenant)
            deactivate_staff(staff=staff, deactivated_by=request.user, request=request)  # type: ignore[arg-type]
            messages.success(
                request,
                gettext("%(naam)s is gedeactiveerd.")
                % {"naam": staff.user.get_full_name() or staff.user.email},
            )
        except TenantStaff.DoesNotExist:
            messages.error(request, gettext("Medewerker niet gevonden."))
        except ValidationError as e:
            messages.error(request, str(e.message if hasattr(e, "message") else e))
        return "handled"

    def _handle_resend(self, request: HttpRequest, tenant: Any) -> str:
        from core.services.staff_service import resend_password_link

        resend_form = MedewerkerResendForm(request.POST, tenant=tenant)
        if not resend_form.is_valid():
            self._form_errors(request, resend_form)
            return "handled"

        d = resend_form.cleaned_data
        try:
            staff = TenantStaff.objects.get(pk=d["staff_id"], tenant=tenant)
            mail_ok = resend_password_link(
                staff=staff, resent_by=request.user, request=request  # type: ignore[arg-type]
            )
            if not mail_ok:
                messages.warning(
                    request,
                    gettext("De mail kon niet verstuurd worden, probeer het later opnieuw."),
                )
            elif staff.accepted_at:
                messages.success(
                    request,
                    gettext("Nieuwe wachtwoord-link gestuurd naar %(email)s.")
                    % {"email": staff.user.email},
                )
            else:
                messages.success(
                    request,
                    gettext("Uitnodiging opnieuw gestuurd naar %(email)s.")
                    % {"email": staff.user.email},
                )
        except TenantStaff.DoesNotExist:
            messages.error(request, gettext("Medewerker niet gevonden."))
        except ValidationError as e:
            messages.error(request, str(e.message if hasattr(e, "message") else e))
        return "handled"

    def _handle_reset_pin(self, request: HttpRequest, tenant: Any) -> str:
        from kassa.services.pin_auth import reset_pin

        reset_form = MedewerkerPinResetForm(request.POST, tenant=tenant)
        if not reset_form.is_valid():
            self._form_errors(request, reset_form)
            return "handled"

        actor = request.user if request.user.is_authenticated else None
        reset_pin(reset_form.staff, actor=actor, request=request)
        messages.success(
            request,
            gettext("Pincode van %(naam)s gewist. De medewerker logt nu weer met wachtwoord in.")
            % {"naam": reset_form.staff.user.get_username()},
        )
        return "handled"

    def _handle_reset_2fa(self, request: HttpRequest, tenant: Any) -> str:
        from accounts.services.totp import reset_totp

        totp_form = MedewerkerTotpResetForm(request.POST, tenant=tenant)
        if not totp_form.is_valid():
            self._form_errors(request, totp_form)
            return "handled"

        reset_totp(
            staff=totp_form.staff,
            tenant=tenant,
            actor=request.user,
            request=request,
        )
        messages.success(
            request,
            gettext(
                "Tweestapsverificatie van %(naam)s gereset. "
                "Bij de volgende login schrijft de medewerker opnieuw in."
            )
            % {"naam": totp_form.staff.user.get_username()},
        )
        return "handled"
