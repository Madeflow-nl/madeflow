"""Service laag voor TenantStaff beheer."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext

from core.models import TenantStaff
from core.services.activity_log import log_activity
from core.services.host_urls import kassa_url_for_tenant
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import revoke_device

if TYPE_CHECKING:
    from django.contrib.auth.tokens import PasswordResetTokenGenerator
    from django.http import HttpRequest

    from core.models import Tenant


def invite_staff(
    *,
    tenant: Tenant,
    invited_by: User,
    email: str,
    name: str,
    role: str,
    request: HttpRequest | None = None,
) -> TenantStaff:
    """Nodig een medewerker uit voor een tenant.

    Als de User al bestaat, maak alleen een TenantStaff record.
    Als de User niet bestaat, maak User met unusable password.
    Stuurt een uitnodigingsemail.

    Returns:
        Het aangemaakte TenantStaff record.

    Raises:
        ValidationError: als email al gekoppeld is aan deze tenant.
    """
    email = email.lower().strip()

    # Check of er al een TenantStaff record bestaat
    existing: TenantStaff | None = TenantStaff.objects.filter(
        user__email=email, tenant=tenant
    ).first()
    if existing:
        if existing.is_active:
            raise ValidationError(
                gettext("%(email)s is al medewerker van %(bakkerij)s.")
                % {"email": email, "bakkerij": tenant.name}
            )
        else:
            # Heractiveer gedeactiveerde medewerker. invited_at/invited_by verversen,
            # anders toont de kaart een uitnodiging van (mogelijk) een jaar geleden.
            existing.is_active = True
            existing.role = role
            existing.invited_at = timezone.now()
            existing.invited_by = invited_by
            existing.save(
                update_fields=["is_active", "role", "invited_at", "invited_by", "updated_at"]
            )
            log_activity(
                tenant=tenant,
                actor=invited_by,
                action="staff_reactivated",
                target_type="tenant_staff",
                target_id=existing.pk,
                target_label=email,
                request=request,
            )
            # Heractiveerde medewerker krijgt weer een mail; weer-toegang-variant als
            # hij al een bruikbaar wachtwoord had, anders de uitnodig-variant.
            existing.mail_sent = _send_staff_mail(  # type: ignore[attr-defined]
                existing, tenant, returning=existing.user.has_usable_password()
            )
            existing.was_reactivated = True  # type: ignore[attr-defined]
            return existing

    with transaction.atomic():
        # Zoek of maak User
        user, user_created = User.objects.get_or_create(
            email=email,
            defaults={
                "username": email,
                "first_name": name.split()[0] if name else "",
                "last_name": " ".join(name.split()[1:]) if name and len(name.split()) > 1 else "",
                "is_staff": True,
                "is_active": True,
            },
        )
        if user_created:
            user.set_unusable_password()
            user.save()

        # Maak TenantStaff record
        staff = TenantStaff.objects.create(
            user=user,
            tenant=tenant,
            role=role,
            invited_by=invited_by,
            invited_at=timezone.now(),
        )

    # Log de actie
    log_activity(
        tenant=tenant,
        actor=invited_by,
        action="staff_invited",
        target_type="tenant_staff",
        target_id=staff.pk,
        target_label=f"{name} ({email}) als {staff.get_role_display()}",
        request=request,
    )

    # Stuur de juiste uitnodigingsmail (rol-gebaseerde afzender, zie _send_staff_mail).
    # Verse invite = altijd de uitnodig-variant (returning=False), ook als de user
    # elders al een wachtwoord heeft.
    staff.mail_sent = _send_staff_mail(staff, tenant, returning=False)  # type: ignore[attr-defined]
    staff.was_reactivated = False  # type: ignore[attr-defined]

    return staff


def change_role(
    *,
    staff: TenantStaff,
    new_role: str,
    changed_by: User,
    request: HttpRequest | None = None,
) -> None:
    """Wijzig de rol van een medewerker.

    Raises:
        ValidationError: als dit de laatste actieve eigenaar zou degraderen.
    """
    old_role = staff.role
    if old_role == new_role:
        return

    if staff.role == TenantStaff.ROLE_OWNER and new_role != TenantStaff.ROLE_OWNER:
        other_owners = (
            TenantStaff.objects.filter(
                tenant=staff.tenant,
                role=TenantStaff.ROLE_OWNER,
                is_active=True,
            )
            .exclude(pk=staff.pk)
            .count()
        )
        if other_owners == 0:
            raise ValidationError(
                gettext(
                    "Je kunt de laatste eigenaar niet degraderen. "
                    "Wijs eerst een andere eigenaar aan."
                )
            )

    staff.role = new_role
    staff.save(update_fields=["role", "updated_at"])

    log_activity(
        tenant=staff.tenant,
        actor=changed_by,
        action="staff_role_changed",
        target_type="tenant_staff",
        target_id=staff.pk,
        target_label=staff.user.get_full_name() or staff.user.email,
        changes={"role": {"old": old_role, "new": new_role}},
        request=request,
    )


def deactivate_staff(
    *,
    staff: TenantStaff,
    deactivated_by: User,
    request: HttpRequest | None = None,
) -> None:
    """Deactiveer een medewerker. Verwijdert nooit.

    Trekt ook de kassa-apparaten in die deze medewerker bij deze bakkerij
    vertrouwde, anders houdt een oud-medewerker zijn pincode-scherm.

    Raises:
        ValidationError: als dit de laatste actieve eigenaar is.
    """
    if staff.role == TenantStaff.ROLE_OWNER:
        other_owners = (
            TenantStaff.objects.filter(
                tenant=staff.tenant,
                role=TenantStaff.ROLE_OWNER,
                is_active=True,
            )
            .exclude(pk=staff.pk)
            .count()
        )
        if other_owners == 0:
            raise ValidationError(
                gettext(
                    "Je kunt de laatste eigenaar niet deactiveren. "
                    "Wijs eerst een andere eigenaar aan."
                )
            )

    staff.is_active = False
    staff.save(update_fields=["is_active", "updated_at"])

    devices = KassaTrustedDevice.objects.for_tenant(staff.tenant).filter(
        user=staff.user, revoked_at__isnull=True
    )
    for device in devices:
        revoke_device(device, actor=deactivated_by, request=request)

    log_activity(
        tenant=staff.tenant,
        actor=deactivated_by,
        action="staff_deactivated",
        target_type="tenant_staff",
        target_id=staff.pk,
        target_label=staff.user.get_full_name() or staff.user.email,
        request=request,
    )


def resend_password_link(
    *,
    staff: TenantStaff,
    resent_by: User,
    request: HttpRequest | None = None,
) -> bool:
    """Stuur een verse toegang-mail naar een actieve medewerker.

    Kiest de mail-variant op ``accepted_at`` (nooit geaccepteerd = uitnodigingsmail,
    anders de weer-toegang/link-mail) en de afzender op de rol (via
    ``_send_staff_mail``). Returnt het ``send_email``-succes; ``False`` = stille
    mislukking (de view toont dan een waarschuwing).

    Raises:
        ValidationError: als de medewerker inactief is (fail-closed vangnet; de
            buitendeur ``MedewerkerResendForm`` weigert dit al netjes).
    """
    if not staff.is_active:
        raise ValidationError(
            gettext(
                "Deze medewerker is gedeactiveerd. "
                "Nodig hem opnieuw uit om weer toegang te geven."
            )
        )

    mail_ok = _send_staff_mail(staff, staff.tenant, returning=bool(staff.accepted_at))

    log_activity(
        tenant=staff.tenant,
        actor=resent_by,
        action="staff_link_resent",
        target_type="tenant_staff",
        target_id=staff.pk,
        target_label=staff.user.get_full_name() or staff.user.email,
        request=request,
    )

    return mail_ok


def _send_staff_mail(staff: TenantStaff, tenant: Tenant, *, returning: bool) -> bool:
    """Kies en verstuur de juiste staff-mail; geef het ``send_email``-succes terug.

    De afzender hangt aan de ROL (besluit 2026-06-11):

    * **Eigenaar** wordt door MadeFlow onboard -> platform-mail van "MadeFlow
      MadeFlow" (``tenant=None``).
    * **Medewerker** (Kassa/Medewerker/Bakker) wordt door de baas uitgenodigd ->
      tenant-branded mail van de bakkerij zelf.

    ``returning`` kiest de copy-variant en wordt door de caller bepaald, want het
    signaal verschilt per flow: verse invite altijd ``False`` (uitnodig-variant,
    ook als de user elders al een wachtwoord heeft); heractivatie =
    ``has_usable_password()``; resend = ``bool(accepted_at)``. True = "je kunt
    weer inloggen", False = "kies een wachtwoord / je hebt toegang gekregen".
    """
    if staff.role == TenantStaff.ROLE_OWNER:
        if returning:
            return _send_owner_password_link_email(staff, tenant)
        return _send_invitation_email(staff, tenant)
    return _send_member_access_email(staff, tenant, returning=returning)


def _staff_token_url(
    staff: TenantStaff,
    tenant: Tenant,
    *,
    token_generator: PasswordResetTokenGenerator | None = None,
    timeout_seconds: int | None = None,
) -> tuple[str, int]:
    """Bouw de wachtwoord-instellen-link en de geldigheidsduur in uren.

    Standaard de uitnodiging: ``default_token_generator``, verloopt na
    ``PASSWORD_RESET_TIMEOUT``. Voor "wachtwoord vergeten" geeft de aanroeper de
    generator en geldigheid uit ``core.services.staff_forgot_token`` mee; de
    hostkeuze per rol is voor beide gelijk.
    """
    from django.conf import settings as django_settings
    from django.contrib.auth.tokens import default_token_generator
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode

    uid = urlsafe_base64_encode(force_bytes(staff.user.pk))
    token = (token_generator or default_token_generator).make_token(staff.user)

    # Cashier (10) + employee (20) zetten hun wachtwoord op de KASSA-host en
    # landen meteen in hun werkplek (Optie 2; de sessie is host-only, dus geen
    # stille cross-host redirect). Bakker (30) + eigenaar (40) blijven de
    # backoffice-host. Token + uid zijn identiek; alleen host + pad verschillen.
    if staff.role in (TenantStaff.ROLE_CASHIER, TenantStaff.ROLE_EMPLOYEE):
        set_password_url = f"{kassa_url_for_tenant(tenant)}/wachtwoord-instellen/{uid}/{token}/"
    else:
        set_password_url = (
            f"{tenant.get_backoffice_url()}/account/wachtwoord-instellen/{uid}/{token}/"
        )

    if timeout_seconds is None:
        timeout_seconds = getattr(django_settings, "PASSWORD_RESET_TIMEOUT", 259200)
    return set_password_url, timeout_seconds // 3600


def _send_madeflow_staff_mail(
    staff: TenantStaff,
    tenant: Tenant,
    *,
    template_name: str,
    subject: str,
    email_type: str,
) -> bool:
    """Platform-mail aan de eigenaar (onboarding/weer-toegang) namens het platformcontact.

    Naam, foto, telefoon en afzender komen uit ``platform_contact``; leeg = dat blok
    valt weg en de mail gaat via ``DEFAULT_FROM_EMAIL``. Returnt of ``send_email``
    slaagde (False = stille mislukking, zie de view).
    """
    from core.services.platform_contact import platform_contact, platform_sender
    from notifications.services import send_email

    contact = platform_contact()
    from_email, reply_to = platform_sender()

    set_password_url, token_expiry_hours = _staff_token_url(staff, tenant)
    context = {
        "subject": subject,
        "name": staff.user.get_full_name() or staff.user.email,
        "tenant_name": tenant.name,
        "role": staff.get_role_display(),
        "set_password_url": set_password_url,
        "backoffice_url": tenant.get_backoffice_url(),
        "token_expiry_hours": token_expiry_hours,
        "contact_name": contact.name,
        "contact_photo_url": contact.photo_url,
        "support_phone": contact.phone_display,
        "support_phone_clean": contact.phone,
    }

    return send_email(
        template_name=template_name,
        context=context,
        recipient_email=staff.user.email,
        subject=subject,
        from_email=from_email,
        reply_to=reply_to,
        tenant=None,
        email_type=email_type,
        communication_context=_staff_mail_context(staff, tenant),
    )


def _staff_mail_context(staff: TenantStaff, tenant: Tenant) -> Any:
    """Mailcontext in de werktaal van de medewerker (COMMIT_77C003).

    Elke toegang-mail is een eigen event, met een unieke ID zonder token of adres. De
    werktaal valt onder de vrijgaveregel; `None` (uitrol uit of fout) laat de mail NL.
    """
    from uuid import uuid4

    from notifications.services.communication_context import context_voor_queue

    return context_voor_queue(
        tenant=tenant,
        event_key=f"staff-access:{staff.pk}:{uuid4().hex}",
        recipient=staff.user.email,
        staff=staff,
    )


def _send_invitation_email(staff: TenantStaff, tenant: Tenant) -> bool:
    """Eigenaar-onboarding: MadeFlow-uitnodiging ("je webshop staat klaar")."""
    return _send_madeflow_staff_mail(
        staff,
        tenant,
        template_name="emails/staff_invitation.html",
        subject=f"Je webshop voor {tenant.name} staat klaar",
        email_type="staff_invitation",
    )


def _send_owner_password_link_email(staff: TenantStaff, tenant: Tenant) -> bool:
    """Eigenaar komt terug: MadeFlow weer-toegang-mail ("je kunt weer inloggen")."""
    return _send_madeflow_staff_mail(
        staff,
        tenant,
        template_name="emails/staff_password_link.html",
        subject=f"Je kunt weer inloggen bij {tenant.name}",
        email_type="staff_password_link",
    )


def _send_member_access_email(staff: TenantStaff, tenant: Tenant, *, returning: bool) -> bool:
    """Medewerker: tenant-branded mail van de bakkerij zelf (geen MadeFlow-afzender).

    ``returning`` kiest de begin-zin: True = "je kunt weer inloggen", False =
    "je hebt toegang gekregen". Returnt het ``send_email``-succes.
    """
    from branding.models import BrandKit
    from notifications.context import _build_brand_context
    from notifications.services import send_email

    set_password_url, token_expiry_hours = _staff_token_url(staff, tenant)
    if returning:
        subject = f"Je kunt weer inloggen bij {tenant.name}"
    else:
        subject = f"Je hebt toegang gekregen tot {tenant.name}"

    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "subject": subject,
            "preheader": subject,
            "name": staff.user.get_full_name() or staff.user.email,
            "role": staff.get_role_display(),
            "set_password_url": set_password_url,
            "token_expiry_hours": token_expiry_hours,
            "returning": returning,
        }
    )

    # tenant=<tenant>: afzender via _get_from_email(tenant) + tenant-mailgun-routing.
    return send_email(
        template_name="emails/staff_member_access.html",
        context=context,
        recipient_email=staff.user.email,
        subject=subject,
        tenant=tenant,
        email_type="staff_member_access",
        communication_context=_staff_mail_context(staff, tenant),
    )


def zet_kassa_rechten(
    *,
    staff: TenantStaff,
    rechten: dict[str, bool],
    changed_by: User,
    request: HttpRequest | None = None,
) -> None:
    """Zet de kassarechten van een medewerker (derving, kastelling, dagrapport).

    Ze tellen alleen voor een kassamedewerker (``kassa.rechten.mag``); voor andere rollen
    worden ze wel bewaard, zodat ze terug zijn als iemand weer kassamedewerker wordt.
    """
    velden = ("mag_derving", "mag_kastelling", "mag_dagrapport")
    wijzigingen = {
        veld: {"oud": getattr(staff, veld), "nieuw": bool(rechten.get(veld))}
        for veld in velden
        if getattr(staff, veld) != bool(rechten.get(veld))
    }
    if not wijzigingen:
        return
    for veld, w in wijzigingen.items():
        setattr(staff, veld, w["nieuw"])
    staff.save(update_fields=[*wijzigingen, "updated_at"])
    log_activity(
        tenant=staff.tenant,
        actor=changed_by,
        action="staff_kassa_rechten_gewijzigd",
        target_type="tenant_staff",
        target_id=staff.pk,
        target_label=staff.user.get_full_name() or staff.user.get_username(),
        changes=wijzigingen,
        request=request,
    )
